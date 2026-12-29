"""
邮件数据库操作层 - 同步控制模块
包含：同步锁、进度管理、UID记录、日期范围设置、签名
"""
from datetime import datetime, timedelta
from typing import Optional, Dict, Any
from Sills.base import get_db_connection
from Sills.db_config import get_datetime_now


def update_mail_sync_status(mail_id: int, status: str, error: str = None) -> bool:
    """
    更新邮件同步状态

    Args:
        mail_id: 邮件ID
        status: 状态 ('pending', 'completed', 'failed')
        error: 错误信息（可选）

    Returns:
        是否更新成功
    """
    with get_db_connection() as conn:
        conn.execute("""
            UPDATE uni_mail SET sync_status = ?, sync_error = ? WHERE id = ?
        """, (status, error, mail_id))
        conn.commit()
        return True


def acquire_sync_lock(lock_id: str) -> bool:
    """
    获取同步锁

    Args:
        lock_id: 锁标识符（进程/线程ID）

    Returns:
        True=获取成功，False=已被锁定
    """
    now = datetime.now()
    expires_at = now + timedelta(minutes=3)  # 3分钟心跳租期，进度推进时自动续期，异常卡死可快速自愈

    with get_db_connection() as conn:
        # 检查是否存在过期锁
        row = conn.execute("SELECT * FROM mail_sync_lock WHERE id = 1").fetchone()
        if row:
            lock = dict(row)
            if lock.get('expires_at'):
                # PostgreSQL 返回 datetime 对象，SQLite 返回字符串
                expires = lock['expires_at']
                if isinstance(expires, str):
                    expires = datetime.fromisoformat(expires)
                if expires > now:
                    return False  # 锁仍然有效

        # 获取或更新锁（包含进度字段）
        conn.execute("""
            INSERT INTO mail_sync_lock (id, locked_at, locked_by, expires_at, progress_total, progress_current, progress_message)
            VALUES (1, ?, ?, ?, 0, 0, '初始化中...')
            ON CONFLICT(id) DO UPDATE SET
                locked_at = excluded.locked_at,
                locked_by = excluded.locked_by,
                expires_at = excluded.expires_at,
                progress_total = 0,
                progress_current = 0,
                progress_message = '初始化中...'
        """, (now.isoformat(), lock_id, expires_at.isoformat()))
        conn.commit()
        return True


def update_sync_progress(current: int, total: int, message: str = "",
                          sync_start_date: str = None, sync_end_date: str = None,
                          total_emails: int = None, synced_emails: int = None) -> bool:
    """
    更新同步进度
    """
    with get_db_connection() as conn:
        # 构建动态更新语句（每次进度推进同步续期3分钟，避免大批量同步过期，同时防止卡死锁60分钟）
        new_expires_at = (datetime.now() + timedelta(minutes=3)).isoformat()
        updates = ["progress_current = ?", "progress_total = ?", "progress_message = ?", "expires_at = ?"]
        params = [current, total, message, new_expires_at]

        if sync_start_date is not None:
            updates.append("sync_start_date = ?")
            params.append(sync_start_date)
        if sync_end_date is not None:
            updates.append("sync_end_date = ?")
            params.append(sync_end_date)
        if total_emails is not None:
            updates.append("total_emails = ?")
            params.append(total_emails)
        if synced_emails is not None:
            updates.append("synced_emails = ?")
            params.append(synced_emails)

        sql = f"UPDATE mail_sync_lock SET {', '.join(updates)} WHERE id = 1"
        conn.execute(sql, params)
        conn.commit()
        return True


def get_sync_progress() -> Dict[str, Any]:
    """
    获取同步进度
    """
    with get_db_connection() as conn:
        row = conn.execute("SELECT * FROM mail_sync_lock WHERE id = 1").fetchone()
        if row:
            lock = dict(row)
            if lock.get('expires_at'):
                expires = lock['expires_at']
                if isinstance(expires, str):
                    expires = datetime.fromisoformat(expires)
                if expires > datetime.now():
                    total_emails = lock.get('total_emails', 0) or 0
                    synced_emails = lock.get('synced_emails', 0) or 0
                    percent = int((synced_emails / total_emails) * 100) if total_emails > 0 else 0
                    return {
                        "syncing": True,
                        "current": lock.get('progress_current', 0) or 0,
                        "total": lock.get('progress_total', 0) or 0,
                        "message": lock.get('progress_message', '') or '',
                        "status": "syncing",
                        "sync_start_date": lock.get('sync_start_date', '') or '',
                        "sync_end_date": lock.get('sync_end_date', '') or '',
                        "total_emails": total_emails,
                        "synced_emails": synced_emails,
                        "percent": percent
                    }
    return {
        "syncing": False,
        "current": 0,
        "total": 0,
        "message": "",
        "status": "idle",
        "sync_start_date": "",
        "sync_end_date": "",
        "total_emails": 0,
        "synced_emails": 0,
        "percent": 0
    }


def release_sync_lock() -> bool:
    """释放同步锁"""
    with get_db_connection() as conn:
        conn.execute("DELETE FROM mail_sync_lock WHERE id = 1")
        conn.commit()
        return True


def is_sync_locked() -> bool:
    """检查同步锁是否有效"""
    with get_db_connection() as conn:
        row = conn.execute("SELECT * FROM mail_sync_lock WHERE id = 1").fetchone()
        if row:
            lock = dict(row)
            if lock.get('expires_at'):
                expires = lock['expires_at']
                if isinstance(expires, str):
                    expires = datetime.fromisoformat(expires)
                return expires > datetime.now()
    return False


def recover_orphaned_syncs() -> int:
    """
    恢复孤立的同步记录（标记超过5分钟的pending为failed）
    """
    cutoff = datetime.now() - timedelta(minutes=5)

    with get_db_connection() as conn:
        result = conn.execute("""
            UPDATE uni_mail
            SET sync_status = 'failed', sync_error = 'Sync timeout - orphaned task'
            WHERE sync_status = 'pending'
            AND created_at < ?
        """, (cutoff.isoformat(),))
        conn.commit()
        return result.rowcount


def get_sync_interval() -> int:
    """获取同步间隔（分钟）"""
    with get_db_connection() as conn:
        row = conn.execute(
            "SELECT value FROM global_settings WHERE key = 'sync_interval'"
        ).fetchone()
        if row:
            return int(row[0])
    return 5  # 默认5分钟


def set_sync_interval(minutes: int) -> bool:
    """设置同步间隔（分钟）"""
    dt_now = get_datetime_now()
    with get_db_connection() as conn:
        conn.execute(f"""
            INSERT INTO global_settings (key, value, updated_at)
            VALUES ('sync_interval', ?, {dt_now})
            ON CONFLICT(key) DO UPDATE SET
                value = excluded.value,
                updated_at = excluded.updated_at
        """, (str(minutes),))
        conn.commit()
        return True


def get_sync_days() -> int:
    """获取同步时间范围（天）"""
    with get_db_connection() as conn:
        row = conn.execute(
            "SELECT value FROM global_settings WHERE key = 'sync_days'"
        ).fetchone()
        if row:
            return int(row[0])
    return 90  # 默认90天


def set_sync_days(days: int) -> bool:
    """设置同步时间范围（天）"""
    dt_now = get_datetime_now()
    with get_db_connection() as conn:
        conn.execute(f"""
            INSERT INTO global_settings (key, value, updated_at)
            VALUES ('sync_days', ?, {dt_now})
            ON CONFLICT(key) DO UPDATE SET
                value = excluded.value,
                updated_at = excluded.updated_at
        """, (str(days),))
        conn.commit()
        return True


def get_undo_send_seconds() -> int:
    """获取发送撤销时间（秒）"""
    with get_db_connection() as conn:
        row = conn.execute(
            "SELECT value FROM global_settings WHERE key = 'undo_send_seconds'"
        ).fetchone()
        if row:
            return int(row[0])
    return 5  # 默认5秒


def set_undo_send_seconds(seconds: int) -> bool:
    """设置发送撤销时间（秒）"""
    dt_now = get_datetime_now()
    with get_db_connection() as conn:
        conn.execute(f"""
            INSERT INTO global_settings (key, value, updated_at)
            VALUES ('undo_send_seconds', ?, {dt_now})
            ON CONFLICT(key) DO UPDATE SET
                value = excluded.value,
                updated_at = excluded.updated_at
        """, (str(seconds),))
        conn.commit()
        return True


def get_folder_last_uid(account_id: int, folder_name: str) -> int:
    """
    获取文件夹最后同步的UID
    """
    with get_db_connection() as conn:
        row = conn.execute(
            "SELECT last_uid FROM mail_folder_sync_progress WHERE account_id = ? AND folder_name = ?",
            (account_id, folder_name)
        ).fetchone()
        return row[0] if row else 0


def update_folder_last_uid(account_id: int, folder_name: str, last_uid: int) -> bool:
    """
    更新文件夹最后同步的UID
    """
    dt_now = get_datetime_now()
    with get_db_connection() as conn:
        conn.execute(f"""
            INSERT INTO mail_folder_sync_progress (account_id, folder_name, last_uid, last_sync_at)
            VALUES (?, ?, ?, {dt_now})
            ON CONFLICT(account_id, folder_name) DO UPDATE SET
                last_uid = excluded.last_uid,
                last_sync_at = excluded.last_sync_at
        """, (account_id, folder_name, last_uid))
        conn.commit()
        return True


def get_all_folder_last_uids(account_id: int) -> dict:
    """
    获取所有文件夹的最后同步UID
    """
    with get_db_connection() as conn:
        rows = conn.execute(
            "SELECT folder_name, last_uid FROM mail_folder_sync_progress WHERE account_id = ?",
            (account_id,)
        ).fetchall()
        return {row[0]: row[1] for row in rows}


def get_signature() -> str:
    """获取邮件签名"""
    with get_db_connection() as conn:
        row = conn.execute(
            "SELECT value FROM global_settings WHERE key = 'email_signature'"
        ).fetchone()
        if row:
            return row[0] or ''
    return ''


def extract_closing_signature_html(raw_sig: str) -> str:
    """从邮件设置签名中智能提取底部正式落款与品牌卡片（自动跳过写信开头的问候语模板）。"""
    sig = str(raw_sig or "").strip()
    if not sig:
        return ""
    # 若签名开头包含写信问候模板（如 "，안녕하세요" / "홍콩유니콘테크 Joy Kim입니다."），
    # 尝试从正式落款 "김정 올림" 所在的 <div> 起截取，避免在邮件末尾重复出现问候语
    has_greeting_prefix = any(k in sig[:1200] for k in ("，안녕하세요", "안녕하세요", "Joy Kim입니다"))
    if has_greeting_prefix:
        for anchor in ("김정 올림", "Unicorn Technology", "<table"):
            idx = sig.find(anchor)
            if idx > 0:
                div_start = sig.rfind("<div", 0, idx)
                cut = div_start if div_start >= 0 else idx
                trimmed = sig[cut:].strip()
                if trimmed:
                    return trimmed
    return sig


def append_signature_to_draft(
    body_text: str,
    body_html: str,
    include_signature: bool = True,
) -> tuple[str, str]:
    """为起草的邮件正文自动追加系统邮件签名（防重复追加）。"""
    import html as html_lib
    import re

    txt = str(body_text or "").strip()
    htm = str(body_html or "").strip()
    if not htm and txt:
        htm = (
            '<div style="font-family: arial; font-size: 13px; color: rgb(0, 0, 0); line-height: 1.5;">'
            + html_lib.escape(txt).replace("\r\n", "\n").replace("\n", "<br>")
            + "</div>"
        )
    if not include_signature:
        return txt, htm

    # 已有签名标记时不重复追加
    sig_markers = ('class="mail-signature"', "Global Accounts Manager", "Hong Kong Unicorn Technology Limited")
    if any(m in htm for m in sig_markers):
        return txt, htm

    sig_html = extract_closing_signature_html(get_signature())
    if not sig_html:
        return txt, htm

    wrapped_sig = (
        sig_html if 'class="mail-signature"' in sig_html[:120]
        else f'<div class="mail-signature" style="margin-top: 16px;">{sig_html}</div>'
    )
    new_html = (htm + "<br>" + wrapped_sig) if htm else wrapped_sig

    # 同步生成纯文本落款
    sig_plain = re.sub(r"<style[^>]*>.*?</style>", " ", sig_html, flags=re.S | re.I)
    sig_plain = re.sub(r"<(br|p|div|tr)[^>]*>", "\n", sig_plain, flags=re.I)
    sig_plain = re.sub(r"<[^>]+>", " ", sig_plain)
    sig_plain = html_lib.unescape(sig_plain)
    sig_lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in sig_plain.splitlines()]
    sig_plain_clean = "\n".join(ln for ln in sig_lines if ln)
    new_txt = (txt + "\n\n--\n" + sig_plain_clean) if (txt and sig_plain_clean) else (txt or sig_plain_clean)
    return new_txt, new_html


def set_signature(signature: str) -> bool:
    """设置邮件签名"""
    dt_now = get_datetime_now()
    with get_db_connection() as conn:
        conn.execute(f"""
            INSERT INTO global_settings (key, value, updated_at)
            VALUES ('email_signature', ?, {dt_now})
            ON CONFLICT(key) DO UPDATE SET
                value = excluded.value,
                updated_at = excluded.updated_at
        """, (signature,))
        conn.commit()
        return True


def get_sync_date_range() -> tuple:
    """
    获取自定义同步日期范围
    """
    with get_db_connection() as conn:
        start_row = conn.execute(
            "SELECT value FROM global_settings WHERE key = 'sync_start_date'"
        ).fetchone()
        end_row = conn.execute(
            "SELECT value FROM global_settings WHERE key = 'sync_end_date'"
        ).fetchone()
        if start_row and end_row:
            return (start_row[0], end_row[0])
    return (None, None)


def set_sync_date_range(start_date: str, end_date: str) -> bool:
    """
    设置自定义同步日期范围
    """
    dt_now = get_datetime_now()
    with get_db_connection() as conn:
        conn.execute(f"""
            INSERT INTO global_settings (key, value, updated_at)
            VALUES ('sync_start_date', ?, {dt_now})
            ON CONFLICT(key) DO UPDATE SET
                value = excluded.value,
                updated_at = excluded.updated_at
        """, (start_date,))
        conn.execute(f"""
            INSERT INTO global_settings (key, value, updated_at)
            VALUES ('sync_end_date', ?, {dt_now})
            ON CONFLICT(key) DO UPDATE SET
                value = excluded.value,
                updated_at = excluded.updated_at
        """, (end_date,))
        conn.commit()
        return True


def clear_sync_date_range() -> bool:
    """清除自定义同步日期范围"""
    with get_db_connection() as conn:
        conn.execute("DELETE FROM global_settings WHERE key IN ('sync_start_date', 'sync_end_date')")
        conn.commit()
        return True


# ==================== 已同步UID记录 ====================

def record_synced_uid(account_id: int, imap_uid: int, imap_folder: str) -> bool:
    """
    记录已同步的邮件UID
    """
    with get_db_connection() as conn:
        try:
            conn.execute("""
                INSERT INTO uni_mail_synced_uid (account_id, imap_uid, imap_folder)
                VALUES (?, ?, ?)
                ON CONFLICT(account_id, imap_uid, imap_folder) DO NOTHING
            """, (account_id, imap_uid, imap_folder))
            conn.commit()
            return True
        except Exception as e:
            print(f"Record synced UID error: {e}")
            return False


def batch_record_synced_uids(account_id: int, uid_folder_pairs: list) -> bool:
    """
    批量记录已同步的邮件UID
    """
    if not uid_folder_pairs:
        return True

    with get_db_connection() as conn:
        try:
            for uid, folder in uid_folder_pairs:
                conn.execute("""
                    INSERT INTO uni_mail_synced_uid (account_id, imap_uid, imap_folder)
                    VALUES (?, ?, ?)
                    ON CONFLICT(account_id, imap_uid, imap_folder) DO NOTHING
                """, (account_id, uid, folder))
            conn.commit()
            return True
        except Exception as e:
            print(f"Batch record synced UIDs error: {e}")
            return False


def get_synced_uids(account_id: int, folder: str = None) -> set:
    """
    获取已同步的UID集合
    """
    with get_db_connection() as conn:
        if folder:
            rows = conn.execute(
                "SELECT imap_uid FROM uni_mail_synced_uid WHERE account_id = ? AND imap_folder = ?",
                (account_id, folder)
            ).fetchall()
            return {row[0] for row in rows}
        else:
            rows = conn.execute(
                "SELECT imap_uid, imap_folder FROM uni_mail_synced_uid WHERE account_id = ?",
                (account_id,)
            ).fetchall()
            return {(row[0], row[1]) for row in rows}


def is_uid_synced(account_id: int, imap_uid: int, imap_folder: str) -> bool:
    """
    检查UID是否已同步过
    """
    with get_db_connection() as conn:
        row = conn.execute("""
            SELECT 1 FROM uni_mail_synced_uid
            WHERE account_id = ? AND imap_uid = ? AND imap_folder = ?
        """, (account_id, imap_uid, imap_folder)).fetchone()
        return row is not None


def get_sync_deleted_setting() -> bool:
    """
    获取"同步已删除邮件"开关设置
    """
    with get_db_connection() as conn:
        row = conn.execute(
            "SELECT value FROM global_settings WHERE key = 'sync_deleted_emails'"
        ).fetchone()
        # 默认开启（True）
        if row is None:
            return True
        return row[0].lower() in ('true', '1', 'yes')


def set_sync_deleted_setting(enabled: bool) -> bool:
    """
    设置"同步已删除邮件"开关
    """
    with get_db_connection() as conn:
        try:
            conn.execute("""
                INSERT INTO global_settings (key, value, updated_at)
                VALUES ('sync_deleted_emails', ?, NOW())
                ON CONFLICT (key) DO UPDATE SET value = ?, updated_at = NOW()
            """, (str(enabled).lower(), str(enabled).lower()))
            conn.commit()
            return True
        except Exception as e:
            print(f"Set sync deleted setting error: {e}")
            return False


def get_last_refresh_at(account_id: str = None) -> Optional[datetime]:
    """
    获取指定邮箱账户的上次刷新时间戳（精确到秒）
    优先读取 global_settings；首次尚无记录时回退取本地最新邮件时间。
    """
    key = f"mail_last_refresh_at:{account_id or 'default'}"
    with get_db_connection() as conn:
        row = conn.execute(
            "SELECT value FROM global_settings WHERE key = ?",
            (key,)
        ).fetchone()
        if row and row[0]:
            try:
                return datetime.fromisoformat(str(row[0]).strip())
            except Exception:
                pass

        # 回退：取当前账户本地最新邮件时间
        try:
            if account_id:
                latest_row = conn.execute(
                    "SELECT MAX(COALESCE(received_at, sent_at, created_at)) FROM uni_mail WHERE account_id = ? AND is_draft = 0",
                    (account_id,)
                ).fetchone()
            else:
                latest_row = conn.execute(
                    "SELECT MAX(COALESCE(received_at, sent_at, created_at)) FROM uni_mail WHERE is_draft = 0"
                ).fetchone()
            if latest_row and latest_row[0]:
                val = latest_row[0]
                if isinstance(val, datetime):
                    return val
                return datetime.fromisoformat(str(val).strip())
        except Exception:
            pass
    return None


def set_last_refresh_at(account_id: str = None, dt: datetime = None) -> bool:
    """
    记录指定邮箱账户的上次刷新时间戳
    """
    key = f"mail_last_refresh_at:{account_id or 'default'}"
    ts_str = (dt or datetime.now()).replace(microsecond=0).isoformat()
    with get_db_connection() as conn:
        try:
            conn.execute("""
                INSERT INTO global_settings (key, value, updated_at)
                VALUES (?, ?, NOW())
                ON CONFLICT (key) DO UPDATE SET value = ?, updated_at = NOW()
            """, (key, ts_str, ts_str))
            conn.commit()
            return True
        except Exception as e:
            print(f"Set last refresh at error: {e}")
            return False
