"""发件箱精准过滤与「仅恢复收件箱联系人已发邮件」核心服务（IMAP 两段式：先拉头过滤，再拉正文）。

作用：
1. 解决发件箱含数千封群发开发信导致同步慢、库膨胀的问题；
2. 长期开关持久化在 `config/mail_sync_filter.json`（零数据库改表）；
3. 两段式 IMAP 过滤：先批量 `UID FETCH BODY.PEEK[HEADER.FIELDS (TO CC BCC)]` 只拉邮件头，
   命中白名单（当前收件箱发件人 + 客户表邮箱）才下载完整正文并入库，其余开发信直接跳过。
"""

from __future__ import annotations

import email as _email_pkg
import json
import re
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from Sills.base import get_db_connection

PROJECT_ROOT = Path(__file__).resolve().parent.parent
FILTER_CFG_FILE = PROJECT_ROOT / "config" / "mail_sync_filter.json"
_EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")
# 腾讯企业邮等 IMAP 服务器在 BODY.PEEK[HEADER.FIELDS (TO CC BCC)] 中会返回 ENVELOPE 元组格式：
# ("display" NIL "local_part" "domain.com")，需同步提取
_IMAP_ADDR_TUPLE_RE = re.compile(r'NIL\s+"([^"\s@]+)"\s+"([^"\s@]+\.[^"\s@]+)"', re.IGNORECASE)


def _extract_emails_from_text(text: str) -> Set[str]:
    """同时提取标准 user@domain 与 IMAP ENVELOPE 元组 NIL "user" "domain" 中的全部邮箱。"""
    out: Set[str] = set()
    if not text:
        return out
    for em in _EMAIL_RE.findall(text):
        out.add(em.lower())
    for local_part, domain in _IMAP_ADDR_TUPLE_RE.findall(text):
        cand = f"{local_part}@{domain}".lower()
        if _EMAIL_RE.fullmatch(cand):
            out.add(cand)
    return out

_RESTORE_LOCK = threading.Lock()
_RESTORE_CANCEL_EVENT = threading.Event()
_RESTORE_STATE: Dict[str, Any] = {
    "running": False,
    "status": "idle",
    "message": "",
    "total_uids": 0,
    "scanned_headers": 0,
    "matched_count": 0,
    "skipped_count": 0,
    "saved_count": 0,
    "whitelist_size": 0,
    "started_at": "",
    "finished_at": "",
}


def get_sent_filter_config() -> Dict[str, Any]:
    """读取发件箱过滤开关配置（默认开启，自动过滤群发开发信）。"""
    default_cfg = {
        "enabled": True,
        "include_cli_table": True,
    }
    if not FILTER_CFG_FILE.exists():
        return default_cfg
    try:
        data = json.loads(FILTER_CFG_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return {
                "enabled": bool(data.get("enabled", True)),
                "include_cli_table": bool(data.get("include_cli_table", True)),
            }
    except Exception:
        pass
    return default_cfg


def set_sent_filter_config(enabled: bool, include_cli_table: bool = True) -> Dict[str, Any]:
    cfg = {
        "enabled": bool(enabled),
        "include_cli_table": bool(include_cli_table),
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    FILTER_CFG_FILE.parent.mkdir(parents=True, exist_ok=True)
    FILTER_CFG_FILE.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    return cfg


def build_inbox_contact_whitelist(include_cli_table: bool = True) -> Set[str]:
    """构建白名单邮箱集合：当前收件箱全部发件人 +（可选）正式客户表与客户联系人表邮箱。"""
    wl: Set[str] = set()
    with get_db_connection() as conn:
        # 1. 当前收件箱全部有效发件人
        rows = conn.execute(
            "SELECT DISTINCT from_addr FROM uni_mail WHERE is_sent = 0 AND is_deleted = 0 AND from_addr IS NOT NULL AND from_addr != ''"
        ).fetchall()
        for r in rows:
            for em in _EMAIL_RE.findall(str(r[0] or "")):
                wl.add(em.lower())

        # 2. 可选：并入正式客户表 uni_cli 及有效客户联系人表 uni_cli_contact（严格不包含营销线索表 uni_contact）
        if include_cli_table:
            try:
                c_rows = conn.execute(
                    "SELECT email, send_mail FROM uni_cli WHERE (email IS NOT NULL AND email != '') OR (send_mail IS NOT NULL AND send_mail != '')"
                ).fetchall()
                for r in c_rows:
                    for field in (r[0], r[1]):
                        for em in _EMAIL_RE.findall(str(field or "")):
                            wl.add(em.lower())
            except Exception:
                pass
            try:
                cc_rows = conn.execute(
                    "SELECT DISTINCT email FROM uni_cli_contact WHERE COALESCE(status, 'active') = 'active' AND email IS NOT NULL AND TRIM(email) != ''"
                ).fetchall()
                for r in cc_rows:
                    for em in _EMAIL_RE.findall(str(r[0] or "")):
                        wl.add(em.lower())
            except Exception:
                pass

    # 排除公司自身域名及系统已配置的全部自身发件账户，避免群发开发信因 BCC/自发误命中
    own_emails = _get_own_account_emails()
    wl = {e for e in wl if not e.endswith("@unicornsemi.com") and e not in own_emails}
    return wl


def _get_own_account_emails() -> Set[str]:
    """获取当前系统已配置的全部自身邮箱地址（用于放行 To=自己 的自发邮件）。"""
    own: Set[str] = set()
    try:
        from Sills.db_mail_account import get_all_mail_accounts
        for acc in get_all_mail_accounts() or []:
            for k in ("username", "email", "email_address"):
                val = str(acc.get(k) or "").strip()
                if val:
                    for em in _EMAIL_RE.findall(val):
                        own.add(em.lower())
    except Exception:
        pass
    return own


def _select_imap_folder_readonly(imap_client, folder: str):
    """兼容 IMAPClient.client 句柄选择发件箱文件夹；失败时显式抛错，绝不静默跳过过滤。"""
    raw_imap = getattr(imap_client, "client", None) or getattr(imap_client, "conn", None)
    if raw_imap is None:
        raise RuntimeError("IMAP 连接未建立（imap_client.client 为空）")

    last_err = None
    candidates = [folder]
    if not (folder.startswith('"') and folder.endswith('"')):
        candidates.append(f'"{folder}"')

    for cand in candidates:
        for ro in (True, False):
            try:
                status, data = raw_imap.select(cand, readonly=ro)
                if status == "OK":
                    return raw_imap
                last_err = f"select({cand}, readonly={ro}) -> {status}: {data}"
            except Exception as e:
                last_err = str(e)
    raise RuntimeError(f"无法选中发件箱文件夹 {folder}：{last_err}")


def _sleep_cancellable(seconds: float, cancel_event: Optional[threading.Event] = None) -> bool:
    """可响应取消事件的休眠；若期间收到取消信号则返回 True。"""
    if seconds <= 0:
        return bool(cancel_event is not None and cancel_event.is_set())
    if cancel_event is not None:
        return cancel_event.wait(timeout=seconds)
    time.sleep(seconds)
    return False


def _reconnect_and_select(
    imap_client,
    folder: str,
    cancel_event: Optional[threading.Event] = None,
    wait_sec: float = 0.8,
):
    """断开已失效的 IMAP 套接字并重新连接、重新选中发件箱文件夹。"""
    try:
        disconnect_fn = getattr(imap_client, "disconnect", None)
        if callable(disconnect_fn):
            disconnect_fn()
    except Exception:
        pass

    if _sleep_cancellable(wait_sec, cancel_event):
        return None

    connect_fn = getattr(imap_client, "connect", None)
    if not callable(connect_fn):
        raise RuntimeError("IMAP 客户端不支持自动重连（缺少 connect 方法）")

    if not connect_fn():
        raise RuntimeError("IMAP 自动重连失败")

    return _select_imap_folder_readonly(imap_client, folder)


def _fetch_header_chunk_with_reconnect(
    raw_imap,
    imap_client,
    folder: str,
    chunk: List[int],
    cancel_event: Optional[threading.Event] = None,
    status_cb: Optional[Callable[[str], None]] = None,
    max_attempts: int = 4,
) -> Tuple[Any, List[Any]]:
    """拉取单个批次的 TO 邮件头；遇到腾讯企业邮等服务器长连接断开 (socket error: EOF / abort) 时
    自动断开重连并续传，绝不丢弃当前批次，也绝不静默跳过过滤。
    """
    uid_str = ",".join(str(u) for u in chunk)
    last_exc: Optional[Exception] = None

    for attempt in range(max_attempts):
        if cancel_event is not None and cancel_event.is_set():
            return raw_imap, []
        try:
            status, data = raw_imap.uid(
                "FETCH",
                uid_str,
                "(UID BODY.PEEK[HEADER.FIELDS (TO)])",
            )
            if status == "OK" and data is not None:
                return raw_imap, list(data)
            last_exc = RuntimeError(f"UID FETCH 返回异常状态: {status}")
        except Exception as e:
            last_exc = e

        if attempt < max_attempts - 1:
            wait_sec = 0.8 * (attempt + 1)
            if status_cb:
                status_cb(
                    f"IMAP 连接被服务器断开（{last_exc}），第 {attempt + 1}/{max_attempts - 1} 次自动重连并续扫..."
                )
            try:
                new_raw = _reconnect_and_select(
                    imap_client,
                    folder,
                    cancel_event=cancel_event,
                    wait_sec=wait_sec,
                )
                if cancel_event is not None and cancel_event.is_set():
                    return raw_imap, []
                if new_raw is not None:
                    raw_imap = new_raw
            except Exception as re_err:
                last_exc = re_err

    # 若单批 200 封在多次重连后仍失败，降级拆分为 50 封子批逐段拉取（避免服务器单次响应体超限）
    if len(chunk) > 50:
        merged_data: List[Any] = []
        if status_cb:
            status_cb(f"单批 {len(chunk)} 封拉头失败，自动拆分为 50 封小批重试...")
        raw_imap = _reconnect_and_select(
            imap_client,
            folder,
            cancel_event=cancel_event,
            wait_sec=1.0,
        ) or raw_imap
        for sub_start in range(0, len(chunk), 50):
            if cancel_event is not None and cancel_event.is_set():
                return raw_imap, merged_data
            sub_chunk = chunk[sub_start:sub_start + 50]
            raw_imap, sub_data = _fetch_header_chunk_with_reconnect(
                raw_imap=raw_imap,
                imap_client=imap_client,
                folder=folder,
                chunk=sub_chunk,
                cancel_event=cancel_event,
                status_cb=status_cb,
                max_attempts=3,
            )
            merged_data.extend(sub_data)
        return raw_imap, merged_data

    raise RuntimeError(str(last_exc))


def filter_sent_uids_by_whitelist(
    imap_client,
    folder: str,
    uids: List[int],
    whitelist: Set[str],
    batch_size: int = 200,
    progress_cb: Optional[Callable[[int, int, int, int], None]] = None,
    cancel_event: Optional[threading.Event] = None,
    status_cb: Optional[Callable[[str], None]] = None,
) -> Tuple[List[int], List[int]]:
    """IMAP 第一阶段：仅批量拉取 TO 邮件头（不拉 CC/BCC，彻底杜绝开发信因抄送/密送个人监控邮箱如 jinzheng519@163.com 导致全量误命中），
    把 UID 分为 (matched_uids, skipped_uids)。
    规则：
    - 仅以 To 中的外部收件人（排除自身邮箱）比对白名单，命中才放行；
    - 纯自发邮件（To 仅含自身邮箱且无其他外部收件人）放行；
    - 长连接超过 100 批遇到服务器主动断开（socket error: EOF）时自动重连并续传；
    - 若多次重连及拆分小批后仍失败，显式抛错中止，绝不静默全量放行！
    """
    own_emails = _get_own_account_emails()
    if not uids or (not whitelist and not own_emails):
        return ([], list(uids or []))

    matched: List[int] = []
    skipped: List[int] = []

    raw_imap = _select_imap_folder_readonly(imap_client, folder)

    total = len(uids)
    scanned = 0

    for start in range(0, total, batch_size):
        if cancel_event is not None and cancel_event.is_set():
            break
        chunk = uids[start:start + batch_size]
        chunk_headers: Dict[int, str] = {}
        try:
            raw_imap, data = _fetch_header_chunk_with_reconnect(
                raw_imap=raw_imap,
                imap_client=imap_client,
                folder=folder,
                chunk=chunk,
                cancel_event=cancel_event,
                status_cb=status_cb,
                max_attempts=4,
            )
        except Exception as e:
            raise RuntimeError(
                f"批量拉取发件箱邮件头失败({folder}, batch {start + 1}-{start + len(chunk)}): {e}"
            )

        if cancel_event is not None and cancel_event.is_set():
            break

        if data:
            for item in data:
                if not isinstance(item, tuple) or len(item) < 2:
                    continue
                meta_bytes = item[0] if isinstance(item[0], (bytes, bytearray)) else str(item[0]).encode("utf-8", errors="ignore")
                hdr_bytes = item[1] if isinstance(item[1], (bytes, bytearray)) else str(item[1]).encode("utf-8", errors="ignore")
                hdr_decoded = hdr_bytes.decode("utf-8", errors="ignore")
                m_uid = re.search(rb"UID\s+(\d+)", meta_bytes)
                if m_uid:
                    chunk_headers[int(m_uid.group(1))] = hdr_decoded
                # 兼容 get_uid_list 返回消息序号（而非真实 UID）的场景
                m_seq = re.match(rb"^\s*(\d+)\s+\(", meta_bytes)
                if m_seq:
                    chunk_headers[int(m_seq.group(1))] = hdr_decoded

        for u in chunk:
            hdr_txt = chunk_headers.get(u, "")
            to_addrs: Set[str] = set()
            try:
                msg_hdr = _email_pkg.message_from_string(hdr_txt)
                for to_val in msg_hdr.get_all("To") or []:
                    to_addrs.update(_extract_emails_from_text(str(to_val)))
            except Exception:
                pass
            if not to_addrs:
                to_addrs = _extract_emails_from_text(hdr_txt)
            external_to = to_addrs - own_emails
            is_pure_self = bool(own_emails and (to_addrs & own_emails) and not external_to)
            if is_pure_self or bool(external_to & whitelist):
                matched.append(u)
            else:
                skipped.append(u)

        scanned += len(chunk)
        if progress_cb:
            progress_cb(scanned, total, len(matched), len(skipped))

    return matched, skipped


def get_sent_restore_status() -> Dict[str, Any]:
    with _RESTORE_LOCK:
        return dict(_RESTORE_STATE)


def stop_restore_inbox_contacts_sent_mails() -> Dict[str, Any]:
    """即时停止正在运行的发件箱精准恢复任务。"""
    _RESTORE_CANCEL_EVENT.set()
    with _RESTORE_LOCK:
        if _RESTORE_STATE.get("running"):
            _RESTORE_STATE["running"] = False
            _RESTORE_STATE["status"] = "stopped"
            _RESTORE_STATE["message"] = (
                f"已手动停止恢复（已扫描头 {_RESTORE_STATE.get('scanned_headers', 0)}/{_RESTORE_STATE.get('total_uids', 0)}，"
                f"已入库 {_RESTORE_STATE.get('saved_count', 0)} 封）"
            )
            _RESTORE_STATE["finished_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        return {"success": True, "message": "已发送停止指令", "state": dict(_RESTORE_STATE)}


def start_restore_inbox_contacts_sent_mails(days: int = 180, include_cli_table: bool = True) -> Dict[str, Any]:
    """启动后台任务：仅恢复当前收件箱联系人（及可选客户表）的历史已发邮件。"""
    with _RESTORE_LOCK:
        if _RESTORE_STATE.get("running"):
            return {"success": False, "message": "已有发件箱恢复任务正在运行，请稍候", "state": dict(_RESTORE_STATE)}
        _RESTORE_CANCEL_EVENT.clear()
        _RESTORE_STATE.update({
            "running": True,
            "status": "running",
            "message": "正在构建收件箱联系人白名单...",
            "total_uids": 0,
            "scanned_headers": 0,
            "matched_count": 0,
            "skipped_count": 0,
            "saved_count": 0,
            "whitelist_size": 0,
            "started_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "finished_at": "",
        })

    def _worker():
        from Sills.db_mail import batch_save_emails, get_mail_config, get_or_create_sent_folder, sync_mail_cli_links
        from Sills.mail_service import IMAPClient

        imap_client = None
        try:
            whitelist = build_inbox_contact_whitelist(include_cli_table=include_cli_table)
            with _RESTORE_LOCK:
                _RESTORE_STATE["whitelist_size"] = len(whitelist)
                _RESTORE_STATE["message"] = f"已加载白名单 {len(whitelist)} 个联系人邮箱，正在连接发件箱..."

            if not whitelist:
                with _RESTORE_LOCK:
                    _RESTORE_STATE.update({
                        "running": False,
                        "status": "completed",
                        "message": "当前收件箱无联系人邮箱，无需恢复",
                        "finished_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    })
                return

            cfg = get_mail_config()
            if not cfg or not cfg.get("imap_server"):
                raise RuntimeError("未配置有效的邮箱 IMAP 账号")

            account_id = str(cfg.get("account_id") or cfg.get("id") or "").strip()
            if not account_id:
                raise RuntimeError("未获取到当前邮箱账户的 account_id，请检查邮件账户配置")
            imap_client = IMAPClient(cfg)
            if not imap_client.connect():
                raise RuntimeError("IMAP 连接失败，请检查邮箱设置与网络")

            sent_folder = imap_client.find_sent_folder()
            if not sent_folder:
                raise RuntimeError("未在邮箱服务器上找到「已发送 / Sent」文件夹")

            with _RESTORE_LOCK:
                _RESTORE_STATE["message"] = f"正在扫描 {sent_folder} 邮件 UID（{'全部历史' if not days else f'最近 {days} 天'}）..."

            # days=0 表示全部历史（传 3650 天覆盖 10 年）
            query_days = 3650 if int(days or 0) <= 0 else int(days)
            server_uids = imap_client.get_uid_list(folder=sent_folder, days=query_days) or []

            # 过滤掉本地 uni_mail 表中已经真实存在的 UID（注意不看 skipped 表，以便用户主动恢复时能完整重扫）
            with get_db_connection() as conn:
                ex_rows = conn.execute(
                    "SELECT imap_uid FROM uni_mail WHERE is_sent = 1 AND is_deleted = 0 AND account_id = ? AND imap_uid IS NOT NULL",
                    (account_id,),
                ).fetchall()
                existing_uids = {int(r[0]) for r in ex_rows if r[0] is not None}

            cand_uids = [u for u in server_uids if u not in existing_uids]
            with _RESTORE_LOCK:
                _RESTORE_STATE["total_uids"] = len(cand_uids)
                _RESTORE_STATE["message"] = f"发件箱共 {len(server_uids)} 封（待筛选 {len(cand_uids)} 封），正在极速拉取邮件头过滤开发信..."

            if not cand_uids:
                with _RESTORE_LOCK:
                    _RESTORE_STATE.update({
                        "running": False,
                        "status": "completed",
                        "message": f"发件箱共 {len(server_uids)} 封，均已在本地，无需重复恢复",
                        "finished_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    })
                return

            def _on_hdr_progress(scanned: int, total: int, matched_n: int, skipped_n: int):
                with _RESTORE_LOCK:
                    _RESTORE_STATE["scanned_headers"] = scanned
                    _RESTORE_STATE["matched_count"] = matched_n
                    _RESTORE_STATE["skipped_count"] = skipped_n
                    _RESTORE_STATE["message"] = f"正在过滤邮件头：{scanned}/{total}（命中 {matched_n} 封联系人邮件，跳过 {skipped_n} 封开发信）"

            def _on_hdr_status(msg: str):
                with _RESTORE_LOCK:
                    _RESTORE_STATE["message"] = msg

            matched_uids, skipped_uids = filter_sent_uids_by_whitelist(
                imap_client=imap_client,
                folder=sent_folder,
                uids=cand_uids,
                whitelist=whitelist,
                batch_size=200,
                progress_cb=_on_hdr_progress,
                cancel_event=_RESTORE_CANCEL_EVENT,
                status_cb=_on_hdr_status,
            )
            if _RESTORE_CANCEL_EVENT.is_set():
                return

            with _RESTORE_LOCK:
                _RESTORE_STATE["matched_count"] = len(matched_uids)
                _RESTORE_STATE["skipped_count"] = len(skipped_uids)

            if not matched_uids:
                with _RESTORE_LOCK:
                    _RESTORE_STATE.update({
                        "running": False,
                        "status": "completed",
                        "message": f"扫描完成：已过滤 {len(skipped_uids)} 封非联系人/开发信，无新增需恢复的已发邮件",
                        "finished_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    })
                return

            total_saved = 0
            total_revived = 0
            fetch_batch = 50
            for idx in range(0, len(matched_uids), fetch_batch):
                if _RESTORE_CANCEL_EVENT.is_set():
                    return
                batch_uids = matched_uids[idx:idx + fetch_batch]
                with _RESTORE_LOCK:
                    _RESTORE_STATE["message"] = f"正在下载命中邮件正文：{idx + 1}-{min(idx + fetch_batch, len(matched_uids))}/{len(matched_uids)}（已跳过 {len(skipped_uids)} 封开发信）"
                emails = None
                body_err = None
                for body_attempt in range(4):
                    if _RESTORE_CANCEL_EVENT.is_set():
                        return
                    try:
                        emails = imap_client.fetch_emails_by_uid(sent_folder, batch_uids)
                        body_err = None
                        break
                    except Exception as e:
                        body_err = e
                        if body_attempt < 3:
                            with _RESTORE_LOCK:
                                _RESTORE_STATE["message"] = (
                                    f"下载正文时 IMAP 连接断开（{e}），第 {body_attempt + 1}/3 次自动重连并续传..."
                                )
                            try:
                                imap_client.disconnect()
                            except Exception:
                                pass
                            if _sleep_cancellable(1.0 * (body_attempt + 1), _RESTORE_CANCEL_EVENT):
                                return
                            try:
                                imap_client.connect()
                            except Exception as re_e:
                                body_err = re_e
                if body_err is not None:
                    raise RuntimeError(
                        f"下载命中邮件正文失败({idx + 1}-{min(idx + fetch_batch, len(matched_uids))}): {body_err}"
                    )
                to_insert = []
                if emails:
                    with get_db_connection() as conn:
                        for em in emails:
                            em["is_sent"] = 1
                            em["is_draft"] = 0
                            em["imap_folder"] = sent_folder
                            em["account_id"] = account_id
                            em["folder_id"] = None

                            uid_val = em.get("imap_uid")
                            msg_id = (em.get("message_id") or "").strip() or None
                            existing = None
                            if uid_val is not None:
                                existing = conn.execute(
                                    """
                                    SELECT id, account_id, is_deleted, is_sent
                                    FROM uni_mail
                                    WHERE imap_uid = ? AND imap_folder = ?
                                      AND (account_id = ? OR account_id IS NULL)
                                    LIMIT 1
                                    """,
                                    (uid_val, sent_folder, account_id),
                                ).fetchone()
                            if not existing and msg_id:
                                existing = conn.execute(
                                    """
                                    SELECT id, account_id, is_deleted, is_sent
                                    FROM uni_mail
                                    WHERE message_id = ?
                                    LIMIT 1
                                    """,
                                    (msg_id,),
                                ).fetchone()

                            if existing:
                                ex_id, ex_acc, ex_del, ex_sent = existing[0], existing[1], existing[2], existing[3]
                                if ex_acc != account_id or int(ex_del or 0) != 0 or int(ex_sent or 0) != 1:
                                    conn.execute(
                                        """
                                        UPDATE uni_mail
                                        SET account_id = ?, is_sent = 1, is_deleted = 0, deleted_at = NULL,
                                            is_draft = 0, imap_uid = COALESCE(imap_uid, ?),
                                            imap_folder = COALESCE(imap_folder, ?), folder_id = NULL
                                        WHERE id = ?
                                        """,
                                        (account_id, uid_val, sent_folder, ex_id),
                                    )
                                    total_revived += 1
                            else:
                                to_insert.append(em)
                        conn.commit()

                if to_insert:
                    saved_n = batch_save_emails(to_insert)
                    total_saved += saved_n
                with _RESTORE_LOCK:
                    _RESTORE_STATE["saved_count"] = total_saved + total_revived

            try:
                sync_mail_cli_links()
            except Exception:
                pass

            restored_total = total_saved + total_revived
            with _RESTORE_LOCK:
                _RESTORE_STATE.update({
                    "running": False,
                    "status": "completed",
                    "saved_count": restored_total,
                    "message": (
                        f"恢复完成！共命中 {len(matched_uids)} 封联系人已发邮件，"
                        f"恢复/入库 {restored_total} 封（新入库 {total_saved} 封，激活修复 {total_revived} 封），"
                        f"已自动跳过 {len(skipped_uids)} 封群发开发信。"
                    ),
                    "finished_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                })
        except Exception as e:
            with _RESTORE_LOCK:
                _RESTORE_STATE.update({
                    "running": False,
                    "status": "error",
                    "message": f"恢复失败：{e}",
                    "finished_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                })
        finally:
            if imap_client:
                try:
                    imap_client.disconnect()
                except Exception:
                    pass

    threading.Thread(target=_worker, daemon=True, name="restore_inbox_sent_mails").start()
    return {"success": True, "message": "已启动发件箱精准恢复任务", "state": get_sent_restore_status()}
