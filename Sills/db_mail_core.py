"""
邮件数据库操作层 - 核心模块
包含：邮件列表、保存/删除、草稿箱、关联关系
"""
import html as html_lib
import re
from typing import Optional, Dict, List, Any
from Sills.base import get_db_connection
from Sills.db_config import get_datetime_now


def _make_content_preview(raw: Any, max_len: int = 160) -> str:
    """将邮件正文前段转为单行纯文本摘要，彻底过滤 HTML/CSS 标签与截断残片。"""
    if not raw:
        return ""
    text = str(raw)
    # 先移除完整的 script/style/head 块及 HTML 注释
    text = re.sub(r"(?is)<(script|style|head)\b.*?>.*?</\1>", " ", text)
    text = re.sub(r"(?is)<!--.*?-->", " ", text)
    # 若结尾截断在未闭合的 script/style/head 块内，一并截掉
    text = re.sub(r"(?is)<(script|style|head)\b.*$", " ", text)
    # 移除所有完整 HTML 标签，以及末尾被截断的不完整标签（如 <div style="width: 2323px;）
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    text = re.sub(r"(?s)<[^>]*$", " ", text)
    # 解码 HTML 实体并压缩空白
    text = html_lib.unescape(text).replace("\xa0", " ")
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > max_len:
        return text[:max_len] + "..."
    return text


def _extract_normalized_email(raw: Any) -> str:
    """从发件人/邮箱文本中提取规范化小写邮箱地址。"""
    if not raw:
        return ""
    text = str(raw).strip()
    m = re.search(r"<([^<>]+@[^<>]+)>", text)
    if m:
        return m.group(1).strip().lower()
    return text.lower()


def _parse_send_mail_addresses(send_mail: Any) -> List[str]:
    """解析 uni_cli.send_mail（支持换行、逗号、分号、空格分隔多个邮箱）。"""
    if not send_mail:
        return []
    parts = re.split(r"[\r\n,，;；\s]+", str(send_mail))
    addrs = []
    seen = set()
    for p in parts:
        addr = _extract_normalized_email(p)
        if addr and "@" in addr and addr not in seen:
            seen.add(addr)
            addrs.append(addr)
    return addrs


def ensure_mail_cli_id_column() -> None:
    """幂等确保 uni_mail.cli_id 字段与索引存在。"""
    with get_db_connection() as conn:
        try:
            conn.execute("SELECT cli_id FROM uni_mail LIMIT 1")
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
            conn.execute("ALTER TABLE uni_mail ADD COLUMN cli_id TEXT DEFAULT NULL")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_mail_cli ON uni_mail(cli_id)")
        conn.commit()


def build_send_mail_cli_map(conn=None) -> Dict[str, str]:
    """构建 {小写发送邮箱: cli_id} 映射表。"""
    own_conn = conn is None
    if own_conn:
        conn = get_db_connection()
    try:
        rows = conn.execute(
            "SELECT cli_id, send_mail FROM uni_cli WHERE send_mail IS NOT NULL AND TRIM(send_mail) != ''"
        ).fetchall()
        mapping: Dict[str, str] = {}
        for r in rows:
            cid = r["cli_id"]
            for addr in _parse_send_mail_addresses(r["send_mail"]):
                if addr not in mapping:
                    mapping[addr] = cid
        return mapping
    finally:
        if own_conn:
            conn.close()


def sync_mail_cli_links(cli_id: Optional[str] = None) -> int:
    """按 uni_cli.send_mail 同步/回填 uni_mail.cli_id（仅针对收件 is_sent = 0）。"""
    ensure_mail_cli_id_column()
    updated = 0
    with get_db_connection() as conn:
        if cli_id:
            conn.execute("UPDATE uni_mail SET cli_id = NULL WHERE cli_id = ? AND is_sent = 0", (cli_id,))
            row = conn.execute("SELECT send_mail FROM uni_cli WHERE cli_id = ?", (cli_id,)).fetchone()
            addrs = _parse_send_mail_addresses(row["send_mail"]) if row else []
            if addrs:
                placeholders = ",".join(["?"] * len(addrs))
                res = conn.execute(
                    f"UPDATE uni_mail SET cli_id = ? WHERE is_sent = 0 AND LOWER(TRIM(from_addr)) IN ({placeholders})",
                    [cli_id] + addrs,
                )
                updated = res.rowcount or 0
        else:
            mapping = build_send_mail_cli_map(conn)
            by_cli: Dict[str, List[str]] = {}
            for addr, cid in mapping.items():
                by_cli.setdefault(cid, []).append(addr)
            for cid, addrs in by_cli.items():
                placeholders = ",".join(["?"] * len(addrs))
                res = conn.execute(
                    f"UPDATE uni_mail SET cli_id = ? WHERE is_sent = 0 AND LOWER(TRIM(from_addr)) IN ({placeholders})",
                    [cid] + addrs,
                )
                updated += res.rowcount or 0
        conn.commit()
    return updated


def get_mail_filter_customers() -> List[Dict[str, Any]]:
    """获取已配置发送邮箱(send_mail)的客户列表，供收件箱客户筛选下拉框使用。"""
    with get_db_connection() as conn:
        rows = conn.execute(
            """
            SELECT cli_id, cli_name, COALESCE(cli_full_name, '') AS cli_full_name
            FROM uni_cli
            WHERE send_mail IS NOT NULL AND TRIM(send_mail) != ''
            ORDER BY LOWER(cli_name) ASC, cli_id ASC
            """
        ).fetchall()
    return [
        {
            "cli_id": r["cli_id"],
            "cli_name": (r["cli_name"] or "").strip(),
            "cli_full_name": (r["cli_full_name"] or "").strip(),
        }
        for r in rows
    ]


def _clean_text(text):
    """
    清理文本中的 NUL 字符（PostgreSQL 不支持字符串中的 NUL 字符）
    """
    if text is None:
        return None
    if isinstance(text, str):
        return text.replace('\x00', '')
    return text


def get_mail_list(page: int = 1, limit: int = 20, is_sent: int = 0,
                  search: str = None, account_id: int = None, cli_id: str = None,
                  include_content: bool = False) -> Dict[str, Any]:
    """
    获取邮件列表（分页，含关联客户信息与按客户筛选）

    Args:
        page: 页码
        limit: 每页数量
        is_sent: 0=收件箱, 1=已发送
        search: 搜索关键词（主题/发件人/收件人/正文）
        account_id: 账户ID（用户隔离）
        cli_id: 客户编号筛选（可选，仅收件箱生效）

    Returns:
        分页结果字典
    """
    offset = (page - 1) * limit
    params = [is_sent]
    count_params = [is_sent]

    # 列表视图只查询必要字段，避免加载大字段（content, html_content），并关联客户全名与名称
    select_fields = (
        "m.id, m.subject, m.from_addr, m.from_name, m.to_addr, m.received_at, m.sent_at, "
        "m.is_sent, m.is_read, m.message_id, m.account_id, m.folder_id, m.cli_id, "
        "LEFT(COALESCE(m.content, ''), 4000) AS content_preview, "
        "COALESCE(c.cli_name, '') AS cli_name, COALESCE(c.cli_full_name, '') AS cli_full_name"
    )

    if is_sent == 0:
        # 收件箱：包含 is_sent=0 或 imap_folder='INBOX'（支持自己给自己发的邮件同时在收件箱与已发送展示）
        query = f"SELECT {select_fields} FROM uni_mail m LEFT JOIN uni_cli c ON m.cli_id = c.cli_id WHERE (m.is_sent = 0 OR m.imap_folder = 'INBOX') AND m.is_deleted = 0 AND m.folder_id IS NULL AND m.is_draft = 0"
        count_query = "SELECT COUNT(*) FROM uni_mail m WHERE (m.is_sent = 0 OR m.imap_folder = 'INBOX') AND m.is_deleted = 0 AND m.folder_id IS NULL AND m.is_draft = 0"
        params = []
        count_params = []
    else:
        query = f"SELECT {select_fields} FROM uni_mail m LEFT JOIN uni_cli c ON m.cli_id = c.cli_id WHERE m.is_sent = ? AND m.is_deleted = 0"
        count_query = "SELECT COUNT(*) FROM uni_mail m WHERE m.is_sent = ? AND m.is_deleted = 0"

    # 用户隔离：按账户ID过滤
    if account_id is not None:
        query += " AND m.account_id = ?"
        count_query += " AND m.account_id = ?"
        params.append(account_id)
        count_params.append(account_id)
    else:
        # 没有指定账户ID时返回空结果
        return {
            "items": [],
            "total_count": 0,
            "page": page,
            "page_size": limit,
            "total_pages": 0
        }

    if cli_id and str(cli_id).strip():
        clean_cli_id = str(cli_id).strip()
        if clean_cli_id == "__UNMATCHED__":
            query += " AND (m.cli_id IS NULL OR TRIM(m.cli_id) = '')"
            count_query += " AND (m.cli_id IS NULL OR TRIM(m.cli_id) = '')"
        else:
            query += " AND m.cli_id = ?"
            count_query += " AND m.cli_id = ?"
            params.append(clean_cli_id)
            count_params.append(clean_cli_id)

    if search and str(search).strip():
        search_param = f"%{str(search).strip().lower()}%"
        if include_content:
            cond = " AND (LOWER(COALESCE(m.from_addr, '')) LIKE ? OR LOWER(COALESCE(m.from_name, '')) LIKE ? OR LOWER(COALESCE(m.subject, '')) LIKE ? OR LOWER(COALESCE(m.content, '')) LIKE ?)"
            params.extend([search_param, search_param, search_param, search_param])
            count_params.extend([search_param, search_param, search_param, search_param])
        else:
            cond = " AND (LOWER(COALESCE(m.from_addr, '')) LIKE ? OR LOWER(COALESCE(m.from_name, '')) LIKE ? OR LOWER(COALESCE(m.subject, '')) LIKE ?)"
            params.extend([search_param, search_param, search_param])
            count_params.extend([search_param, search_param, search_param])
        query += cond
        count_query += cond

    query += " ORDER BY m.received_at DESC, m.id DESC LIMIT ? OFFSET ?"
    params.extend([limit, offset])

    with get_db_connection() as conn:
        total_count = conn.execute(count_query, count_params).fetchone()[0]
        rows = conn.execute(query, params).fetchall()

        items = []
        for row in rows:
            item = dict(row)
            item['content_preview'] = _make_content_preview(item.get('content_preview'))
            item['body_truncated'] = False
            item['attachments'] = load_mail_attachments(item.get('id'))
            item['is_replied'] = 0
            item['is_forwarded'] = 0
            items.append(item)

        if items:
            _annotate_inbox_reply_forward_flags(conn, [x for x in items if not x.get('is_sent')])

    return {
        "items": items,
        "total_count": total_count,
        "page": page,
        "page_size": limit,
        "total_pages": (total_count + limit - 1) // limit if total_count > 0 else 0
    }


_SUBJ_PREFIX_RE = re.compile(r"^(?:\s*(?:re|fwd?|回复|答复|转发|fw)\s*[:：]\s*)+", re.IGNORECASE)
_FWD_PREFIX_RE = re.compile(r"^\s*(?:fwd?|fw|转发)\s*[:：]", re.IGNORECASE)
_RE_PREFIX_RE = re.compile(r"^\s*(?:re|回复|答复)\s*[:：]", re.IGNORECASE)
_EMAIL_ADDR_RE = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")


def _normalize_mail_subject(subj: str) -> str:
    s = str(subj or "").strip()
    s = _SUBJ_PREFIX_RE.sub("", s).strip()
    return re.sub(r"\s+", " ", s).lower()


def _annotate_inbox_reply_forward_flags(conn, items: List[Dict[str, Any]]) -> None:
    """为当前页收件箱邮件批量标记 is_replied / is_forwarded（零改表，兼容历史与外部客户端发件）。"""
    try:
        min_dt = None
        indexed = []
        for it in items:
            base = _normalize_mail_subject(it.get("subject") or "")
            if not base:
                continue
            dt = str(it.get("received_at") or it.get("created_at") or "")
            if dt and (min_dt is None or dt < min_dt):
                min_dt = dt
            m_from = _EMAIL_ADDR_RE.search(str(it.get("from_addr") or ""))
            from_email = m_from.group(0).lower() if m_from else ""
            indexed.append((it, base, dt, from_email))
        if not indexed:
            return

        if min_dt:
            sent_rows = conn.execute(
                """
                SELECT subject, to_addr, cc_addr, COALESCE(sent_at, received_at, created_at) AS ts
                FROM uni_mail
                WHERE is_sent = 1 AND is_deleted = 0
                  AND COALESCE(sent_at, received_at, created_at) >= ?
                """,
                (min_dt,),
            ).fetchall()
        else:
            sent_rows = conn.execute(
                """
                SELECT subject, to_addr, cc_addr, COALESCE(sent_at, received_at, created_at) AS ts
                FROM uni_mail
                WHERE is_sent = 1 AND is_deleted = 0
                ORDER BY id DESC LIMIT 500
                """
            ).fetchall()

        # 按规范化主题建索引，O(N) 精准匹配
        sent_by_base: Dict[str, List[tuple]] = {}
        for sr in sent_rows:
            s_subj = str(sr["subject"] or "")
            base = _normalize_mail_subject(s_subj)
            if not base:
                continue
            is_fwd = bool(_FWD_PREFIX_RE.match(s_subj))
            is_re = bool(_RE_PREFIX_RE.match(s_subj))
            to_all = (str(sr["to_addr"] or "") + " " + str(sr["cc_addr"] or "")).lower()
            s_ts = str(sr["ts"] or "")
            sent_by_base.setdefault(base, []).append((is_re, is_fwd, to_all, s_ts))

        for it, base, dt, from_email in indexed:
            cands = sent_by_base.get(base)
            if not cands:
                continue
            for is_re, is_fwd, to_all, s_ts in cands:
                if dt and s_ts and s_ts < dt:
                    continue
                if is_fwd:
                    it["is_forwarded"] = 1
                elif is_re or (from_email and from_email in to_all):
                    it["is_replied"] = 1
    except Exception:
        pass


def get_mail_by_id(mail_id: int) -> Optional[Dict[str, Any]]:
    """获取单封邮件详情（含关联客户信息）"""
    with get_db_connection() as conn:
        row = conn.execute(
            """
            SELECT m.*, COALESCE(c.cli_name, '') AS cli_name, COALESCE(c.cli_full_name, '') AS cli_full_name
            FROM uni_mail m
            LEFT JOIN uni_cli c ON m.cli_id = c.cli_id
            WHERE m.id = ?
            """,
            (mail_id,)
        ).fetchone()
        if row:
            return dict(row)
    return None


def get_trash_list(page: int = 1, limit: int = 20, search: str = None, account_id: int = None,
                   include_content: bool = False) -> Dict[str, Any]:
    """
    获取回收站邮件列表（分页）
    """
    offset = (page - 1) * limit
    params = []
    count_params = []

    # 列表视图只查询必要字段，避免加载大字段
    select_fields = "id, subject, from_addr, from_name, to_addr, received_at, sent_at, is_sent, is_read, message_id, account_id, folder_id, deleted_at, LEFT(COALESCE(content, ''), 4000) AS content_preview"

    query = f"SELECT {select_fields} FROM uni_mail WHERE is_deleted = 1"
    count_query = "SELECT COUNT(*) FROM uni_mail WHERE is_deleted = 1"

    # 回收站不按账户过滤，显示所有已删除邮件

    if search and str(search).strip():
        search_param = f"%{str(search).strip().lower()}%"
        if include_content:
            cond = " AND (LOWER(COALESCE(from_addr, '')) LIKE ? OR LOWER(COALESCE(from_name, '')) LIKE ? OR LOWER(COALESCE(subject, '')) LIKE ? OR LOWER(COALESCE(content, '')) LIKE ?)"
            params.extend([search_param, search_param, search_param, search_param])
            count_params.extend([search_param, search_param, search_param, search_param])
        else:
            cond = " AND (LOWER(COALESCE(from_addr, '')) LIKE ? OR LOWER(COALESCE(from_name, '')) LIKE ? OR LOWER(COALESCE(subject, '')) LIKE ?)"
            params.extend([search_param, search_param, search_param])
            count_params.extend([search_param, search_param, search_param])
        query += cond
        count_query += cond

    query += " ORDER BY deleted_at DESC, id DESC LIMIT ? OFFSET ?"
    params.extend([limit, offset])

    with get_db_connection() as conn:
        total_count = conn.execute(count_query, count_params).fetchone()[0]
        rows = conn.execute(query, params).fetchall()

        items = []
        for row in rows:
            item = dict(row)
            item['content_preview'] = _make_content_preview(item.get('content_preview'))
            item['body_truncated'] = False
            item['attachments'] = load_mail_attachments(item.get('id'))
            item['is_replied'] = 0
            item['is_forwarded'] = 0
            items.append(item)

        if items:
            _annotate_inbox_reply_forward_flags(conn, [x for x in items if not x.get('is_sent')])

    return {
        "items": items,
        "total_count": total_count,
        "page": page,
        "page_size": limit,
        "total_pages": (total_count + limit - 1) // limit if total_count > 0 else 0
    }



def save_email(mail_data: Dict[str, Any]) -> int:
    """
    保存邮件到数据库（防止重复插入）

    Args:
        mail_data: 邮件数据字典

    Returns:
        新邮件的ID，如果已存在返回已有ID
    """
    # 将空字符串的message_id转为None，避免唯一约束冲突
    message_id = mail_data.get('message_id')
    if message_id == '':
        message_id = None

    with get_db_connection() as conn:
        imap_uid = mail_data.get('imap_uid')
        imap_folder = mail_data.get('imap_folder')
        account_id = mail_data.get('account_id')

        # 检查1：通过imap_uid + imap_folder + account_id
        if imap_uid and imap_folder and account_id:
            existing = conn.execute(
                "SELECT id, is_sent, is_draft FROM uni_mail WHERE imap_uid = ? AND imap_folder = ? AND account_id = ?",
                (imap_uid, imap_folder, account_id)
            ).fetchone()
            if existing:
                # 如果is_sent或is_draft不同，更新它们
                new_is_sent = mail_data.get('is_sent', 0)
                new_is_draft = mail_data.get('is_draft', 0)
                if existing[1] != new_is_sent or existing[2] != new_is_draft:
                    conn.execute(
                        "UPDATE uni_mail SET is_sent = ?, is_draft = ? WHERE id = ?",
                        (new_is_sent, new_is_draft, existing[0])
                    )
                    conn.commit()
                return existing[0]

        # 检查2：通过message_id（同一封邮件可能同时存在于 INBOX 与已发送，例如自己给自己发）
        if message_id:
            existing = conn.execute(
                "SELECT id, is_sent, is_draft, imap_folder FROM uni_mail WHERE message_id = ?",
                (message_id,)
            ).fetchone()
            if existing:
                existing_id = existing[0]
                old_is_sent = existing[1]
                old_is_draft = existing[2]
                old_folder = existing[3] or ''
                new_is_sent = mail_data.get('is_sent', 0)
                new_is_draft = mail_data.get('is_draft', 0)
                new_folder = mail_data.get('imap_folder') or ''

                merged_is_sent = 1 if (old_is_sent == 1 or new_is_sent == 1) else 0
                merged_folder = 'INBOX' if (old_folder == 'INBOX' or new_folder == 'INBOX') else (old_folder or new_folder)
                if merged_is_sent != old_is_sent or new_is_draft != old_is_draft or merged_folder != old_folder:
                    conn.execute(
                        "UPDATE uni_mail SET is_sent = ?, is_draft = ?, imap_folder = ? WHERE id = ?",
                        (merged_is_sent, new_is_draft, merged_folder, existing_id)
                    )
                    conn.commit()
                if mail_data.get('attachments'):
                    save_mail_attachments(existing_id, mail_data['attachments'])
                return existing_id

        resolved_cli_id = mail_data.get('cli_id')
        if not resolved_cli_id and mail_data.get('is_sent', 0) == 0:
            cli_map = build_send_mail_cli_map(conn)
            resolved_cli_id = cli_map.get(_extract_normalized_email(mail_data.get('from_addr')))

        cursor = conn.execute("""
            INSERT INTO uni_mail (subject, from_addr, from_name, to_addr, cc_addr, content, html_content,
                                  received_at, sent_at, is_sent, is_draft, message_id, sync_status, account_id,
                                  imap_uid, imap_folder, folder_id, cli_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            RETURNING id
        """, (
            _clean_text(mail_data.get('subject')),
            _clean_text(mail_data.get('from_addr')),
            _clean_text(mail_data.get('from_name')),
            _clean_text(mail_data.get('to_addr')),
            _clean_text(mail_data.get('cc_addr')),
            _clean_text(mail_data.get('content')),
            _clean_text(mail_data.get('html_content')),
            _clean_text(mail_data.get('received_at')),
            _clean_text(mail_data.get('sent_at')),
            mail_data.get('is_sent', 0),
            mail_data.get('is_draft', 0),
            _clean_text(message_id),
            _clean_text(mail_data.get('sync_status', 'completed')),
            mail_data.get('account_id'),
            _clean_text(mail_data.get('imap_uid')),
            _clean_text(mail_data.get('imap_folder')),
            mail_data.get('folder_id'),
            resolved_cli_id
        ))
        row = cursor.fetchone()
        conn.commit()
        new_id = (row['id'] if isinstance(row, dict) else row[0]) if row is not None else cursor.lastrowid
        if new_id and mail_data.get('attachments') is not None:
            save_mail_attachments(new_id, mail_data['attachments'], write_empty_manifest=True)
        return new_id


def batch_save_emails(emails_data: list) -> int:
    """
    批量保存邮件到数据库（一次事务，更高效）

    Args:
        emails_data: 邮件数据字典列表

    Returns:
        成功保存的邮件数量
    """
    if not emails_data:
        return 0

    saved_count = 0
    with get_db_connection() as conn:
        cli_map = build_send_mail_cli_map(conn)
        for mail_data in emails_data:
            # 将空字符串的message_id转为None
            message_id = mail_data.get('message_id')
            if message_id == '':
                message_id = None

            imap_uid = mail_data.get('imap_uid')
            imap_folder = mail_data.get('imap_folder')
            account_id = mail_data.get('account_id')

            # 检查重复并更新is_sent/is_draft
            existing_id = None
            if imap_uid and imap_folder and account_id:
                existing = conn.execute(
                    "SELECT id, is_sent, is_draft FROM uni_mail WHERE imap_uid = ? AND imap_folder = ? AND account_id = ?",
                    (imap_uid, imap_folder, account_id)
                ).fetchone()
                if existing:
                    existing_id = existing[0]
                    # 如果is_sent或is_draft不同，更新它们
                    new_is_sent = mail_data.get('is_sent', 0)
                    new_is_draft = mail_data.get('is_draft', 0)
                    if existing[1] != new_is_sent or existing[2] != new_is_draft:
                        conn.execute(
                            "UPDATE uni_mail SET is_sent = ?, is_draft = ? WHERE id = ?",
                            (new_is_sent, new_is_draft, existing_id)
                        )

            if not existing_id and message_id:
                existing = conn.execute(
                    "SELECT id, is_sent, is_draft FROM uni_mail WHERE message_id = ?",
                    (message_id,)
                ).fetchone()
                if existing:
                    existing_id = existing[0]
                    # 如果is_sent或is_draft不同，更新它们
                    new_is_sent = mail_data.get('is_sent', 0)
                    new_is_draft = mail_data.get('is_draft', 0)
                    if existing[1] != new_is_sent or existing[2] != new_is_draft:
                        conn.execute(
                            "UPDATE uni_mail SET is_sent = ?, is_draft = ? WHERE id = ?",
                            (new_is_sent, new_is_draft, existing_id)
                        )

            if existing_id:
                continue

            resolved_cli_id = mail_data.get('cli_id')
            if not resolved_cli_id and mail_data.get('is_sent', 0) == 0:
                resolved_cli_id = cli_map.get(_extract_normalized_email(mail_data.get('from_addr')))

            cursor = conn.execute("""
                INSERT INTO uni_mail (subject, from_addr, from_name, to_addr, cc_addr, content, html_content,
                                      received_at, sent_at, is_sent, is_draft, message_id, sync_status, account_id,
                                      imap_uid, imap_folder, folder_id, cli_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                RETURNING id
            """, (
                _clean_text(mail_data.get('subject')),
                _clean_text(mail_data.get('from_addr')),
                _clean_text(mail_data.get('from_name')),
                _clean_text(mail_data.get('to_addr')),
                _clean_text(mail_data.get('cc_addr')),
                _clean_text(mail_data.get('content')),
                _clean_text(mail_data.get('html_content')),
                _clean_text(mail_data.get('received_at')),
                _clean_text(mail_data.get('sent_at')),
                mail_data.get('is_sent', 0),
                mail_data.get('is_draft', 0),
                _clean_text(message_id),
                _clean_text(mail_data.get('sync_status', 'completed')),
                mail_data.get('account_id'),
                _clean_text(mail_data.get('imap_uid')),
                _clean_text(mail_data.get('imap_folder')),
                mail_data.get('folder_id'),
                resolved_cli_id
            ))
            row = cursor.fetchone()
            new_id = (row['id'] if isinstance(row, dict) else row[0]) if row is not None else cursor.lastrowid
            if new_id and mail_data.get('attachments') is not None:
                save_mail_attachments(new_id, mail_data['attachments'], write_empty_manifest=True)
            saved_count += 1

        # 一次性提交所有邮件
        conn.commit()

    return saved_count


def _get_mail_attachments_root() -> str:
    import os
    return os.environ.get("MAIL_DOWNLOAD_DIR") or r"E:\WorkPlace\7_AI_APP\UniMail\down"


def _safe_mail_att_name(name: str) -> str:
    import os
    base = os.path.basename(name or "attachment").strip() or "attachment"
    return re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", base)[:180]


def save_mail_attachments(mail_id: int, attachments: list, write_empty_manifest: bool = False) -> list:
    """将邮件附件本地持久化到 E:\\WorkPlace\\7_AI_APP\\UniMail\\down\\{mail_id}\\（仅在确有附件时建目录，保持下载目录整洁）"""
    import os
    import json
    import shutil
    if not mail_id or not attachments:
        return []
    mail_dir = os.path.join(_get_mail_attachments_root(), str(int(mail_id)))
    os.makedirs(mail_dir, exist_ok=True)
    manifest = []
    for idx, att in enumerate(attachments or []):
        filename = att.get("filename") or f"attachment_{idx}"
        content_type = att.get("content_type") or "application/octet-stream"
        stored_name = f"{idx}_{_safe_mail_att_name(filename)}"
        dst_path = os.path.join(mail_dir, stored_name)
        size = 0
        if att.get("content") is not None:
            data_bytes = att["content"]
            with open(dst_path, "wb") as f:
                f.write(data_bytes)
            size = len(data_bytes)
        elif att.get("path") and os.path.exists(att["path"]):
            shutil.copy2(att["path"], dst_path)
            size = os.path.getsize(dst_path)
        else:
            continue
        manifest.append({
            "stored_name": stored_name,
            "filename": filename,
            "content_type": content_type,
            "size": size,
            "url": f"/api/mail/{int(mail_id)}/attachment/{stored_name}",
        })
    if manifest:
        with open(os.path.join(mail_dir, "manifest.json"), "w", encoding="utf-8") as mf:
            json.dump(manifest, mf, ensure_ascii=False, indent=2)
    return manifest


def has_mail_attachments_manifest(mail_id: int) -> bool:
    import os
    if not mail_id:
        return False
    return os.path.isfile(os.path.join(_get_mail_attachments_root(), str(int(mail_id)), "manifest.json"))


def load_mail_attachments(mail_id: int) -> list:
    import os
    import json
    if not mail_id:
        return []
    mail_dir = os.path.join(_get_mail_attachments_root(), str(int(mail_id)))
    manifest_path = os.path.join(mail_dir, "manifest.json")
    if not os.path.isfile(manifest_path):
        return []
    try:
        with open(manifest_path, "r", encoding="utf-8") as mf:
            items = json.load(mf)
        return [
            item for item in items
            if item.get("stored_name") and os.path.isfile(os.path.join(mail_dir, os.path.basename(item["stored_name"])))
        ]
    except Exception:
        return []


def get_mail_attachment_file(mail_id: int, stored_name: str) -> Optional[Dict[str, Any]]:
    import os
    if not mail_id or not stored_name or os.path.basename(stored_name) != stored_name:
        return None
    mail_dir = os.path.join(_get_mail_attachments_root(), str(int(mail_id)))
    file_path = os.path.join(mail_dir, stored_name)
    if not os.path.isfile(file_path):
        return None
    filename = stored_name
    content_type = "application/octet-stream"
    for item in load_mail_attachments(mail_id):
        if item.get("stored_name") == stored_name:
            filename = item.get("filename") or stored_name
            content_type = item.get("content_type") or content_type
            break
    return {"path": file_path, "filename": filename, "content_type": content_type}


def save_mail_attachment_to_download_dir(mail_id: int, stored_name: str, download_dir: str = None) -> Optional[Dict[str, Any]]:
    """将邮件附件保存到指定本地下载目录（默认 E:\\WorkPlace\\7_AI_APP\\UniMail\\down）"""
    import os
    import shutil
    info = get_mail_attachment_file(mail_id, stored_name)
    if not info:
        return None
    target_dir = download_dir or os.environ.get("MAIL_DOWNLOAD_DIR") or r"E:\WorkPlace\7_AI_APP\UniMail\down"
    os.makedirs(target_dir, exist_ok=True)
    safe_name = _safe_mail_att_name(info["filename"])
    dst_path = os.path.join(target_dir, safe_name)
    # 同名文件自动追加序号避免误覆盖
    if os.path.exists(dst_path):
        stem, ext = os.path.splitext(safe_name)
        idx = 1
        while os.path.exists(os.path.join(target_dir, f"{stem}({idx}){ext}")):
            idx += 1
        dst_path = os.path.join(target_dir, f"{stem}({idx}){ext}")
    shutil.copy2(info["path"], dst_path)
    return {
        "saved_path": dst_path,
        "filename": os.path.basename(dst_path),
        "download_dir": target_dir,
        "size": os.path.getsize(dst_path),
    }


def delete_email(mail_id: int) -> bool:
    """删除邮件（移入回收站）"""
    dt_now = get_datetime_now()
    with get_db_connection() as conn:
        # 软删除：设置 is_deleted = 1
        result = conn.execute(f"""
            UPDATE uni_mail SET is_deleted = 1, deleted_at = {dt_now} WHERE id = ?
        """, (mail_id,))
        conn.commit()
        return result.rowcount > 0


def restore_email(mail_id: int) -> bool:
    """恢复邮件（从回收站）"""
    with get_db_connection() as conn:
        result = conn.execute("""
            UPDATE uni_mail SET is_deleted = 0, deleted_at = NULL WHERE id = ?
        """, (mail_id,))
        conn.commit()
        return result.rowcount > 0


def permanently_delete_email(mail_id: int) -> bool:
    """永久删除邮件"""
    with get_db_connection() as conn:
        # 先删除关联关系
        conn.execute("DELETE FROM uni_mail_rel WHERE mail_id = ?", (mail_id,))
        result = conn.execute("DELETE FROM uni_mail WHERE id = ?", (mail_id,))
        conn.commit()
        return result.rowcount > 0


def empty_trash() -> int:
    """清空回收站"""
    with get_db_connection() as conn:
        # 先删除关联关系
        conn.execute("DELETE FROM uni_mail_rel WHERE mail_id IN (SELECT id FROM uni_mail WHERE is_deleted = 1)")
        result = conn.execute("DELETE FROM uni_mail WHERE is_deleted = 1")
        conn.commit()
        return result.rowcount


def get_trash_count() -> int:
    """获取回收站邮件数量"""
    with get_db_connection() as conn:
        row = conn.execute("SELECT COUNT(*) FROM uni_mail WHERE is_deleted = 1").fetchone()
        return row[0] if row else 0


def batch_delete_emails(mail_ids: list) -> int:
    """批量删除邮件（移入回收站）"""
    if not mail_ids:
        return 0
    dt_now = get_datetime_now()
    with get_db_connection() as conn:
        placeholders = ','.join('?' * len(mail_ids))
        # 软删除：设置 is_deleted = 1
        result = conn.execute(f"UPDATE uni_mail SET is_deleted = 1, deleted_at = {dt_now} WHERE id IN ({placeholders})", mail_ids)
        conn.commit()
        return result.rowcount


def batch_permanently_delete_emails(mail_ids: list) -> int:
    """批量永久删除邮件"""
    if not mail_ids:
        return 0
    with get_db_connection() as conn:
        placeholders = ','.join('?' * len(mail_ids))
        # 先删除关联关系
        conn.execute(f"DELETE FROM uni_mail_rel WHERE mail_id IN ({placeholders})", mail_ids)
        # 再永久删除邮件
        result = conn.execute(f"DELETE FROM uni_mail WHERE id IN ({placeholders})", mail_ids)
        conn.commit()
        return result.rowcount


def batch_restore_emails(mail_ids: list) -> int:
    """批量恢复邮件（从回收站）"""
    if not mail_ids:
        return 0
    with get_db_connection() as conn:
        placeholders = ','.join('?' * len(mail_ids))
        result = conn.execute(f"UPDATE uni_mail SET is_deleted = 0, deleted_at = NULL WHERE id IN ({placeholders})", mail_ids)
        conn.commit()
        return result.rowcount


def mark_email_read(mail_id: int) -> bool:
    """标记邮件为已读"""
    with get_db_connection() as conn:
        conn.execute("UPDATE uni_mail SET is_read = 1 WHERE id = ?", (mail_id,))
        conn.commit()
        return True


# ============ 草稿箱功能 ============

def save_draft(mail_data: Dict[str, Any]) -> int:
    """
    保存草稿

    Args:
        mail_data: 草稿数据字典，包含 to_addr, cc_addr, subject, content, html_content 等

    Returns:
        新草稿的ID
    """
    from Sills.base import get_db_connection

    with get_db_connection() as conn:
        cursor = conn.execute("""
            INSERT INTO uni_mail (subject, from_addr, to_addr, cc_addr, content, html_content,
                                  is_sent, is_draft, sync_status, account_id)
            VALUES (?, ?, ?, ?, ?, ?, 0, 1, 'draft', ?)
            RETURNING id
        """, (
            mail_data.get('subject'),
            mail_data.get('from_addr', ''),
            mail_data.get('to_addr'),
            mail_data.get('cc_addr'),
            mail_data.get('content'),
            mail_data.get('html_content'),
            mail_data.get('account_id')
        ))
        row = cursor.fetchone()
        conn.commit()
        if row is not None:
            return row['id'] if isinstance(row, dict) else row[0]
        return cursor.lastrowid


def get_draft_list(page: int = 1, limit: int = 20, search: str = None, account_id: int = None,
                   include_content: bool = False) -> Dict[str, Any]:
    """
    获取草稿列表（分页）
    """
    offset = (page - 1) * limit
    params = []
    count_params = []

    # 列表视图只查询必要字段，避免加载大字段
    select_fields = "id, subject, from_addr, from_name, to_addr, received_at, sent_at, is_sent, is_read, message_id, account_id, folder_id, created_at, LEFT(COALESCE(content, ''), 4000) AS content_preview"

    query = f"SELECT {select_fields} FROM uni_mail WHERE is_draft = 1 AND is_deleted = 0"
    count_query = "SELECT COUNT(*) FROM uni_mail WHERE is_draft = 1 AND is_deleted = 0"

    if account_id is not None:
        query += " AND account_id = ?"
        count_query += " AND account_id = ?"
        params.append(account_id)
        count_params.append(account_id)

    if search and str(search).strip():
        search_param = f"%{str(search).strip().lower()}%"
        if include_content:
            cond = " AND (LOWER(COALESCE(to_addr, '')) LIKE ? OR LOWER(COALESCE(from_addr, '')) LIKE ? OR LOWER(COALESCE(subject, '')) LIKE ? OR LOWER(COALESCE(content, '')) LIKE ?)"
            params.extend([search_param, search_param, search_param, search_param])
            count_params.extend([search_param, search_param, search_param, search_param])
        else:
            cond = " AND (LOWER(COALESCE(to_addr, '')) LIKE ? OR LOWER(COALESCE(from_addr, '')) LIKE ? OR LOWER(COALESCE(subject, '')) LIKE ?)"
            params.extend([search_param, search_param, search_param])
            count_params.extend([search_param, search_param, search_param])
        query += cond
        count_query += cond

    # 草稿按实际最近时间倒序（本地新建草稿 received_at 为空，回退到 sent_at/created_at）
    query += " ORDER BY COALESCE(received_at, sent_at, created_at) DESC NULLS LAST, id DESC LIMIT ? OFFSET ?"
    params.extend([limit, offset])

    with get_db_connection() as conn:
        total_count = conn.execute(count_query, count_params).fetchone()[0]
        rows = conn.execute(query, params).fetchall()

        items = []
        for row in rows:
            item = dict(row)
            item['content_preview'] = _make_content_preview(item.get('content_preview'))
            item['body_truncated'] = False
            item['attachments'] = load_mail_attachments(item.get('id'))
            item['is_replied'] = 0
            item['is_forwarded'] = 0
            items.append(item)

        if items:
            _annotate_inbox_reply_forward_flags(conn, [x for x in items if not x.get('is_sent')])

    return {
        "items": items,
        "total_count": total_count,
        "page": page,
        "page_size": limit,
        "total_pages": (total_count + limit - 1) // limit if total_count > 0 else 0
    }



def get_draft_by_id(draft_id: int) -> Optional[Dict[str, Any]]:
    """获取单个草稿详情"""
    with get_db_connection() as conn:
        row = conn.execute("SELECT * FROM uni_mail WHERE id = ? AND is_draft = 1", (draft_id,)).fetchone()
        if row:
            return dict(row)
    return None


def update_draft(draft_id: int, mail_data: Dict[str, Any]) -> bool:
    """更新草稿"""
    with get_db_connection() as conn:
        result = conn.execute("""
            UPDATE uni_mail SET
                subject = ?,
                to_addr = ?,
                cc_addr = ?,
                content = ?,
                html_content = ?
            WHERE id = ? AND is_draft = 1
        """, (
            mail_data.get('subject'),
            mail_data.get('to_addr'),
            mail_data.get('cc_addr'),
            mail_data.get('content'),
            mail_data.get('html_content'),
            draft_id
        ))
        conn.commit()
        return result.rowcount > 0


def delete_draft(draft_id: int) -> bool:
    """删除草稿"""
    with get_db_connection() as conn:
        result = conn.execute("DELETE FROM uni_mail WHERE id = ? AND is_draft = 1", (draft_id,))
        conn.commit()
        return result.rowcount > 0


def get_draft_count(account_id: int = None) -> int:
    """获取草稿数量"""
    with get_db_connection() as conn:
        if account_id is not None:
            row = conn.execute(
                "SELECT COUNT(*) FROM uni_mail WHERE is_draft = 1 AND is_deleted = 0 AND account_id = ?",
                (account_id,)
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT COUNT(*) FROM uni_mail WHERE is_draft = 1 AND is_deleted = 0"
            ).fetchone()
        return row[0] if row else 0


# ============ 邮件关联关系 ============

def create_mail_relation(mail_id: int, ref_type: str, ref_id: str) -> int:
    """
    创建邮件与ERP实体的关联关系

    Args:
        mail_id: 邮件ID
        ref_type: 关联类型 ('cli' 或 'order')
        ref_id: 关联的实体ID

    Returns:
        关联记录ID
    """
    with get_db_connection() as conn:
        cursor = conn.execute("""
            INSERT INTO uni_mail_rel (mail_id, ref_type, ref_id)
            VALUES (?, ?, ?)
        """, (mail_id, ref_type, ref_id))
        conn.commit()
        return cursor.lastrowid


def get_mail_relations(mail_id: int) -> List[Dict[str, Any]]:
    """获取邮件的所有关联关系"""
    with get_db_connection() as conn:
        rows = conn.execute("""
            SELECT r.*, c.cli_name, o.order_no
            FROM uni_mail_rel r
            LEFT JOIN uni_cli c ON r.ref_type = 'cli' AND r.ref_id = c.cli_id
            LEFT JOIN uni_order o ON r.ref_type = 'order' AND r.ref_id = o.order_id
            WHERE r.mail_id = ?
        """, (mail_id,)).fetchall()
        return [dict(row) for row in rows]


def remove_mail_relation(relation_id: int) -> bool:
    """删除邮件关联关系"""
    with get_db_connection() as conn:
        result = conn.execute("DELETE FROM uni_mail_rel WHERE id = ?", (relation_id,))
        conn.commit()
        return result.rowcount > 0


def remove_mail_relations_by_ref(ref_type: str, ref_id: str) -> int:
    """
    删除指定实体的所有邮件关联关系

    Args:
        ref_type: 实体类型 ('cli' 或 'order')
        ref_id: 实体ID

    Returns:
        删除的记录数
    """
    with get_db_connection() as conn:
        result = conn.execute(
            "DELETE FROM uni_mail_rel WHERE ref_type = ? AND ref_id = ?",
            (ref_type, ref_id)
        )
        conn.commit()
        return result.rowcount


def get_latest_mail_time(account_id: int = None, is_sent: int = 0) -> Optional[str]:
    """
    获取最新邮件的时间（用于增量同步）

    Args:
        account_id: 账户ID
        is_sent: 0=收件箱, 1=已发送

    Returns:
        ISO格式的时间字符串，或None
    """
    with get_db_connection() as conn:
        if account_id is not None:
            row = conn.execute("""
                SELECT MAX(received_at) as latest_time FROM uni_mail
                WHERE is_sent = ? AND account_id = ?
            """, (is_sent, account_id)).fetchone()
        else:
            row = conn.execute("""
                SELECT MAX(received_at) as latest_time FROM uni_mail
                WHERE is_sent = ?
            """, (is_sent,)).fetchone()

        if row and row["latest_time"]:
            return row["latest_time"]
    return None


def get_local_uids(folder: str, account_id: int) -> set:
    """
    获取本地已存储的邮件UID集合（用于增量同步优化）

    Args:
        folder: 邮箱文件夹名称（如 'INBOX'）
        account_id: 账户ID

    Returns:
        UID集合
    """
    with get_db_connection() as conn:
        rows = conn.execute(
            "SELECT imap_uid FROM uni_mail WHERE imap_folder = ? AND account_id = ? AND imap_uid IS NOT NULL",
            (folder, account_id)
        ).fetchall()
        return {row[0] for row in rows if row[0] is not None}


def get_local_message_ids(account_id: int) -> set:
    """
    获取本地已存储的邮件Message-ID集合（备用方案）

    Args:
        account_id: 账户ID

    Returns:
        Message-ID集合
    """
    with get_db_connection() as conn:
        rows = conn.execute(
            "SELECT message_id FROM uni_mail WHERE account_id = ? AND message_id IS NOT NULL",
            (account_id,)
        ).fetchall()
        return {row[0] for row in rows if row[0] is not None}


def cleanup_duplicate_emails(account_id: int = None) -> dict:
    """
    清理重复邮件，保留最早的一条

    Args:
        account_id: 指定账户ID，为None时清理所有账户

    Returns:
        {"deleted": 删除数量, "kept": 保留数量}
    """
    with get_db_connection() as conn:
        # 查找重复邮件（相同imap_uid + imap_folder + account_id）
        if account_id:
            duplicates = conn.execute("""
                SELECT imap_uid, imap_folder, account_id, COUNT(*) as cnt,
                       GROUP_CONCAT(id ORDER BY id) as ids
                FROM uni_mail
                WHERE imap_uid IS NOT NULL AND account_id = ?
                GROUP BY imap_uid, imap_folder, account_id
                HAVING COUNT(*) > 1
            """, (account_id,)).fetchall()
        else:
            duplicates = conn.execute("""
                SELECT imap_uid, imap_folder, account_id, COUNT(*) as cnt,
                       GROUP_CONCAT(id ORDER BY id) as ids
                FROM uni_mail
                WHERE imap_uid IS NOT NULL
                GROUP BY imap_uid, imap_folder, account_id
                HAVING COUNT(*) > 1
            """).fetchall()

        deleted_count = 0
        kept_count = 0

        for row in duplicates:
            ids = row['ids'].split(',')
            # 保留第一个（最早插入的），删除其余的
            keep_id = ids[0]
            delete_ids = ids[1:]

            if delete_ids:
                placeholders = ','.join('?' * len(delete_ids))
                conn.execute(f"DELETE FROM uni_mail WHERE id IN ({placeholders})", delete_ids)
                deleted_count += len(delete_ids)
                kept_count += 1

        conn.commit()
        return {"deleted": deleted_count, "kept": kept_count}


def clear_account_emails(account_id: int) -> dict:
    """
    清空指定账户的所有本地邮件

    Args:
        account_id: 账户ID

    Returns:
        {"deleted": 删除数量}
    """
    with get_db_connection() as conn:
        # 清空邮件
        result = conn.execute(
            "DELETE FROM uni_mail WHERE account_id = ?",
            (account_id,)
        )
        deleted_count = result.rowcount
        # 同时清理已同步UID记录，确保重新同步时能获取所有邮件
        uid_result = conn.execute(
            "DELETE FROM uni_mail_synced_uid WHERE account_id = ?",
            (account_id,)
        )
        uid_deleted = uid_result.rowcount if hasattr(uid_result, 'rowcount') else 0
        conn.commit()
        print(f"[DB] 清空账户 {account_id} 邮件: 删除 {deleted_count} 封邮件, 清理 {uid_deleted} 条同步记录")
        return {"deleted": deleted_count, "synced_uids_cleared": uid_deleted}


def clear_folder_mails(folder: str, account_id: int = None) -> Dict[str, Any]:
    """按邮件箱清空邮件（方式 A：草稿箱/回收站彻底删除，其余邮件箱移入回收站）。"""
    folder_key = (folder or "").strip()
    dt_now = get_datetime_now()

    with get_db_connection() as conn:
        if folder_key == "trash":
            where = "is_deleted = 1"
            params: list = []
            if account_id is not None:
                where += " AND account_id = ?"
                params.append(account_id)
            conn.execute(f"DELETE FROM uni_mail_rel WHERE mail_id IN (SELECT id FROM uni_mail WHERE {where})", params)
            res = conn.execute(f"DELETE FROM uni_mail WHERE {where}", params)
            conn.commit()
            return {"success": True, "deleted": res.rowcount, "mode": "permanent"}

        if folder_key == "draft":
            where = "is_draft = 1 AND is_deleted = 0"
            params = []
            if account_id is not None:
                where += " AND account_id = ?"
                params.append(account_id)
            conn.execute(f"DELETE FROM uni_mail_rel WHERE mail_id IN (SELECT id FROM uni_mail WHERE {where})", params)
            res = conn.execute(f"DELETE FROM uni_mail WHERE {where}", params)
            conn.commit()
            return {"success": True, "deleted": res.rowcount, "mode": "permanent"}

        # 其余邮件箱：移入回收站（软删除，防误删）
        params = []
        if folder_key == "inbox":
            where = "is_sent = 0 AND is_deleted = 0 AND folder_id IS NULL AND is_draft = 0"
        elif folder_key == "sent":
            where = "is_sent = 1 AND is_deleted = 0"
        elif folder_key == "blacklisted":
            where = "is_blacklisted = 1 AND is_deleted = 0"
        elif folder_key == "spam":
            from Sills.db_mail_folder import get_or_create_spam_folder
            spam_folder_id = get_or_create_spam_folder(account_id)
            where = "folder_id = ? AND is_deleted = 0"
            params.append(spam_folder_id)
        elif folder_key.startswith("folder_"):
            try:
                fid = int(folder_key.split("_", 1)[1])
            except (ValueError, IndexError):
                return {"success": False, "deleted": 0, "message": f"无效文件夹标识: {folder_key}"}
            where = "folder_id = ? AND is_deleted = 0"
            params.append(fid)
        else:
            return {"success": False, "deleted": 0, "message": f"不支持的邮件箱类型: {folder_key}"}

        if account_id is not None:
            where += " AND account_id = ?"
            params.append(account_id)

        res = conn.execute(
            f"UPDATE uni_mail SET is_deleted = 1, deleted_at = {dt_now} WHERE {where}",
            params,
        )
        conn.commit()
        return {"success": True, "deleted": res.rowcount, "mode": "trash"}


# ============ 邮件地址联想（基于 uni_mail + uni_contact，纯邮箱） ============

_MAIL_ADDR_BOOK_CACHE: Dict[str, Any] = {"ts": 0.0, "entries": [], "my_emails": set()}


def _split_and_parse_addr_field(raw: str) -> list:
    """将可能包含多个邮箱的地址字段拆分为 [(display_name, email_lower, raw_email), ...]"""
    if not raw:
        return []
    results = []
    parts = re.split(r'[,;，；、](?=(?:[^"]*"[^"]*")*[^"]*$)', str(raw))
    for part in parts:
        token = part.strip()
        if not token:
            continue
        angle_m = re.search(r'<([^<>]+@[^<>]+)>', token)
        if angle_m:
            email_raw = angle_m.group(1).strip()
            name_part = token[:angle_m.start()].strip().strip('"').strip("'").strip()
        else:
            plain_m = re.search(r'[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}', token)
            if not plain_m:
                continue
            email_raw = plain_m.group(0).strip()
            name_part = token.replace(email_raw, '').strip().strip('"').strip("'").strip()
        if not email_raw or '@' not in email_raw:
            continue
        if name_part.lower() == email_raw.lower():
            name_part = ''
        results.append((name_part, email_raw.lower(), email_raw))
    return results


def _get_mail_address_book() -> tuple:
    """构建/缓存来自 uni_mail 与 uni_cli 的常用邮件地址簿（60 秒缓存）"""
    import time
    now = time.time()
    if _MAIL_ADDR_BOOK_CACHE["entries"] and (now - _MAIL_ADDR_BOOK_CACHE["ts"] < 60):
        return _MAIL_ADDR_BOOK_CACHE["entries"], _MAIL_ADDR_BOOK_CACHE["my_emails"]

    my_emails = set()
    addr_map: Dict[str, Dict[str, Any]] = {}

    with get_db_connection() as conn:
        # 收集当前系统自身邮箱账号（联想时排除）
        try:
            acct_rows = conn.execute("SELECT username FROM uni_email_account").fetchall()
            for r in acct_rows:
                val = (r[0] or '').strip().lower()
                if val:
                    my_emails.add(val)
        except Exception:
            pass

        # 收集客户 send_mail -> 客户显示名
        cli_email_map: Dict[str, str] = {}
        try:
            cli_rows = conn.execute(
                "SELECT cli_name, cli_full_name, send_mail FROM uni_cli WHERE COALESCE(send_mail, '') <> ''"
            ).fetchall()
            for r in cli_rows:
                cli_label = (r[1] or r[0] or '').strip()
                if not cli_label:
                    continue
                for _, em_low, _ in _split_and_parse_addr_field(r[2] or ''):
                    if em_low not in cli_email_map:
                        cli_email_map[em_low] = cli_label
        except Exception:
            pass

        # 聚合 uni_mail 中的发件人/收件人/抄送
        rows = conn.execute(
            """
            SELECT from_addr, from_name, to_addr, cc_addr,
                   COALESCE(received_at, sent_at, created_at) AS ts
            FROM uni_mail
            WHERE is_deleted = 0 AND is_draft = 0
            ORDER BY id DESC
            """
        ).fetchall()

    for r in rows:
        from_addr, from_name, to_addr, cc_addr, ts = r[0], r[1], r[2], r[3], r[4]
        ts_str = ts.isoformat() if hasattr(ts, 'isoformat') else str(ts or '')

        parsed_all = []
        for dn, em_low, em_raw in _split_and_parse_addr_field(from_addr or ''):
            parsed_all.append((dn or (from_name or '').strip(), em_low, em_raw))
        for dn, em_low, em_raw in _split_and_parse_addr_field(to_addr or ''):
            parsed_all.append((dn, em_low, em_raw))
        for dn, em_low, em_raw in _split_and_parse_addr_field(cc_addr or ''):
            parsed_all.append((dn, em_low, em_raw))

        for dn, em_low, em_raw in parsed_all:
            if em_low in my_emails:
                continue
            item = addr_map.get(em_low)
            if not item:
                item = {
                    "email": em_raw,
                    "email_lower": em_low,
                    "name": dn or '',
                    "customer": cli_email_map.get(em_low, ''),
                    "count": 1,
                    "last_ts": ts_str,
                    "source": "mail",
                }
                addr_map[em_low] = item
            else:
                item["count"] += 1
                if not item["name"] and dn:
                    item["name"] = dn
                if ts_str > item["last_ts"]:
                    item["last_ts"] = ts_str

    entries = sorted(
        addr_map.values(),
        key=lambda x: (x["count"], x["last_ts"]),
        reverse=True,
    )
    _MAIL_ADDR_BOOK_CACHE["ts"] = now
    _MAIL_ADDR_BOOK_CACHE["entries"] = entries
    _MAIL_ADDR_BOOK_CACHE["my_emails"] = my_emails
    return entries, my_emails


def suggest_mail_addresses(q: str = "", limit: int = 8) -> list:
    """
    收件人/抄送纯邮箱联想：
    1. 优先匹配 uni_mail 历史往来地址（按频次与最近时间排序）；
    2. 补充匹配 uni_contact 联系人表（邮箱/姓名/公司/客户名）；
    3. 排除系统自身账户邮箱并按邮箱去重。
    """
    kw = (q or "").strip().lower()
    safe_limit = max(1, min(30, int(limit or 8)))
    entries, my_emails = _get_mail_address_book()

    matched = []
    seen = set()

    # 1. 从邮件历史地址簿匹配
    for item in entries:
        if kw:
            hay_email = item["email_lower"]
            hay_name = (item["name"] or "").lower()
            hay_cli = (item["customer"] or "").lower()
            if kw not in hay_email and kw not in hay_name and kw not in hay_cli:
                continue
            # 前缀命中权重更高
            score = 0
            if hay_email.startswith(kw):
                score = 3
            elif hay_name.startswith(kw) or hay_cli.startswith(kw):
                score = 2
            else:
                score = 1
        else:
            score = 1
        seen.add(item["email_lower"])
        matched.append({
            "email": item["email"],
            "name": item["name"],
            "customer": item["customer"],
            "source": "mail",
            "count": item["count"],
            "last_ts": item["last_ts"],
            "_score": score,
        })

    # 邮件命中排序：命中权重 -> 往来频次 -> 最近时间
    matched.sort(key=lambda x: (x["_score"], x["count"], x["last_ts"]), reverse=True)
    result = matched[:safe_limit]

    # 2. 若数量不足（或有关键字需要从 uni_contact 补充），查询 uni_contact
    if len(result) < safe_limit:
        need = safe_limit - len(result)
        fetch_cap = max(need * 3, 25)
        with get_db_connection() as conn:
            if kw:
                like_kw = f"%{kw}%"
                c_rows = conn.execute(
                    """
                    SELECT email, contact_name, company, prospect_name, COALESCE(send_count, 0) AS sc, last_sent_at
                    FROM uni_contact
                    WHERE COALESCE(is_deleted, 0) = 0
                      AND COALESCE(email, '') <> ''
                      AND (
                          LOWER(email) LIKE ?
                          OR LOWER(COALESCE(contact_name, '')) LIKE ?
                          OR LOWER(COALESCE(company, '')) LIKE ?
                          OR LOWER(COALESCE(prospect_name, '')) LIKE ?
                      )
                    ORDER BY COALESCE(send_count, 0) DESC, last_sent_at DESC NULLS LAST
                    LIMIT ?
                    """,
                    (like_kw, like_kw, like_kw, like_kw, fetch_cap),
                ).fetchall()
            else:
                c_rows = conn.execute(
                    """
                    SELECT email, contact_name, company, prospect_name, COALESCE(send_count, 0) AS sc, last_sent_at
                    FROM uni_contact
                    WHERE COALESCE(is_deleted, 0) = 0
                      AND COALESCE(email, '') <> ''
                    ORDER BY COALESCE(send_count, 0) DESC, last_sent_at DESC NULLS LAST
                    LIMIT ?
                    """,
                    (fetch_cap,),
                ).fetchall()

        for r in c_rows:
            em = (r[0] or "").strip()
            em_low = em.lower()
            if not em or "@" not in em or em_low in my_emails or em_low in seen:
                continue
            seen.add(em_low)
            result.append({
                "email": em,
                "name": (r[1] or "").strip(),
                "customer": (r[2] or r[3] or "").strip(),
                "source": "contact",
                "count": int(r[4] or 0),
                "last_ts": r[5].isoformat() if hasattr(r[5], "isoformat") else str(r[5] or ""),
            })
            if len(result) >= safe_limit:
                break

    # 清理内部排序字段
    return [
        {
            "email": x["email"],
            "name": x["name"],
            "customer": x["customer"],
            "source": x["source"],
            "count": x["count"],
        }
        for x in result
    ]


def suggest_customer_mail_recipients(
    q: str = "",
    cli_id: str = "",
    current_email: str = "",
    limit: int = 20,
) -> List[Dict[str, Any]]:
    """写邮件收件人/抄送栏智能联想：汇总当前客户（或关键词匹配客户）名下全部邮箱。

    聚合来源（自动去重）：
    1. uni_cli（客户主邮箱 email / 发送邮箱 send_mail）
    2. uni_contact（该客户名下全部联系人邮箱）
    3. uni_mail（该客户 cli_id 及同域名历史往来邮箱）
    """
    safe_limit = max(1, min(int(limit or 20), 40))
    kw = str(q or "").strip().lower()
    cid = str(cli_id or "").strip()
    cur_em = ""
    if current_email:
        m = _EMAIL_ADDR_RE.search(str(current_email))
        if m:
            cur_em = m.group(0).lower()

    free_domains = {
        "gmail.com", "qq.com", "163.com", "126.com", "hotmail.com", "outlook.com",
        "yahoo.com", "naver.com", "daum.net", "hanmail.net", "icloud.com", "foxmail.com",
    }

    seen: Dict[str, Dict[str, Any]] = {}

    def _add(email_raw: str, cli_name: str = "", label: str = "", source: str = "cli", priority: int = 50):
        for em in _EMAIL_ADDR_RE.findall(str(email_raw or "")):
            e_low = em.lower().strip()
            if not e_low or "@" not in e_low:
                continue
            prev = seen.get(e_low)
            if not prev:
                seen[e_low] = {
                    "email": e_low,
                    "cli_name": (cli_name or "").strip(),
                    "label": (label or "").strip(),
                    "source": source,
                    "_prio": priority,
                }
            else:
                if priority < prev["_prio"]:
                    prev["_prio"] = priority
                    prev["source"] = source
                if cli_name and not prev["cli_name"]:
                    prev["cli_name"] = cli_name.strip()
                if label and not prev["label"]:
                    prev["label"] = label.strip()

    with get_db_connection() as conn:
        # 1. 若未显式传 cli_id，但有 current_email（如正在看/回复某封邮件），自动反查所属客户
        if not cid and cur_em:
            row = conn.execute(
                """
                SELECT cli_id FROM uni_cli
                WHERE LOWER(COALESCE(email, '')) LIKE ? OR LOWER(COALESCE(send_mail, '')) LIKE ?
                LIMIT 1
                """,
                (f"%{cur_em}%", f"%{cur_em}%"),
            ).fetchone()
            if row and row[0]:
                cid = str(row[0]).strip()
            if not cid:
                row = conn.execute(
                    "SELECT cli_id FROM uni_contact WHERE LOWER(COALESCE(email, '')) = ? AND cli_id IS NOT NULL AND cli_id != '' LIMIT 1",
                    (cur_em,),
                ).fetchone()
                if row and row[0]:
                    cid = str(row[0]).strip()
            if not cid and "@" in cur_em:
                dom = cur_em.split("@", 1)[1]
                if dom and dom not in free_domains:
                    row = conn.execute(
                        """
                        SELECT cli_id FROM uni_cli
                        WHERE LOWER(COALESCE(domain, '')) = ?
                           OR LOWER(COALESCE(email, '')) LIKE ?
                           OR LOWER(COALESCE(send_mail, '')) LIKE ?
                        LIMIT 1
                        """,
                        (dom, f"%@{dom}%", f"%@{dom}%"),
                    ).fetchone()
                    if row and row[0]:
                        cid = str(row[0]).strip()

        matched_cli_ids: List[str] = []
        cli_name_map: Dict[str, str] = {}
        cli_domains: set = set()

        # 2. 按 cli_id 或关键字查客户表
        if cid:
            rows = conn.execute(
                "SELECT cli_id, cli_name, contact_name, email, send_mail, domain FROM uni_cli WHERE cli_id = ?",
                (cid,),
            ).fetchall()
            for r in rows:
                c_id, c_name = str(r[0] or ""), str(r[1] or "")
                matched_cli_ids.append(c_id)
                cli_name_map[c_id] = c_name
                _add(r[3], c_name, f"{r[2]} · 客户主邮箱" if r[2] else "客户主邮箱", "cli", 10)
                _add(r[4], c_name, "客户发送邮箱", "cli", 12)
                for dom_src in (r[5], r[3], r[4]):
                    if dom_src and "@" in str(dom_src):
                        d = str(dom_src).split("@")[-1].split(",")[0].strip().lower()
                        if d and d not in free_domains:
                            cli_domains.add(d)
                    elif dom_src and "." in str(dom_src) and "@" not in str(dom_src):
                        d = str(dom_src).strip().lower()
                        if d and d not in free_domains:
                            cli_domains.add(d)

        if kw:
            like = f"%{kw}%"
            rows = conn.execute(
                """
                SELECT cli_id, cli_name, contact_name, email, send_mail, domain
                FROM uni_cli
                WHERE LOWER(COALESCE(cli_id, '')) LIKE ?
                   OR LOWER(COALESCE(cli_name, '')) LIKE ?
                   OR LOWER(COALESCE(cli_full_name, '')) LIKE ?
                   OR LOWER(COALESCE(cli_name_en, '')) LIKE ?
                   OR LOWER(COALESCE(contact_name, '')) LIKE ?
                   OR LOWER(COALESCE(email, '')) LIKE ?
                   OR LOWER(COALESCE(send_mail, '')) LIKE ?
                LIMIT 25
                """,
                (like, like, like, like, like, like, like),
            ).fetchall()
            for r in rows:
                c_id, c_name = str(r[0] or ""), str(r[1] or "")
                if c_id and c_id not in cli_name_map:
                    matched_cli_ids.append(c_id)
                    cli_name_map[c_id] = c_name
                _add(r[3], c_name, f"{r[2]} · 主邮箱" if r[2] else "客户主邮箱", "cli", 15)
                _add(r[4], c_name, "客户发送邮箱", "cli", 18)

        # 3. 查匹配客户名下的全部联系人邮箱
        if matched_cli_ids:
            ph = ",".join("?" for _ in matched_cli_ids[:20])
            c_rows = conn.execute(
                f"SELECT cli_id, contact_name, position, email FROM uni_contact WHERE cli_id IN ({ph}) AND email IS NOT NULL AND email != '' LIMIT 80",
                tuple(matched_cli_ids[:20]),
            ).fetchall()
            for r in c_rows:
                c_id = str(r[0] or "")
                c_name = cli_name_map.get(c_id, "")
                lbl = " ".join(x for x in [str(r[1] or "").strip(), str(r[2] or "").strip()] if x) or "客户联系人"
                _add(r[3], c_name, lbl, "contact", 20)

        if kw:
            like = f"%{kw}%"
            c_rows = conn.execute(
                """
                SELECT ct.cli_id, ct.contact_name, ct.position, ct.email, COALESCE(c.cli_name, '')
                FROM uni_contact ct
                LEFT JOIN uni_cli c ON ct.cli_id = c.cli_id
                WHERE ct.email IS NOT NULL AND ct.email != ''
                  AND (LOWER(ct.email) LIKE ? OR LOWER(COALESCE(ct.contact_name, '')) LIKE ? OR LOWER(COALESCE(c.cli_name, '')) LIKE ?)
                LIMIT 30
                """,
                (like, like, like),
            ).fetchall()
            for r in c_rows:
                lbl = " ".join(x for x in [str(r[1] or "").strip(), str(r[2] or "").strip()] if x) or "联系人"
                _add(r[3], str(r[4] or ""), lbl, "contact", 22)

        # 4. 查当前客户（或匹配客户）在 uni_mail 中的历史往来邮箱
        if matched_cli_ids:
            ph = ",".join("?" for _ in matched_cli_ids[:10])
            m_rows = conn.execute(
                f"""
                SELECT cli_id, from_addr, from_name, to_addr, cc_addr, is_sent
                FROM uni_mail
                WHERE is_deleted = 0 AND cli_id IN ({ph})
                ORDER BY id DESC LIMIT 120
                """,
                tuple(matched_cli_ids[:10]),
            ).fetchall()
            for r in m_rows:
                c_name = cli_name_map.get(str(r[0] or ""), "")
                if not r[5]:  # 收件箱发件人 + 抄送
                    _add(r[1], c_name, (r[2] or "").strip() or "历史往来", "history", 30)
                    _add(r[4], c_name, "历史抄送", "history", 35)
                else:  # 已发送收件人 + 抄送
                    _add(r[3], c_name, "历史收件人", "history", 32)
                    _add(r[4], c_name, "历史抄送", "history", 36)

        # 5. 同公司域名历史往来邮箱兜底（即使未绑定 cli_id 也能联想出同公司同事邮箱）
        if cur_em and "@" in cur_em:
            d0 = cur_em.split("@", 1)[1]
            if d0 and d0 not in free_domains:
                cli_domains.add(d0)
        for dom in list(cli_domains)[:3]:
            d_like = f"%@{dom}%"
            d_rows = conn.execute(
                """
                SELECT from_addr, from_name, to_addr, cc_addr
                FROM uni_mail
                WHERE is_deleted = 0
                  AND (LOWER(COALESCE(from_addr, '')) LIKE ? OR LOWER(COALESCE(to_addr, '')) LIKE ? OR LOWER(COALESCE(cc_addr, '')) LIKE ?)
                ORDER BY id DESC LIMIT 80
                """,
                (d_like, d_like, d_like),
            ).fetchall()
            c_hint = cli_name_map.get(cid, "") if cid else ""
            for r in d_rows:
                for addr_val, lbl_hint in ((r[0], r[1] or "同域名往来"), (r[2], "同域名往来"), (r[3], "同域名抄送")):
                    for em in _EMAIL_ADDR_RE.findall(str(addr_val or "")):
                        if em.lower().endswith("@" + dom):
                            _add(em, c_hint, str(lbl_hint).strip(), "history", 34)

    # 若用户输入了关键字，按关键字进一步过滤（允许匹配邮箱、客户名或联系人标签）
    out = list(seen.values())
    if kw:
        filtered = [
            x for x in out
            if kw in x["email"] or kw in x["cli_name"].lower() or kw in x["label"].lower()
        ]
        # 若过滤后为空但匹配到了客户，仍返回该客户名下邮箱
        if filtered:
            out = filtered

    # 过滤掉自身发件箱邮箱
    out = [x for x in out if not x["email"].endswith("@unicornsemi.com")]
    out.sort(key=lambda x: (x["_prio"], x["email"]))
    return [
        {
            "email": x["email"],
            "cli_name": x["cli_name"],
            "label": x["label"],
            "source": x["source"],
        }
        for x in out[:safe_limit]
    ]


