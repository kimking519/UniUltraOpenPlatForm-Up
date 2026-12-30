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

_RESTORE_LOCK = threading.Lock()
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
    """构建白名单邮箱集合：当前收件箱全部发件人 +（可选）客户表与联系人表邮箱。"""
    wl: Set[str] = set()
    with get_db_connection() as conn:
        # 1. 当前收件箱全部有效发件人
        rows = conn.execute(
            "SELECT DISTINCT from_addr FROM uni_mail WHERE is_sent = 0 AND is_deleted = 0 AND from_addr IS NOT NULL AND from_addr != ''"
        ).fetchall()
        for r in rows:
            for em in _EMAIL_RE.findall(str(r[0] or "")):
                wl.add(em.lower())

        # 2. 可选：仅并入正式客户表 uni_cli（不包含营销线索/联系人表 uni_contact，避免把上万条开发信线索混入白名单）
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

    # 排除公司自身发件箱地址，避免群发开发信因 BCC/自发误命中
    wl = {e for e in wl if not e.endswith("@unicornsemi.com")}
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


def filter_sent_uids_by_whitelist(
    imap_client,
    folder: str,
    uids: List[int],
    whitelist: Set[str],
    batch_size: int = 200,
    progress_cb: Optional[Callable[[int, int, int, int], None]] = None,
) -> Tuple[List[int], List[int]]:
    """IMAP 第一阶段：仅批量拉取 TO/CC/BCC 邮件头，把 UID 分为 (matched_uids, skipped_uids)。
    规则：
    - To 字段包含自身邮箱（自己发给自己的邮件）直接放行；
    - To/Cc/Bcc 命中白名单放行（Bcc 中的公司邮箱不在白名单内，继续屏蔽群发开发信）。
    """
    own_emails = _get_own_account_emails()
    if not uids or (not whitelist and not own_emails):
        return ([], list(uids or []))

    matched: List[int] = []
    skipped: List[int] = []

    try:
        imap_client._select_folder(folder, readonly=True)
    except Exception:
        try:
            imap_client.conn.select(f'"{folder}"', readonly=True)
        except Exception:
            return (list(uids), [])

    total = len(uids)
    scanned = 0

    for start in range(0, total, batch_size):
        chunk = uids[start:start + batch_size]
        uid_str = ",".join(str(u) for u in chunk)
        chunk_headers: Dict[int, str] = {}
        try:
            status, data = imap_client.conn.uid(
                "FETCH",
                uid_str,
                "(UID BODY.PEEK[HEADER.FIELDS (TO CC BCC)])",
            )
            if status == "OK" and data:
                for item in data:
                    if not isinstance(item, tuple) or len(item) < 2:
                        continue
                    meta_bytes = item[0] if isinstance(item[0], (bytes, bytearray)) else str(item[0]).encode("utf-8", errors="ignore")
                    hdr_bytes = item[1] if isinstance(item[1], (bytes, bytearray)) else str(item[1]).encode("utf-8", errors="ignore")
                    m_uid = re.search(rb"UID\s+(\d+)", meta_bytes)
                    if m_uid:
                        u_val = int(m_uid.group(1))
                        chunk_headers[u_val] = hdr_bytes.decode("utf-8", errors="ignore")
        except Exception as e:
            print(f"[SentFilter] 批量拉取邮件头失败({folder}): {e}")
            # 异常时保守保留当前批，避免误丢邮件
            matched.extend(chunk)
            scanned += len(chunk)
            if progress_cb:
                progress_cb(scanned, total, len(matched), len(skipped))
            continue

        for u in chunk:
            hdr_txt = chunk_headers.get(u, "")
            to_addrs: Set[str] = set()
            try:
                msg_hdr = _email_pkg.message_from_string(hdr_txt)
                for to_val in msg_hdr.get_all("To") or []:
                    for em in _EMAIL_RE.findall(str(to_val)):
                        to_addrs.add(em.lower())
            except Exception:
                pass
            addrs = {em.lower() for em in _EMAIL_RE.findall(hdr_txt)}
            if (own_emails and (to_addrs & own_emails)) or (addrs & whitelist):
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


def start_restore_inbox_contacts_sent_mails(days: int = 180, include_cli_table: bool = True) -> Dict[str, Any]:
    """启动后台任务：仅恢复当前收件箱联系人（及可选客户表）的历史已发邮件。"""
    with _RESTORE_LOCK:
        if _RESTORE_STATE.get("running"):
            return {"success": False, "message": "已有发件箱恢复任务正在运行，请稍候", "state": dict(_RESTORE_STATE)}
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

            matched_uids, skipped_uids = filter_sent_uids_by_whitelist(
                imap_client=imap_client,
                folder=sent_folder,
                uids=cand_uids,
                whitelist=whitelist,
                batch_size=200,
                progress_cb=_on_hdr_progress,
            )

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
                batch_uids = matched_uids[idx:idx + fetch_batch]
                with _RESTORE_LOCK:
                    _RESTORE_STATE["message"] = f"正在下载命中邮件正文：{idx + 1}-{min(idx + fetch_batch, len(matched_uids))}/{len(matched_uids)}（已跳过 {len(skipped_uids)} 封开发信）"
                emails = imap_client.fetch_emails_by_uid(sent_folder, batch_uids)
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
