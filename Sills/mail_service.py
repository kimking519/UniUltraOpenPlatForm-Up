"""
邮件服务层
SmartMail Integration - Mail Service Layer

IMAP/SMTP 客户端实现，支持后台同步
"""
import imaplib

# 增加 IMAP 行长度限制，避免大量UID时 "got more than 1000000 bytes" 错误
imaplib._MAXLINE = 10 * 1024 * 1024  # 10MB

import base64
import gc
import os
import re
import smtplib
import time
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from email.mime.image import MIMEImage
from email.header import decode_header
from email.utils import parseaddr
import email
from datetime import datetime
from typing import Dict, Any, List, Optional
import uuid
import threading

from Sills.db_mail import (
    save_email, get_mail_config, acquire_sync_lock,
    release_sync_lock, update_mail_sync_status, recover_orphaned_syncs,
    update_sync_progress, get_sync_days, get_sync_date_range
)

# 全局取消同步标志（使用线程锁保证线程安全）
_cancel_sync_flag = threading.Event()


_STATIC_IMAGES_ROOT = os.path.abspath(
    os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static", "images")
)


def _build_html_mime_part(html_body: str):
    """将 HTML 中的 /static/images/... 与 data:image/...;base64,... 自动转为标准 MIME CID 内嵌图片，
    确保 Outlook / Naver / Gmail / Apple Mail 等客户端 100% 清晰显示品牌图标。
    """
    if not html_body:
        return MIMEText("", "html", "utf-8")

    inline_parts: list[MIMEImage] = []
    cid_cache: dict[str, str] = {}

    def _register_image(cache_key: str, raw_bytes: bytes, subtype: str, filename: str) -> str:
        if cache_key in cid_cache:
            return cid_cache[cache_key]
        idx = len(inline_parts) + 1
        cid = f"unicorn_inline_{idx}_{uuid.uuid4().hex[:8]}@unicornsemi.com"
        norm_sub = "jpeg" if subtype.lower() in ("jpg", "jpeg") else (subtype.lower() or "png")
        img_part = MIMEImage(raw_bytes, _subtype=norm_sub)
        img_part.add_header("Content-ID", f"<{cid}>")
        img_part.add_header("Content-Disposition", "inline", filename=filename)
        inline_parts.append(img_part)
        cid_cache[cache_key] = cid
        return cid

    def _replace_src(match: re.Match) -> str:
        prefix, src_val, quote = match.group(1), match.group(2), match.group(3)
        raw_src = src_val.strip()

        # 1) 本地 /static/images/... 静态图片
        m_static = re.match(
            r"^(?:https?://(?:127\.0\.0\.1|localhost)(?::\d+)?)?/static/images/([^?#]+)",
            raw_src,
            flags=re.IGNORECASE,
        )
        if m_static:
            rel = m_static.group(1).replace("/", os.sep)
            full_path = os.path.abspath(os.path.join(_STATIC_IMAGES_ROOT, rel))
            try:
                if os.path.commonpath([full_path, _STATIC_IMAGES_ROOT]) == _STATIC_IMAGES_ROOT and os.path.isfile(full_path):
                    ext = os.path.splitext(full_path)[1].lstrip(".").lower() or "png"
                    with open(full_path, "rb") as f:
                        cid = _register_image(f"file:{full_path}", f.read(), ext, os.path.basename(full_path))
                    return f"{prefix}cid:{cid}{quote}"
            except Exception:
                return match.group(0)

        # 2) 内联 data:image/...;base64,... 图片
        m_data = re.match(r"^data:image/([a-zA-Z0-9+.-]+);base64,([A-Za-z0-9+/=\s]+)$", raw_src)
        if m_data:
            subtype = m_data.group(1).lower()
            try:
                raw_bytes = base64.b64decode(re.sub(r"\s+", "", m_data.group(2)))
                ext = "jpg" if subtype in ("jpg", "jpeg") else subtype
                cid = _register_image(f"data:{hash(raw_bytes)}", raw_bytes, subtype, f"inline_{len(inline_parts) + 1}.{ext}")
                return f"{prefix}cid:{cid}{quote}"
            except Exception:
                return match.group(0)

        return match.group(0)

    rewritten_html = re.sub(
        r"""(<img\b[^>]*?\bsrc\s*=\s*["'])([^"']+)(["'])""",
        _replace_src,
        html_body,
        flags=re.IGNORECASE,
    )

    if not inline_parts:
        return MIMEText(rewritten_html, "html", "utf-8")

    related = MIMEMultipart("related")
    related.attach(MIMEText(rewritten_html, "html", "utf-8"))
    for img_part in inline_parts:
        related.attach(img_part)
    return related


_SYNC_MICRO_BATCH_MAX_COUNT = 8
_SYNC_MICRO_BATCH_MAX_BYTES = 3 * 1024 * 1024      # 单批原始邮件体上限 3MB
_SYNC_LARGE_EMAIL_BYTES = 2 * 1024 * 1024          # >= 2MB 的带大附件邮件单独流式拉取
_SYNC_DEFAULT_EST_EMAIL_BYTES = 256 * 1024         # 服务器未返回大小时的保守估算 256KB


def plan_size_aware_batches(
    uids: List[int],
    size_map: Dict[int, int],
    max_count: int = _SYNC_MICRO_BATCH_MAX_COUNT,
    max_bytes: int = _SYNC_MICRO_BATCH_MAX_BYTES,
    large_threshold: int = _SYNC_LARGE_EMAIL_BYTES,
) -> List[List[int]]:
    """方案 A（默认稳妥）：按 RFC822.SIZE 切分自适应微批次。
    - 普通小邮件：单批最多 max_count 封且总字节 <= max_bytes；
    - 大附件邮件（>= large_threshold）：单封独立成批，解析落盘后立即释放内存，避免内存峰值与 GIL 长时间阻塞。
    """
    batches: List[List[int]] = []
    cur_batch: List[int] = []
    cur_bytes = 0

    for uid in uids:
        sz = int(size_map.get(uid, _SYNC_DEFAULT_EST_EMAIL_BYTES) or _SYNC_DEFAULT_EST_EMAIL_BYTES)
        if sz >= large_threshold:
            if cur_batch:
                batches.append(cur_batch)
                cur_batch = []
                cur_bytes = 0
            batches.append([uid])
            continue

        if cur_batch and (len(cur_batch) >= max_count or cur_bytes + sz > max_bytes):
            batches.append(cur_batch)
            cur_batch = []
            cur_bytes = 0

        cur_batch.append(uid)
        cur_bytes += sz

    if cur_batch:
        batches.append(cur_batch)
    return batches


def _make_blacklist_checker(account_id: Any):
    """同步开始前一次性加载黑名单到内存集合，替代逐封邮件查库。"""
    from Sills.db_mail_blacklist import get_blacklist_list, _extract_pure_email

    try:
        rows = get_blacklist_list(account_id)
        bl_set = {
            str(r.get("email_addr") or "").strip().lower()
            for r in (rows or [])
            if str(r.get("email_addr") or "").strip()
        }
    except Exception:
        bl_set = set()

    def _check(email_addr: str) -> bool:
        if not bl_set or not email_addr:
            return False
        pure = _extract_pure_email(email_addr)
        return bool(pure and pure in bl_set)

    return _check


class _ThrottledProgress:
    """进度写库节流器：同步高峰期至少间隔 min_interval 秒才写一次数据库，大幅减少锁竞争。"""

    def __init__(self, min_interval: float = 0.5):
        self.min_interval = min_interval
        self._last_ts = 0.0

    def update(self, current: int, total: int, message: str, force: bool = False, **kwargs):
        now = time.monotonic()
        if force or (now - self._last_ts) >= self.min_interval:
            self._last_ts = now
            update_sync_progress(current, total, message, **kwargs)


def _release_email_buffers(emails: List[Dict[str, Any]]) -> None:
    """落盘后主动清空邮件正文与附件二进制缓冲，协助及时回收内存。"""
    for e in emails:
        atts = e.get("attachments")
        if isinstance(atts, list):
            for a in atts:
                if isinstance(a, dict) and "content" in a:
                    a["content"] = None
            atts.clear()
        e.pop("html_content", None)
        e.pop("content", None)
    emails.clear()


def request_cancel_sync():
    """请求取消同步"""
    _cancel_sync_flag.set()


def is_sync_cancelled() -> bool:
    """检查是否请求了取消同步"""
    return _cancel_sync_flag.is_set()


def reset_cancel_flag():
    """重置取消标志"""
    _cancel_sync_flag.clear()


class IMAPClient:
    """IMAP 邮件接收客户端"""

    def __init__(self, config: Dict[str, Any] = None):
        """
        初始化 IMAP 客户端

        Args:
            config: 邮件配置（可选，未提供则从数据库读取）
        """
        self.config = config or get_mail_config()
        self.client = None

    def connect(self) -> bool:
        """建立 IMAP 连接"""
        if not self.config:
            raise ValueError("Mail config not found")

        try:
            server = self.config.get('imap_server')
            port = self.config.get('imap_port', 993)
            use_ssl = self.config.get('use_tls', 1)

            # 添加ID命令支持（163/126邮箱需要）
            imaplib.Commands['ID'] = ('NONAUTH', 'AUTH', 'SELECTED')

            if use_ssl:
                self.client = imaplib.IMAP4_SSL(server, port, timeout=60)
            else:
                self.client = imaplib.IMAP4(server, port, timeout=60)

            # 处理非ASCII字符密码 - IMAP LOGIN命令默认使用ASCII编码
            password = self.config['password']
            try:
                # 尝试ASCII编码登录
                self.client.login(self.config['username'], password)
            except UnicodeEncodeError:
                # 如果密码包含非ASCII字符，使用UTF-8编码
                # 通过AUTHENTICATE PLAIN命令实现
                import base64
                auth_string = f"\x00{self.config['username']}\x00{password}"
                auth_bytes = auth_string.encode('utf-8')
                encoded = base64.b64encode(auth_bytes).decode('ascii')
                self.client.authenticate('PLAIN', lambda x: encoded.encode('ascii'))

            # 发送ID命令（163/126等网易邮箱需要，否则会出现Unsafe Login错误）
            try:
                self.client._simple_command('ID', '("name" "Thunderbird" "version" "115.0")')
            except Exception as e:
                print(f"[Mail] ID命令发送失败（部分邮箱不需要）: {e}")

            return True
        except Exception as e:
            raise ConnectionError(f"IMAP connection failed: {str(e)}")

    def disconnect(self):
        """断开 IMAP 连接"""
        if self.client:
            try:
                self.client.close()
                self.client.logout()
            except:
                pass
            self.client = None

    def _decode_imap_utf7(self, s: str) -> str:
        """
        解码 IMAP UTF-7 编码的文件夹名称

        Args:
            s: 编码的字符串，如 '&XfJT0ZAB-'

        Returns:
            解码后的字符串，如 '已发送'
        """
        result = []
        i = 0
        while i < len(s):
            if s[i] == '&' and i + 1 < len(s) and s[i+1] != '-':
                # 找到结束符 '-'
                end = s.find('-', i)
                if end != -1:
                    # 提取编码部分
                    encoded = s[i+1:end]
                    # 将 ',' 替换回 '/' (IMAP UTF-7 特殊规则)
                    encoded = encoded.replace(',', '/')
                    # Base64 解码为 UTF-16-BE
                    import base64
                    try:
                        # 补齐 Base64 padding
                        padding = 4 - len(encoded) % 4
                        if padding != 4:
                            encoded += '=' * padding
                        decoded = base64.b64decode(encoded).decode('utf-16-be')
                        result.append(decoded)
                    except Exception as e:
                        print(f"[Mail] UTF-7 解码失败 '{s[i:end+1]}': {e}")
                        result.append(s[i:end+1])
                    i = end + 1
                    continue
            result.append(s[i])
            i += 1
        return ''.join(result)

    def list_folders(self) -> List[tuple]:
        """
        获取所有邮箱文件夹列表

        Returns:
            文件夹列表，每项为 (原始名称, 解码后名称)
        """
        if not self.client:
            raise ConnectionError("Not connected to IMAP server")

        folders = []
        try:
            status, data = self.client.list()
            if status == 'OK':
                for item in data:
                    if item:
                        # 解析文件夹名称，格式如: (\HasNoChildren) "." "INBOX"
                        parts = item.decode().split('"')
                        if len(parts) >= 3:
                            folder_name = parts[-2] if parts[-2] else parts[-1].strip('"')
                        else:
                            folder_name = item.decode().split()[-1].strip('"')

                        # 解码 UTF-7 编码的名称
                        decoded_name = self._decode_imap_utf7(folder_name)
                        folders.append((folder_name, decoded_name))
                        print(f"[Mail] 发现文件夹: {folder_name} -> {decoded_name}")
        except Exception as e:
            print(f"[Mail] 获取文件夹列表失败: {e}")

        return folders

    def find_sent_folder(self) -> Optional[str]:
        """
        自动查找发件箱文件夹

        Returns:
            发件箱文件夹原始名称，未找到返回None
        """
        folders = self.list_folders()

        # 常见的发件箱名称（按优先级）
        sent_names = [
            'Sent', 'Sent Items', 'Sent Messages', '已发送', '发件箱', '发送',
            'INBOX.Sent', 'INBOX/Sent', 'Sent Mail',
            'SENT', 'SENT ITEMS', 'SENT MESSAGES'  # 添加大写版本
        ]

        # 先精确匹配解码后的名称（不区分大小写）
        for raw_name, decoded_name in folders:
            if decoded_name in sent_names or decoded_name.lower() in [n.lower() for n in sent_names]:
                print(f"[Mail] 找到发件箱: {raw_name} ({decoded_name})")
                return raw_name

        # 再模糊匹配
        for raw_name, decoded_name in folders:
            decoded_lower = decoded_name.lower()
            if 'sent' in decoded_lower or '发件' in decoded_name or '发送' in decoded_name:
                print(f"[Mail] 模糊匹配找到发件箱: {raw_name} ({decoded_name})")
                return raw_name

        print("[Mail] 未找到发件箱文件夹")
        print(f"[Mail] 可用文件夹列表: {[decoded for raw, decoded in folders]}")
        return None

    def find_spam_folder(self) -> Optional[str]:
        """
        自动查找垃圾邮件文件夹

        Returns:
            垃圾邮件文件夹原始名称，未找到返回None
        """
        folders = self.list_folders()

        # 常见的垃圾邮件文件夹名称
        spam_names = [
            'Spam', 'Junk', 'Junk E-mail', '垃圾邮件', '垃圾箱',
            'Bulk Mail', '垃圾信', '&V4NXPpCuTvY-'  # IMAP UTF-7 编码的"垃圾邮件"
        ]

        # 先精确匹配解码后的名称
        for raw_name, decoded_name in folders:
            if decoded_name in spam_names or raw_name in spam_names:
                print(f"[Mail] 找到垃圾邮件文件夹: {raw_name} ({decoded_name})")
                return raw_name

        # 再模糊匹配
        for raw_name, decoded_name in folders:
            decoded_lower = decoded_name.lower()
            if 'spam' in decoded_lower or 'junk' in decoded_lower or '垃圾' in decoded_name:
                print(f"[Mail] 模糊匹配找到垃圾邮件文件夹: {raw_name} ({decoded_name})")
                return raw_name

        print("[Mail] 未找到垃圾邮件文件夹")
        return None

    def find_draft_folder(self) -> Optional[str]:
        """
        自动查找草稿箱文件夹

        Returns:
            草稿箱文件夹原始名称，未找到返回None
        """
        folders = self.list_folders()

        # 常见的草稿箱文件夹名称
        draft_names = [
            'Drafts', 'Draft', '草稿', '草稿箱',
            'INBOX.Drafts', 'INBOX/Drafts',
            '&g0l6P3ux-',  # IMAP UTF-7 编码
            'DRAFTS', 'DRAFT'  # 添加大写版本
        ]

        # 先精确匹配解码后的名称（不区分大小写）
        for raw_name, decoded_name in folders:
            if decoded_name in draft_names or decoded_name.lower() in [n.lower() for n in draft_names]:
                print(f"[Mail] 找到草稿箱: {raw_name} ({decoded_name})")
                return raw_name

        # 再模糊匹配
        for raw_name, decoded_name in folders:
            decoded_lower = decoded_name.lower()
            if 'draft' in decoded_lower or '草稿' in decoded_name:
                print(f"[Mail] 模糊匹配找到草稿箱: {raw_name} ({decoded_name})")
                return raw_name

        print("[Mail] 未找到草稿箱文件夹")
        print(f"[Mail] 可用文件夹列表: {[decoded for raw, decoded in folders]}")
        return None

    def find_system_folder(self) -> Optional[str]:
        """
        自动查找系统邮件文件夹（退信、系统通知等）

        Returns:
            系统邮件文件夹原始名称，未找到返回None
        """
        folders = self.list_folders()

        # 常见的系统邮件/退信文件夹名称
        system_names = [
            'System', 'System Messages', '系统邮件', '系统通知',
            'Notifications', 'Notices', 'Alerts',
            'Undelivered', 'Bounced', 'Returned',
            '&fPt+35AAT+E-'  # IMAP UTF-7 编码的"系统邮件"
        ]

        # 先精确匹配解码后的名称
        for raw_name, decoded_name in folders:
            if decoded_name in system_names or raw_name in system_names:
                print(f"[Mail] 找到系统邮件文件夹: {raw_name} ({decoded_name})")
                return raw_name

        # 再模糊匹配（系统邮件、退信等）
        for raw_name, decoded_name in folders:
            decoded_lower = decoded_name.lower()
            if 'system' in decoded_lower or '系统' in decoded_name or 'notification' in decoded_lower:
                print(f"[Mail] 模糊匹配找到系统邮件文件夹: {raw_name} ({decoded_name})")
                return raw_name

        # 查找退信文件夹（退回、bounced等）
        for raw_name, decoded_name in folders:
            decoded_lower = decoded_name.lower()
            if '退回' in decoded_name or '退信' in decoded_name or 'bounced' in decoded_lower or 'undelivered' in decoded_lower:
                # 优先选择包含"退回"的文件夹
                if '退回' in decoded_name and '/' not in decoded_name:
                    print(f"[Mail] 找到退信文件夹: {raw_name} ({decoded_name})")
                    return raw_name

        # 如果有"自定义垃圾邮件/退回"这样的文件夹，返回父文件夹
        for raw_name, decoded_name in folders:
            if '退回' in decoded_name:
                print(f"[Mail] 找到退信文件夹（含子目录）: {raw_name} ({decoded_name})")
                return raw_name

        print("[Mail] 未找到系统邮件文件夹")
        return None

    def fetch_emails(self, folder: str = 'INBOX', days: int = 90, since_date: datetime = None, date_range: tuple = None) -> List[Dict[str, Any]]:
        """
        获取邮件列表

        Args:
            folder: 邮箱文件夹
            days: 同步时间范围（天）
            since_date: 增量同步起始时间（优先于days参数）
            date_range: 自定义日期范围 (start_date, end_date)，格式 'YYYY-MM-DD'

        Returns:
            邮件数据列表
        """
        if not self.client:
            raise ConnectionError("Not connected to IMAP server")

        emails = []

        try:
            # 尝试选择文件夹（不使用readonly，因为163邮箱不支持）
            status, data = self.client.select(folder)
            if status != 'OK':
                print(f"[Mail] 无法选择文件夹 '{folder}': {status}, {data}")
                return emails

            print(f"[Mail] 成功选择文件夹: {folder}")

            # 构建搜索条件
            from datetime import datetime, timedelta

            search_criteria = None

            if date_range:
                # 自定义日期范围
                start_date, end_date = date_range
                # IMAP日期格式: 01-Jan-2024
                start_dt = datetime.strptime(start_date, '%Y-%m-%d')
                end_dt = datetime.strptime(end_date, '%Y-%m-%d')
                # SINCE: 包含当天及之后，BEFORE: 不包含当天
                # 所以end_date要加1天才能包含当天
                end_dt_search = end_dt + timedelta(days=1)
                start_str = start_dt.strftime('%d-%b-%Y')
                end_str = end_dt_search.strftime('%d-%b-%Y')
                search_criteria = f'SINCE {start_str} BEFORE {end_str}'
                print(f"[Mail] 自定义日期范围同步: {start_date} 至 {end_date}")
            elif since_date:
                # 增量同步：从指定时间开始
                # 稍微往前推1小时，避免遗漏
                search_date = since_date - timedelta(hours=1)
                date_str = search_date.strftime('%d-%b-%Y')
                search_criteria = f'SINCE {date_str}'
                print(f"[Mail] 增量同步，起始时间: {search_date}")
            else:
                # 全量同步
                search_date = datetime.now() - timedelta(days=days)
                date_str = search_date.strftime('%d-%b-%Y')  # IMAP日期格式: 01-Jan-2024
                search_criteria = f'SINCE {date_str}'

            # 使用搜索条件获取邮件
            status, messages = self.client.search(None, search_criteria)

            if status != 'OK':
                print(f"[Mail] 搜索失败 '{folder}': {status}")
                return emails

            message_ids = messages[0].split()
            print(f"[Mail] 文件夹 '{folder}' 找到 {len(message_ids)} 封邮件")

            for msg_id in message_ids:
                status, msg_data = self.client.fetch(msg_id, '(INTERNALDATE RFC822)')
                if status != 'OK' or not msg_data or not isinstance(msg_data[0], tuple):
                    continue

                header_bytes = msg_data[0][0]
                raw_email = msg_data[0][1]
                internal_iso = self._parse_internaldate(header_bytes)
                email_data = self._parse_email(raw_email, internaldate=internal_iso)
                if email_data:
                    # 标记邮件来源文件夹
                    email_data['folder'] = folder
                    emails.append(email_data)

        except Exception as e:
            print(f"[Mail] Fetch emails error for '{folder}': {e}")
            import traceback
            traceback.print_exc()

        return emails

    def get_uid_list(self, folder: str = 'INBOX', days: int = 90, date_range: tuple = None) -> List[int]:
        """
        获取邮件UID列表（轻量操作，不下载邮件内容）

        Args:
            folder: 邮箱文件夹
            days: 同步时间范围（天）
            date_range: 自定义日期范围 (start_date, end_date)

        Returns:
            UID列表
        """
        if not self.client:
            raise ConnectionError("Not connected to IMAP server")

        try:
            status, data = self.client.select(folder)
            if status != 'OK':
                print(f"[Mail] 无法选择文件夹 '{folder}': {status}, data={data}")
                # 尝试重连
                print(f"[Mail] 尝试重新连接 IMAP 服务器...")
                try:
                    self.disconnect()
                    self.connect()
                    status, data = self.client.select(folder)
                    if status != 'OK':
                        print(f"[Mail] 重连后仍无法选择文件夹 '{folder}': {status}")
                        return []
                except Exception as e:
                    print(f"[Mail] 重连失败: {e}")
                    return []

            print(f"[Mail] get_uid_list: 已选择文件夹 '{folder}'")

            from datetime import datetime, timedelta

            # 构建搜索条件
            if date_range:
                start_date, end_date = date_range
                start_dt = datetime.strptime(start_date, '%Y-%m-%d')
                end_dt = datetime.strptime(end_date, '%Y-%m-%d')
                end_dt_search = end_dt + timedelta(days=1)
                start_str = start_dt.strftime('%d-%b-%Y')
                end_str = end_dt_search.strftime('%d-%b-%Y')
                search_criteria = f'SINCE {start_str} BEFORE {end_str}'
                print(f"[Mail] get_uid_list: folder={folder}, date_range={date_range}, criteria={search_criteria}")
            else:
                search_date = datetime.now() - timedelta(days=days)
                date_str = search_date.strftime('%d-%b-%Y')
                search_criteria = f'SINCE {date_str}'

            # 搜索获取序号列表
            print(f"[Mail] IMAP search criteria: {search_criteria}")
            status, messages = self.client.search(None, search_criteria)
            print(f"[Mail] IMAP search result: status={status}, messages={messages}")
            if status != 'OK':
                return []

            sequence_nums = messages[0].split()
            if not sequence_nums:
                return []

            # 批量获取UID（使用FETCH命令获取UID）
            # 将序号列表转换为范围以减少请求次数
            uid_list = []
            batch_size = 500  # 每批处理的邮件数

            for i in range(0, len(sequence_nums), batch_size):
                batch = sequence_nums[i:i + batch_size]
                # 构建序号范围，如 "1:100" 或 "1,2,3,4,5"
                seq_range = ','.join([s.decode() if isinstance(s, bytes) else str(s) for s in batch])
                status, uid_data = self.client.fetch(seq_range, '(UID)')
                if status == 'OK':
                    for item in uid_data:
                        # 处理返回数据，可能是 tuple 或 bytes
                        if isinstance(item, tuple):
                            response = item[0].decode() if isinstance(item[0], bytes) else str(item[0])
                        elif isinstance(item, bytes):
                            response = item.decode()
                        else:
                            response = str(item)

                        import re
                        uid_match = re.search(r'UID (\d+)', response)
                        if uid_match:
                            uid_list.append(int(uid_match.group(1)))

            print(f"[Mail] 文件夹 '{folder}' 获取到 {len(uid_list)} 个UID")
            return uid_list

        except Exception as e:
            print(f"[Mail] 获取UID列表失败: {e}")
            return []

    def get_uids_after(self, folder: str, last_uid: int) -> List[int]:
        """
        获取指定UID之后的所有新邮件UID（用于增量同步）

        Args:
            folder: 邮箱文件夹
            last_uid: 上次同步的最后UID，获取大于此UID的所有邮件

        Returns:
            UID列表（大于last_uid的）
        """
        if not self.client:
            raise ConnectionError("Not connected to IMAP server")

        try:
            status, data = self.client.select(folder)
            if status != 'OK':
                print(f"[Mail] 无法选择文件夹 '{folder}': {status}")
                return []

            # 使用UID SEARCH获取大于last_uid的邮件
            # IMAP的UID搜索命令: UID SEARCH UID <min>:
            if last_uid > 0:
                search_criteria = f'UID {last_uid + 1}:*'
                status, messages = self.client.uid('search', None, search_criteria)
            else:
                # 如果last_uid为0，获取所有邮件
                status, messages = self.client.uid('search', None, 'ALL')

            if status != 'OK':
                return []

            uid_list = []
            if messages[0]:
                # RFC 3501: UID <n>:* 会包含服务端当前最大 UID（即使 <= last_uid），必须严格过滤 uid > last_uid
                uid_list = sorted(
                    int(uid) for uid in messages[0].split()
                    if int(uid) > last_uid
                )

            print(f"[Mail] 文件夹 '{folder}' 获取到 {len(uid_list)} 个新UID (last_uid={last_uid})")
            return uid_list

        except Exception as e:
            print(f"[Mail] 获取新UID失败: {e}")
            return []

    def fetch_uid_sizes(self, folder: str, uids: List[int]) -> Dict[int, int]:
        """批量轻量探测邮件大小（仅拉 UID + RFC822.SIZE，不拉正文与附件），用于自适应分批。"""
        if not self.client or not uids:
            return {}
        sizes: Dict[int, int] = {}
        try:
            status, _ = self.client.select(folder)
            if status != 'OK':
                return sizes
            chunk_size = 200
            for i in range(0, len(uids), chunk_size):
                chunk = uids[i:i + chunk_size]
                uid_range = ','.join(str(u) for u in chunk)
                st, data = self.client.uid('fetch', uid_range, '(UID RFC822.SIZE)')
                if st != 'OK' or not data:
                    continue
                for entry in data:
                    raw = entry[0] if isinstance(entry, tuple) else entry
                    if not raw:
                        continue
                    text = raw.decode('latin1', errors='ignore') if isinstance(raw, bytes) else str(raw)
                    m_uid = re.search(r'UID\s+(\d+)', text)
                    m_sz = re.search(r'RFC822\.SIZE\s+(\d+)', text)
                    if m_uid and m_sz:
                        sizes[int(m_uid.group(1))] = int(m_sz.group(1))
        except Exception as e:
            print(f"[Mail] 探测邮件大小失败（回退默认分批）: {e}")
        return sizes

    def iter_fetch_emails_by_uid(
        self,
        folder: str,
        uids: List[int],
        max_batch_count: int = _SYNC_MICRO_BATCH_MAX_COUNT,
        max_batch_bytes: int = _SYNC_MICRO_BATCH_MAX_BYTES,
        yield_sleep: float = 0.015,
    ):
        """方案 A 流式微批次拉取：按大小动态分批，逐批解析产出并主动让出 Python GIL，避免大附件阻塞主界面。"""
        if not self.client:
            raise ConnectionError("Not connected to IMAP server")
        if not uids:
            return

        try:
            status, _ = self.client.select(folder)
            if status != 'OK':
                print(f"[Mail] 无法选择文件夹 '{folder}'")
                return

            size_map = self.fetch_uid_sizes(folder, uids)
            batches = plan_size_aware_batches(
                uids,
                size_map,
                max_count=max_batch_count,
                max_bytes=max_batch_bytes,
            )

            for batch_uids in batches:
                if is_sync_cancelled():
                    return
                uid_range = ','.join(str(uid) for uid in batch_uids)
                status, msg_data = self.client.uid('fetch', uid_range, '(UID INTERNALDATE RFC822)')
                if status != 'OK' or not msg_data:
                    continue

                batch_emails: List[Dict[str, Any]] = []
                for idx, item in enumerate(msg_data):
                    if is_sync_cancelled():
                        return
                    if isinstance(item, tuple) and len(item) >= 2:
                        raw_email = item[1]
                        raw_len = len(raw_email) if isinstance(raw_email, (bytes, bytearray)) else 0
                        response_bytes = item[0] if isinstance(item[0], bytes) else str(item[0]).encode('latin1', errors='ignore')
                        response = response_bytes.decode('latin1', errors='ignore')
                        uid_match = re.search(r'UID (\d+)', response)
                        uid = int(uid_match.group(1)) if uid_match else None
                        internal_iso = self._parse_internaldate(response_bytes)

                        email_data = self._parse_email(raw_email, internaldate=internal_iso)
                        # 尽快释放原始大字节引用
                        raw_email = None
                        msg_data[idx] = None
                        if email_data:
                            email_data['folder'] = folder
                            email_data['imap_uid'] = uid
                            batch_emails.append(email_data)
                        # 大附件邮件解析后主动让出 GIL，保证 FastAPI HTTP 请求零卡顿
                        if raw_len >= 512 * 1024:
                            time.sleep(yield_sleep)

                del msg_data
                if batch_emails:
                    yield batch_emails
                time.sleep(yield_sleep)
        except Exception as e:
            print(f"[Mail] 流式获取邮件失败: {e}")
            import traceback
            traceback.print_exc()

    def fetch_emails_by_uid(self, folder: str, uids: List[int]) -> List[Dict[str, Any]]:
        """
        根据UID列表获取邮件（兼容旧调用：底层已改为按大小自适应微批次拉取并让出 GIL）
        """
        if not self.client:
            raise ConnectionError("Not connected to IMAP server")
        if not uids:
            return []
        emails: List[Dict[str, Any]] = []
        for batch in self.iter_fetch_emails_by_uid(folder, uids):
            emails.extend(batch)
        print(f"[Mail] 根据UID获取到 {len(emails)} 封邮件")
        return emails

    @staticmethod
    def _parse_internaldate(resp_bytes) -> Optional[str]:
        """解析 IMAP INTERNALDATE 并转为本地时区（北京时间）无时区 ISO 字符串"""
        if not resp_bytes:
            return None
        try:
            raw = resp_bytes if isinstance(resp_bytes, bytes) else str(resp_bytes).encode('latin1', errors='ignore')
            tup = imaplib.Internaldate2tuple(raw)
            if tup:
                return datetime(*tup[:6]).isoformat()
        except Exception:
            pass
        return None

    def _parse_email(self, raw_email: bytes, internaldate: str = None) -> Optional[Dict[str, Any]]:
        """解析原始邮件（统一将时间转换为本地时区/北京时间，避免 UTC/海外时区偏差）"""
        try:
            msg = email.message_from_bytes(raw_email)

            # 解码主题
            subject = self._decode_header(msg.get('Subject', ''))

            # 解析发件人
            from_header = self._decode_header(msg.get('From', ''))
            from_name, from_email = parseaddr(from_header)

            # 解析收件人
            to_addr = self._decode_header(msg.get('To', ''))

            # 解析抄送
            cc_addr = self._decode_header(msg.get('Cc', '') or msg.get('CC', ''))

            # 解析发件时间（Date 头转为本地北京时间）与到达时间（优先 IMAP INTERNALDATE）
            date_str = msg.get('Date', '')
            header_local_iso = None
            if date_str:
                try:
                    from email.utils import parsedate_to_datetime
                    parsed_dt = parsedate_to_datetime(date_str)
                    if parsed_dt.tzinfo is not None:
                        parsed_dt = parsed_dt.astimezone().replace(tzinfo=None)
                    header_local_iso = parsed_dt.isoformat()
                except Exception:
                    header_local_iso = None

            fallback_now = datetime.now().replace(microsecond=0).isoformat()
            received_at = internaldate or header_local_iso or fallback_now
            sent_at = header_local_iso or received_at

            # 提取正文与附件
            content = ''
            html_content = ''
            attachments = []

            def decode_payload(payload, part):
                """智能解码邮件正文"""
                if not payload:
                    return ''
                charset = part.get_content_charset()
                # 韩文邮件常用编码列表
                encodings = ['euc-kr', 'ks_c_5601-1987', 'iso-2022-kr', 'utf-8', 'gbk', 'gb2312', 'iso-8859-1']

                # 如果检测到charset，优先尝试
                if charset:
                    try:
                        return payload.decode(charset, errors='replace')
                    except (LookupError, UnicodeDecodeError):
                        pass

                # 尝试各种编码
                for enc in encodings:
                    try:
                        decoded = payload.decode(enc, errors='strict')
                        # 检查是否有乱码特征（太多替换字符）
                        if decoded.count('\ufffd') / len(decoded) < 0.1:
                            return decoded
                    except (LookupError, UnicodeDecodeError):
                        continue

                # 最后用utf-8强制解码
                return payload.decode('utf-8', errors='replace')

            if msg.is_multipart():
                # 先收集所有内嵌图片
                embedded_images = {}  # cid -> base64 data
                for part in msg.walk():
                    content_type = part.get_content_type()
                    content_id = part.get('Content-ID', '')
                    if content_id and content_type.startswith('image/'):
                        payload = part.get_payload(decode=True)
                        if payload:
                            import base64
                            b64_data = base64.b64encode(payload).decode('ascii')
                            # 移除cid两端的尖括号
                            cid = content_id.strip('<>')
                            embedded_images[cid] = f"data:{content_type};base64,{b64_data}"

                # 再解析正文与附件
                for part in msg.walk():
                    if part.is_multipart():
                        continue
                    content_type = part.get_content_type()
                    content_disposition = str(part.get('Content-Disposition') or '')
                    raw_filename = part.get_filename()
                    decoded_filename = self._decode_header(raw_filename) if raw_filename else ''
                    content_id = (part.get('Content-ID') or '').strip('<>')

                    # 处理 Outlook TNEF (winmail.dat)：解包其中的真实 HTML 正文与附件
                    if content_type == 'application/ms-tnef' or decoded_filename.lower() == 'winmail.dat':
                        payload = part.get_payload(decode=True)
                        if payload:
                            tnef_res = self._extract_tnef_part(payload)
                            if tnef_res and (tnef_res.get('html') or tnef_res.get('text') or tnef_res.get('attachments') or tnef_res.get('embedded_images')):
                                if tnef_res.get('html') and not html_content:
                                    html_content = tnef_res['html']
                                if tnef_res.get('text') and not content:
                                    content = tnef_res['text']
                                if tnef_res.get('embedded_images'):
                                    embedded_images.update(tnef_res['embedded_images'])
                                if tnef_res.get('attachments'):
                                    attachments.extend(tnef_res['attachments'])
                                continue
                            # 解析失败时回退保留原附件，避免丢数据
                            attachments.append({
                                'filename': decoded_filename or 'winmail.dat',
                                'content_type': content_type or 'application/ms-tnef',
                                'content': payload,
                            })
                        continue

                    is_attachment = (
                        'attachment' in content_disposition.lower()
                        or (bool(decoded_filename) and not (content_id and content_type.startswith('image/')))
                    )
                    if is_attachment:
                        payload = part.get_payload(decode=True)
                        if payload is not None:
                            attachments.append({
                                'filename': decoded_filename or f'attachment_{len(attachments) + 1}',
                                'content_type': content_type or 'application/octet-stream',
                                'content': payload,
                            })
                        continue

                    if content_type == 'text/plain':
                        payload = part.get_payload(decode=True)
                        if payload:
                            content += decode_payload(payload, part)
                    elif content_type == 'text/html':
                        payload = part.get_payload(decode=True)
                        if payload:
                            html_content += decode_payload(payload, part)

                # 替换HTML中的cid引用为base64数据
                import re
                for cid, data_url in embedded_images.items():
                    html_content = re.sub(
                        rf'src=["\']cid:{re.escape(cid)}["\']',
                        f'src="{data_url}"',
                        html_content,
                        flags=re.IGNORECASE
                    )
                    # 也处理不带cid:前缀的情况
                    html_content = re.sub(
                        rf'src=["\']cid:{re.escape(cid)}@[^"\']+["\']',
                        f'src="{data_url}"',
                        html_content,
                        flags=re.IGNORECASE
                    )
            else:
                payload = msg.get_payload(decode=True)
                if payload:
                    content = decode_payload(payload, msg)

            return {
                'subject': subject,
                'from_addr': from_email or from_header,
                'from_name': from_name or '',
                'to_addr': to_addr,
                'cc_addr': cc_addr,
                'content': content,
                'html_content': html_content,
                'received_at': received_at,
                'sent_at': sent_at,
                'message_id': msg.get('Message-ID', ''),
                'is_sent': 0,
                'attachments': attachments
            }
        except Exception as e:
            print(f"Parse email error: {e}")
            return None

    def _extract_tnef_part(self, payload: bytes) -> Optional[Dict[str, Any]]:
        """解包 Outlook TNEF (winmail.dat) 中的 HTML 正文、纯文本、内嵌图片和真实附件"""
        try:
            import base64
            import mimetypes
            from tnefparse import TNEF

            tnef = TNEF(payload)
            html_out = ''
            text_out = ''
            embedded_images = {}
            extracted_atts = []

            def _decode_bytes_smart(raw_val) -> str:
                if not raw_val:
                    return ''
                if isinstance(raw_val, str):
                    return raw_val
                for enc in ('utf-8', 'cp949', 'euc-kr', 'gbk', 'gb2312', 'latin1'):
                    try:
                        return raw_val.decode(enc)
                    except (LookupError, UnicodeDecodeError):
                        continue
                return raw_val.decode('utf-8', errors='replace')

            # 1. 优先读取 TNEF 直接携带的 htmlbody
            if getattr(tnef, 'htmlbody', None):
                html_out = _decode_bytes_smart(tnef.htmlbody)

            # 2. 若无直接 htmlbody，则尝试从压缩 RTF 中反封装 HTML（Outlook 常见形式）
            if not html_out and getattr(tnef, 'rtfbody', None):
                rtf_bytes = tnef.rtfbody
                if isinstance(rtf_bytes, str):
                    rtf_bytes = rtf_bytes.encode('latin1', errors='ignore')
                if rtf_bytes and not rtf_bytes.lstrip().startswith(b'{\\rtf'):
                    try:
                        import compressed_rtf
                        rtf_bytes = compressed_rtf.decompress(rtf_bytes)
                    except Exception:
                        pass
                if rtf_bytes and rtf_bytes.lstrip().startswith(b'{\\rtf'):
                    try:
                        from RTFDE.deencapsulate import DeEncapsulator
                        de = DeEncapsulator(rtf_bytes)
                        de.deencapsulate()
                        if getattr(de, 'content_type', '') == 'html' and getattr(de, 'html', None):
                            html_out = _decode_bytes_smart(de.html)
                    except Exception as rtf_err:
                        print(f"[TNEF] RTFDE deencapsulate warning: {rtf_err}")

            # 3. 纯文本兜底
            if getattr(tnef, 'body', None):
                text_out = _decode_bytes_smart(tnef.body)

            # 4. 提取真实附件与内嵌图片（兼容韩文/中文非 UTF-8 文件名）
            for idx, att in enumerate(getattr(tnef, 'attachments', None) or [], 1):
                data = getattr(att, 'data', None)
                if data is None:
                    continue
                filename = ''
                try:
                    lf = att.long_filename()
                    if lf:
                        filename = lf if isinstance(lf, str) else _decode_bytes_smart(lf)
                except Exception:
                    pass
                if not filename:
                    raw_name = getattr(att, '_name', b'')
                    filename = _decode_bytes_smart(raw_name).strip('\x00')
                filename = (filename or f'attachment_{idx}').strip()
                guessed_ct = mimetypes.guess_type(filename)[0] or 'application/octet-stream'

                # 检查是否为内嵌图片（带 Content-ID）
                cid = ''
                try:
                    for mp in getattr(att, 'mapi_attrs', None) or []:
                        if getattr(mp, 'name', None) == 0x3712 and getattr(mp, 'data', None):
                            cid = _decode_bytes_smart(mp.data).strip('<>\x00 ')
                            break
                except Exception:
                    pass

                if cid and guessed_ct.startswith('image/'):
                    b64_data = base64.b64encode(data).decode('ascii')
                    embedded_images[cid] = f"data:{guessed_ct};base64,{b64_data}"
                else:
                    extracted_atts.append({
                        'filename': filename,
                        'content_type': guessed_ct,
                        'content': data,
                    })

            return {
                'html': html_out,
                'text': text_out,
                'embedded_images': embedded_images,
                'attachments': extracted_atts,
            }
        except Exception as e:
            print(f"[TNEF] Parse winmail.dat failed: {e}")
            return None

    def _decode_header(self, header: str) -> str:
        """解码邮件头"""
        if not header:
            return ''
        decoded_parts = decode_header(header)
        result = []
        for part, charset in decoded_parts:
            if isinstance(part, bytes):
                # 尝试多种编码方式
                decoded = None
                # 优先使用检测到的charset
                if charset:
                    try:
                        decoded = part.decode(charset, errors='replace')
                    except (LookupError, UnicodeDecodeError):
                        pass
                # 如果charset无效或未指定，尝试常见编码
                if decoded is None:
                    for enc in ['utf-8', 'euc-kr', 'iso-8859-1', 'gbk', 'gb2312']:
                        try:
                            decoded = part.decode(enc, errors='replace')
                            break
                        except (LookupError, UnicodeDecodeError):
                            continue
                # 最后使用utf-8强制解码
                if decoded is None:
                    decoded = part.decode('utf-8', errors='replace')
                result.append(decoded)
            else:
                result.append(part)
        return ''.join(result)


def _extract_recipient_emails(to: str, cc: str = None) -> List[str]:
    """从收件人/抄送字符串中解析规范的纯邮箱地址列表（支持逗号、分号、空格分隔及显示名去重）"""
    import re
    seen = set()
    result = []
    for raw in (to, cc):
        if not raw:
            continue
        # 按引号外的逗号/分号（兼容英文 ,; 与中文 ，；、）拆分
        parts = re.split(r'[,;，；、](?=(?:[^"]*"[^"]*")*[^"]*$)', str(raw))
        for part in parts:
            token = part.strip()
            if not token:
                continue
            # 先提取所有尖括号 <email>，再从剩余文本中提取纯邮箱（兼顾显示名与空格分隔多邮箱）
            angle_matches = re.findall(r'<([^<>]+@[^<>]+)>', token)
            rem = re.sub(r'"[^"]*"', ' ', re.sub(r'<[^<>]+>', ' ', token))
            plain_matches = re.findall(r'[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}', rem)
            found = plain_matches + angle_matches
            for addr in found:
                email_addr = addr.strip()
                if not email_addr:
                    continue
                key = email_addr.lower()
                if key not in seen:
                    seen.add(key)
                    result.append(email_addr)
    return result


def _format_from_header(account_name: str, username: str) -> str:
    """将账户显示名与发件邮箱格式化为规范 RFC 5322 From 头（支持中/韩/英文）。"""
    addr = str(username or "").strip()
    name = str(account_name or "").strip()
    if not name or name.lower() == addr.lower():
        return addr
    from email.utils import formataddr
    return formataddr((name, addr), charset="utf-8")


class SMTPClient:
    """SMTP 邮件发送客户端"""

    def __init__(self, config: Dict[str, Any] = None):
        """
        初始化 SMTP 客户端

        Args:
            config: 邮件配置（可选，未提供则从数据库读取）
        """
        self.config = config or get_mail_config()
        self.client = None

    def connect(self) -> bool:
        """建立 SMTP 连接"""
        if not self.config:
            raise ValueError("Mail config not found")

        try:
            server = self.config.get('smtp_server')
            port = self.config.get('smtp_port', 587)

            # 端口465使用SSL直连，其他端口使用STARTTLS（大附件设置120秒超时）
            if port == 465:
                self.client = smtplib.SMTP_SSL(server, port, timeout=120)
            else:
                self.client = smtplib.SMTP(server, port, timeout=120)
                self.client.ehlo()

                if self.config.get('use_tls', 1):
                    self.client.starttls()

            self.client.login(self.config['username'], self.config['password'])
            return True
        except Exception as e:
            raise ConnectionError(f"SMTP connection failed: {str(e)}")

    def disconnect(self):
        """断开 SMTP 连接"""
        if self.client:
            try:
                self.client.quit()
            except:
                pass
            self.client = None

    def send_email(self, to: str, subject: str, body: str,
                   html_body: str = None, cc: str = None) -> Dict[str, Any]:
        """
        发送邮件

        Args:
            to: 收件人
            subject: 主题
            body: 正文（纯文本）
            html_body: HTML 正文（可选）
            cc: 抄送（可选）

        Returns:
            {"success": bool, "message_id": str, "error": str}
        """
        if not self.client:
            raise ConnectionError("Not connected to SMTP server")

        try:
            msg = MIMEMultipart('alternative')
            msg['From'] = _format_from_header(self.config.get('account_name', ''), self.config['username'])
            to_list = _extract_recipient_emails(to)
            cc_list = _extract_recipient_emails(cc)
            recipients = _extract_recipient_emails(to, cc)
            if not recipients:
                return {"success": False, "message_id": None, "error": "未找到有效的收件人邮箱地址"}

            msg['To'] = ', '.join(to_list)
            msg['Subject'] = subject

            if cc_list:
                msg['Cc'] = ', '.join(cc_list)

            # 请求标准已读回执（MDN）
            sender_addr = str(self.config.get('username') or '').strip()
            if '@' in sender_addr:
                msg['Disposition-Notification-To'] = sender_addr
                msg['Return-Receipt-To'] = sender_addr

            # 添加纯文本正文
            msg.attach(MIMEText(body, 'plain', 'utf-8'))

            # 添加 HTML 正文（自动将本地/data URI 图片转为标准 MIME CID 内嵌）
            if html_body:
                msg.attach(_build_html_mime_part(html_body))

            if not msg.get('Message-ID'):
                from email.utils import make_msgid
                domain = self.config['username'].split('@', 1)[1] if '@' in (self.config.get('username') or '') else None
                msg['Message-ID'] = make_msgid(domain=domain)

            self.client.sendmail(self.config['username'], recipients, msg.as_string())

            return {
                "success": True,
                "message_id": msg.get('Message-ID', ''),
                "error": None
            }
        except Exception as e:
            return {
                "success": False,
                "message_id": None,
                "error": str(e)
            }


def sync_inbox(background_tasks=None) -> Dict[str, Any]:
    """
    同步邮件（收件箱和发件箱）

    Args:
        background_tasks: FastAPI BackgroundTasks（暂未使用，保留扩展性）

    Returns:
        {"status": "started"|"error", "message": str}
    """
    lock_id = str(uuid.uuid4())

    # 恢复孤立的同步记录
    recover_orphaned_syncs()

    # 尝试获取锁
    if not acquire_sync_lock(lock_id):
        return {"status": "already_running", "message": "Sync already in progress"}

    try:
        config = get_mail_config()
        if not config or not config.get('imap_server'):
            update_sync_progress(0, 1, "邮件配置未找到")
            return {"status": "error", "message": "Mail config not found"}

        # 获取当前账户ID用于用户隔离
        current_account_id = config.get('account_id')
        sync_days = get_sync_days()
        date_range = get_sync_date_range()
        print(f"[Mail] sync_inbox: sync_days={sync_days}, date_range={date_range}")

        # 获取分批处理配置（默认：每批100封，暂停0.1秒）
        batch_size = config.get('sync_batch_size') or 100
        pause_seconds = config.get('sync_pause_seconds') or 0.1
        print(f"[Mail] 分批配置: 每批 {batch_size} 封, 暂停 {pause_seconds} 秒")

        # 确定同步范围描述和日期
        if date_range[0] and date_range[1]:
            sync_desc = f"{date_range[0]} 至 {date_range[1]}"
            sync_start = date_range[0]
            sync_end = date_range[1]
        else:
            from datetime import datetime, timedelta
            sync_start = (datetime.now() - timedelta(days=sync_days)).strftime('%Y-%m-%d')
            sync_end = datetime.now().strftime('%Y-%m-%d')
            sync_desc = f"最近{sync_days}天"

        # 初始化进度（包含日期范围）
        update_sync_progress(
            0, 100, f"连接邮件服务器...",
            sync_start_date=sync_start,
            sync_end_date=sync_end,
            total_emails=0,
            synced_emails=0
        )

        imap_client = IMAPClient(config)
        imap_client.connect()

        # 自动检测发件箱和垃圾邮件文件夹
        update_sync_progress(5, 100, "检测邮箱文件夹...")

        # 一次性获取所有文件夹，避免多次调用
        all_folders = imap_client.list_folders()
        print(f"[Mail] 服务器共有 {len(all_folders)} 个文件夹:")
        for raw_name, decoded_name in all_folders:
            print(f"  - {raw_name} ({decoded_name})")

        # 在获取的文件夹中查找发件箱、垃圾邮件、草稿箱
        sent_folder = None
        spam_folder = None
        draft_folder = None

        # 常见的发件箱名称
        sent_names = ['Sent', 'Sent Items', 'Sent Messages', '已发送', '发件箱',
                      'INBOX.Sent', 'INBOX/Sent', 'Sent Mail', '&XfJT0ZAB-']  # UTF-7 编码
        # 常见的垃圾邮件名称
        spam_names = ['Spam', 'Junk', 'Junk E-mail', '垃圾邮件', '垃圾箱',
                      'Bulk Mail', '垃圾信', '&V4NXPpCuTvY-']
        # 常见的草稿箱名称
        draft_names = ['Drafts', 'Draft', '草稿', '草稿箱', '&g0l6P3ux-']

        for raw_name, decoded_name in all_folders:
            decoded_lower = decoded_name.lower()
            # 检测发件箱
            if not sent_folder:
                if decoded_name in sent_names or raw_name in sent_names:
                    sent_folder = raw_name
                    print(f"[Mail] 找到发件箱: {raw_name} ({decoded_name})")
                elif 'sent' in decoded_lower or '发件' in decoded_name or '发送' in decoded_name:
                    sent_folder = raw_name
                    print(f"[Mail] 模糊匹配找到发件箱: {raw_name} ({decoded_name})")

            # 检测垃圾邮件
            if not spam_folder:
                if decoded_name in spam_names or raw_name in spam_names:
                    spam_folder = raw_name
                    print(f"[Mail] 找到垃圾邮件文件夹: {raw_name} ({decoded_name})")
                elif 'spam' in decoded_lower or 'junk' in decoded_lower or '垃圾' in decoded_name:
                    spam_folder = raw_name
                    print(f"[Mail] 模糊匹配找到垃圾邮件: {raw_name} ({decoded_name})")

            # 检测草稿箱
            if not draft_folder:
                if decoded_name in draft_names or raw_name in draft_names:
                    draft_folder = raw_name
                    print(f"[Mail] 找到草稿箱: {raw_name} ({decoded_name})")
                elif 'draft' in decoded_lower or '草稿' in decoded_name:
                    draft_folder = raw_name
                    print(f"[Mail] 模糊匹配找到草稿箱: {raw_name} ({decoded_name})")

        if not sent_folder:
            print("[Mail] ⚠️ 警告：未检测到发件箱，请检查邮箱文件夹命名")
        if not spam_folder:
            print("[Mail] ⚠️ 警告：未检测到垃圾邮件文件夹，请检查邮箱文件夹命名")
        if not draft_folder:
            print("[Mail] ⚠️ 警告：未检测到草稿箱，请检查邮箱文件夹命名")

        # 只获取垃圾邮件文件夹ID（已发送和草稿箱通过is_sent和is_draft字段区分，不需要folder_id）
        from Sills.db_mail import get_or_create_spam_folder
        spam_folder_id = get_or_create_spam_folder(current_account_id) if spam_folder else None

        # 处理其他文件夹（已在上面的 all_folders 中获取）
        other_folders = []
        for raw_name, decoded_name in all_folders:
            # 跳过已处理的文件夹
            if raw_name == 'INBOX' or raw_name == sent_folder or raw_name == spam_folder or raw_name == draft_folder:
                continue
            # 其他文件夹都同步到收件箱
            other_folders.append(raw_name)
            print(f"[Mail] 其他文件夹同步到收件箱: {decoded_name}")

        # 同步收件箱、发件箱、垃圾邮件、草稿箱、其他文件夹
        # (文件夹名, is_sent, is_draft, 显示标签, 本地folder_id)
        # 已发送通过is_sent=1区分，草稿箱通过is_draft=1区分，都不需要folder_id
        folders_to_sync = [('INBOX', 0, 0, '收件箱', None)]
        if sent_folder:
            print(f"[Mail] 添加发件箱到同步列表: {sent_folder}")
            folders_to_sync.append((sent_folder, 1, 0, '发件箱', None))
        else:
            print("[Mail] 警告: 未检测到发件箱文件夹，已发送邮件将不会被同步")
        if draft_folder:
            print(f"[Mail] 添加草稿箱到同步列表: {draft_folder}")
            folders_to_sync.append((draft_folder, 0, 1, '草稿箱', None))
        else:
            print("[Mail] 警告: 未检测到草稿箱文件夹，草稿邮件将不会被同步")
        if spam_folder:
            print(f"[Mail] 添加垃圾邮件到同步列表: {spam_folder}, folder_id={spam_folder_id}")
            folders_to_sync.append((spam_folder, 0, 0, '垃圾邮件', spam_folder_id))
        else:
            print("[Mail] DEBUG: 无垃圾邮件文件夹")
        # 其他文件夹都归入收件箱
        print(f"[Mail] DEBUG: other_folders 数量 = {len(other_folders)}")
        for folder_name in other_folders:
            folders_to_sync.append((folder_name, 0, 0, '收件箱', None))

        print(f"[Mail] DEBUG: folders_to_sync 长度 = {len(folders_to_sync)}")
        print(f"[Mail] 共需同步 {len(folders_to_sync)} 个文件夹: {[f[2] for f in folders_to_sync]}")

        total_saved = 0
        total_updated = 0
        total_processed = 0

        # === 流式处理：分批获取并立即写入数据库，避免内存溢出 ===
        from Sills.base import get_db_connection
        from Sills.db_mail import get_local_uids
        import gc
        import time

        # 第一遍：统计所有文件夹的新邮件总数（不下载内容，不存储UID列表）
        grand_total_new = 0

        for folder_name, is_sent, is_draft, folder_label, local_folder_id in folders_to_sync:
            try:
                update_sync_progress(5, 100, f"扫描{folder_label}UID...")

                # Step 1: 获取服务器UID列表（轻量操作）
                server_uids = imap_client.get_uid_list(
                    folder=folder_name,
                    days=sync_days,
                    date_range=date_range if date_range[0] and date_range[1] else None
                )

                if not server_uids:
                    print(f"[Mail] {folder_label}: 无邮件")
                    continue

                # Step 2: 获取本地已有UID（仅此文件夹）
                local_uids = get_local_uids(folder_name, current_account_id)

                # Step 3: 计算需要获取的UID数量（不存储列表）
                new_count = len(set(server_uids) - local_uids)
                print(f"[Mail] {folder_label}: 服务器 {len(server_uids)} 封, 本地 {len(local_uids)} 封, 新增 {new_count} 封")

                if new_count > 0:
                    grand_total_new += new_count

                # 释放内存
                del server_uids
                del local_uids
                gc.collect()

            except Exception as e:
                print(f"[Mail] 扫描 {folder_name} 失败: {e}")
                import traceback
                traceback.print_exc()

        print(f"[Mail] 总计 {grand_total_new} 封新邮件待同步")
        update_sync_progress(10, 100, f"共发现 {grand_total_new} 封新邮件", total_emails=grand_total_new)

        # 第二遍：流式微批次处理（方案 A：按大小自适应分批，边拉边存边释放，不霸占 GIL 与内存）
        from Sills.db_mail import batch_save_emails, batch_record_synced_uids
        progress_writer = _ThrottledProgress(min_interval=0.5)
        is_blacklisted_addr = _make_blacklist_checker(current_account_id)

        for folder_name, is_sent, is_draft, folder_label, local_folder_id in folders_to_sync:
            try:
                server_uids = imap_client.get_uid_list(
                    folder=folder_name,
                    days=sync_days,
                    date_range=date_range if date_range[0] and date_range[1] else None
                )
                if not server_uids:
                    continue

                local_uids = get_local_uids(folder_name, current_account_id)
                new_uids = [uid for uid in server_uids if uid not in local_uids]

                del server_uids
                del local_uids

                if not new_uids:
                    continue

                # 长期过滤开关：同步发件箱时，先只拉邮件头过滤，跳过群发开发信
                if is_sent == 1:
                    try:
                        from Sills.mail_sent_filter import (
                            build_inbox_contact_whitelist,
                            filter_sent_uids_by_whitelist,
                            get_sent_filter_config,
                        )
                        sf_cfg = get_sent_filter_config()
                        if sf_cfg.get("enabled"):
                            wl = build_inbox_contact_whitelist(include_cli_table=sf_cfg.get("include_cli_table", True))
                            if wl:
                                matched_u, skipped_u = filter_sent_uids_by_whitelist(imap_client, folder_name, new_uids, wl)
                                if skipped_u:
                                    batch_record_synced_uids(current_account_id, [(u, folder_name) for u in skipped_u])
                                    print(f"[Mail] 发件箱白名单过滤：命中 {len(matched_u)} 封，跳过开发信 {len(skipped_u)} 封")
                                new_uids = matched_u
                    except Exception as _sfe:
                        print(f"[Mail] 发件箱白名单过滤异常（回退正常同步）: {_sfe}")
                    if not new_uids:
                        continue

                # 按大小自适应微批次流式拉取并立即落库释放
                for emails in imap_client.iter_fetch_emails_by_uid(folder_name, new_uids):
                    if is_sync_cancelled():
                        update_sync_progress(0, 100, "同步已取消")
                        return {"status": "cancelled", "message": "同步已取消"}

                    to_save = []
                    uid_folder_pairs = []
                    for email_data in emails:
                        email_data['is_sent'] = is_sent
                        email_data['is_draft'] = is_draft
                        email_data['folder_label'] = folder_label
                        email_data['imap_folder'] = folder_name
                        email_data['account_id'] = current_account_id
                        if local_folder_id:
                            email_data['folder_id'] = local_folder_id
                        if email_data.get('imap_uid'):
                            uid_folder_pairs.append((email_data['imap_uid'], folder_name))
                        if not is_sent and not is_draft and is_blacklisted_addr(email_data.get('from_addr', '')):
                            continue
                        to_save.append(email_data)

                    if to_save:
                        total_saved += batch_save_emails(to_save)
                    total_processed += len(emails)

                    if uid_folder_pairs:
                        batch_record_synced_uids(current_account_id, uid_folder_pairs)

                    percent = int(10 + (total_processed / grand_total_new) * 85) if grand_total_new > 0 else 50
                    progress_writer.update(
                        percent, 100,
                        f"同步{folder_label} {total_processed}/{grand_total_new}",
                        synced_emails=total_processed,
                    )

                    _release_email_buffers(emails)
                    del to_save, emails

                del new_uids
                gc.collect()

            except Exception as e:
                print(f"[Mail] 处理文件夹 {folder_name} 失败: {e}")
                import traceback
                traceback.print_exc()

        update_sync_progress(95, 100, "断开连接...")
        imap_client.disconnect()

        update_sync_progress(100, 100, f"完成！新增 {total_saved} 封，更新 {total_updated} 封")

        return {
            "status": "completed",
            "message": f"Synced {total_saved} new emails, updated {total_updated} existing"
        }

    except Exception as e:
        update_sync_progress(0, 100, f"错误: {str(e)}")
        return {"status": "error", "message": str(e)}

    finally:
        release_sync_lock()


def sync_inbox_async() -> Dict[str, Any]:
    """
    异步同步收件箱（启动后台线程）

    Returns:
        {"status": "started"}
    """
    thread = threading.Thread(target=sync_inbox)
    thread.daemon = True
    thread.start()
    return {"status": "started"}


def sync_new_emails(background_tasks=None) -> Dict[str, Any]:
    """
    增量同步：对比服务器UID和本地UID，只获取本地没有的邮件

    Returns:
        {"status": "completed", "new_count": int}
    """
    from Sills.db_mail import get_local_uids, get_sync_deleted_setting, get_synced_uids, batch_record_synced_uids, get_sync_date_range
    from datetime import datetime

    # 重置取消标志
    reset_cancel_flag()

    lock_id = str(uuid.uuid4())

    # 恢复孤立的同步记录
    recover_orphaned_syncs()

    # 尝试获取锁
    if not acquire_sync_lock(lock_id):
        return {"status": "already_running", "message": "Sync already in progress"}

    try:
        config = get_mail_config()
        if not config or not config.get('imap_server'):
            update_sync_progress(0, 1, "邮件配置未找到")
            return {"status": "error", "message": "Mail config not found"}

        current_account_id = config.get('account_id')

        # 获取同步日期范围设置
        date_range = get_sync_date_range()
        update_sync_progress(0, 100, "连接邮件服务器...")

        # 检查取消
        if is_sync_cancelled():
            update_sync_progress(0, 100, "同步已取消")
            return {"status": "cancelled", "message": "同步已取消"}

        imap_client = IMAPClient(config)
        imap_client.connect()

        # 自动检测发件箱、垃圾邮件、草稿箱
        update_sync_progress(10, 100, "检测邮箱文件夹...")
        sent_folder = imap_client.find_sent_folder()
        spam_folder = imap_client.find_spam_folder()
        draft_folder = imap_client.find_draft_folder()

        # 只获取垃圾邮件文件夹ID（已发送和草稿箱通过is_sent和is_draft字段区分，不需要folder_id）
        from Sills.db_mail import get_or_create_spam_folder
        spam_folder_id = get_or_create_spam_folder(current_account_id) if spam_folder else None

        # 获取所有文件夹，同步除垃圾邮件外的其他文件夹到收件箱
        all_folders = imap_client.list_folders()
        other_folders = []
        for raw_name, decoded_name in all_folders:
            # 跳过已处理的文件夹
            if raw_name == 'INBOX' or raw_name == sent_folder or raw_name == spam_folder or raw_name == draft_folder:
                continue
            # 其他文件夹都同步到收件箱
            other_folders.append(raw_name)

        # 同步收件箱、发件箱、垃圾邮件、草稿箱、其他文件夹
        # (文件夹名, is_sent, is_draft, 显示标签, 本地folder_id)
        # 已发送通过is_sent=1区分，草稿箱通过is_draft=1区分，都不需要folder_id
        folders_to_sync = [('INBOX', 0, 0, '收件箱', None)]
        if sent_folder:
            print(f"[Mail] 添加发件箱到同步列表: {sent_folder}")
            folders_to_sync.append((sent_folder, 1, 0, '发件箱', None))
        else:
            print("[Mail] 警告: 未检测到发件箱文件夹，已发送邮件将不会被同步")
        if draft_folder:
            print(f"[Mail] 添加草稿箱到同步列表: {draft_folder}")
            folders_to_sync.append((draft_folder, 0, 1, '草稿箱', None))
        else:
            print("[Mail] 警告: 未检测到草稿箱文件夹，草稿邮件将不会被同步")
        if spam_folder:
            folders_to_sync.append((spam_folder, 0, 0, '垃圾邮件', spam_folder_id))
        # 其他文件夹都归入收件箱
        for folder_name in other_folders:
            folders_to_sync.append((folder_name, 0, 0, '收件箱', None))

        total_saved = 0

        # 获取分批处理配置
        batch_size = config.get('sync_batch_size') or 100
        pause_seconds = config.get('sync_pause_seconds') or 0.1

        # 收集所有需要同步的UID
        update_sync_progress(20, 100, "扫描服务器UID...")
        all_uids_to_fetch = []  # [(folder_name, is_sent, is_draft, folder_label, local_folder_id, uid), ...]

        for folder_name, is_sent, is_draft, folder_label, local_folder_id in folders_to_sync:
            # 检查取消
            if is_sync_cancelled():
                update_sync_progress(0, 100, "同步已取消")
                imap_client.disconnect()
                return {"status": "cancelled", "message": "同步已取消", "new_count": total_saved}

            try:
                print(f"[Mail] 检查文件夹: {folder_name}")
                # 获取服务器上的UID列表（轻量操作，使用用户设置的日期范围）
                server_uids = imap_client.get_uid_list(
                    folder=folder_name,
                    date_range=date_range if date_range[0] and date_range[1] else None
                )
                if not server_uids:
                    print(f"[Mail] {folder_label}: 无邮件")
                    continue

                # 获取本地已存储的UID
                local_uids = get_local_uids(folder_name, current_account_id)

                # 计算差集：需要同步的新UID
                new_uids = set(server_uids) - local_uids

                # 如果"同步已删除邮件"开关关闭，排除已同步过但已删除的邮件
                sync_deleted_enabled = get_sync_deleted_setting()
                if not sync_deleted_enabled:
                    # 获取已同步过的UID记录
                    synced_uids = get_synced_uids(current_account_id, folder_name)
                    # 只保留从未同步过的UID
                    new_uids = new_uids - synced_uids
                    print(f"[Mail] {folder_label}: 已同步过{len(synced_uids)}封, 开关关闭，跳过已删除邮件")

                print(f"[Mail] {folder_label}: 服务器{len(server_uids)}封, 本地{len(local_uids)}封, 新增{len(new_uids)}封")

                for uid in new_uids:
                    all_uids_to_fetch.append((folder_name, is_sent, is_draft, folder_label, local_folder_id, uid))

            except Exception as e:
                print(f"[Mail] 扫描 {folder_name} 失败: {e}")

        grand_total_emails = len(all_uids_to_fetch)
        print(f"[Mail] 总计 {grand_total_emails} 封新邮件待同步")

        if grand_total_emails == 0:
            update_sync_progress(100, 100, "完成！无新邮件")
            imap_client.disconnect()
            return {"status": "completed", "new_count": 0, "message": "无新邮件"}

        # 设置同步日期范围
        from datetime import timedelta
        sync_start = (datetime.now() - timedelta(days=7)).strftime('%Y-%m-%d')
        sync_end = datetime.now().strftime('%Y-%m-%d')

        # 更新总邮件数
        update_sync_progress(30, 100, f"共发现 {grand_total_emails} 封新邮件",
                           sync_start_date=sync_start, sync_end_date=sync_end,
                           total_emails=grand_total_emails, synced_emails=0)

        # 按文件夹分组，批量获取邮件
        import time
        from collections import defaultdict
        uids_by_folder = defaultdict(list)
        for folder_name, is_sent, is_draft, folder_label, local_folder_id, uid in all_uids_to_fetch:
            uids_by_folder[(folder_name, is_sent, is_draft, folder_label, local_folder_id)].append(uid)

        processed_count = 0
        for (folder_name, is_sent, is_draft, folder_label, local_folder_id), uids in uids_by_folder.items():
            # 检查取消
            if is_sync_cancelled():
                update_sync_progress(0, 100, "同步已取消")
                imap_client.disconnect()
                return {"status": "cancelled", "message": "同步已取消", "new_count": total_saved}

            print(f"[Mail] 同步 {folder_label} 的 {len(uids)} 封邮件...")

            is_blacklisted_addr = _make_blacklist_checker(current_account_id)
            progress_writer = _ThrottledProgress(min_interval=0.5)

            for emails in imap_client.iter_fetch_emails_by_uid(folder_name, uids):
                if is_sync_cancelled():
                    update_sync_progress(0, 100, "同步已取消")
                    imap_client.disconnect()
                    return {"status": "cancelled", "message": "同步已取消", "new_count": total_saved}

                synced_uid_pairs = []
                for email_data in emails:
                    if is_sync_cancelled():
                        update_sync_progress(0, 100, "同步已取消")
                        imap_client.disconnect()
                        return {"status": "cancelled", "message": "同步已取消", "new_count": total_saved}

                    email_data['is_sent'] = is_sent
                    email_data['is_draft'] = is_draft
                    email_data['folder_label'] = folder_label
                    email_data['imap_folder'] = folder_name
                    email_data['account_id'] = current_account_id
                    if local_folder_id:
                        email_data['folder_id'] = local_folder_id

                    if not is_sent and not is_draft and is_blacklisted_addr(email_data.get('from_addr', '')):
                        processed_count += 1
                        if email_data.get('imap_uid'):
                            synced_uid_pairs.append((email_data['imap_uid'], folder_name))
                        continue

                    save_email(email_data)
                    total_saved += 1
                    processed_count += 1

                    if email_data.get('imap_uid'):
                        synced_uid_pairs.append((email_data['imap_uid'], folder_name))

                if synced_uid_pairs:
                    batch_record_synced_uids(current_account_id, synced_uid_pairs)

                percent = int(30 + (processed_count / grand_total_emails) * 65)
                progress_writer.update(
                    percent, 100,
                    f"{folder_label} {processed_count}/{grand_total_emails}",
                    synced_emails=processed_count,
                )
                _release_email_buffers(emails)
                del emails

        update_sync_progress(95, 100, "断开连接...")
        imap_client.disconnect()

        update_sync_progress(100, 100, f"完成！新增 {total_saved} 封邮件")

        return {
            "status": "completed",
            "new_count": total_saved,
            "message": f"获取了 {total_saved} 封新邮件"
        }

    except Exception as e:
        update_sync_progress(0, 100, f"错误: {str(e)}")
        return {"status": "error", "message": str(e)}

    finally:
        release_sync_lock()


def sync_new_emails_async() -> Dict[str, Any]:
    """
    异步增量同步（启动后台线程）
    """
    thread = threading.Thread(target=sync_new_emails)
    thread.daemon = True
    thread.start()
    return {"status": "started"}


def refresh_emails(background_tasks=None) -> Dict[str, Any]:
    """
    刷新邮件：对比服务器UID与本地UID差集，同步遗漏的邮件
    使用差集方式（与sync_new_emails一致），避免依赖last_uid递增假设导致漏邮件

    Returns:
        {"status": "completed", "new_count": int, "message": "..."}
    """
    from Sills.db_mail import get_local_uids, batch_record_synced_uids
    from datetime import datetime

    # 重置取消标志
    reset_cancel_flag()

    lock_id = str(uuid.uuid4())

    # 尝试获取锁
    if not acquire_sync_lock(lock_id):
        return {"status": "already_running", "message": "同步任务正在进行中"}

    try:
        config = get_mail_config()
        if not config or not config.get('imap_server'):
            update_sync_progress(0, 1, "邮件配置未找到")
            return {"status": "error", "message": "邮件配置未找到"}

        current_account_id = config.get('account_id')
        from Sills.db_mail_sync import (
            get_last_refresh_at, set_last_refresh_at,
            get_folder_last_uid, update_folder_last_uid
        )

        refresh_started_at = datetime.now()
        today_str = refresh_started_at.strftime('%Y-%m-%d')
        print(f"[Mail] 刷新（严格从各文件夹最后 UID+1 往后拉取）: account={current_account_id}")

        update_sync_progress(0, 100, "连接邮件服务器...")

        imap_client = IMAPClient(config)
        imap_client.connect()

        # 检测文件夹（一次性获取全部，避免多次请求）
        update_sync_progress(10, 100, "检测邮箱文件夹...")
        all_folders = imap_client.list_folders()

        sent_folder = None
        spam_folder = None
        draft_folder = None
        sent_names = ['Sent', 'Sent Items', 'Sent Messages', '已发送', '发件箱', 'INBOX.Sent', 'INBOX/Sent', 'Sent Mail', '&XfJT0ZAB-']
        spam_names = ['Spam', 'Junk', 'Junk E-mail', '垃圾邮件', '垃圾箱', 'Bulk Mail', '垃圾信', '&V4NXPpCuTvY-']
        draft_names = ['Drafts', 'Draft', '草稿', '草稿箱', '&g0l6P3ux-']

        for raw_name, decoded_name in all_folders:
            decoded_lower = decoded_name.lower()
            if not sent_folder:
                if decoded_name in sent_names or raw_name in sent_names:
                    sent_folder = raw_name
                elif 'sent' in decoded_lower or '发件' in decoded_name or '发送' in decoded_name:
                    sent_folder = raw_name
            if not spam_folder:
                if decoded_name in spam_names or raw_name in spam_names:
                    spam_folder = raw_name
                elif 'spam' in decoded_lower or 'junk' in decoded_lower or '垃圾' in decoded_name:
                    spam_folder = raw_name
            if not draft_folder:
                if decoded_name in draft_names or raw_name in draft_names:
                    draft_folder = raw_name
                elif 'draft' in decoded_lower or '草稿' in decoded_name:
                    draft_folder = raw_name

        from Sills.db_mail import get_or_create_spam_folder
        spam_folder_id = get_or_create_spam_folder(current_account_id) if spam_folder else None

        # 刷新只同步核心文件夹（收件箱、发件箱、草稿箱、系统垃圾箱），
        # 不再把“已删除 / 广告邮件 / 自定义垃圾邮件/* / 无需处理”等历史垃圾文件夹全量扫入收件箱
        folders_to_sync = [('INBOX', 0, 0, '收件箱', None)]
        if sent_folder:
            folders_to_sync.append((sent_folder, 1, 0, '发件箱', None))
        if draft_folder:
            folders_to_sync.append((draft_folder, 0, 1, '草稿箱', None))
        if spam_folder:
            folders_to_sync.append((spam_folder, 0, 0, '垃圾邮件', spam_folder_id))

        total_saved = 0

        # 扫描各文件夹，用差集找出未同步的UID
        update_sync_progress(20, 100, "扫描新邮件...")
        all_uids_to_fetch = []

        for folder_name, is_sent, is_draft, folder_label, local_folder_id in folders_to_sync:
            if is_sync_cancelled():
                update_sync_progress(0, 100, "同步已取消")
                imap_client.disconnect()
                return {"status": "cancelled", "message": "同步已取消"}

            try:
                # 计算当前文件夹已同步的最大 UID（综合进度表与本地已同步/已入库 UID）
                local_uids = get_local_uids(folder_name, current_account_id)
                progress_uid = get_folder_last_uid(current_account_id, folder_name) or 0
                max_local_uid = max(local_uids) if local_uids else 0
                last_uid = max(progress_uid, max_local_uid)

                if last_uid > 0:
                    # 严格从最后一个邮件的 UID+1 开始往后刷新
                    new_uids = imap_client.get_uids_after(folder_name, last_uid)
                    new_uids = [uid for uid in new_uids if uid > last_uid and uid not in local_uids]
                else:
                    # 首次该文件夹无本地 UID 时，仅拉取今天开始的邮件作为起点（不拉全量历史）
                    server_uids = imap_client.get_uid_list(
                        folder=folder_name,
                        days=1,
                        date_range=(today_str, today_str)
                    )
                    new_uids = [uid for uid in server_uids if uid not in local_uids]

                print(f"[Mail] {folder_label}: last_uid={last_uid}, 新增={len(new_uids)}封")

                for uid in new_uids:
                    all_uids_to_fetch.append((folder_name, is_sent, is_draft, folder_label, local_folder_id, uid))

            except Exception as e:
                print(f"[Mail] 扫描 {folder_name} 失败: {e}")

        grand_total = len(all_uids_to_fetch)

        if grand_total == 0:
            set_last_refresh_at(current_account_id, refresh_started_at)
            update_sync_progress(100, 100, "完成！没有新邮件")
            imap_client.disconnect()
            return {"status": "completed", "new_count": 0, "message": "没有新邮件"}

        update_sync_progress(30, 100, f"发现 {grand_total} 封新邮件", total_emails=grand_total)

        # 按文件夹分组获取邮件
        import time
        from collections import defaultdict
        uids_by_folder = defaultdict(list)
        for folder_name, is_sent, is_draft, folder_label, local_folder_id, uid in all_uids_to_fetch:
            uids_by_folder[(folder_name, is_sent, is_draft, folder_label, local_folder_id)].append(uid)

        processed_count = 0
        is_blacklisted_addr = _make_blacklist_checker(current_account_id)
        progress_writer = _ThrottledProgress(min_interval=0.5)

        for (folder_name, is_sent, is_draft, folder_label, local_folder_id), uids in uids_by_folder.items():
            if is_sync_cancelled():
                update_sync_progress(0, 100, "同步已取消")
                imap_client.disconnect()
                return {"status": "cancelled", "message": "同步已取消"}

            print(f"[Mail] 同步 {folder_label} 的 {len(uids)} 封邮件, is_sent={is_sent}, is_draft={is_draft}")

            # 长期过滤开关：增量同步发件箱时，先只拉邮件头过滤，跳过群发开发信
            if is_sent == 1 and uids:
                try:
                    from Sills.mail_sent_filter import (
                        build_inbox_contact_whitelist,
                        filter_sent_uids_by_whitelist,
                        get_sent_filter_config,
                    )
                    sf_cfg = get_sent_filter_config()
                    if sf_cfg.get("enabled"):
                        wl = build_inbox_contact_whitelist(include_cli_table=sf_cfg.get("include_cli_table", True))
                        if wl:
                            matched_u, skipped_u = filter_sent_uids_by_whitelist(imap_client, folder_name, uids, wl)
                            if skipped_u:
                                from Sills.db_mail import batch_record_synced_uids
                                batch_record_synced_uids(current_account_id, [(u, folder_name) for u in skipped_u])
                                print(f"[Mail] 增量发件箱过滤：命中 {len(matched_u)} 封，跳过开发信 {len(skipped_u)} 封")
                            uids = matched_u
                except Exception as _sfe:
                    print(f"[Mail] 增量发件箱过滤异常（回退正常同步）: {_sfe}")
                if not uids:
                    continue

            # 方案 A：按邮件大小自适应微批次拉取（普通 ≤8 封/≤3MB，大附件单封拉取），落盘即释放内存
            for emails in imap_client.iter_fetch_emails_by_uid(folder_name, uids):
                if is_sync_cancelled():
                    update_sync_progress(0, 100, "同步已取消")
                    imap_client.disconnect()
                    return {"status": "cancelled", "message": "同步已取消"}

                synced_uid_pairs = []
                max_batch_uid = 0
                for email_data in emails:
                    email_data['is_sent'] = is_sent
                    email_data['is_draft'] = is_draft
                    email_data['folder_label'] = folder_label
                    email_data['imap_folder'] = folder_name
                    email_data['account_id'] = current_account_id
                    if local_folder_id:
                        email_data['folder_id'] = local_folder_id

                    # 内存黑名单 O(1) 校验：发件人在黑名单中的收件直接拒收（不入库，但推进 UID 水位）
                    if not is_sent and not is_draft and is_blacklisted_addr(email_data.get('from_addr', '')):
                        processed_count += 1
                        uid_val = email_data.get('imap_uid')
                        if uid_val:
                            synced_uid_pairs.append((uid_val, folder_name))
                            try:
                                max_batch_uid = max(max_batch_uid, int(uid_val))
                            except Exception:
                                pass
                        continue

                    save_email(email_data)
                    total_saved += 1
                    processed_count += 1

                    uid_val = email_data.get('imap_uid')
                    if uid_val:
                        synced_uid_pairs.append((uid_val, folder_name))
                        try:
                            max_batch_uid = max(max_batch_uid, int(uid_val))
                        except Exception:
                            pass

                if synced_uid_pairs:
                    batch_record_synced_uids(current_account_id, synced_uid_pairs)
                if max_batch_uid > 0:
                    prev_uid = get_folder_last_uid(current_account_id, folder_name) or 0
                    if max_batch_uid > prev_uid:
                        update_folder_last_uid(current_account_id, folder_name, max_batch_uid)

                percent = int(30 + (processed_count / grand_total) * 65)
                progress_writer.update(percent, 100, f"同步中 {processed_count}/{grand_total}", synced_emails=processed_count)

                _release_email_buffers(emails)
                del emails

        imap_client.disconnect()
        set_last_refresh_at(current_account_id, refresh_started_at)
        update_sync_progress(100, 100, f"完成！新增 {total_saved} 封邮件")

        return {
            "status": "completed",
            "new_count": total_saved,
            "message": f"新增 {total_saved} 封邮件" if total_saved > 0 else "没有新邮件"
        }

    except Exception as e:
        import traceback
        traceback.print_exc()
        update_sync_progress(0, 100, f"错误: {str(e)}")
        return {"status": "error", "message": str(e)}

    finally:
        release_sync_lock()


def refresh_emails_async() -> Dict[str, Any]:
    """
    异步刷新邮件（启动后台线程）
    """
    thread = threading.Thread(target=refresh_emails)
    thread.daemon = True
    thread.start()
    return {"status": "started"}


def send_email_now(to: str, subject: str, body: str,
                   html_body: str = None, cc: str = None) -> Dict[str, Any]:
    """
    立即发送邮件

    Args:
        to: 收件人
        subject: 主题
        body: 正文
        html_body: HTML 正文（可选）
        cc: 抄送（可选）

    Returns:
        发送结果
    """
    smtp_client = SMTPClient()

    try:
        smtp_client.connect()
        result = smtp_client.send_email(to, subject, body, html_body, cc)
        smtp_client.disconnect()

        if result['success']:
            # SMTP 已成功发出；本地落库放独立 try/except，绝不因落库异常误判为“发送失败”
            try:
                message_id = result.get('message_id')
                from Sills.base import get_db_connection

                existing = None
                if message_id:
                    with get_db_connection() as conn:
                        existing = conn.execute(
                            "SELECT id FROM uni_mail WHERE message_id = ?",
                            (message_id,)
                        ).fetchone()

                if existing:
                    # 若自己给自己发时 INBOX 先同步入库，确保合并标记 is_sent=1 并补全 sent_at / from_name
                    with get_db_connection() as conn:
                        conn.execute(
                            "UPDATE uni_mail SET is_sent = 1, sent_at = COALESCE(sent_at, ?), from_name = CASE WHEN COALESCE(from_name, '') = '' THEN ? ELSE from_name END WHERE id = ?",
                            (datetime.now().isoformat(), smtp_client.config.get('account_name', ''), existing[0])
                        )
                        conn.commit()
                else:
                    save_email({
                        'subject': subject,
                        'from_addr': smtp_client.config.get('username', ''),
                        'from_name': smtp_client.config.get('account_name', ''),
                        'to_addr': to,
                        'cc_addr': cc,
                        'content': body,
                        'html_content': html_body,
                        'sent_at': datetime.now().isoformat(),
                        'is_sent': 1,
                        'is_read': 1,
                        'message_id': message_id,
                        'sync_status': 'completed',
                        'account_id': smtp_client.config.get('account_id')  # 关联当前账户ID
                    })
            except Exception as db_err:
                import traceback
                print(f"[Mail] 邮件已通过 SMTP 发出，但写入已发邮件表失败: {db_err}")
                traceback.print_exc()

        return result

    except Exception as e:
        return {"success": False, "error": str(e)}

    finally:
        smtp_client.disconnect()


def send_email_with_attachments(to: str, subject: str, body: str,
                                  html_body: str = None, cc: str = None,
                                  attachments: list = None) -> Dict[str, Any]:
    """
    发送带附件的邮件

    Args:
        to: 收件人
        subject: 主题
        body: 正文
        html_body: HTML 正文（可选）
        cc: 抄送（可选）
        attachments: 附件列表 [{'path': '文件路径', 'filename': '文件名', 'content_type': 'MIME类型'}]

    Returns:
        发送结果
    """
    from email.mime.base import MIMEBase
    from email import encoders

    config = get_mail_config()
    if not config:
        return {"success": False, "error": "邮件配置未找到"}

    smtp_client = SMTPClient(config)

    try:
        smtp_client.connect()

        # 创建带附件的邮件
        if attachments:
            msg = MIMEMultipart('mixed')
        else:
            msg = MIMEMultipart('alternative')

        msg['From'] = _format_from_header(config.get('account_name', ''), config['username'])
        to_list = _extract_recipient_emails(to)
        cc_list = _extract_recipient_emails(cc)
        msg['To'] = ', '.join(to_list)
        msg['Subject'] = subject

        if cc_list:
            msg['Cc'] = ', '.join(cc_list)

        # 请求标准已读回执（MDN）
        sender_addr = str(config.get('username') or '').strip()
        if '@' in sender_addr:
            msg['Disposition-Notification-To'] = sender_addr
            msg['Return-Receipt-To'] = sender_addr

        # 添加正文部分
        if attachments:
            # 有附件时，正文需要放在multipart/alternative中
            text_part = MIMEMultipart('alternative')
            text_part.attach(MIMEText(body, 'plain', 'utf-8'))
            if html_body:
                text_part.attach(_build_html_mime_part(html_body))
            msg.attach(text_part)
        else:
            # 无附件直接添加正文
            msg.attach(MIMEText(body, 'plain', 'utf-8'))
            if html_body:
                msg.attach(_build_html_mime_part(html_body))

        # 添加附件
        if attachments:
            for att in attachments:
                with open(att['path'], 'rb') as f:
                    part = MIMEBase(*att.get('content_type', 'application/octet-stream').split('/'))
                    part.set_payload(f.read())
                    encoders.encode_base64(part)
                    part.add_header(
                        'Content-Disposition',
                        'attachment',
                        filename=att['filename']
                    )
                    msg.attach(part)

        # 解析并去重所有收件人与抄送的纯邮箱地址
        recipients = _extract_recipient_emails(to, cc)
        if not recipients:
            return {"success": False, "error": "未找到有效的收件人邮箱地址"}

        if not msg.get('Message-ID'):
            from email.utils import make_msgid
            domain = config['username'].split('@', 1)[1] if '@' in (config.get('username') or '') else None
            msg['Message-ID'] = make_msgid(domain=domain)

        smtp_client.client.sendmail(config['username'], recipients, msg.as_string())

        # SMTP 已成功发出；后续落库异常不能再判为“发送失败”或保存为失败草稿
        result = {"success": True, "message_id": msg.get('Message-ID', '')}
        try:
            message_id = result.get('message_id')
            from Sills.base import get_db_connection

            existing = None
            if message_id:
                with get_db_connection() as conn:
                    existing = conn.execute(
                        "SELECT id FROM uni_mail WHERE message_id = ?",
                        (message_id,)
                    ).fetchone()

            if existing:
                with get_db_connection() as conn:
                    conn.execute(
                        "UPDATE uni_mail SET is_sent = 1, sent_at = COALESCE(sent_at, ?), from_name = CASE WHEN COALESCE(from_name, '') = '' THEN ? ELSE from_name END WHERE id = ?",
                        (datetime.now().isoformat(), config.get('account_name', ''), existing[0])
                    )
                    conn.commit()
            else:
                save_email({
                    'subject': subject,
                    'from_addr': config.get('username', ''),
                    'from_name': config.get('account_name', ''),
                    'to_addr': ', '.join(to_list) or to,
                    'cc_addr': ', '.join(cc_list) if cc_list else cc,
                    'content': body,
                    'html_content': html_body,
                    'sent_at': datetime.now().isoformat(),
                    'is_sent': 1,
                    'is_read': 1,
                    'message_id': message_id,
                    'sync_status': 'completed',
                    'account_id': config.get('account_id'),
                    'attachments': attachments or []
                })
        except Exception as db_err:
            import traceback
            print(f"[Mail] 邮件已通过 SMTP 发出，但写入已发邮件表失败: {db_err}")
            traceback.print_exc()

        return result

    except Exception as e:
        import traceback
        print(f"[Mail] send_email_with_attachments 失败: {e}")
        traceback.print_exc()
        return {"success": False, "error": str(e)}

    finally:
        smtp_client.disconnect()


# ============ 后端全局定时增量收信守护线程 ============
_AUTO_REFRESH_STOP_EVENT = threading.Event()
_AUTO_REFRESH_THREAD: Optional[threading.Thread] = None


def start_background_mail_refresh() -> bool:
    """启动后端全局定时增量收信线程（复用邮件设置中的 sync_interval 分钟数，0=关闭）。"""
    global _AUTO_REFRESH_THREAD
    if _AUTO_REFRESH_THREAD and _AUTO_REFRESH_THREAD.is_alive():
        return False
    _AUTO_REFRESH_STOP_EVENT.clear()

    def _loop():
        # 启动后稍等 30 秒，避免与启动期初始化抢占资源
        if _AUTO_REFRESH_STOP_EVENT.wait(30):
            return
        while not _AUTO_REFRESH_STOP_EVENT.is_set():
            interval_min = 0
            try:
                from Sills.db_mail import get_sync_interval
                interval_min = int(get_sync_interval() or 0)
            except Exception:
                interval_min = 0

            if interval_min <= 0:
                # 已关闭自动同步，每 60 秒重新检查设置是否重新开启
                if _AUTO_REFRESH_STOP_EVENT.wait(60):
                    break
                continue

            try:
                cfg = get_mail_config()
                if cfg and cfg.get("imap_server") and not is_syncing():
                    res = refresh_emails()
                    st = (res or {}).get("status", "")
                    new_cnt = (res or {}).get("new_count", 0)
                    if st == "completed" and new_cnt:
                        print(f"[MailAutoRefresh] 后台增量同步完成，新增 {new_cnt} 封邮件")
            except Exception as exc:
                print(f"[MailAutoRefresh] 后台增量同步异常: {exc}")

            # 分段等待，以便修改 sync_interval 或服务退出时能快速响应
            wait_sec = max(60, interval_min * 60)
            if _AUTO_REFRESH_STOP_EVENT.wait(wait_sec):
                break

    _AUTO_REFRESH_THREAD = threading.Thread(
        target=_loop,
        daemon=True,
        name="mail_background_auto_refresh",
    )
    _AUTO_REFRESH_THREAD.start()
    print("[MailAutoRefresh] 后端全局自动收信守护线程已启动")
    return True


def stop_background_mail_refresh() -> None:
    """停止后端全局定时增量收信线程。"""
    _AUTO_REFRESH_STOP_EVENT.set()
