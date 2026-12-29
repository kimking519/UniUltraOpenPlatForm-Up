"""全生命周期跟单中心数据层（uni_case + uni_case_event）。

核心业务规则：
1. 双轨分流：order（订单跟单）/ rma（老单售后）/ ops（非订单专项与报表）；
2. 订单默认 8 步骤（询价/下单/收款/采购/入库/发货/退款退货/验收通过），每笔 Case 支持董事长手动加减节点；
3. 关联询价/报价编号（offer_ids_json）1 对多绑定，支持随时加减；
4. 每个派发任务记录所属/完成阶段、版本号(v1/v2...)、MCP调用记录与董事长验收/打回状态；
5. 关闭/归档权限：仅需董事长（管理员）本人同意即可关闭或归档，不再要求财务确认或跟单确认；
   归档原因/备注写入时间轴留痕（actor_role='chairman'）。
"""

from __future__ import annotations

import json
import random
import string
from datetime import datetime
from typing import Any, Optional

from Sills.base import get_db_connection

DEFAULT_ORDER_STAGES: list[dict[str, str]] = [
    {"id": "presale", "label": "售前"},
    {"id": "shipping", "label": "发货"},
    {"id": "aftersale", "label": "售后"},
]

# 专项事务无阶段
DEFAULT_OPS_STAGES: list[dict[str, str]] = []

LEGACY_STAGE_MAP: dict[str, str] = {
    "inquiry": "presale",
    "order": "presale",
    "payment": "presale",
    "purchase": "presale",
    "warehouse": "presale",
    "presale": "presale",
    "售前": "presale",
    "shipping": "shipping",
    "发货": "shipping",
    "rma": "aftersale",
    "accepted": "aftersale",
    "aftersale": "aftersale",
    "售后": "aftersale",
}

ORDER_STAGE_LABELS: dict[str, str] = {s["id"]: s["label"] for s in DEFAULT_ORDER_STAGES}


def normalize_order_stage(raw_stage: str) -> str:
    """将旧 8 阶段或中文阶段名规范化为售前/发货/售后三阶段 ID。"""
    key = str(raw_stage or "").strip().lower()
    if key in LEGACY_STAGE_MAP:
        return LEGACY_STAGE_MAP[key]
    if str(raw_stage or "").strip() in LEGACY_STAGE_MAP:
        return LEGACY_STAGE_MAP[str(raw_stage).strip()]
    return "presale"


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
    migrate_case_stages_to_3()


def migrate_case_stages_to_3() -> int:
    """幂等迁移：将存量旧 8 阶段订单归并为售前/发货/售后 3 阶段，将 ops 专项阶段清空。"""
    order_stages_str = json.dumps(DEFAULT_ORDER_STAGES, ensure_ascii=False)
    updated_cnt = 0
    try:
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT case_id, case_type, stage, stages_json FROM uni_case")
                rows = _fetch_dicts(cur)
                for r in rows:
                    cid = r["case_id"]
                    ctype = r.get("case_type") or "order"
                    if ctype == "ops":
                        if (r.get("stage") or "") != "" or (r.get("stages_json") or "[]") != "[]":
                            cur.execute(
                                "UPDATE uni_case SET stage = '', stages_json = '[]' WHERE case_id = %s",
                                (cid,),
                            )
                            updated_cnt += 1
                    else:
                        new_stage = normalize_order_stage(r.get("stage") or "")
                        parsed_stages = _parse_json(r.get("stages_json"), [])
                        stage_ids = [s.get("id") for s in parsed_stages if isinstance(s, dict)]
                        if stage_ids != ["presale", "shipping", "aftersale"] or (r.get("stage") or "") != new_stage:
                            cur.execute(
                                "UPDATE uni_case SET stage = %s, stages_json = %s WHERE case_id = %s",
                                (new_stage, order_stages_str, cid),
                            )
                            updated_cnt += 1
            conn.commit()
    except Exception as e:
        print(f"[db_case] 阶段迁移跳过或异常: {e}")
    return updated_cnt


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
    d["items"] = _parse_json(d.get("items_json"), [])
    if ctype == "ops":
        d["stages"] = []
        d["stage"] = ""
    else:
        d["stages"] = [dict(s) for s in DEFAULT_ORDER_STAGES]
        d["stage"] = normalize_order_stage(d.get("stage") or "")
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
    active_tasks = [t for t in tasks if t.get("status") != "cancelled"]
    d["pending_approval_count"] = sum(1 for t in active_tasks if t.get("status") == "pending_approval")
    d["pending_review_count"] = sum(1 for t in active_tasks if t.get("status") == "pending_review")
    d["all_tasks_accepted"] = (len(active_tasks) == 0) or all(t.get("status") == "accepted" for t in active_tasks)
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
    if ctype == "ops":
        stages = []
        init_stage = ""
    else:
        stages = [dict(s) for s in DEFAULT_ORDER_STAGES]
        init_stage = normalize_order_stage(stage) if stage else "presale"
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
    """统计各阶段、待验收任务、财务预警及任务已齐可关单数（关单本身仅需董事长同意）。"""
    cases = list_cases(limit=200)
    order_cases = [c for c in cases if c["case_type"] in ("order", "rma")]
    ops_cases = [c for c in cases if c["case_type"] == "ops"]
    stage_counts: dict[str, int] = {}
    for c in order_cases:
        if c["status"] == "active":
            stage_counts[c["stage"]] = stage_counts.get(c["stage"], 0) + 1
    pending_approval_tasks = sum(c["pending_approval_count"] for c in cases if c["status"] == "active")
    pending_review = sum(c["pending_review_count"] for c in cases if c["status"] == "active")
    finance_warn = sum(1 for c in order_cases if c["status"] == "active" and c["finance_status"] == "warn")
    ready_to_close = sum(
        1 for c in order_cases
        if c["status"] == "active" and c["all_tasks_accepted"]
    )
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) AS cnt FROM uni_case WHERE status = 'pending_review'")
            staging_row = _fetch_one_dict(cur)
    staging_pending = int((staging_row or {}).get("cnt") or 0)
    order_active = sum(1 for c in order_cases if c["status"] == "active")
    ops_active = sum(1 for c in ops_cases if c["status"] == "active")
    return {
        "order_total": len(order_cases),
        "order_active": order_active,
        "ops_total": len(ops_cases),
        "ops_active": ops_active,
        "active_total": order_active + ops_active,
        "archived_total": sum(1 for c in cases if c["status"] == "closed"),
        "staging_pending": staging_pending,
        "pending_approval_tasks": pending_approval_tasks,
        "pending_review": pending_review,
        "finance_warn": finance_warn,
        "ready_to_close": ready_to_close,
        "badge_total": pending_approval_tasks + pending_review + finance_warn + staging_pending,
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


def clear_pending_cases() -> tuple[bool, str, int]:
    """一键清空待转区（仅删除 status='pending_review' 的待审记录及其时间轴，绝不触碰正式/归档跟单）。"""
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT case_id FROM uni_case WHERE status = 'pending_review'")
            rows = cur.fetchall()
            ids = [r["case_id"] if isinstance(r, dict) else r[0] for r in rows]
            if not ids:
                return True, "待转区本来就是空的", 0
            cur.execute("DELETE FROM uni_case_event WHERE case_id = ANY(%s)", (ids,))
            cur.execute("DELETE FROM uni_case WHERE status = 'pending_review'")
        conn.commit()
    return True, f"已清空待转区全部 {len(ids)} 条记录", len(ids)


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


def propose_case_task(
    case_id: str,
    agent_id: str,
    agent_name: str,
    instruction: str,
    proposed_by: str = "ceo",
    reason: str = "",
) -> tuple[bool, str, Optional[dict[str, Any]]]:
    """生成一条「待董事长批准执行 (pending_approval)」的任务提案，不直接唤醒 Agent。"""
    c = get_case_detail(case_id)
    if not c:
        return False, f"未找到跟单 {case_id}", None
    if c.get("status") == "closed":
        return False, "该跟单已归档，无法新增任务", None
    stages = c.get("stages") or []
    stage_label = ""
    if c.get("case_type") != "ops":
        stage_label = next((s["label"] for s in stages if s["id"] == c.get("stage")), ORDER_STAGE_LABELS.get(c.get("stage") or "", "售前"))
    else:
        stage_label = "专项"
    tasks = list(c.get("tasks") or [])
    task_id = f"T{datetime.now().strftime('%H%M%S')}{random.randint(10, 99)}"
    task = {
        "id": task_id,
        "stage": stage_label,
        "agent_id": agent_id,
        "agent_name": agent_name,
        "version": 1,
        "status": "pending_approval",
        "proposed_by": proposed_by or "ceo",
        "propose_reason": reason or "",
        "instruction": (instruction or "").strip(),
        "mcps": [],
        "summary": (instruction or "").strip()[:240],
        "detail": "",
        "reject_history": [],
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    tasks.append(task)
    update_case_fields(case_id, {"tasks": tasks})
    append_case_event(
        case_id=case_id,
        stage=stage_label,
        actor_role=proposed_by or "ceo",
        agent_id=agent_id,
        event_type="task_proposed",
        title=f"AI CEO 建议派发给【{agent_name}】（待董事长批准执行）",
        content=f"任务指令：{task['instruction']}" + (f"\n安排理由：{reason}" if reason else ""),
        payload={"task_id": task_id, "agent_id": agent_id},
    )
    return True, "已生成待审批任务（待董事长批准后执行）", task


def cancel_case_task(case_id: str, task_id: str, reason: str = "", actor: str = "chairman") -> tuple[bool, str]:
    """董事长驳回取消待批准任务（不执行）。"""
    c = get_case_detail(case_id)
    if not c:
        return False, "跟单不存在"
    tasks = list(c.get("tasks") or [])
    target = next((t for t in tasks if t.get("id") == task_id), None)
    if not target:
        return False, "任务不存在"
    if target.get("status") not in ("pending_approval", "pending_review"):
        return False, f"当前任务状态（{target.get('status')}）不可取消"
    target["status"] = "cancelled"
    target["cancel_reason"] = (reason or "").strip()
    target["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    update_case_fields(case_id, {"tasks": tasks})
    append_case_event(
        case_id=case_id,
        stage=target.get("stage") or "",
        actor_role=actor or "chairman",
        agent_id=target.get("agent_id") or "",
        event_type="task_cancelled",
        title=f"董事长驳回取消【{target.get('agent_name')}】待执行任务",
        content=reason or "董事长决定暂不执行此任务。",
    )
    return True, "已驳回并取消该待执行任务"


def update_case_stage_by_actor(
    case_id: str,
    new_stage: str,
    actor_role: str = "chairman",
    reason: str = "",
) -> tuple[bool, str, Optional[dict[str, Any]]]:
    """修改订单类 Case 的阶段（售前/发货/售后）；专项事务无阶段自动拦截。"""
    c = get_case_detail(case_id)
    if not c:
        return False, f"跟单 {case_id} 不存在", None
    if c.get("case_type") == "ops":
        return False, "专项事务没有阶段，无需切换阶段", c
    if c.get("status") == "closed":
        return False, "该单已归档，请先恢复后再修改阶段", c
    norm = normalize_order_stage(new_stage)
    old_stage = c.get("stage") or "presale"
    old_lbl = ORDER_STAGE_LABELS.get(old_stage, old_stage)
    new_lbl = ORDER_STAGE_LABELS.get(norm, norm)
    updated = update_case_fields(case_id, {"stage": norm})
    actor_cn = "AI CEO" if actor_role == "ceo" else "董事长"
    append_case_event(
        case_id=case_id,
        stage=new_lbl,
        actor_role=actor_role or "chairman",
        event_type="stage_change",
        title=f"{actor_cn}切换阶段：{old_lbl} → {new_lbl}",
        content=reason or "",
    )
    return True, f"已将 {case_id} 阶段更新为「{new_lbl}」", updated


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


def close_case_strict(case_id: str, note: str = "", force: bool = True, actor: str = "chairman", action: str = "archive") -> tuple[bool, str]:
    """关闭/归档 Case：仅需董事长（管理员）同意即可，无需财务确认或跟单确认（由路由层校验管理员权限）。

    - 必填关闭/归档原因（note），记录进时间轴供事后复查；
    - 关闭与归档均将 status 置为 closed（归入「已归档（已关闭归档）」列表），并推进到最终节点；
    - action 仅用于区分时间轴标题（close=关闭 / archive=归档）。
    """
    c = get_case_detail(case_id)
    if not c:
        return False, "跟单不存在"
    if c.get("status") == "closed":
        return True, "该单已关闭归档"
    if c.get("status") == "pending_review":
        return False, "该记录尚在待转区，请先同意转入正式区（或删除），无需关闭归档"

    reason = (note or "").strip()
    if not reason:
        return False, "原因/备注不能为空，请说明关闭或归档原因"

    tasks = c.get("tasks") or []
    unaccepted_cnt = sum(1 for t in tasks if t.get("status") not in ("accepted", "cancelled"))
    stages = c.get("stages") or []
    final_stage = stages[-1]["id"] if stages else ""
    final_label = stages[-1]["label"] if stages else "专项归档"

    is_close = str(action or "archive").lower() == "close"
    update_case_fields(case_id, {"status": "closed", "stage": final_stage})

    ref_notes = []
    if unaccepted_cnt:
        ref_notes.append(f"{unaccepted_cnt} 个任务未验收")
    if c.get("case_type") in ("order", "rma"):
        if int(c.get("tracker_confirmed") or 0) != 1:
            ref_notes.append("跟单未确认")
        if int(c.get("finance_confirmed") or 0) != 1:
            ref_notes.append("财务未确认")
    ref_txt = f"\n（关单时参考状态：{'；'.join(ref_notes)}）" if ref_notes else ""

    append_case_event(
        case_id=case_id,
        stage=final_label,
        actor_role="chairman",
        event_type="closed",
        title=("董事长确认关闭" if is_close else "董事长确认归档"),
        content=f"原因/备注：{reason}{ref_txt}",
    )
    return True, ("已关闭并移入「已归档」" if is_close else "已归档并移入「已归档」")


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
