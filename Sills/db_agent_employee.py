"""AI 员工档案、专属 LLM 绑定、手动分配 MCP 权限、Timer 定时配置与打卡日志数据层。

操作两张独立表：
1. uni_agent_employee: 每个 AI 员工的岗位、专属 llm_account_id、allowed_mcp_tools_json、Timer 策略
2. uni_agent_run_log:  每次定时/手动/派发执行的打卡日志与 MCP 调用审计记录
"""

from __future__ import annotations

import json
import random
import string
from datetime import datetime, timedelta
from typing import Any, Optional

from Sills.base import get_db_connection

# 首次启动预置的 0~7 八大岗位 AI 员工（董事长可在 /agents 页面随时增删、改模型、改 Timer、手动勾选 MCP）
DEFAULT_AGENTS: list[dict[str, Any]] = [
    {
        "agent_id": "AGT-0-CEO",
        "dept_code": "0_ceo",
        "name": "0. CEO · 全局效能汇总官",
        "role_type": "ceo",
        "avatar": "👔",
        "description": "定时汇总全公司活跃跟单、待董事长验收任务、财务红灯与跟单8项体检异常，生成晨报/晚报。",
        "system_prompt": "你是公司 0.CEO 效能汇总官。请通过授权 MCP 查询全盘订单与异常，用简洁中文输出《董事长经营卡点简报》，绝不越权拍板。",
        "allowed_mcp_tools": ["case_list", "case_detail", "case_tracker_audit", "offer_list", "customer_order_list", "bank_ledger_summary", "todo_list", "agent_list", "delegate_to_employee", "request_resource_from_chairman"],
        "timer_enabled": 0,
        "timer_mode": "daily",
        "timer_interval_minutes": 60,
        "timer_daily_times": "09:00,17:30",
        "work_hours": "08:30-21:00",
        "config": {},
    },
    {
        "agent_id": "AGT-1-MKT",
        "dept_code": "1_marketing",
        "name": "1. 营销 · 客源与维护专员",
        "role_type": "marketing",
        "avatar": "📣",
        "description": "整理潜在客户与联系人档案，起草 1:1 定制开发信与定期客户维护邮件草稿（仅存草稿箱）。",
        "system_prompt": "你是 1.营销专员。请通过授权 MCP 查阅客户与线索资料，起草高质量 1:1 开发/维护邮件草稿供董事长审阅。",
        "allowed_mcp_tools": ["prospect_list", "customer_list", "contact_list", "email_template_list", "mail_draft_create", "todo_create"],
        "timer_enabled": 0,
        "timer_mode": "daily",
        "timer_interval_minutes": 120,
        "timer_daily_times": "09:30,15:00",
        "work_hours": "09:00-19:00",
        "config": {},
    },
    {
        "agent_id": "AGT-2-SALES",
        "dept_code": "2_sales",
        "name": "2. 销售 · 巡查/需求与报价员",
        "role_type": "sales",
        "avatar": "💼",
        "description": "负责邮件巡查初筛、社媒/邮件询价型号拆解、1年历史报价与三平台国内现货查价、录入报价与起草外语报价邮件。",
        "system_prompt": "你是 2.销售与需求分析员。只提取当前询价型号，结合历史报价与立创/云汉/圣禾堂国内现货推荐价完成系统录入与报价草稿，呈报董事长验收。",
        "allowed_mcp_tools": [
            "mail_list", "mail_detail", "mail_draft_create", "mail_draft_update",
            "offer_list", "offer_create", "offer_update", "customer_list",
            "customer_order_list", "platform_price_check",
            "case_list", "case_detail", "case_create_from_intake", "case_append_event",
            "case_generate_quote_doc", "case_generate_pi_ci",
        ],
        "timer_enabled": 0,
        "timer_mode": "interval",
        "timer_interval_minutes": 5,
        "timer_daily_times": "",
        "work_hours": "08:30-21:00",
        "config": {"patrol_batch_size": 15},
    },
    {
        "agent_id": "AGT-3-WH",
        "dept_code": "3_warehouse",
        "name": "3. 仓库 · 入库打包与物流员",
        "role_type": "warehouse",
        "avatar": "📦",
        "description": "登记入库检验/产品打包照片与物流单号，生成 CI 单据与发货通知邮件草稿（附 CI）。",
        "system_prompt": "你是 3.仓库管理员。负责核对发货清单、登记照片与物流单号、生成 CI 与物流通知邮件草稿呈报董事长。",
        "allowed_mcp_tools": ["customer_order_list", "customer_order_detail", "buy_list", "case_list", "case_detail", "case_append_event", "case_generate_pi_ci", "mail_draft_create"],
        "timer_enabled": 0,
        "timer_mode": "manual",
        "timer_interval_minutes": 30,
        "timer_daily_times": "",
        "work_hours": "09:00-20:00",
        "config": {},
    },
    {
        "agent_id": "AGT-4-BUY",
        "dept_code": "4_procurement",
        "name": "4. 采购 · 寻源与采购专员",
        "role_type": "buyer",
        "avatar": "🛒",
        "description": "负责公网三平台比价、私域询价清单整理、供应商资质评估、订单转采购单与 XT 结汇记录。",
        "system_prompt": "你是 4.采购专员。按交期短、价格低、渠道可靠原则评估最优货源，整理采购方案与供应商风险提示呈报董事长。",
        "allowed_mcp_tools": ["offer_list", "customer_order_list", "customer_order_detail", "buy_list", "vendor_list", "exchange_rates_get", "platform_price_check", "case_list", "case_detail", "case_append_event"],
        "timer_enabled": 0,
        "timer_mode": "interval",
        "timer_interval_minutes": 15,
        "timer_daily_times": "",
        "work_hours": "08:30-21:00",
        "config": {},
    },
    {
        "agent_id": "AGT-5-FIN",
        "dept_code": "5_finance",
        "name": "5. 财务 · 毛利与流水核验官",
        "role_type": "finance",
        "avatar": "💰",
        "description": "负责核算报价/订单毛利率（<5%自动红灯预警）、核对订单金额与银行收付款流水一致性、通过 MCP 提交财务无误确认。",
        "system_prompt": "你是 5.财务核验官。严格按标准核验毛利率（红线 5%）与银行收付款流水一致性，输出清晰红绿灯报告；全部无误时通过 case_finance_confirm 提交确认，绝不越权关单。",
        "allowed_mcp_tools": [
            "offer_list", "customer_order_list", "customer_order_detail", "buy_list",
            "exchange_rates_get", "bank_transaction_list", "bank_ledger_summary", "bank_unmatched_list",
            "case_list", "case_detail", "case_append_event", "case_finance_check", "case_finance_confirm",
        ],
        "timer_enabled": 0,
        "timer_mode": "interval",
        "timer_interval_minutes": 15,
        "timer_daily_times": "",
        "work_hours": "08:30-21:00",
        "config": {"min_margin_pct": 5.0},
    },
    {
        "agent_id": "AGT-6-TRACK",
        "dept_code": "6_tracker",
        "name": "6. 跟单员 · 8项体检闭环官",
        "role_type": "tracker",
        "avatar": "🔍",
        "description": "定时运行跟单 8 项自动体检（询价中积压、已转未入订单、缺采购、流水差异、未发货、客户缺字段、下月底到期结案、退货RMA）并通过 MCP 提交跟单确认。",
        "system_prompt": "你是 6.跟单员。通过 case_tracker_audit 严格核查 8 项标准清单，如实汇报每项异常；全部达标且无未结售后时通过 case_tracker_confirm 提交确认。",
        "allowed_mcp_tools": [
            "offer_list", "customer_order_list", "customer_order_detail", "buy_list",
            "bank_ledger_summary", "customer_list", "mail_list", "mail_draft_create", "todo_create",
            "case_list", "case_detail", "case_append_event", "case_tracker_audit", "case_tracker_confirm",
        ],
        "timer_enabled": 0,
        "timer_mode": "interval",
        "timer_interval_minutes": 30,
        "timer_daily_times": "",
        "work_hours": "08:30-21:00",
        "config": {"followup_hours": 48},
    },
    {
        "agent_id": "AGT-7-DEV",
        "dept_code": "7_dev",
        "name": "7. 系统开发 · 需求整理员",
        "role_type": "dev",
        "avatar": "🛠️",
        "description": "汇总各岗位提出的待建设能力缺口(gap)与系统改进需求，输出结构化需求规格待办。",
        "system_prompt": "你是 7.系统开发需求整理员。将业务需求整理为清晰的功能规格与待办，呈报董事长确认排期。",
        "allowed_mcp_tools": ["todo_list", "todo_create", "case_list", "case_detail", "case_append_event"],
        "timer_enabled": 0,
        "timer_mode": "manual",
        "timer_interval_minutes": 60,
        "timer_daily_times": "",
        "work_hours": "09:00-21:00",
        "config": {},
    },
]


def _fmt_dt(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, datetime):
        return val.strftime("%Y-%m-%d %H:%M:%S")
    return str(val)[:19].replace("T", " ")


def _gen_agent_id() -> str:
    rand = "".join(random.choices(string.ascii_uppercase + string.digits, k=5))
    return f"AGT-CUSTOM-{rand}"


def ensure_agent_tables() -> None:
    """确保 uni_agent_employee 与 uni_agent_run_log 两张表及索引存在。"""
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                CREATE TABLE IF NOT EXISTS uni_agent_employee (
                    agent_id TEXT PRIMARY KEY,
                    dept_code TEXT NOT NULL DEFAULT '0_ceo',
                    name TEXT NOT NULL,
                    role_type TEXT NOT NULL DEFAULT 'custom',
                    avatar TEXT DEFAULT '🤖',
                    description TEXT DEFAULT '',
                    system_prompt TEXT DEFAULT '',
                    llm_account_id TEXT DEFAULT '',
                    allowed_mcp_tools_json TEXT NOT NULL DEFAULT '[]',
                    is_enabled INTEGER NOT NULL DEFAULT 1,
                    timer_enabled INTEGER NOT NULL DEFAULT 0,
                    timer_mode TEXT NOT NULL DEFAULT 'manual',
                    timer_interval_minutes INTEGER NOT NULL DEFAULT 15,
                    timer_daily_times TEXT DEFAULT '',
                    work_hours TEXT DEFAULT '08:30-21:00',
                    config_json TEXT NOT NULL DEFAULT '{}',
                    last_run_at TIMESTAMP,
                    next_run_at TIMESTAMP,
                    last_run_status TEXT DEFAULT 'idle',
                    last_run_summary TEXT DEFAULT '',
                    total_runs INTEGER NOT NULL DEFAULT 0,
                    is_builtin INTEGER NOT NULL DEFAULT 0,
                    created_at TIMESTAMP DEFAULT NOW(),
                    updated_at TIMESTAMP DEFAULT NOW()
                )
            """)
            cur.execute("""
                CREATE TABLE IF NOT EXISTS uni_agent_run_log (
                    run_id SERIAL PRIMARY KEY,
                    agent_id TEXT NOT NULL REFERENCES uni_agent_employee(agent_id) ON DELETE CASCADE,
                    case_id TEXT DEFAULT '',
                    trigger_type TEXT NOT NULL DEFAULT 'manual',
                    llm_account_name TEXT DEFAULT '',
                    llm_model TEXT DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'success',
                    cases_processed INTEGER NOT NULL DEFAULT 0,
                    mcp_calls_json TEXT NOT NULL DEFAULT '[]',
                    summary TEXT DEFAULT '',
                    detail_json TEXT NOT NULL DEFAULT '{}',
                    latency_ms INTEGER NOT NULL DEFAULT 0,
                    started_at TIMESTAMP DEFAULT NOW(),
                    finished_at TIMESTAMP
                )
            """)
            cur.execute("CREATE INDEX IF NOT EXISTS idx_agent_emp_timer ON uni_agent_employee(is_enabled, timer_enabled, next_run_at)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_agent_log_agent ON uni_agent_run_log(agent_id, run_id DESC)")
        conn.commit()


def calc_next_run_at(agent: dict[str, Any], base_dt: Optional[datetime] = None) -> Optional[datetime]:
    """根据员工 Timer 配置计算下一次计划运行时间。"""
    if not int(agent.get("timer_enabled") or 0):
        return None
    mode = str(agent.get("timer_mode") or "manual").strip().lower()
    now = base_dt or datetime.now()
    if mode == "interval":
        mins = max(1, int(agent.get("timer_interval_minutes") or 15))
        return now + timedelta(minutes=mins)
    if mode == "daily":
        raw_times = str(agent.get("timer_daily_times") or "").strip()
        candidates: list[datetime] = []
        for tok in raw_times.replace("，", ",").split(","):
            tok = tok.strip()
            if ":" not in tok:
                continue
            try:
                hh, mm = [int(x) for x in tok.split(":", 1)]
                dt_today = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
                if dt_today > now + timedelta(seconds=15):
                    candidates.append(dt_today)
                else:
                    candidates.append(dt_today + timedelta(days=1))
            except Exception:
                continue
        return min(candidates) if candidates else (now + timedelta(hours=24))
    return None


def seed_default_agents() -> None:
    """首次初始化 0~7 八大岗位默认 AI 员工（幂等）。"""
    ensure_agent_tables()
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            for item in DEFAULT_AGENTS:
                cur.execute(
                    """
                    INSERT INTO uni_agent_employee
                        (agent_id, dept_code, name, role_type, avatar, description, system_prompt,
                         llm_account_id, allowed_mcp_tools_json, is_enabled, timer_enabled,
                         timer_mode, timer_interval_minutes, timer_daily_times, work_hours,
                         config_json, is_builtin)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 1, %s, %s, %s, %s, %s, %s, 1)
                    ON CONFLICT (agent_id) DO NOTHING
                    """,
                    (
                        item["agent_id"],
                        item["dept_code"],
                        item["name"],
                        item["role_type"],
                        item["avatar"],
                        item["description"],
                        item["system_prompt"],
                        "",
                        json.dumps(item["allowed_mcp_tools"], ensure_ascii=False),
                        item["timer_enabled"],
                        item["timer_mode"],
                        item["timer_interval_minutes"],
                        item["timer_daily_times"],
                        item["work_hours"],
                        json.dumps(item["config"], ensure_ascii=False),
                    ),
                )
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


def _agent_row_to_dict(row: dict[str, Any]) -> dict[str, Any]:
    d = dict(row)
    try:
        d["allowed_mcp_tools"] = json.loads(d.get("allowed_mcp_tools_json") or "[]")
    except Exception:
        d["allowed_mcp_tools"] = []
    try:
        d["config"] = json.loads(d.get("config_json") or "{}")
    except Exception:
        d["config"] = {}
    d["last_run_at"] = _fmt_dt(d.get("last_run_at"))
    d["next_run_at"] = _fmt_dt(d.get("next_run_at"))
    d["created_at"] = _fmt_dt(d.get("created_at"))
    d["updated_at"] = _fmt_dt(d.get("updated_at"))
    return d


def list_agents(enabled_only: bool = False) -> list[dict[str, Any]]:
    sql = "SELECT * FROM uni_agent_employee"
    if enabled_only:
        sql += " WHERE is_enabled = 1"
    sql += " ORDER BY dept_code ASC, is_builtin DESC, created_at ASC"
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(sql)
            return [_agent_row_to_dict(r) for r in _fetch_dicts(cur)]


def get_agent(agent_id: str) -> Optional[dict[str, Any]]:
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM uni_agent_employee WHERE agent_id = %s", (agent_id,))
            row = _fetch_one_dict(cur)
    return _agent_row_to_dict(row) if row else None


def get_agent_by_dept(dept_code: str) -> Optional[dict[str, Any]]:
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT * FROM uni_agent_employee WHERE dept_code = %s AND is_enabled = 1 ORDER BY is_builtin DESC LIMIT 1",
                (dept_code,),
            )
            row = _fetch_one_dict(cur)
    return _agent_row_to_dict(row) if row else None


def create_agent(data: dict[str, Any]) -> dict[str, Any]:
    """新建自定义 AI 员工。"""
    agent_id = _gen_agent_id()
    timer_enabled = 1 if data.get("timer_enabled") else 0
    timer_mode = str(data.get("timer_mode") or "manual").strip().lower()
    interval = max(1, int(data.get("timer_interval_minutes") or 15))
    daily_times = str(data.get("timer_daily_times") or "").strip()
    next_run = calc_next_run_at({
        "timer_enabled": timer_enabled,
        "timer_mode": timer_mode,
        "timer_interval_minutes": interval,
        "timer_daily_times": daily_times,
    })
    tools = data.get("allowed_mcp_tools") if isinstance(data.get("allowed_mcp_tools"), list) else []
    cfg = data.get("config") if isinstance(data.get("config"), dict) else {}
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO uni_agent_employee
                    (agent_id, dept_code, name, role_type, avatar, description, system_prompt,
                     llm_account_id, allowed_mcp_tools_json, is_enabled, timer_enabled,
                     timer_mode, timer_interval_minutes, timer_daily_times, work_hours,
                     config_json, next_run_at, is_builtin)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 0)
                RETURNING *
                """,
                (
                    agent_id,
                    str(data.get("dept_code") or "0_ceo").strip(),
                    str(data.get("name") or "自定义 AI 员工").strip(),
                    str(data.get("role_type") or "custom").strip(),
                    str(data.get("avatar") or "🤖").strip(),
                    str(data.get("description") or "").strip(),
                    str(data.get("system_prompt") or "").strip(),
                    str(data.get("llm_account_id") or "").strip(),
                    json.dumps(tools, ensure_ascii=False),
                    1 if data.get("is_enabled", True) else 0,
                    timer_enabled,
                    timer_mode,
                    interval,
                    daily_times,
                    str(data.get("work_hours") or "08:30-21:00").strip(),
                    json.dumps(cfg, ensure_ascii=False),
                    next_run,
                ),
            )
            row = _fetch_one_dict(cur)
        conn.commit()
    return _agent_row_to_dict(row)


def update_agent(agent_id: str, data: dict[str, Any]) -> Optional[dict[str, Any]]:
    """更新 AI 员工配置（专属 LLM、手动勾选 MCP 工具、Timer 策略、提示词、参数等）。"""
    existing = get_agent(agent_id)
    if not existing:
        return None
    merged = dict(existing)
    sets = []
    params: list[Any] = []
    field_map = {
        "dept_code": "dept_code",
        "name": "name",
        "role_type": "role_type",
        "avatar": "avatar",
        "description": "description",
        "system_prompt": "system_prompt",
        "llm_account_id": "llm_account_id",
        "is_enabled": "is_enabled",
        "timer_enabled": "timer_enabled",
        "timer_mode": "timer_mode",
        "timer_interval_minutes": "timer_interval_minutes",
        "timer_daily_times": "timer_daily_times",
        "work_hours": "work_hours",
    }
    for k, col in field_map.items():
        if k in data:
            val = data[k]
            if k in ("is_enabled", "timer_enabled"):
                val = 1 if val else 0
            elif k == "timer_interval_minutes":
                val = max(1, int(val or 15))
            else:
                val = str(val or "").strip()
            sets.append(f"{col} = %s")
            params.append(val)
            merged[k] = val

    if "allowed_mcp_tools" in data and isinstance(data["allowed_mcp_tools"], list):
        sets.append("allowed_mcp_tools_json = %s")
        params.append(json.dumps(data["allowed_mcp_tools"], ensure_ascii=False))
    if "config" in data and isinstance(data["config"], dict):
        sets.append("config_json = %s")
        params.append(json.dumps(data["config"], ensure_ascii=False))

    # 重算下一次定时运行时间
    if any(k in data for k in ("timer_enabled", "timer_mode", "timer_interval_minutes", "timer_daily_times")):
        next_run = calc_next_run_at(merged)
        sets.append("next_run_at = %s")
        params.append(next_run)

    if not sets:
        return existing
    sets.append("updated_at = NOW()")
    params.append(agent_id)
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"UPDATE uni_agent_employee SET {', '.join(sets)} WHERE agent_id = %s RETURNING *",
                tuple(params),
            )
            row = _fetch_one_dict(cur)
        conn.commit()
    return _agent_row_to_dict(row) if row else None


def delete_agent(agent_id: str) -> tuple[bool, str]:
    """删除自定义 AI 员工（内置 0~7 岗位不可删除，可停用）。"""
    existing = get_agent(agent_id)
    if not existing:
        return False, "员工不存在"
    if int(existing.get("is_builtin") or 0) == 1:
        return False, "系统预置 0~7 核心岗位员工不可删除，您可以将其停用或编辑配置。"
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM uni_agent_employee WHERE agent_id = %s", (agent_id,))
        conn.commit()
    return True, "已删除"


def list_due_agents(now_dt: Optional[datetime] = None) -> list[dict[str, Any]]:
    """查询所有到点且处于启用状态的定时 AI 员工。"""
    now = now_dt or datetime.now()
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT * FROM uni_agent_employee
                WHERE is_enabled = 1
                  AND timer_enabled = 1
                  AND timer_mode IN ('interval', 'daily')
                  AND (next_run_at IS NULL OR next_run_at <= %s)
                ORDER BY next_run_at ASC NULLS FIRST
                """,
                (now,),
            )
            return [_agent_row_to_dict(r) for r in _fetch_dicts(cur)]


def record_agent_run_start(agent_id: str, trigger_type: str = "manual", case_id: str = "") -> int:
    """记录员工开始打卡运行，返回 run_id。"""
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE uni_agent_employee SET last_run_status = 'running', updated_at = NOW() WHERE agent_id = %s",
                (agent_id,),
            )
            cur.execute(
                """
                INSERT INTO uni_agent_run_log (agent_id, case_id, trigger_type, status, started_at)
                VALUES (%s, %s, %s, 'running', NOW())
                RETURNING run_id
                """,
                (agent_id, case_id or "", trigger_type or "manual"),
            )
            row = cur.fetchone()
        conn.commit()
    return int(row["run_id"] if isinstance(row, dict) else row[0])


def record_agent_run_finish(
    run_id: int,
    agent_id: str,
    status: str,
    summary: str,
    llm_account_name: str = "",
    llm_model: str = "",
    cases_processed: int = 0,
    mcp_calls: Optional[list[dict[str, Any]]] = None,
    detail: Optional[dict[str, Any]] = None,
    latency_ms: int = 0,
) -> None:
    """记录员工执行完成并推进下一次 Timer 时间。"""
    agent = get_agent(agent_id)
    next_run = calc_next_run_at(agent) if agent else None
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE uni_agent_run_log
                SET status = %s,
                    summary = %s,
                    llm_account_name = %s,
                    llm_model = %s,
                    cases_processed = %s,
                    mcp_calls_json = %s,
                    detail_json = %s,
                    latency_ms = %s,
                    finished_at = NOW()
                WHERE run_id = %s
                """,
                (
                    status,
                    (summary or "")[:1000],
                    llm_account_name or "",
                    llm_model or "",
                    int(cases_processed or 0),
                    json.dumps(mcp_calls or [], ensure_ascii=False, default=str),
                    json.dumps(detail or {}, ensure_ascii=False, default=str),
                    int(latency_ms or 0),
                    run_id,
                ),
            )
            cur.execute(
                """
                UPDATE uni_agent_employee
                SET last_run_at = NOW(),
                    next_run_at = %s,
                    last_run_status = %s,
                    last_run_summary = %s,
                    total_runs = COALESCE(total_runs, 0) + 1,
                    updated_at = NOW()
                WHERE agent_id = %s
                """,
                (next_run, status, (summary or "")[:300], agent_id),
            )
        conn.commit()


def list_agent_run_logs(agent_id: str = "", limit: int = 30) -> list[dict[str, Any]]:
    """查询 AI 员工打卡与 MCP 调用审计日志。"""
    sql = "SELECT * FROM uni_agent_run_log"
    params: list[Any] = []
    if agent_id:
        sql += " WHERE agent_id = %s"
        params.append(agent_id)
    sql += " ORDER BY run_id DESC LIMIT %s"
    params.append(max(1, min(int(limit or 30), 200)))
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, tuple(params))
            rows = _fetch_dicts(cur)
    out = []
    for r in rows:
        d = dict(r)
        try:
            d["mcp_calls"] = json.loads(d.get("mcp_calls_json") or "[]")
        except Exception:
            d["mcp_calls"] = []
        try:
            d["detail"] = json.loads(d.get("detail_json") or "{}")
        except Exception:
            d["detail"] = {}
        d["started_at"] = _fmt_dt(d.get("started_at"))
        d["finished_at"] = _fmt_dt(d.get("finished_at"))
        out.append(d)
    return out
