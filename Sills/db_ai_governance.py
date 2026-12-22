"""AI 虚拟组织治理、工单流转、董事长审批与不可篡改审计日志数据层。

包含两张独立治理表（不改动任何现有业务表结构）：
1. uni_ai_work_order: AI 业务工单与版本状态机主表
2. uni_ai_audit_log:  只增不改的操作与打回审计日志表（保留每次提交快照）
"""

from datetime import datetime
import hashlib
import json
import random
import string
from typing import Any, Optional

from Sills.base import get_db_connection

# 7 个标准 AI 虚拟员工档案（写入 uni_emp，3 位 emp_id 符合表约束）
AI_VIRTUAL_EMPLOYEES = [
    ("901", "总裁办", "AI CEO", "AI CEO", "ai_ceo", "全局调度、派单督办、经营简报、打回路由、呈报董事长"),
    ("902", "需求风控部", "需求与风控专员", "AI需求风控", "ai_demand", "拆询价邮件、客户匹配、型号排坑与历史比对"),
    ("903", "寻源采购部", "寻源核价采购员", "AI寻源采购", "ai_buyer", "立创/云汉/圣禾堂现货价量汇报、IC网QQ待询清单"),
    ("904", "商务单证部", "商务报价与单证专员", "AI商务单证", "ai_sales_doc", "多币种报价草稿、PI/CI生成、客户邮件草稿"),
    ("905", "财务风控部", "财务核销专员", "AI财务核销", "ai_finance", "银行水单与客户订单对账、差额预警、采购放行审核"),
    ("906", "履约售后部", "履约物流与售后专员", "AI履约售后", "ai_fulfillment", "采购四步跟催、物流单号跟踪、签收回访与RMA退换货"),
    ("907", "市场营销部", "销售营销专员", "AI销售营销", "ai_marketing", "主动找客户、Prospect筛选、开发信草稿与线索转化"),
]

VALID_STAGES = (
    "marketing",
    "inquiry",
    "sourcing",
    "quote",
    "pi",
    "finance",
    "fulfillment",
    "rma",
)

STAGE_LABELS = {
    "marketing": "销售营销",
    "inquiry": "需求排坑",
    "sourcing": "寻源核价",
    "quote": "商务报价",
    "pi": "订单与PI",
    "finance": "财务核销",
    "fulfillment": "采购物流",
    "rma": "售后退换货",
}

VALID_STATUSES = (
    "working",
    "pending_review",
    "approved",
    "rejected",
    "executed",
    "closed",
)

STATUS_LABELS = {
    "working": "作业中",
    "pending_review": "待董事长审批",
    "approved": "已批准",
    "rejected": "已打回返工",
    "executed": "已执行",
    "closed": "已结案",
}

ACTION_LABELS = {
    "create": "立案创建",
    "submit": "提交呈批",
    "resubmit": "打回后重提",
    "approve": "批准通过",
    "reject": "打回返工",
    "execute": "标记执行",
    "close": "结案归档",
}


def _fmt_dt(val: Any) -> str:
    """统一格式化时间戳为 YYYY-MM-DD HH:MM:SS 字符串。"""
    if val is None:
        return ""
    if isinstance(val, datetime):
        return val.strftime("%Y-%m-%d %H:%M:%S")
    return str(val)[:19].replace("T", " ")


def _gen_work_id() -> str:
    """生成唯一工单号：WO-YYYYMMDD-XXXX。"""
    date_part = datetime.now().strftime("%Y%m%d")
    rand_part = "".join(random.choices(string.ascii_uppercase + string.digits, k=4))
    return f"WO-{date_part}-{rand_part}"


def _dump_json(obj: Any) -> str:
    """安全序列化为 JSON 字符串。"""
    if obj is None:
        return "{}"
    if isinstance(obj, str):
        stripped = obj.strip()
        if not stripped:
            return "{}"
        try:
            json.loads(stripped)
            return stripped
        except Exception:
            return json.dumps({"raw": obj}, ensure_ascii=False)
    return json.dumps(obj, ensure_ascii=False, default=str)


def _parse_json(raw: Any) -> Any:
    """安全解析 JSON 字段。"""
    if not raw:
        return {}
    if isinstance(raw, (dict, list)):
        return raw
    try:
        return json.loads(raw)
    except Exception:
        return {"raw": str(raw)}


def _serialize_work_order(row: Any) -> dict[str, Any]:
    """序列化工单记录为前后端通用字典。"""
    d = dict(row)
    stage = d.get("biz_stage") or "inquiry"
    status = d.get("status") or "working"
    return {
        "work_id": d["work_id"],
        "biz_stage": stage,
        "biz_stage_label": STAGE_LABELS.get(stage, stage),
        "title": d.get("title") or "",
        "ref_type": d.get("ref_type") or "",
        "ref_id": d.get("ref_id") or "",
        "cli_id": d.get("cli_id") or "",
        "cli_name": d.get("cli_name") or "",
        "owner_emp_id": d.get("owner_emp_id") or "",
        "owner_name": d.get("owner_name") or d.get("owner_emp_id") or "",
        "owner_position": d.get("owner_position") or "",
        "created_by": d.get("created_by") or "",
        "priority": int(d.get("priority") or 2),
        "version": int(d.get("version") or 1),
        "status": status,
        "status_label": STATUS_LABELS.get(status, status),
        "summary": d.get("summary") or "",
        "basis_text": d.get("basis_text") or "",
        "payload": _parse_json(d.get("payload_json")),
        "reject_count": int(d.get("reject_count") or 0),
        "last_decision_by": d.get("last_decision_by") or "",
        "last_decision_name": d.get("last_decision_name") or d.get("last_decision_by") or "",
        "last_decision_note": d.get("last_decision_note") or "",
        "created_at": _fmt_dt(d.get("created_at")),
        "updated_at": _fmt_dt(d.get("updated_at")),
    }


def _serialize_audit_log(row: Any) -> dict[str, Any]:
    """序列化审计日志记录。"""
    d = dict(row)
    action = d.get("action") or ""
    return {
        "log_id": d.get("log_id"),
        "work_id": d.get("work_id") or "",
        "version": int(d.get("version") or 1),
        "actor_emp_id": d.get("actor_emp_id") or "",
        "actor_name": d.get("actor_name") or d.get("actor_emp_id") or "",
        "actor_position": d.get("actor_position") or "",
        "action": action,
        "action_label": ACTION_LABELS.get(action, action),
        "from_status": d.get("from_status") or "",
        "to_status": d.get("to_status") or "",
        "comment": d.get("comment") or "",
        "snapshot": _parse_json(d.get("snapshot_json")),
        "created_at": _fmt_dt(d.get("created_at")),
    }


def init_ai_governance_tables() -> None:
    """幂等初始化 uni_ai_work_order、uni_ai_audit_log 表及 901~907 虚拟 AI 员工。"""
    with get_db_connection() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS uni_ai_work_order (
                work_id TEXT PRIMARY KEY,
                biz_stage TEXT NOT NULL,
                title TEXT NOT NULL,
                ref_type TEXT DEFAULT '',
                ref_id TEXT DEFAULT '',
                cli_id TEXT DEFAULT '',
                owner_emp_id TEXT NOT NULL,
                created_by TEXT NOT NULL,
                priority INTEGER NOT NULL DEFAULT 2,
                version INTEGER NOT NULL DEFAULT 1,
                status TEXT NOT NULL DEFAULT 'working',
                summary TEXT DEFAULT '',
                basis_text TEXT DEFAULT '',
                payload_json TEXT NOT NULL DEFAULT '{}',
                reject_count INTEGER NOT NULL DEFAULT 0,
                last_decision_by TEXT DEFAULT '',
                last_decision_note TEXT DEFAULT '',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS uni_ai_audit_log (
                log_id SERIAL PRIMARY KEY,
                work_id TEXT NOT NULL,
                version INTEGER NOT NULL DEFAULT 1,
                actor_emp_id TEXT NOT NULL,
                action TEXT NOT NULL,
                from_status TEXT DEFAULT '',
                to_status TEXT DEFAULT '',
                comment TEXT DEFAULT '',
                snapshot_json TEXT NOT NULL DEFAULT '{}',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (work_id) REFERENCES uni_ai_work_order(work_id) ON DELETE CASCADE
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_ai_wo_status ON uni_ai_work_order(status)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_ai_wo_stage ON uni_ai_work_order(biz_stage)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_ai_wo_owner ON uni_ai_work_order(owner_emp_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_ai_wo_updated ON uni_ai_work_order(updated_at DESC)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_ai_log_work ON uni_ai_audit_log(work_id, log_id DESC)")

        # 幂等写入 901~907 虚拟 AI 员工（仅做身份归属与留痕，不开放弱口令登录）
        hire_date = datetime.now().strftime("%Y-%m-%d")
        for emp_id, dept, pos, name, account, remark in AI_VIRTUAL_EMPLOYEES:
            exists = conn.execute(
                "SELECT 1 FROM uni_emp WHERE emp_id = ? OR account = ?",
                (emp_id, account),
            ).fetchone()
            if not exists:
                locked_pwd = hashlib.md5(f"AI_VIRTUAL_LOCKED_{emp_id}_{account}".encode("utf-8")).hexdigest()
                conn.execute(
                    """
                    INSERT INTO uni_emp (emp_id, department, position, emp_name, contact, account, password, hire_date, rule, remark)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (emp_id, dept, pos, name, "AI-MCP", account, locked_pwd, hire_date, "2", remark),
                )
        conn.commit()


def _insert_audit_log(
    conn: Any,
    work_id: str,
    version: int,
    actor_emp_id: str,
    action: str,
    from_status: str,
    to_status: str,
    comment: str,
    snapshot_json: str,
) -> None:
    """内部辅助：追加一条不可篡改审计日志。"""
    conn.execute(
        """
        INSERT INTO uni_ai_audit_log
            (work_id, version, actor_emp_id, action, from_status, to_status, comment, snapshot_json, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            work_id,
            version,
            actor_emp_id,
            action,
            from_status,
            to_status,
            comment or "",
            snapshot_json or "{}",
            datetime.now(),
        ),
    )


def create_work_order(
    title: str,
    biz_stage: str,
    owner_emp_id: str,
    created_by: str = "901",
    ref_type: str = "",
    ref_id: str = "",
    cli_id: str = "",
    priority: int = 2,
    summary: str = "",
    basis_text: str = "",
    payload: Any = None,
    submit_immediately: bool = False,
    comment: str = "",
) -> tuple[bool, str, Optional[dict[str, Any]]]:
    """创建 AI 业务工单（可选直接提交呈批）。"""
    clean_title = (title or "").strip()
    if not clean_title:
        return False, "工单标题不能为空", None
    if biz_stage not in VALID_STAGES:
        return False, f"无效的业务阶段: {biz_stage}，可选: {', '.join(VALID_STAGES)}", None

    owner = (owner_emp_id or "").strip()
    creator = (created_by or "901").strip()
    if not owner:
        return False, "必须指定责任岗位工号 owner_emp_id", None

    prio = max(1, min(3, int(priority or 2)))
    payload_str = _dump_json(payload)
    initial_status = "pending_review" if submit_immediately else "working"
    now = datetime.now()

    with get_db_connection() as conn:
        work_id = _gen_work_id()
        while conn.execute("SELECT 1 FROM uni_ai_work_order WHERE work_id = ?", (work_id,)).fetchone():
            work_id = _gen_work_id()

        conn.execute(
            """
            INSERT INTO uni_ai_work_order (
                work_id, biz_stage, title, ref_type, ref_id, cli_id,
                owner_emp_id, created_by, priority, version, status,
                summary, basis_text, payload_json, reject_count,
                created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, 0, ?, ?)
            """,
            (
                work_id,
                biz_stage,
                clean_title,
                (ref_type or "").strip(),
                (ref_id or "").strip(),
                (cli_id or "").strip(),
                owner,
                creator,
                prio,
                initial_status,
                (summary or "").strip(),
                (basis_text or "").strip(),
                payload_str,
                now,
                now,
            ),
        )
        _insert_audit_log(
            conn,
            work_id=work_id,
            version=1,
            actor_emp_id=creator,
            action="create",
            from_status="",
            to_status="working",
            comment=comment or f"立案并指派给工号 {owner}",
            snapshot_json=payload_str,
        )
        if submit_immediately:
            _insert_audit_log(
                conn,
                work_id=work_id,
                version=1,
                actor_emp_id=owner,
                action="submit",
                from_status="working",
                to_status="pending_review",
                comment=comment or summary or "提交 v1 呈请董事长审批",
                snapshot_json=payload_str,
            )
        conn.commit()

    detail = get_work_order_detail(work_id)
    return True, f"工单 {work_id} 创建成功", detail


def submit_work_order(
    work_id: str,
    actor_emp_id: str,
    summary: str = "",
    basis_text: str = "",
    payload: Any = None,
    comment: str = "",
) -> tuple[bool, str, Optional[dict[str, Any]]]:
    """将作业中工单提交呈批（working -> pending_review）。"""
    wid = (work_id or "").strip()
    actor = (actor_emp_id or "").strip()
    if not wid or not actor:
        return False, "work_id 与 actor_emp_id 不能为空", None

    with get_db_connection() as conn:
        row = conn.execute("SELECT * FROM uni_ai_work_order WHERE work_id = ?", (wid,)).fetchone()
        if not row:
            return False, f"未找到工单: {wid}", None
        cur = dict(row)
        if cur["status"] != "working":
            return False, f"当前状态为 {cur['status']}，仅 working 状态可直接 submit（被打回请使用 resubmit）", None

        new_summary = summary.strip() if summary else (cur.get("summary") or "")
        new_basis = basis_text.strip() if basis_text else (cur.get("basis_text") or "")
        new_payload_str = _dump_json(payload) if payload is not None else (cur.get("payload_json") or "{}")
        ver = int(cur.get("version") or 1)

        conn.execute(
            """
            UPDATE uni_ai_work_order
            SET status = 'pending_review', summary = ?, basis_text = ?, payload_json = ?, updated_at = ?
            WHERE work_id = ?
            """,
            (new_summary, new_basis, new_payload_str, datetime.now(), wid),
        )
        _insert_audit_log(
            conn,
            work_id=wid,
            version=ver,
            actor_emp_id=actor,
            action="submit",
            from_status="working",
            to_status="pending_review",
            comment=(comment or new_summary or f"提交 v{ver} 呈请审批").strip(),
            snapshot_json=new_payload_str,
        )
        conn.commit()

    return True, f"工单 {wid} 已提交呈批", get_work_order_detail(wid)


def resubmit_work_order(
    work_id: str,
    actor_emp_id: str,
    change_note: str,
    summary: str = "",
    basis_text: str = "",
    payload: Any = None,
) -> tuple[bool, str, Optional[dict[str, Any]]]:
    """被打回工单修订后重新呈批（rejected -> pending_review，版本号 +1，保留历史快照）。"""
    wid = (work_id or "").strip()
    actor = (actor_emp_id or "").strip()
    note = (change_note or "").strip()
    if not wid or not actor:
        return False, "work_id 与 actor_emp_id 不能为空", None
    if not note:
        return False, "重提时必须填写修订差异说明 change_note（说明按打回批示改了什么）", None

    with get_db_connection() as conn:
        row = conn.execute("SELECT * FROM uni_ai_work_order WHERE work_id = ?", (wid,)).fetchone()
        if not row:
            return False, f"未找到工单: {wid}", None
        cur = dict(row)
        if cur["status"] != "rejected":
            return False, f"当前状态为 {cur['status']}，仅 rejected 状态可使用 resubmit", None

        new_ver = int(cur.get("version") or 1) + 1
        new_summary = summary.strip() if summary else (cur.get("summary") or "")
        new_basis = basis_text.strip() if basis_text else (cur.get("basis_text") or "")
        new_payload_str = _dump_json(payload) if payload is not None else (cur.get("payload_json") or "{}")

        conn.execute(
            """
            UPDATE uni_ai_work_order
            SET status = 'pending_review', version = ?, summary = ?, basis_text = ?, payload_json = ?, updated_at = ?
            WHERE work_id = ?
            """,
            (new_ver, new_summary, new_basis, new_payload_str, datetime.now(), wid),
        )
        _insert_audit_log(
            conn,
            work_id=wid,
            version=new_ver,
            actor_emp_id=actor,
            action="resubmit",
            from_status="rejected",
            to_status="pending_review",
            comment=note,
            snapshot_json=new_payload_str,
        )
        conn.commit()

    return True, f"工单 {wid} 已修订重提为 v{new_ver}", get_work_order_detail(wid)


def approve_work_order(
    work_id: str,
    actor_emp_id: str = "000",
    note: str = "",
) -> tuple[bool, str, Optional[dict[str, Any]]]:
    """董事长批准工单（pending_review -> approved）。"""
    wid = (work_id or "").strip()
    actor = (actor_emp_id or "000").strip()
    if not wid:
        return False, "work_id 不能为空", None

    with get_db_connection() as conn:
        row = conn.execute("SELECT * FROM uni_ai_work_order WHERE work_id = ?", (wid,)).fetchone()
        if not row:
            return False, f"未找到工单: {wid}", None
        cur = dict(row)
        if cur["status"] != "pending_review":
            return False, f"当前状态为 {cur['status']}，仅 pending_review 状态可批准", None

        ver = int(cur.get("version") or 1)
        clean_note = (note or "批准通过").strip()
        conn.execute(
            """
            UPDATE uni_ai_work_order
            SET status = 'approved', last_decision_by = ?, last_decision_note = ?, updated_at = ?
            WHERE work_id = ?
            """,
            (actor, clean_note, datetime.now(), wid),
        )
        _insert_audit_log(
            conn,
            work_id=wid,
            version=ver,
            actor_emp_id=actor,
            action="approve",
            from_status="pending_review",
            to_status="approved",
            comment=clean_note,
            snapshot_json=cur.get("payload_json") or "{}",
        )
        conn.commit()

    return True, f"工单 {wid} 已批准通过", get_work_order_detail(wid)


def reject_work_order(
    work_id: str,
    reason: str,
    actor_emp_id: str = "000",
) -> tuple[bool, str, Optional[dict[str, Any]]]:
    """打回工单返工（pending_review/approved -> rejected，必填打回批示，累计打回次数 +1）。"""
    wid = (work_id or "").strip()
    clean_reason = (reason or "").strip()
    actor = (actor_emp_id or "000").strip()
    if not wid:
        return False, "work_id 不能为空", None
    if not clean_reason:
        return False, "打回工单必须填写打回原因/批示", None

    with get_db_connection() as conn:
        row = conn.execute("SELECT * FROM uni_ai_work_order WHERE work_id = ?", (wid,)).fetchone()
        if not row:
            return False, f"未找到工单: {wid}", None
        cur = dict(row)
        if cur["status"] not in ("pending_review", "approved"):
            return False, f"当前状态为 {cur['status']}，无法打回", None

        ver = int(cur.get("version") or 1)
        new_reject_count = int(cur.get("reject_count") or 0) + 1
        conn.execute(
            """
            UPDATE uni_ai_work_order
            SET status = 'rejected', reject_count = ?, last_decision_by = ?, last_decision_note = ?, updated_at = ?
            WHERE work_id = ?
            """,
            (new_reject_count, actor, clean_reason, datetime.now(), wid),
        )
        _insert_audit_log(
            conn,
            work_id=wid,
            version=ver,
            actor_emp_id=actor,
            action="reject",
            from_status=cur["status"],
            to_status="rejected",
            comment=clean_reason,
            snapshot_json=cur.get("payload_json") or "{}",
        )
        conn.commit()

    return True, f"工单 {wid} 已打回给工号 {cur['owner_emp_id']} 返工", get_work_order_detail(wid)


def mark_work_order_executed(
    work_id: str,
    actor_emp_id: str,
    note: str = "",
    close: bool = False,
) -> tuple[bool, str, Optional[dict[str, Any]]]:
    """标记已批准工单为已执行（executed）或直接结案（closed）。"""
    wid = (work_id or "").strip()
    actor = (actor_emp_id or "901").strip()
    if not wid:
        return False, "work_id 不能为空", None

    with get_db_connection() as conn:
        row = conn.execute("SELECT * FROM uni_ai_work_order WHERE work_id = ?", (wid,)).fetchone()
        if not row:
            return False, f"未找到工单: {wid}", None
        cur = dict(row)
        if cur["status"] not in ("approved", "executed"):
            return False, f"当前状态为 {cur['status']}，需先批准后再标记执行或结案", None

        target_status = "closed" if close else "executed"
        action = "close" if close else "execute"
        ver = int(cur.get("version") or 1)
        clean_note = (note or ("已结案归档" if close else "已按批示执行完毕")).strip()

        conn.execute(
            "UPDATE uni_ai_work_order SET status = ?, updated_at = ? WHERE work_id = ?",
            (target_status, datetime.now(), wid),
        )
        _insert_audit_log(
            conn,
            work_id=wid,
            version=ver,
            actor_emp_id=actor,
            action=action,
            from_status=cur["status"],
            to_status=target_status,
            comment=clean_note,
            snapshot_json=cur.get("payload_json") or "{}",
        )
        conn.commit()

    return True, f"工单 {wid} 状态已更新为 {target_status}", get_work_order_detail(wid)


def get_work_order_list(
    page: int = 1,
    page_size: int = 20,
    status: str = "",
    biz_stage: str = "",
    owner_emp_id: str = "",
    cli_id: str = "",
    search_kw: str = "",
) -> tuple[list[dict[str, Any]], int]:
    """分页查询 AI 业务工单列表。"""
    p = max(1, int(page or 1))
    ps = max(1, min(100, int(page_size or 20)))
    offset = (p - 1) * ps

    where_clauses = ["w.work_id <> ?"]
    params: list[Any] = [MCP_AUDIT_ANCHOR_WORK_ID]

    if status and status in VALID_STATUSES:
        where_clauses.append("w.status = ?")
        params.append(status)
    if biz_stage and biz_stage in VALID_STAGES:
        where_clauses.append("w.biz_stage = ?")
        params.append(biz_stage)
    if owner_emp_id:
        where_clauses.append("w.owner_emp_id = ?")
        params.append(owner_emp_id.strip())
    if cli_id:
        where_clauses.append("w.cli_id = ?")
        params.append(cli_id.strip())
    if search_kw:
        kw = f"%{search_kw.strip()}%"
        where_clauses.append("(w.work_id LIKE ? OR w.title LIKE ? OR w.summary LIKE ? OR w.ref_id LIKE ? OR COALESCE(c.cli_name, '') LIKE ?)")
        params.extend([kw, kw, kw, kw, kw])

    where_sql = " AND ".join(where_clauses)
    base_from = """
        FROM uni_ai_work_order w
        LEFT JOIN uni_emp e ON w.owner_emp_id = e.emp_id
        LEFT JOIN uni_emp d ON w.last_decision_by = d.emp_id
        LEFT JOIN uni_cli c ON w.cli_id = c.cli_id
    """

    with get_db_connection() as conn:
        total = conn.execute(f"SELECT COUNT(*) {base_from} WHERE {where_sql}", params).fetchone()[0]
        rows = conn.execute(
            f"""
            SELECT w.*,
                   e.emp_name AS owner_name,
                   e.position AS owner_position,
                   d.emp_name AS last_decision_name,
                   c.cli_name AS cli_name
            {base_from}
            WHERE {where_sql}
            ORDER BY
                CASE w.status
                    WHEN 'pending_review' THEN 0
                    WHEN 'rejected' THEN 1
                    WHEN 'approved' THEN 2
                    WHEN 'working' THEN 3
                    WHEN 'executed' THEN 4
                    ELSE 5
                END,
                w.priority ASC,
                w.updated_at DESC
            LIMIT ? OFFSET ?
            """,
            params + [ps, offset],
        ).fetchall()

    return [_serialize_work_order(r) for r in rows], int(total or 0)


def get_work_order_detail(work_id: str) -> Optional[dict[str, Any]]:
    """查询单个工单完整详情（含按时间倒序的完整不可篡改审计日志）。"""
    wid = (work_id or "").strip()
    if not wid:
        return None

    with get_db_connection() as conn:
        row = conn.execute(
            """
            SELECT w.*,
                   e.emp_name AS owner_name,
                   e.position AS owner_position,
                   d.emp_name AS last_decision_name,
                   c.cli_name AS cli_name
            FROM uni_ai_work_order w
            LEFT JOIN uni_emp e ON w.owner_emp_id = e.emp_id
            LEFT JOIN uni_emp d ON w.last_decision_by = d.emp_id
            LEFT JOIN uni_cli c ON w.cli_id = c.cli_id
            WHERE w.work_id = ?
            """,
            (wid,),
        ).fetchone()
        if not row:
            return None

        log_rows = conn.execute(
            """
            SELECT l.*,
                   e.emp_name AS actor_name,
                   e.position AS actor_position
            FROM uni_ai_audit_log l
            LEFT JOIN uni_emp e ON l.actor_emp_id = e.emp_id
            WHERE l.work_id = ?
            ORDER BY l.log_id DESC
            """,
            (wid,),
        ).fetchall()

    order_dict = _serialize_work_order(row)
    order_dict["audit_logs"] = [_serialize_audit_log(lr) for lr in log_rows]
    return order_dict


def get_work_order_stats() -> dict[str, int]:
    """获取各状态工单数量统计（用于董事长审批台顶部卡片与侧边栏角标）。"""
    stats = {s: 0 for s in VALID_STATUSES}
    stats["total"] = 0
    stats["high_reject_count"] = 0

    with get_db_connection() as conn:
        rows = conn.execute(
            "SELECT status, COUNT(*) AS cnt FROM uni_ai_work_order WHERE work_id <> ? GROUP BY status",
            (MCP_AUDIT_ANCHOR_WORK_ID,),
        ).fetchall()
        for r in rows:
            st = r["status"]
            cnt = int(r["cnt"] or 0)
            if st in stats:
                stats[st] = cnt
            stats["total"] += cnt

        high_rej = conn.execute(
            "SELECT COUNT(*) FROM uni_ai_work_order WHERE work_id <> ? AND reject_count >= 2 AND status NOT IN ('executed', 'closed')",
            (MCP_AUDIT_ANCHOR_WORK_ID,),
        ).fetchone()[0]
        stats["high_reject_count"] = int(high_rej or 0)

    return stats


def get_audit_logs(
    work_id: str = "",
    actor_emp_id: str = "",
    action: str = "",
    page: int = 1,
    page_size: int = 50,
) -> tuple[list[dict[str, Any]], int]:
    """分页查询操作与打回审计日志。"""
    p = max(1, int(page or 1))
    ps = max(1, min(100, int(page_size or 50)))
    offset = (p - 1) * ps

    where_clauses = ["1=1"]
    params: list[Any] = []
    if work_id:
        where_clauses.append("l.work_id = ?")
        params.append(work_id.strip())
    if actor_emp_id:
        where_clauses.append("l.actor_emp_id = ?")
        params.append(actor_emp_id.strip())
    if action:
        where_clauses.append("l.action = ?")
        params.append(action.strip())

    where_sql = " AND ".join(where_clauses)
    with get_db_connection() as conn:
        total = conn.execute(f"SELECT COUNT(*) FROM uni_ai_audit_log l WHERE {where_sql}", params).fetchone()[0]
        rows = conn.execute(
            f"""
            SELECT l.*,
                   e.emp_name AS actor_name,
                   e.position AS actor_position
            FROM uni_ai_audit_log l
            LEFT JOIN uni_emp e ON l.actor_emp_id = e.emp_id
            WHERE {where_sql}
            ORDER BY l.log_id DESC
            LIMIT ? OFFSET ?
            """,
            params + [ps, offset],
        ).fetchall()

    return [_serialize_audit_log(r) for r in rows], int(total or 0)


# ============ MCP 写操作全量审计留痕（零改表，外键锚点） ============

MCP_AUDIT_ANCHOR_WORK_ID = "WO-MCP-AUDIT-SYS"


def _ensure_mcp_audit_anchor(conn: Any) -> None:
    """确保系统审计锚点工单存在（满足 uni_ai_audit_log 外键约束，不进入审批台列表/统计）。"""
    exists = conn.execute(
        "SELECT 1 FROM uni_ai_work_order WHERE work_id = ?",
        (MCP_AUDIT_ANCHOR_WORK_ID,),
    ).fetchone()
    if exists:
        return
    now = datetime.now()
    conn.execute(
        """
        INSERT INTO uni_ai_work_order (
            work_id, title, biz_stage, status, version,
            owner_emp_id, created_by, ref_type, ref_id, cli_id,
            priority, summary, basis_text, payload_json,
            reject_count, last_decision_by, last_decision_note, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            MCP_AUDIT_ANCHOR_WORK_ID,
            "MCP 受控写操作审计锚点（系统内置）",
            "system_audit",
            "closed",
            1,
            "901",
            "901",
            "mcp",
            "system",
            "",
            3,
            "用于承接 MCP 业务写操作全量审计日志，不计入董事长审批台工单列表与统计。",
            "",
            "{}",
            0,
            "",
            "",
            now,
            now,
        ),
    )


def record_mcp_audit_log(
    actor_emp_id: str,
    tool_name: str,
    target_id: str = "",
    payload: Any = None,
    comment: str = "",
) -> bool:
    """将 MCP 受控写操作自动写入 uni_ai_audit_log（全量留痕）。"""
    actor = (actor_emp_id or "901").strip() or "901"
    action = f"mcp:{(tool_name or 'unknown').strip()}"
    snapshot = {
        "tool": tool_name,
        "target_id": str(target_id or ""),
        "payload": payload,
    }
    try:
        with get_db_connection() as conn:
            _ensure_mcp_audit_anchor(conn)
            _insert_audit_log(
                conn,
                work_id=MCP_AUDIT_ANCHOR_WORK_ID,
                version=1,
                actor_emp_id=actor,
                action=action,
                from_status="",
                to_status="recorded",
                comment=(comment or f"{action} target={target_id}").strip(),
                snapshot_json=_dump_json(snapshot),
            )
            conn.commit()
        return True
    except Exception as e:
        print(f"[MCP Audit] 写入审计日志失败 ({action}): {e}")
        return False

