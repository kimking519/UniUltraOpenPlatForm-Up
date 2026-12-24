"""公司业务宪章与 0~7 岗位动态能力边界数据层（uni_biz_capability）。

设计理念：
1. 将公司围绕「高质量履行订单」的 0~7 八大岗位职责、未做到能力缺口及严禁越界规则数据化；
2. 董事长可随时在界面动态增删改或启停任意能力项；
3. build_role_boundary_prompt(dept_code) 实时把该岗位当前有效职责与业务边界注入 AI 员工系统提示词。
"""

from __future__ import annotations

import json
import random
import string
from datetime import datetime
from typing import Any, Optional

from Sills.base import get_db_connection

DEPARTMENTS: list[dict[str, str]] = [
    {"code": "0_ceo", "name": "0. CEO", "boundary": "负责全局效率汇总、卡点督办简报；不替代董事长做最终裁决、不直接修改业务单据或外发邮件。"},
    {"code": "1_marketing", "name": "1. 营销", "boundary": "只负责客源收集、1:1定制开发信草稿、社媒维护与客户动态收集；严禁报价定价、严禁碰财务流水与订单。"},
    {"code": "2_sales", "name": "2. 销售", "boundary": "负责邮件/社媒接询价、元器件属性与风险分析、定价报价草稿、还盘、下单与PI；严禁绕过财务核验、严禁直接外发邮件或关闭订单。"},
    {"code": "3_warehouse", "name": "3. 仓库管理", "boundary": "负责打包耗材、入库质检拍照、打包、叫物流提供CI、起草物流+CI邮件草稿；严禁修改报价/订单金额与收付款。"},
    {"code": "4_procurement", "name": "4. 采购", "boundary": "负责供应商合同/登记/评估/资质核查、公私域询价选优、订单转采购、XT结汇登记；严禁修改客户报价或越权付款。"},
    {"code": "5_finance", "name": "5. 财务", "boundary": "负责收付款核对、毛利率(<5%红灯)与银行流水一致性核验、总财务状况表、审计资料与通过MCP提交财务确认；只算账汇报，最终放行由董事长拍板。"},
    {"code": "6_tracker", "name": "6. 跟单员", "boundary": "负责8项全链路自动体检、跟进发货至下月底客户使用、协调退货RMA与通过MCP提交跟单确认；不可替代财务确认或擅自关闭订单。"},
    {"code": "7_dev", "name": "7. 系统开发", "boundary": "负责承接各岗位标记为「待建设(gap)」的新业务需求与系统演进清单，不介入日常客户订单操作。"},
]

DEPT_MAP = {d["code"]: d for d in DEPARTMENTS}

# 首次启动预置的公司完整业务能力清单（严格对应董事长梳理的 0~7 岗位业务及待补齐缺口）
DEFAULT_CAPABILITIES: list[tuple[str, str, str, str, str, str, list[str], int]] = [
    # (cap_id, dept_code, title, description, status, trigger_mode, linked_mcp_tools, sort_order)
    ("CAP-001", "0_ceo", "全局订单效率与卡点简报", "定时汇总全公司活跃跟单、待董事长验收任务、财务红灯与跟单体检异常，生成晨报/晚报。", "active", "timer", ["case_list", "case_tracker_audit"], 10),
    ("CAP-101", "1_marketing", "收集客户信息与社媒档案", "收集潜在客户公司名、邮箱与社媒联系方式并录入客户/线索库。", "active", "manual", ["prospect_list", "customer_list", "contact_list"], 10),
    ("CAP-102", "1_marketing", "定制开发邮件与定期维护邮件", "结合客户背景起草定制开发信与定期维护邮件草稿（存草稿箱待董事长审阅）。", "active", "timer", ["mail_draft_create", "email_template_list", "customer_list"], 20),
    ("CAP-103", "1_marketing", "1:1 个性化开发/维护邮件发送", "【目前未做到·待建设】按单个客户近期业务与行业画像实现 1:1 高度个性化触达。", "gap", "timer", ["mail_draft_create", "customer_list"], 30),
    ("CAP-104", "1_marketing", "定期收集客户最新动态变化", "【目前未做到·待建设】定时跟踪重点客户官网/新闻/采购动态变化并汇总提示。", "gap", "timer", ["customer_list", "todo_create"], 40),
    ("CAP-201", "2_sales", "邮件与社媒多渠道接收元器件询价", "通过邮件巡查与董事长社媒投喂（微信/WhatsApp/Kakao）统一立项跟单。", "active", "event", ["mail_list", "mail_detail", "case_create_from_intake"], 10),
    ("CAP-202", "2_sales", "元器件属性、历史报价与进货注意点分析", "分析是否常规料、后缀/标签/DC风险、1年内历史报价及立创/云汉/圣禾堂国内现货推荐价。", "active", "event", ["offer_list", "platform_price_check"], 20),
    ("CAP-203", "2_sales", "报价录入、BOM单报价与外语报价邮件/社媒话术", "系统录入 uni_offer，生成 BOM/报价单、套用真实签名与历史称呼起草外语报价邮件或社媒报价。", "active", "event", ["offer_create", "offer_update", "mail_draft_create", "case_generate_quote_doc"], 30),
    ("CAP-204", "2_sales", "客户还盘应对、下单转订单与发 PI", "处理邮件/社媒还盘草稿，客户下单后协助转客户订单、生成 PI 单据与客户资质评审。", "active", "event", ["customer_order_list", "case_generate_pi_ci", "mail_draft_create"], 40),
    ("CAP-301", "3_warehouse", "入库检验留存产品照与打包照", "货物入库核对型号/数量/DC/标签，登记产品照与打包照记录。", "manual", "event", ["case_append_event", "buy_list"], 10),
    ("CAP-302", "3_warehouse", "打包耗材管理、叫物流与发物流+CI邮件", "管理打包材料，生成 CI 给物流取货，并起草物流单号+CI 邮件草稿发给客户。", "active", "event", ["case_generate_pi_ci", "mail_draft_create", "case_append_event"], 20),
    ("CAP-401", "4_procurement", "公网三平台（立创/云汉/圣禾堂）国内现货比价", "并发查询三平台国内现货库存、批号 DC 与内地含税 RMB 阶梯价并给出最优推荐。", "active", "event", ["platform_price_check"], 10),
    ("CAP-402", "4_procurement", "客户订单转采购单与最优货源评估", "结合交期短、价格低、渠道可靠评估货源，协助订单转采购单与已采购供应商预警。", "active", "event", ["customer_order_list", "buy_list", "vendor_list"], 20),
    ("CAP-403", "4_procurement", "私域询价（IC网/华强网）与供应商资质查验", "整理私域询价清单，结合企查查与 iczhenxin.com 核查供应商资质、登记合同与资料。", "manual", "manual", ["vendor_list", "case_append_event"], 30),
    ("CAP-404", "4_procurement", "XT 平台结汇到国内账户登记", "记录并核对香港收款经 XT 平台结汇至国内公司采购账户的进度与汇率。", "manual", "event", ["exchange_rates_get", "case_append_event"], 40),
    ("CAP-501", "5_finance", "毛利率(<5%红灯)与订单/银行流水一致性核验", "核对关联报价与订单毛利率（<5%自动红灯预警）及银行水单收付款金额一致性，并通过 MCP 提交财务确认。", "active", "event", ["offer_list", "customer_order_list", "buy_list", "exchange_rates_get", "bank_transaction_list", "bank_ledger_summary", "case_finance_check", "case_finance_confirm"], 10),
    ("CAP-502", "5_finance", "收客户打款、国内供应商打款与客户退款核销", "核对香港公司收款/退款与中国公司采购打款流水，准备审计资料。", "active", "event", ["bank_transaction_list", "bank_ledger_summary", "bank_unmatched_list"], 20),
    ("CAP-503", "5_finance", "多账户总财务状况表（XT/支付宝/招商银行）", "【待深化】汇总 XT 余额、支付宝、招商银行等全账户资金与经营利润总表。", "gap", "timer", ["bank_ledger_summary", "bank_transaction_list"], 30),
    ("CAP-504", "5_finance", "当月财务目标、国外打款、双主体维系费/耗材/贷款/社保", "【目前未做到·待建设】管理月度财务目标、国外供应商打款、香港/国内公司维系费、耗材、贷款与员工社保。", "gap", "manual", ["todo_create"], 40),
    ("CAP-601", "6_tracker", "跟单 8 项全链路自动体检", "定时巡检：询价中积压、已转未入订单、未完结缺采购、流水金额不一致、采购未发货、客户字段缺失等并呈报。", "active", "timer", ["offer_list", "customer_order_list", "buy_list", "bank_ledger_summary", "customer_list", "case_tracker_audit"], 10),
    ("CAP-602", "6_tracker", "发货至下月底使用跟进与 MCP 标准验收确认", "跟踪发货后至下个月底客户使用情况，无异常则通过 MCP 提交跟单确认无误（满足关单门禁）。", "active", "timer", ["case_tracker_audit", "case_tracker_confirm"], 20),
    ("CAP-603", "6_tracker", "退货 RMA 全闭环协调", "客户反馈→供应商协商→客户退回→我方收货→退供应商拿款→香港公司退款客户（财务核验）。", "active", "event", ["case_append_event", "mail_draft_create"], 30),
    ("CAP-701", "7_dev", "承接各岗位能力缺口(gap)与系统迭代需求", "汇总公司业务宪章中标记为待建设的功能缺口，排期迭代系统能力。", "active", "manual", ["todo_list", "todo_create"], 10),
]


def _fmt_dt(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, datetime):
        return val.strftime("%Y-%m-%d %H:%M:%S")
    return str(val)[:19].replace("T", " ")


def _gen_cap_id() -> str:
    rand = "".join(random.choices(string.ascii_uppercase + string.digits, k=5))
    return f"CAP-{rand}"


def ensure_biz_capability_tables() -> None:
    """确保 uni_biz_capability 表与索引存在。"""
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                CREATE TABLE IF NOT EXISTS uni_biz_capability (
                    cap_id TEXT PRIMARY KEY,
                    dept_code TEXT NOT NULL,
                    dept_name TEXT NOT NULL,
                    title TEXT NOT NULL,
                    description TEXT DEFAULT '',
                    boundary_note TEXT DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'active',
                    trigger_mode TEXT NOT NULL DEFAULT 'event',
                    linked_mcp_tools TEXT NOT NULL DEFAULT '[]',
                    sort_order INTEGER NOT NULL DEFAULT 100,
                    is_builtin INTEGER NOT NULL DEFAULT 0,
                    created_at TIMESTAMP DEFAULT NOW(),
                    updated_at TIMESTAMP DEFAULT NOW()
                )
            """)
            cur.execute("CREATE INDEX IF NOT EXISTS idx_biz_cap_dept ON uni_biz_capability(dept_code, sort_order)")
        conn.commit()


def seed_default_capabilities() -> None:
    """首次初始化公司 0~7 八大岗位业务能力库（幂等，不覆盖用户后续修改）。"""
    ensure_biz_capability_tables()
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) AS cnt FROM uni_biz_capability")
            row = cur.fetchone()
            cnt = int(row["cnt"] if isinstance(row, dict) else row[0])
            if cnt > 0:
                return
            for cap_id, dept_code, title, desc, status, trigger_mode, mcp_tools, sort_order in DEFAULT_CAPABILITIES:
                dept = DEPT_MAP.get(dept_code, {"name": dept_code, "boundary": ""})
                cur.execute(
                    """
                    INSERT INTO uni_biz_capability
                        (cap_id, dept_code, dept_name, title, description, boundary_note, status, trigger_mode, linked_mcp_tools, sort_order, is_builtin)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 1)
                    ON CONFLICT (cap_id) DO NOTHING
                    """,
                    (
                        cap_id,
                        dept_code,
                        dept["name"],
                        title,
                        desc,
                        dept["boundary"],
                        status,
                        trigger_mode,
                        json.dumps(mcp_tools, ensure_ascii=False),
                        sort_order,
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


def _row_to_dict(row: dict[str, Any]) -> dict[str, Any]:
    d = dict(row)
    try:
        d["linked_mcp_tools"] = json.loads(d.get("linked_mcp_tools") or "[]")
    except Exception:
        d["linked_mcp_tools"] = []
    d["created_at"] = _fmt_dt(d.get("created_at"))
    d["updated_at"] = _fmt_dt(d.get("updated_at"))
    return d


def list_capabilities(dept_code: str = "", status: str = "") -> list[dict[str, Any]]:
    """查询公司业务能力列表，支持按岗位与状态筛选。"""
    where = []
    params: list[Any] = []
    if dept_code:
        where.append("dept_code = %s")
        params.append(dept_code)
    if status:
        where.append("status = %s")
        params.append(status)
    sql = "SELECT * FROM uni_biz_capability"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY dept_code ASC, sort_order ASC, created_at ASC"
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, tuple(params))
            return [_row_to_dict(r) for r in _fetch_dicts(cur)]


def create_capability(
    dept_code: str,
    title: str,
    description: str = "",
    boundary_note: str = "",
    status: str = "active",
    trigger_mode: str = "event",
    linked_mcp_tools: Optional[list[str]] = None,
    sort_order: int = 100,
) -> dict[str, Any]:
    """动态新增一条岗位业务能力。"""
    dept = DEPT_MAP.get(dept_code, {"name": dept_code, "boundary": ""})
    cap_id = _gen_cap_id()
    tools_json = json.dumps(linked_mcp_tools or [], ensure_ascii=False)
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO uni_biz_capability
                    (cap_id, dept_code, dept_name, title, description, boundary_note, status, trigger_mode, linked_mcp_tools, sort_order, is_builtin)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 0)
                RETURNING *
                """,
                (
                    cap_id,
                    dept_code,
                    dept["name"],
                    title.strip(),
                    description.strip(),
                    (boundary_note or dept["boundary"]).strip(),
                    status if status in ("active", "manual", "gap", "disabled") else "active",
                    trigger_mode if trigger_mode in ("event", "timer", "manual") else "event",
                    tools_json,
                    int(sort_order or 100),
                ),
            )
            row = _fetch_one_dict(cur)
        conn.commit()
    return _row_to_dict(row)


def update_capability(cap_id: str, updates: dict[str, Any]) -> Optional[dict[str, Any]]:
    """更新岗位业务能力（名称、说明、边界、状态、关联 MCP 等）。"""
    allowed = ("dept_code", "title", "description", "boundary_note", "status", "trigger_mode", "linked_mcp_tools", "sort_order")
    sets = []
    params: list[Any] = []
    for k in allowed:
        if k not in updates:
            continue
        val = updates[k]
        if k == "dept_code":
            dept = DEPT_MAP.get(str(val), {"name": str(val)})
            sets.append("dept_code = %s")
            params.append(str(val))
            sets.append("dept_name = %s")
            params.append(dept["name"])
            continue
        if k == "linked_mcp_tools":
            val = json.dumps(val if isinstance(val, list) else [], ensure_ascii=False)
        sets.append(f"{k} = %s")
        params.append(val)
    if not sets:
        return None
    sets.append("updated_at = NOW()")
    params.append(cap_id)
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"UPDATE uni_biz_capability SET {', '.join(sets)} WHERE cap_id = %s RETURNING *",
                tuple(params),
            )
            row = _fetch_one_dict(cur)
        conn.commit()
    return _row_to_dict(row) if row else None


def delete_capability(cap_id: str) -> bool:
    """删除一条业务能力项。"""
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM uni_biz_capability WHERE cap_id = %s", (cap_id,))
            deleted = cur.rowcount > 0
        conn.commit()
    return deleted


def build_role_boundary_prompt(dept_code: str) -> str:
    """根据当前数据库中的动态能力库，实时拼装该岗位的职责清单与严禁越界声明。"""
    dept = DEPT_MAP.get(dept_code, {"name": dept_code, "boundary": "严格在董事长授权的 MCP 工具范围内做事，所有判断与最终拍板交由董事长。"})
    caps = list_capabilities(dept_code=dept_code)
    active_caps = [c for c in caps if c.get("status") in ("active", "manual")]
    lines = [
        f"【岗位身份】{dept['name']}（隶属 UniUltra 香港+中国双主体电子元器件贸易公司，北极星目标：高质量履行订单）",
        f"【硬性业务边界】{dept['boundary']}",
        "【最高铁律】你只负责做事、查数、算账、起草与汇报，绝不代替董事长做最终判断、绝不擅自发真实邮件、绝不关闭订单。",
    ]
    if active_caps:
        lines.append("【当前已启用本岗位职责清单】")
        for idx, c in enumerate(active_caps, 1):
            lines.append(f"{idx}. {c['title']}：{c['description']}")
    return "\n".join(lines)
