"""全生命周期跟单中心数据层（uni_case + uni_case_event）。

核心业务规则：
1. 双轨分流：order（订单跟单）/ rma（老单售后）/ ops（非订单专项与报表）；
2. 订单默认 8 步骤（询价/下单/收款/采购/入库/发货/退款退货/验收通过），每笔 Case 支持董事长手动加减节点；
3. 关联询价/报价编号（offer_ids_json）1 对多绑定，支持随时加减；
4. 每个派发任务记录所属/完成阶段、版本号(v1/v2...)、MCP调用记录与董事长验收/打回状态；
5. 硬性三门禁关闭（订单/售后类）：
   ① 本单全部任务已由董事长验收通过；
   ② 跟单员通过 MCP 标准验收确认（tracker_confirmed = 1）；
   ③ 财务通过 MCP 标准验收确认（finance_confirmed = 1）。
   （非订单 ops 类需满足 ① 全部任务已验收通过，即可由董事长归档。）
"""

from __future__ import annotations

import json
import random
import string
from datetime import datetime
from typing import Any, Optional

from Sills.base import get_db_connection

DEFAULT_ORDER_STAGES: list[dict[str, str]] = [
    {"id": "inquiry", "label": "询价"},
    {"id": "order", "label": "下单"},
    {"id": "payment", "label": "收款"},
    {"id": "purchase", "label": "采购"},
    {"id": "warehouse", "label": "入库"},
    {"id": "shipping", "label": "发货"},
    {"id": "rma", "label": "退款退货"},
    {"id": "accepted", "label": "验收通过"},
]

DEFAULT_OPS_STAGES: list[dict[str, str]] = [
    {"id": "init", "label": "立项"},
    {"id": "collect", "label": "资料收集"},
    {"id": "review", "label": "复核整理"},
    {"id": "done", "label": "验收归档"},
]


def _fmt_dt(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, datetime):
        return val.strftime("%Y-%m-%d %H:%M:%S")
    return str(val)[:19].replace("T", " ")


def _gen_case_id(case_type: str = "order") -> str:
    prefix = "OPS" if case_type == "ops" else ("RMA" if case_type == "rma" else "CASE")
    date_part = datetime.now().strftime("%Y%m%d")
    rand = "".join(random.choices(string.ascii_uppercase + string.digits, k=4))
    return f"{prefix}-{date_part}-{rand}"


def _parse_json(raw: Any, default: Any) -> Any:
    if raw is None or raw == "":
        return default
    if isinstance(raw, (list, dict)):
        return raw
    try:
        return json.loads(raw)
    except Exception:
        return default


def ensure_case_tables() -> None:
    """确保 uni_case 与 uni_case_event 两张表及索引存在。"""
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                CREATE TABLE IF NOT EXISTS uni_case (
                    case_id TEXT PRIMARY KEY,
                    case_type TEXT NOT NULL DEFAULT 'order',
                    parent_case_id TEXT DEFAULT '',
                    source_channel TEXT NOT NULL DEFAULT 'manual',
                    source_mail_id INTEGER,
                    cli_id TEXT DEFAULT '',
                    cli_name TEXT DEFAULT '',
                    contact_name TEXT DEFAULT '',
                    order_no TEXT DEFAULT '',
                    title TEXT NOT NULL,
                    raw_requirement TEXT DEFAULT '',
                    items_json TEXT NOT NULL DEFAULT '[]',
                    stages_json TEXT NOT NULL DEFAULT '[]',
                    stage TEXT NOT NULL DEFAULT 'inquiry',
                    tasks_json TEXT NOT NULL DEFAULT '[]',
                    offer_ids_json TEXT NOT NULL DEFAULT '[]',
                    order_ids_json TEXT NOT NULL DEFAULT '[]',
                    buy_ids_json TEXT NOT NULL DEFAULT '[]',
                    bank_tx_ids_json TEXT NOT NULL DEFAULT '[]',
                    finance_status TEXT NOT NULL DEFAULT 'pending',
                    finance_report TEXT DEFAULT '',
                    finance_confirmed INTEGER NOT NULL DEFAULT 0,
                    finance_confirm_note TEXT DEFAULT '',
                    finance_confirmed_at TIMESTAMP,
                    tracker_confirmed INTEGER NOT NULL DEFAULT 0,
                    tracker_confirm_note TEXT DEFAULT '',
                    tracker_confirmed_at TIMESTAMP,
                    priority INTEGER NOT NULL DEFAULT 2,
                    auto_close_after DATE,
                    status TEXT NOT NULL DEFAULT 'active',
                    created_by TEXT DEFAULT '',
                    created_at TIMESTAMP DEFAULT NOW(),
                    updated_at TIMESTAMP DEFAULT NOW()
                )
            """)
            cur.execute("""
                CREATE TABLE IF NOT EXISTS uni_case_event (
                    event_id SERIAL PRIMARY KEY,
                    case_id TEXT NOT NULL REFERENCES uni_case(case_id) ON DELETE CASCADE,
                    stage TEXT NOT NULL DEFAULT '',
                    actor_role TEXT NOT NULL DEFAULT 'system',
                    agent_id TEXT DEFAULT '',
                    llm_model TEXT DEFAULT '',
                    event_type TEXT NOT NULL,
                    title TEXT NOT NULL,
                    content TEXT DEFAULT '',
                    payload_json TEXT NOT NULL DEFAULT '{}',
                    ref_type TEXT DEFAULT '',
                    ref_id TEXT DEFAULT '',
                    created_at TIMESTAMP DEFAULT NOW()
                )
            """)
            cur.execute("CREATE INDEX IF NOT EXISTS idx_case_type_status ON uni_case(case_type, status, updated_at DESC)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_case_stage ON uni_case(stage)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_case_mail ON uni_case(source_mail_id)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_case_event_case ON uni_case_event(case_id, event_id DESC)")
        conn.commit()


def _fetch_one_dict(cur) -> Optional[dict[str, Any]]:
    row = cur.fetchone()
    if row is None:
        return None
    if isinstance(row, dict):
        return dict(row)
    return dict(zip([d[0] for d in cur.description], row))


def _fetch_dicts(cur) -> list[dict[str, Any]]:
    rows = cur.fetchall()
    if not rows:
        return []
    if isinstance(rows[0], dict):
        return [dict(r) for r in rows]
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, r)) for r in rows]


def _case_row_to_dict(row: dict[str, Any]) -> dict[str, Any]:
    d = dict(row)
    ctype = d.get("case_type") or "order"
    default_stages = DEFAULT_OPS_STAGES if ctype == "ops" else DEFAULT_ORDER_STAGES
    d["items"] = _parse_json(d.get("items_json"), [])
    d["stages"] = _parse_json(d.get("stages_json"), default_stages) or default_stages
    d["tasks"] = _parse_json(d.get("tasks_json"), [])
    d["offer_ids"] = _parse_json(d.get("offer_ids_json"), [])
    d["order_ids"] = _parse_json(d.get("order_ids_json"), [])
    d["buy_ids"] = _parse_json(d.get("buy_ids_json"), [])
    d["bank_tx_ids"] = _parse_json(d.get("bank_tx_ids_json"), [])
    d["finance_confirmed"] = int(d.get("finance_confirmed") or 0)
    d["tracker_confirmed"] = int(d.get("tracker_confirmed") or 0)
    d["finance_confirmed_at"] = _fmt_dt(d.get("finance_confirmed_at"))
    d["tracker_confirmed_at"] = _fmt_dt(d.get("tracker_confirmed_at"))
    d["created_at"] = _fmt_dt(d.get("created_at"))
    d["updated_at"] = _fmt_dt(d.get("updated_at"))
    if d.get("auto_close_after"):
        d["auto_close_after"] = str(d["auto_close_after"])[:10]
    else:
        d["auto_close_after"] = ""
    tasks = d["tasks"]
    d["pending_review_count"] = sum(1 for t in tasks if t.get("status") == "pending_review")
    d["all_tasks_accepted"] = (len(tasks) == 0) or all(t.get("status") == "accepted" for t in tasks)
    return d


def append_case_event(
    case_id: str,
    event_type: str,
    title: str,
    content: str = "",
    stage: str = "",
    actor_role: str = "system",
    agent_id: str = "",
    llm_model: str = "",
    payload: Optional[dict[str, Any]] = None,
    ref_type: str = "",
    ref_id: str = "",
) -> dict[str, Any]:
    """向全生命周期时间轴追加一条不可篡改事件。"""
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO uni_case_event
                    (case_id, stage, actor_role, agent_id, llm_model, event_type, title, content, payload_json, ref_type, ref_id)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING *
                """,
                (
                    case_id,
                    stage or "",
                    actor_role or "system",
                    agent_id or "",
                    llm_model or "",
                    event_type,
                    title[:200],
                    content or "",
                    json.dumps(payload or {}, ensure_ascii=False, default=str),
                    ref_type or "",
                    str(ref_id or ""),
                ),
            )
            row = _fetch_one_dict(cur)
            cur.execute("UPDATE uni_case SET updated_at = NOW() WHERE case_id = %s", (case_id,))
        conn.commit()
    d = dict(row)
    d["payload"] = _parse_json(d.get("payload_json"), {})
    d["created_at"] = _fmt_dt(d.get("created_at"))
    return d


def create_case(
    title: str,
    case_type: str = "order",
    source_channel: str = "manual",
    source_mail_id: Optional[int] = None,
    cli_id: str = "",
    cli_name: str = "",
    contact_name: str = "",
    order_no: str = "",
    raw_requirement: str = "",
    items: Optional[list[Any]] = None,
    offer_ids: Optional[list[str]] = None,
    stage: str = "",
    parent_case_id: str = "",
    priority: int = 2,
    created_by: str = "chairman",
    manual_create: bool = False,
) -> dict[str, Any]:
    """创建一条新的全生命周期跟单或非订单专项 Case。

    安全规则：非手动创建（AI 巡查、MCP 调用等 manual_create=False）一律进入待转区
    （status='pending_review'），须经董事长在页面点击「同意进入」后转为 active。
    """
    ctype = case_type if case_type in ("order", "rma", "ops") else "order"
    stages = [dict(s) for s in (DEFAULT_OPS_STAGES if ctype == "ops" else DEFAULT_ORDER_STAGES)]
    init_stage = stage or stages[0]["id"]
    case_id = _gen_case_id(ctype)
    init_status = "active" if manual_create else "pending_review"
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO uni_case
                    (case_id, case_type, parent_case_id, source_channel, source_mail_id,
                     cli_id, cli_name, contact_name, order_no, title, raw_requirement,
                     items_json, stages_json, stage, offer_ids_json, priority, status, created_by)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING *
                """,
                (
                    case_id,
                    ctype,
                    parent_case_id or "",
                    source_channel or "manual",
                    source_mail_id,
                    cli_id or "",
                    cli_name or "",
                    contact_name or "",
                    order_no or "",
                    (title or "未命名跟单").strip()[:200],
                    raw_requirement or "",
                    json.dumps(items or [], ensure_ascii=False),
                    json.dumps(stages, ensure_ascii=False),
                    init_stage,
                    json.dumps(offer_ids or [], ensure_ascii=False),
                    int(priority or 2),
                    init_status,
                    created_by or "chairman",
                ),
            )
            row = _fetch_one_dict(cur)
        conn.commit()
    case_obj = _case_row_to_dict(row)
    st_label = next((s["label"] for s in stages if s["id"] == init_stage), init_stage)
    append_case_event(
        case_id=case_id,
        stage=st_label,
        actor_role=created_by or "chairman",
        event_type="intake",
        title="创建跟单（来源：" + str(source_channel or "manual") + "）" if manual_create else "自动建单进入待转区（待董事长审批）",
        content=(raw_requirement or title)[:600],
        ref_type="mail" if source_mail_id else "",
        ref_id=str(source_mail_id or ""),
    )
    return case_obj


def find_case_by_mail_id(mail_id: int) -> Optional[dict[str, Any]]:
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM uni_case WHERE source_mail_id = %s ORDER BY created_at DESC LIMIT 1", (int(mail_id),))
            row = _fetch_one_dict(cur)
    return _case_row_to_dict(row) if row else None


def get_case_detail(case_id: str) -> Optional[dict[str, Any]]:
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM uni_case WHERE case_id = %s", (case_id,))
            row = _fetch_one_dict(cur)
            if not row:
                return None
            cur.execute("SELECT * FROM uni_case_event WHERE case_id = %s ORDER BY event_id DESC LIMIT 100", (case_id,))
            events = []
            for ev in _fetch_dicts(cur):
                ed = dict(ev)
                ed["payload"] = _parse_json(ed.get("payload_json"), {})
                ed["created_at"] = _fmt_dt(ed.get("created_at"))
                events.append(ed)
    case_obj = _case_row_to_dict(row)
    case_obj["events"] = events
    details_map = {}
    try:
        from Sills.db_offer import get_offers_by_ids
        details_map = {d["offer_id"]: d for d in get_offers_by_ids(case_obj.get("offer_ids") or [])}
    except Exception:
        details_map = {}
    case_obj["offer_details_map"] = details_map
    return case_obj


def sanitize_offer_ids(offer_ids: Any) -> tuple[list[str], list[str]]:
    """清洗并校验报价编号是否在报价库中存在，返回 (有效编号列表去重保序, 无效编号列表)。"""
    raw_list = offer_ids if isinstance(offer_ids, (list, tuple)) else []
    seen = set()
    clean = []
    for x in raw_list:
        s = str(x or "").strip()
        if s and s not in seen:
            seen.add(s)
            clean.append(s)
    if not clean:
        return [], []
    from Sills.db_offer import get_offers_by_ids
    found_ids = {d["offer_id"] for d in get_offers_by_ids(clean)}
    valid = [x for x in clean if x in found_ids]
    invalid = [x for x in clean if x not in found_ids]
    return valid, invalid


def list_cases(
    case_type: str = "",
    stage: str = "",
    status: str = "",
    search: str = "",
    finance_status: str = "",
    limit: int = 80,
) -> list[dict[str, Any]]:
    where = []
    params: list[Any] = []
    if case_type:
        if case_type == "order_all":
            where.append("case_type IN ('order', 'rma')")
        else:
            where.append("case_type = %s")
            params.append(case_type)
    if stage:
        where.append("stage = %s")
        params.append(stage)
    if status == "pending_review":
        where.append("status = 'pending_review'")
    elif status:
        where.append("status = %s")
        params.append(status)
    else:
        # 未显式指定状态时排除待转区记录，避免非正式数据混入正常跟单列表
        where.append("COALESCE(status, 'active') <> 'pending_review'")
    if finance_status:
        where.append("finance_status = %s")
        params.append(finance_status)
    if search:
        kw = f"%{search.strip()}%"
        where.append("(case_id ILIKE %s OR title ILIKE %s OR cli_name ILIKE %s OR order_no ILIKE %s OR offer_ids_json ILIKE %s)")
        params.extend([kw, kw, kw, kw, kw])
    sql = "SELECT * FROM uni_case"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY CASE WHEN status = 'active' THEN 0 ELSE 1 END, updated_at DESC LIMIT %s"
    params.append(max(1, min(int(limit or 80), 200)))
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, tuple(params))
            return [_case_row_to_dict(r) for r in _fetch_dicts(cur)]


def get_case_stats() -> dict[str, Any]:
    """统计各阶段、待验收任务、财务预警及双签待关闭数。"""
    cases = list_cases(limit=200)
    order_cases = [c for c in cases if c["case_type"] in ("order", "rma")]
    ops_cases = [c for c in cases if c["case_type"] == "ops"]
    stage_counts: dict[str, int] = {}
    for c in order_cases:
        if c["status"] == "active":
            stage_counts[c["stage"]] = stage_counts.get(c["stage"], 0) + 1
    pending_review = sum(c["pending_review_count"] for c in cases if c["status"] == "active")
    finance_warn = sum(1 for c in order_cases if c["status"] == "active" and c["finance_status"] == "warn")
    ready_to_close = sum(
        1 for c in order_cases
        if c["status"] == "active" and c["all_tasks_accepted"] and c["tracker_confirmed"] == 1 and c["finance_confirmed"] == 1
    )
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) AS cnt FROM uni_case WHERE status = 'pending_review'")
            staging_row = _fetch_one_dict(cur)
    staging_pending = int((staging_row or {}).get("cnt") or 0)
    return {
        "order_total": len(order_cases),
        "order_active": sum(1 for c in order_cases if c["status"] == "active"),
        "ops_total": len(ops_cases),
        "ops_active": sum(1 for c in ops_cases if c["status"] == "active"),
        "archived_total": sum(1 for c in cases if c["status"] == "closed"),
        "staging_pending": staging_pending,
        "pending_review": pending_review,
        "finance_warn": finance_warn,
        "ready_to_close": ready_to_close,
        "badge_total": pending_review + finance_warn + ready_to_close + staging_pending,
        "stage_counts": stage_counts,
    }


def approve_pending_case(case_id: str, actor: str = "chairman") -> tuple[bool, str]:
    """董事长同意待转区 Case 进入正式跟单区。"""
    c = get_case_detail(case_id)
    if not c:
        return False, "待转记录不存在或已被处理"
    if c.get("status") != "pending_review":
        return False, "该跟单不在待转区（无需重复审批）"
    update_case_fields(case_id, {"status": "active"})
    append_case_event(
        case_id=case_id,
        stage=c.get("stage") or "",
        actor_role=actor or "chairman",
        event_type="approve_intake",
        title="董事长同意进入正式跟单区",
        content="已人工审核批准，正式进入跟单列表并可派发 AI 员工处理。",
    )
    return True, "已同意进入正式跟单区"


def delete_case(case_id: str, actor: str = "chairman") -> tuple[bool, str]:
    """删除待转区（或指定）跟单及其时间轴记录。"""
    c = get_case_detail(case_id)
    if not c:
        return False, "记录不存在或已被删除"
    title_txt = c.get("title") or ""
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM uni_case_event WHERE case_id = %s", (case_id,))
            cur.execute("DELETE FROM uni_case WHERE case_id = %s", (case_id,))
        conn.commit()
    return True, f"已删除跟单 {case_id}（{title_txt[:30]}）"


def update_case_fields(case_id: str, updates: dict[str, Any]) -> Optional[dict[str, Any]]:
    """通用更新 Case 字段（阶段、自定义步骤、关联报价编号、任务列表、财务/跟单确认状态等）。"""
    json_fields = {
        "items": "items_json",
        "stages": "stages_json",
        "tasks": "tasks_json",
        "offer_ids": "offer_ids_json",
        "order_ids": "order_ids_json",
        "buy_ids": "buy_ids_json",
        "bank_tx_ids": "bank_tx_ids_json",
    }
    direct_fields = (
        "cli_id", "cli_name", "contact_name", "order_no", "title", "raw_requirement",
        "stage", "finance_status", "finance_report",
        "finance_confirmed", "finance_confirm_note", "finance_confirmed_at",
        "tracker_confirmed", "tracker_confirm_note", "tracker_confirmed_at",
        "priority", "auto_close_after", "status",
    )
    sets = []
    params: list[Any] = []
    for k, col in json_fields.items():
        if k in updates:
            sets.append(f"{col} = %s")
            params.append(json.dumps(updates[k], ensure_ascii=False, default=str))
    for col in direct_fields:
        if col in updates:
            sets.append(f"{col} = %s")
            params.append(updates[col])
    if not sets:
        return get_case_detail(case_id)
    sets.append("updated_at = NOW()")
    params.append(case_id)
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"UPDATE uni_case SET {', '.join(sets)} WHERE case_id = %s RETURNING *",
                tuple(params),
            )
            row = _fetch_one_dict(cur)
        conn.commit()
    return _case_row_to_dict(row) if row else None


def add_case_task(
    case_id: str,
    stage_label: str,
    agent_id: str,
    agent_name: str,
    summary: str,
    mcps_used: Optional[list[str]] = None,
    instruction: str = "",
    status: str = "pending_review",
    detail_text: str = "",
) -> Optional[dict[str, Any]]:
    """在 Case 中记录一条新任务（明确标注所属/完成阶段与版本号）。"""
    c = get_case_detail(case_id)
    if not c:
        return None
    tasks = list(c.get("tasks") or [])
    task_id = f"T{datetime.now().strftime('%H%M%S')}{random.randint(10, 99)}"
    task = {
        "id": task_id,
        "stage": stage_label,
        "agent_id": agent_id,
        "agent_name": agent_name,
        "version": 1,
        "status": status,
        "instruction": instruction,
        "mcps": mcps_used or [],
        "summary": summary,
        "detail": detail_text,
        "reject_history": [],
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    tasks.append(task)
    update_case_fields(case_id, {"tasks": tasks})
    return task


def accept_case_task(case_id: str, task_id: str, note: str = "") -> tuple[bool, str]:
    """董事长验收通过指定任务。"""
    c = get_case_detail(case_id)
    if not c:
        return False, "跟单不存在"
    tasks = list(c.get("tasks") or [])
    target = next((t for t in tasks if t.get("id") == task_id), None)
    if not target:
        return False, "任务不存在"
    target["status"] = "accepted"
    target["accepted_note"] = note
    target["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    update_case_fields(case_id, {"tasks": tasks})
    append_case_event(
        case_id=case_id,
        stage=target.get("stage") or "",
        actor_role="chairman",
        event_type="task_accepted",
        title=f"董事长验收通过【{target.get('agent_name')}】v{target.get('version', 1)}",
        content=note or f"验收通过阶段 [{target.get('stage')}] 的任务成果。",
    )
    return True, "验收通过"


def reject_case_task(case_id: str, task_id: str, reason: str) -> tuple[bool, str, Optional[dict[str, Any]]]:
    """董事长打回任务并准备重做（版本号 +1）。"""
    c = get_case_detail(case_id)
    if not c:
        return False, "跟单不存在", None
    tasks = list(c.get("tasks") or [])
    target = next((t for t in tasks if t.get("id") == task_id), None)
    if not target:
        return False, "任务不存在", None
    target.setdefault("reject_history", []).append({
        "version": target.get("version", 1),
        "reason": reason,
        "at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    })
    target["version"] = int(target.get("version") or 1) + 1
    target["status"] = "reworking"
    target["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    update_case_fields(case_id, {"tasks": tasks})
    append_case_event(
        case_id=case_id,
        stage=target.get("stage") or "",
        actor_role="chairman",
        event_type="task_rejected",
        title=f"董事长打回【{target.get('agent_name')}】重做（v{target['version']}）",
        content=f"整改要求：{reason}",
    )
    return True, "已打回重做", target


def close_case_strict(case_id: str, note: str = "", force: bool = False) -> tuple[bool, str]:
    """归档/关闭 Case：
    - force=True（董事长一键归档）：任意阶段均可归档，但必须填写归档原因/备注，并在时间轴留痕门禁状态；
    - force=False（标准三门禁关闭）：要求全部任务验收通过，且 order/rma 类需跟单员+财务 MCP 确认无误。
    """
    c = get_case_detail(case_id)
    if not c:
        return False, "跟单不存在"
    if c.get("status") == "closed":
        return True, "该单已归档"

    reason = (note or "").strip()
    if force and not reason:
        return False, "归档原因/备注不能为空，请说明归档原因"

    missing = []
    tasks = c.get("tasks") or []
    unaccepted = [t for t in tasks if t.get("status") != "accepted"]
    if unaccepted:
        missing.append(f"尚有 {len(unaccepted)} 个任务未验收通过")
    elif not tasks:
        missing.append("尚未派发并验收任务")

    if c.get("case_type") in ("order", "rma"):
        if int(c.get("tracker_confirmed") or 0) != 1:
            missing.append("未完成跟单员 MCP 确认")
        if int(c.get("finance_confirmed") or 0) != 1:
            missing.append("未完成财务 MCP 确认")

    if missing and not force:
        return False, "无法关闭：" + "；".join(missing)

    stages = c.get("stages") or []
    cur_stage = c.get("stage") or ""
    cur_label = next((s["label"] for s in stages if s["id"] == cur_stage), cur_stage or "归档")
    final_stage = stages[-1]["id"] if stages else ("done" if c.get("case_type") == "ops" else "accepted")
    final_label = stages[-1]["label"] if stages else "已归档"

    if missing:
        update_case_fields(case_id, {"status": "closed"})
        event_stage = cur_label
        event_title = "董事长一键归档"
        event_content = f"归档原因：{reason}\n（归档时门禁状态：{'；'.join(missing)}）"
    else:
        update_case_fields(case_id, {"status": "closed", "stage": final_stage})
        event_stage = final_label
        event_title = "董事长确认正式归档"
        event_content = f"归档原因：{reason}" if reason else "所有门禁校验通过，已正式归档。"

    append_case_event(
        case_id=case_id,
        stage=event_stage,
        actor_role="chairman",
        event_type="closed",
        title=event_title,
        content=event_content,
    )
    return True, "已归档并移入「已归档」"


def restore_case(case_id: str, reason: str, actor: str = "chairman") -> tuple[bool, str]:
    """恢复已归档 Case 到进行中（必须填写恢复原因，时间轴留痕）。"""
    text = (reason or "").strip()
    if not text:
        return False, "恢复原因不能为空，请填写恢复原因"
    c = get_case_detail(case_id)
    if not c:
        return False, "跟单不存在或已被删除"
    if c.get("status") != "closed":
        return False, "该跟单不在已归档状态，无需恢复"

    update_case_fields(case_id, {"status": "active"})
    stages = c.get("stages") or []
    cur_stage = c.get("stage") or ""
    cur_label = next((s["label"] for s in stages if s["id"] == cur_stage), cur_stage or "恢复")
    append_case_event(
        case_id=case_id,
        stage=cur_label,
        actor_role=actor or "chairman",
        event_type="reopened",
        title="恢复已归档跟单（重新启用）",
        content=f"恢复原因：{text}",
    )
    return True, "已恢复至正式跟单区（进行中）"
