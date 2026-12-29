"""AI 个性化营销邮件草稿队列数据操作层（uni_email_task_item）。

职责：
1. 幂等创建 `uni_email_task_item` 表（不修改任何既有表结构）；
2. 查询老客户（uni_cli + uni_contact）可发送收件人池并附带档案/询价/订单统计；
3. 创建与 `uni_email_task` 无缝衔接的 AI 个性化发送任务；
4. 管理每封一对一草稿的读写、自动质检状态分流、批量处理预警件、供 EmailSenderWorker 读取待发队列。
"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from Sills.base import gen_unique_id, get_db_connection

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_TABLE_READY = False


def _now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def ensure_email_task_item_table() -> None:
    """幂等创建 uni_email_task_item 表及索引。"""
    global _TABLE_READY
    if _TABLE_READY:
        return
    with get_db_connection() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS uni_email_task_item (
                item_id TEXT PRIMARY KEY,
                task_id TEXT NOT NULL,
                cli_id TEXT DEFAULT '',
                contact_id TEXT DEFAULT '',
                email TEXT NOT NULL,
                company_name TEXT DEFAULT '',
                contact_name TEXT DEFAULT '',
                region TEXT DEFAULT '',
                language TEXT DEFAULT 'en',
                context_summary TEXT DEFAULT '',
                source_badges TEXT DEFAULT '[]',
                ai_hook TEXT DEFAULT '',
                subject TEXT NOT NULL,
                body_html TEXT NOT NULL,
                used_fallback INTEGER DEFAULT 0,
                quality_status TEXT DEFAULT 'pass',
                quality_warnings TEXT DEFAULT '[]',
                review_status TEXT DEFAULT 'approved',
                ai_model TEXT DEFAULT '',
                error_msg TEXT DEFAULT '',
                created_at TEXT,
                updated_at TEXT
            )
            """
        )
        try:
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_email_task_item_task ON uni_email_task_item (task_id, review_status)"
            )
        except Exception:
            pass
        conn.commit()
    _TABLE_READY = True


def _extract_emails(raw: str) -> List[str]:
    if not raw:
        return []
    found = _EMAIL_RE.findall(str(raw))
    seen = set()
    res = []
    for em in found:
        low = em.strip().lower()
        if low and low not in seen:
            seen.add(low)
            res.append(low)
    return res


def get_blacklisted_email_set() -> set[str]:
    """读取邮件中心黑名单邮箱集合（小写）。"""
    try:
        with get_db_connection() as conn:
            rows = conn.execute("SELECT email_addr FROM uni_mail_blacklist").fetchall()
            return {str(r[0]).strip().lower() for r in rows if r and r[0]}
    except Exception:
        return set()


def get_recent_replied_email_set(days: int = 14) -> set[str]:
    """查询最近 N 天在收件箱有来信的发件人邮箱（用于避免对近期刚联系/已回复的老客户重复打扰）。"""
    try:
        from datetime import timedelta

        cutoff = (datetime.now() - timedelta(days=max(1, int(days or 14)))).strftime("%Y-%m-%d %H:%M:%S")
        with get_db_connection() as conn:
            rows = conn.execute(
                """
                SELECT DISTINCT LOWER(TRIM(from_addr)) AS em
                FROM uni_mail
                WHERE is_sent = 0
                  AND COALESCE(is_deleted, 0) = 0
                  AND from_addr IS NOT NULL AND TRIM(from_addr) != ''
                  AND COALESCE(received_at, created_at) >= ?
                """,
                (cutoff,),
            ).fetchall()
            result = set()
            for r in rows:
                for em in _extract_emails(r[0] if r else ""):
                    result.add(em)
            return result
    except Exception:
        return set()


def list_old_customer_recipients(
    region: str = "",
    has_profile_only: bool = False,
    has_history_only: bool = False,
    search_kw: str = "",
    limit: int = 500,
) -> Dict[str, Any]:
    """查询老客户（uni_cli）可发送邮箱列表，合并 uni_contact 与 uni_cli.email，并附带档案与交易统计。"""
    ensure_email_task_item_table()
    with get_db_connection() as conn:
        cli_rows = conn.execute(
            """
            SELECT cli_id, cli_name, cli_full_name, cli_name_en, contact_name,
                   region, email, remark, COALESCE(profile_doc_path, '') AS profile_doc_path
            FROM uni_cli
            ORDER BY cli_id ASC
            """
        ).fetchall()

        # 统计每个客户的报价/订单数量
        quote_counts: Dict[str, int] = {}
        try:
            for r in conn.execute("SELECT cli_id, COUNT(*) FROM uni_quote GROUP BY cli_id").fetchall():
                if r[0]:
                    quote_counts[str(r[0])] = int(r[1] or 0)
        except Exception:
            pass

        order_counts: Dict[str, int] = {}
        try:
            for r in conn.execute("SELECT cli_id, COUNT(*) FROM uni_order GROUP BY cli_id").fetchall():
                if r[0]:
                    order_counts[str(r[0])] = int(r[1] or 0)
        except Exception:
            pass

        # 读取关联到 uni_cli 的有效联系人
        contacts_by_cli: Dict[str, List[Dict[str, Any]]] = {}
        try:
            c_rows = conn.execute(
                """
                SELECT contact_id, cli_id, email, contact_name, country, position, company
                FROM uni_contact
                WHERE cli_id IS NOT NULL AND TRIM(cli_id) != ''
                  AND COALESCE(is_deleted, 0) = 0
                  AND COALESCE(is_bounced, 0) = 0
                """
            ).fetchall()
            for r in c_rows:
                d = {k: ("" if v is None else v) for k, v in dict(r).items()}
                contacts_by_cli.setdefault(str(d["cli_id"]), []).append(d)
        except Exception:
            pass

    reg_filter = (region or "").strip().lower()
    kw = (search_kw or "").strip().lower()
    regions_set = set()
    recipients: List[Dict[str, Any]] = []
    seen_emails = set()

    for r in cli_rows:
        cli = {k: ("" if v is None else v) for k, v in dict(r).items()}
        cli_id = str(cli["cli_id"])
        cli_region = str(cli.get("region") or "").strip()
        if cli_region:
            regions_set.add(cli_region)

        if reg_filter and reg_filter != cli_region.lower():
            continue

        profile_path = str(cli.get("profile_doc_path") or "").strip()
        has_profile = bool(profile_path and os.path.isfile(profile_path))
        q_cnt = quote_counts.get(cli_id, 0)
        o_cnt = order_counts.get(cli_id, 0)
        has_history = (q_cnt + o_cnt) > 0

        if has_profile_only and not has_profile:
            continue
        if has_history_only and not has_history:
            continue

        company_display = (
            cli.get("cli_name_en")
            or cli.get("cli_full_name")
            or cli.get("cli_name")
            or cli_id
        ).strip()

        # 收集该老客户下所有有效邮箱（优先 uni_contact，再补 uni_cli.email）
        cand_list: List[Tuple[str, str, str]] = []  # (email, contact_id, contact_name)
        for c in contacts_by_cli.get(cli_id, []):
            for em in _extract_emails(c.get("email", "")):
                cand_list.append((em, str(c.get("contact_id") or ""), str(c.get("contact_name") or cli.get("contact_name") or "").strip()))
        for em in _extract_emails(cli.get("email", "")):
            cand_list.append((em, "", str(cli.get("contact_name") or "").strip()))

        for em, cid, cname in cand_list:
            if em in seen_emails:
                continue
            if kw:
                hay = f"{cli_id} {cli.get('cli_name','')} {cli.get('cli_full_name','')} {cli.get('cli_name_en','')} {cname} {em} {cli_region}".lower()
                if kw not in hay:
                    continue
            seen_emails.add(em)
            recipients.append({
                "cli_id": cli_id,
                "contact_id": cid,
                "email": em,
                "cli_name": cli.get("cli_name", ""),
                "company_name": company_display,
                "contact_name": cname,
                "region": cli_region,
                "profile_doc_path": profile_path if has_profile else "",
                "has_profile": has_profile,
                "quote_count": q_cnt,
                "order_count": o_cnt,
            })

    total = len(recipients)
    profile_cnt = sum(1 for x in recipients if x["has_profile"])
    history_cnt = sum(1 for x in recipients if (x["quote_count"] + x["order_count"]) > 0)
    return {
        "total": total,
        "profile_count": profile_cnt,
        "history_count": history_cnt,
        "regions": sorted(regions_set),
        "recipients": recipients[: max(1, int(limit or 500))],
    }


def create_ai_marketing_task(
    task_name: str,
    account_ids: List[str],
    subject_tpl: str,
    body_tpl: str,
    meta: Dict[str, Any],
    total_count: int,
    send_interval: int = 45,
    skip_enabled: int = 1,
    skip_days: int = 7,
    daily_limit_per_account: int = 200,
) -> Tuple[bool, str]:
    """在 uni_email_task 创建一条 AI 个性化营销任务记录（兼容原有任务管理与发送器）。"""
    ensure_email_task_item_table()
    if not task_name or not task_name.strip():
        return False, "任务名称不能为空"
    if not account_ids:
        return False, "请选择至少一个发件人账号"
    task_id = gen_unique_id("ET")
    placeholders_payload = dict(meta or {})
    placeholders_payload["ai_personalized"] = True

    try:
        with get_db_connection() as conn:
            conn.execute(
                """
                INSERT INTO uni_email_task (
                    task_id, task_name, account_ids, group_ids,
                    subject, body, placeholders,
                    schedule_start, schedule_end, send_interval,
                    skip_enabled, skip_days, daily_limit_per_account,
                    current_account_index,
                    status, total_count, sent_count, failed_count, skipped_count
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 'pending', ?, 0, 0, 0)
                """,
                (
                    task_id,
                    task_name.strip(),
                    json.dumps(account_ids, ensure_ascii=False),
                    json.dumps(["AI_OLD_CUSTOMERS"], ensure_ascii=False),
                    (subject_tpl or "").strip() or "AI 个性化老客户营销",
                    (body_tpl or "").strip() or "AI 个性化正文",
                    json.dumps(placeholders_payload, ensure_ascii=False),
                    "00:00",
                    "23:59",
                    max(1, int(send_interval or 45)),
                    1 if skip_enabled else 0,
                    max(1, int(skip_days or 7)),
                    max(10, int(daily_limit_per_account or 200)),
                    int(total_count or 0),
                ),
            )
            conn.commit()
        return True, task_id
    except Exception as e:
        return False, str(e)


def save_task_items(task_id: str, items: List[Dict[str, Any]], replace: bool = True) -> None:
    """保存任务的个性化草稿条目，并同步更新 uni_email_task.total_count。"""
    ensure_email_task_item_table()
    now = _now_str()
    with get_db_connection() as conn:
        if replace:
            conn.execute("DELETE FROM uni_email_task_item WHERE task_id = ?", (task_id,))
        for it in items:
            item_id = str(it.get("item_id") or gen_unique_id("EI"))
            conn.execute(
                """
                INSERT INTO uni_email_task_item (
                    item_id, task_id, cli_id, contact_id, email, company_name, contact_name,
                    region, language, context_summary, source_badges, ai_hook,
                    subject, body_html, used_fallback, quality_status, quality_warnings,
                    review_status, ai_model, error_msg, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    item_id,
                    task_id,
                    str(it.get("cli_id") or ""),
                    str(it.get("contact_id") or ""),
                    str(it.get("email") or "").strip().lower(),
                    str(it.get("company_name") or ""),
                    str(it.get("contact_name") or ""),
                    str(it.get("region") or ""),
                    str(it.get("language") or "en"),
                    str(it.get("context_summary") or ""),
                    json.dumps(it.get("source_badges") or [], ensure_ascii=False),
                    str(it.get("ai_hook") or ""),
                    str(it.get("subject") or ""),
                    str(it.get("body_html") or ""),
                    1 if it.get("used_fallback") else 0,
                    str(it.get("quality_status") or "pass"),
                    json.dumps(it.get("quality_warnings") or [], ensure_ascii=False),
                    str(it.get("review_status") or "approved"),
                    str(it.get("ai_model") or ""),
                    str(it.get("error_msg") or ""),
                    now,
                    now,
                ),
            )
        approved_cnt = sum(1 for x in items if x.get("review_status") == "approved")
        conn.execute(
            "UPDATE uni_email_task SET total_count = ? WHERE task_id = ?",
            (approved_cnt, task_id),
        )
        conn.commit()


def _hydrate_item(row: Any) -> Dict[str, Any]:
    d = {k: ("" if v is None else v) for k, v in dict(row).items()}
    for json_field in ("source_badges", "quality_warnings"):
        try:
            d[json_field] = json.loads(d.get(json_field) or "[]")
        except Exception:
            d[json_field] = []
    d["used_fallback"] = bool(d.get("used_fallback"))
    return d


def has_task_items(task_id: str) -> bool:
    """判断任务是否为个性化草稿队列任务。"""
    ensure_email_task_item_table()
    with get_db_connection() as conn:
        row = conn.execute(
            "SELECT COUNT(*) FROM uni_email_task_item WHERE task_id = ?",
            (task_id,),
        ).fetchone()
        return bool(row and int(row[0] or 0) > 0)


def get_task_item_stats(task_id: str) -> Dict[str, int]:
    """统计任务下各类草稿状态数量。"""
    ensure_email_task_item_table()
    stats = {
        "total": 0,
        "approved": 0,
        "warning": 0,
        "skipped": 0,
        "sent": 0,
        "failed": 0,
        "fallback_count": 0,
    }
    with get_db_connection() as conn:
        rows = conn.execute(
            """
            SELECT review_status, quality_status, used_fallback
            FROM uni_email_task_item
            WHERE task_id = ?
            """,
            (task_id,),
        ).fetchall()
    for r in rows:
        stats["total"] += 1
        r_status = str(r[0] or "")
        q_status = str(r[1] or "")
        if r[2]:
            stats["fallback_count"] += 1
        if r_status == "approved":
            stats["approved"] += 1
        elif r_status == "warning" or (r_status == "draft" and q_status == "warning"):
            stats["warning"] += 1
        elif r_status in ("skipped", "rejected"):
            stats["skipped"] += 1
        elif r_status == "sent":
            stats["sent"] += 1
        elif r_status == "failed":
            stats["failed"] += 1
    return stats


def get_task_items(
    task_id: str,
    status_filter: str = "",
    search_kw: str = "",
    page: int = 1,
    page_size: int = 50,
) -> Tuple[List[Dict[str, Any]], int]:
    """分页查询任务个性化草稿列表。"""
    ensure_email_task_item_table()
    where = ["task_id = ?"]
    params: List[Any] = [task_id]

    if status_filter:
        if status_filter == "skipped":
            where.append("review_status IN ('skipped', 'rejected')")
        else:
            where.append("review_status = ?")
            params.append(status_filter)

    if search_kw:
        like = f"%{search_kw.strip()}%"
        where.append("(email LIKE ? OR company_name LIKE ? OR cli_id LIKE ? OR subject LIKE ?)")
        params.extend([like, like, like, like])

    where_sql = " AND ".join(where)
    offset = max(0, (max(1, int(page)) - 1) * max(1, int(page_size)))

    with get_db_connection() as conn:
        total = int(conn.execute(f"SELECT COUNT(*) FROM uni_email_task_item WHERE {where_sql}", params).fetchone()[0] or 0)
        rows = conn.execute(
            f"""
            SELECT * FROM uni_email_task_item
            WHERE {where_sql}
            ORDER BY CASE review_status
                WHEN 'warning' THEN 0
                WHEN 'approved' THEN 1
                WHEN 'failed' THEN 2
                WHEN 'sent' THEN 3
                ELSE 4
            END, item_id ASC
            LIMIT ? OFFSET ?
            """,
            params + [int(page_size), offset],
        ).fetchall()
    return [_hydrate_item(r) for r in rows], total


def get_task_item_by_id(item_id: str) -> Optional[Dict[str, Any]]:
    ensure_email_task_item_table()
    with get_db_connection() as conn:
        row = conn.execute("SELECT * FROM uni_email_task_item WHERE item_id = ?", (item_id,)).fetchone()
        return _hydrate_item(row) if row else None


def update_task_item(item_id: str, updates: Dict[str, Any]) -> bool:
    """更新单条个性化草稿字段，并同步刷新所属任务的可发送总数。"""
    ensure_email_task_item_table()
    allowed = {
        "subject", "body_html", "ai_hook", "used_fallback",
        "quality_status", "quality_warnings", "review_status",
        "ai_model", "error_msg",
    }
    sets = []
    params: List[Any] = []
    for k, v in updates.items():
        if k not in allowed:
            continue
        if k == "quality_warnings" and not isinstance(v, str):
            v = json.dumps(v or [], ensure_ascii=False)
        elif k == "used_fallback":
            v = 1 if v else 0
        sets.append(f"{k} = ?")
        params.append(v)
    if not sets:
        return False
    sets.append("updated_at = ?")
    params.append(_now_str())
    params.append(item_id)

    with get_db_connection() as conn:
        row = conn.execute("SELECT task_id FROM uni_email_task_item WHERE item_id = ?", (item_id,)).fetchone()
        if not row:
            return False
        task_id = str(row[0])
        conn.execute(f"UPDATE uni_email_task_item SET {', '.join(sets)} WHERE item_id = ?", params)
        ready_cnt = conn.execute(
            "SELECT COUNT(*) FROM uni_email_task_item WHERE task_id = ? AND review_status IN ('approved', 'sent', 'failed')",
            (task_id,),
        ).fetchone()[0]
        conn.execute("UPDATE uni_email_task SET total_count = ? WHERE task_id = ?", (int(ready_cnt or 0), task_id))
        conn.commit()
    return True


def mark_task_item_delivery(item_id: str, status: str, error_msg: str = "") -> None:
    """供 EmailSenderWorker 在每封邮件发送后回写条目投递结果（sent / failed / skipped）。"""
    ensure_email_task_item_table()
    with get_db_connection() as conn:
        conn.execute(
            """
            UPDATE uni_email_task_item
            SET review_status = ?, error_msg = ?, updated_at = ?
            WHERE item_id = ?
            """,
            (status, (error_msg or "")[:300], _now_str(), item_id),
        )
        conn.commit()


def get_approved_task_items(task_id: str, failed_only: bool = False) -> List[Dict[str, Any]]:
    """供 EmailSenderWorker 读取待发送的已批准个性化邮件队列。"""
    ensure_email_task_item_table()
    target_status = "failed" if failed_only else "approved"
    with get_db_connection() as conn:
        rows = conn.execute(
            """
            SELECT * FROM uni_email_task_item
            WHERE task_id = ? AND review_status = ?
            ORDER BY item_id ASC
            """,
            (task_id, target_status),
        ).fetchall()
    return [_hydrate_item(r) for r in rows]


def bulk_skip_warnings(task_id: str) -> int:
    """将任务中所有规则预警条目一键标记为跳过不发。"""
    ensure_email_task_item_table()
    with get_db_connection() as conn:
        cur = conn.execute(
            """
            UPDATE uni_email_task_item
            SET review_status = 'skipped', updated_at = ?
            WHERE task_id = ? AND review_status = 'warning'
            """,
            (_now_str(), task_id),
        )
        affected = int(cur.rowcount or 0)
        ready_cnt = conn.execute(
            "SELECT COUNT(*) FROM uni_email_task_item WHERE task_id = ? AND review_status IN ('approved', 'sent', 'failed')",
            (task_id,),
        ).fetchone()[0]
        conn.execute("UPDATE uni_email_task SET total_count = ? WHERE task_id = ?", (int(ready_cnt or 0), task_id))
        conn.commit()
    return affected
