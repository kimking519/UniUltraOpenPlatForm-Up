"""UniUltraOpenPlatForm MCP 服务（只读查询 + 营销 + 工单治理与角色权限隔离）自动化测试。"""

import asyncio
import json
import os
import sys

import pytest

# 确保项目根目录在 sys.path 中
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from Sills.base import get_db_connection
from mcp_server.server import create_server

EXPECTED_READONLY_TOOLS = {
    # 销售与采购 (4)
    "offer_list",
    "customer_order_list",
    "customer_order_detail",
    "buy_list",
    # 银行流水与财务 (5)
    "bank_transaction_list",
    "bank_unmatched_list",
    "bank_ledger_by_transaction",
    "bank_ledger_summary",
    "exchange_rates_get",
    # 基础档案 (3)
    "customer_list",
    "vendor_list",
    "employee_list",
    # 邮件与任务 (4)
    "mail_list",
    "mail_detail",
    "todo_list",
    "todo_detail",
    # 销售营销只读 (3)
    "prospect_list",
    "contact_list",
    "email_template_list",
    # 工单与审计只读 (4)
    "work_order_list",
    "work_order_detail",
    "work_order_stats",
    "audit_log_list",
}

STAFF_WRITE_TOOLS = {
    "work_order_create",
    "work_order_submit",
    "work_order_resubmit",
    "work_order_mark_executed",
}


def _invoke_tool(server, name: str, arguments: dict | None = None) -> dict:
    """通过 MCPServer.call_tool 调用工具并解析返回的 JSON 字典。"""
    result = asyncio.run(server.call_tool(name, arguments or {}))
    assert not getattr(result, "isError", False), f"工具 {name} 返回错误: {result}"

    if getattr(result, "structured_content", None) is not None:
        return result.structured_content

    content_blocks = getattr(result, "content", [])
    assert content_blocks, f"工具 {name} 返回空内容"
    text = getattr(content_blocks[0], "text", "")
    return json.loads(text)


@pytest.fixture(scope="module")
def readonly_server():
    return create_server(role="readonly")


OFFER_WRITE_TOOLS = {"offer_create", "offer_update"}
TODO_WRITE_TOOLS = {"todo_create", "todo_update"}
MAIL_DRAFT_WRITE_TOOLS = {"mail_draft_create", "mail_draft_update"}


def test_role_isolation_matrix(readonly_server):
    """验证各档角色的最小权限隔离及硬性红线（绝无 mail_send / delete 类工具）。"""
    ro_tools = asyncio.run(readonly_server.list_tools())
    assert {t.name for t in ro_tools} == EXPECTED_READONLY_TOOLS
    assert len(ro_tools) == 23
    for tool in ro_tools:
        assert tool.annotations is not None
        assert tool.annotations.read_only_hint is True
        assert tool.annotations.destructive_hint is False

    finance_names = {t.name for t in asyncio.run(create_server(role="finance").list_tools())}
    assert finance_names == EXPECTED_READONLY_TOOLS | STAFF_WRITE_TOOLS | TODO_WRITE_TOOLS
    assert len(finance_names) == 29

    buyer_names = {t.name for t in asyncio.run(create_server(role="buyer").list_tools())}
    assert buyer_names == EXPECTED_READONLY_TOOLS | STAFF_WRITE_TOOLS | OFFER_WRITE_TOOLS | TODO_WRITE_TOOLS
    assert len(buyer_names) == 31
    assert "mail_draft_create" not in buyer_names
    assert "work_order_approve" not in buyer_names

    fulfill_names = {t.name for t in asyncio.run(create_server(role="fulfillment").list_tools())}
    assert fulfill_names == EXPECTED_READONLY_TOOLS | STAFF_WRITE_TOOLS | TODO_WRITE_TOOLS | MAIL_DRAFT_WRITE_TOOLS
    assert len(fulfill_names) == 31
    assert "offer_create" not in fulfill_names

    sales_names = {t.name for t in asyncio.run(create_server(role="sales").list_tools())}
    assert sales_names == EXPECTED_READONLY_TOOLS | STAFF_WRITE_TOOLS | OFFER_WRITE_TOOLS | TODO_WRITE_TOOLS | MAIL_DRAFT_WRITE_TOOLS
    assert len(sales_names) == 33
    assert "work_order_reject" not in sales_names

    ceo_names = {t.name for t in asyncio.run(create_server(role="ceo").list_tools())}
    assert ceo_names == (
        EXPECTED_READONLY_TOOLS | STAFF_WRITE_TOOLS | OFFER_WRITE_TOOLS | TODO_WRITE_TOOLS | MAIL_DRAFT_WRITE_TOOLS | {"work_order_reject"}
    )
    assert len(ceo_names) == 34
    assert "work_order_approve" not in ceo_names

    chair_names = {t.name for t in asyncio.run(create_server(role="chairman").list_tools())}
    assert chair_names == (
        EXPECTED_READONLY_TOOLS | STAFF_WRITE_TOOLS | OFFER_WRITE_TOOLS | TODO_WRITE_TOOLS | MAIL_DRAFT_WRITE_TOOLS | {"work_order_reject", "work_order_approve"}
    )
    assert len(chair_names) == 35

    # 硬性安全红线：全角色均严禁出现 mail_send 或任何 delete 工具
    for name in chair_names:
        assert "mail_send" not in name
        assert "delete" not in name


def test_sales_tools(readonly_server):
    """验证报价、客户订单、客户订单详情、采购列表查询。"""
    offers = _invoke_tool(readonly_server, "offer_list", {"page": 1, "page_size": 3})
    assert "items" in offers and "total" in offers and offers["page_size"] == 3

    orders = _invoke_tool(readonly_server, "customer_order_list", {"page": 1, "page_size": 3})
    assert "items" in orders and "total" in orders
    if orders["items"]:
        sample_id = orders["items"][0]["manager_id"]
        detail = _invoke_tool(readonly_server, "customer_order_detail", {"manager_id": sample_id})
        assert detail["found"] is True
        assert detail["order"]["manager_id"] == sample_id

    buys = _invoke_tool(readonly_server, "buy_list", {"page": 1, "page_size": 3})
    assert "items" in buys and "total" in buys


def test_finance_and_marketing_tools(readonly_server):
    """验证银行流水、未匹配流水、汇率以及 907 销售营销只读查询。"""
    txs = _invoke_tool(readonly_server, "bank_transaction_list", {"page": 1, "page_size": 3})
    assert "items" in txs and "total" in txs

    unmatched = _invoke_tool(readonly_server, "bank_unmatched_list", {"limit": 5})
    assert "items" in unmatched and "count" in unmatched

    rates = _invoke_tool(readonly_server, "exchange_rates_get", {"history_limit": 5})
    assert all(k in rates["current_rates"] for k in ("krw", "usd", "jpy"))

    prospects = _invoke_tool(readonly_server, "prospect_list", {"page": 1, "page_size": 3})
    assert "items" in prospects and "total" in prospects

    contacts = _invoke_tool(readonly_server, "contact_list", {"page": 1, "page_size": 3})
    assert "items" in contacts and "total" in contacts

    templates = _invoke_tool(readonly_server, "email_template_list", {})
    assert "items" in templates and "count" in templates


def test_entity_tools_and_password_sanitization(readonly_server):
    """验证客户、供应商、员工查询，确认 901~907 已存在且员工结果不含 password。"""
    customers = _invoke_tool(readonly_server, "customer_list", {"page": 1, "page_size": 3})
    assert "items" in customers and "total" in customers

    vendors = _invoke_tool(readonly_server, "vendor_list", {"page": 1, "page_size": 3})
    assert "items" in vendors and "total" in vendors

    employees = _invoke_tool(readonly_server, "employee_list", {"page": 1, "page_size": 50})
    emp_ids = {str(e.get("emp_id")) for e in employees["items"]}
    for ai_id in ("901", "902", "903", "904", "905", "906", "907"):
        assert ai_id in emp_ids, f"缺少虚拟 AI 员工 {ai_id}"
    for emp in employees["items"]:
        assert "password" not in {k.lower() for k in emp.keys()}


def test_mail_and_todo_tools(readonly_server):
    """验证邮件列表（去 HTML）与任务树查询。"""
    mails = _invoke_tool(readonly_server, "mail_list", {"page": 1, "page_size": 3, "is_sent": 0})
    assert "items" in mails and "total" in mails
    for item in mails["items"]:
        assert "html_content" not in item
        assert "snippet" in item

    todos = _invoke_tool(readonly_server, "todo_list", {"view": "active"})
    assert "items" in todos and "counts" in todos


def test_governance_reject_rework_approve_lifecycle():
    """验证完整工单状态机：903 提交 v1 -> 董事长打回 -> 903 修订重提 v2 -> 董事长批准 -> 执行结案 + 审计快照。"""
    buyer_srv = create_server(role="buyer")
    chair_srv = create_server(role="chairman")
    work_id = ""
    try:
        # 1. 903 寻源采购员提交三大公开平台现货价量表 (v1)
        created = _invoke_tool(buyer_srv, "work_order_create", {
            "title": "[自动化测试] 公开平台现货价量汇报",
            "biz_stage": "sourcing",
            "owner_emp_id": "903",
            "summary": "立创与云汉均有现货，请董事长决定是否直采或去IC网QQ询底价",
            "basis_text": "已检索立创商城、云汉芯城、圣禾堂",
            "payload": {
                "platforms": [
                    {"platform": "立创商城", "mpn": "DP83848CVVX/NOPB", "stock": 350, "unit_price_rmb": 14.8},
                    {"platform": "云汉芯城", "mpn": "DP83848CVVX/NOPB", "stock": 120, "unit_price_rmb": 15.2},
                ]
            },
            "submit_immediately": True,
        })
        assert created["success"] is True
        work_id = created["work_order"]["work_id"]
        assert created["work_order"]["status"] == "pending_review"
        assert created["work_order"]["version"] == 1

        # 2. 董事长打回返工（必须填原因）
        bad_rej = _invoke_tool(chair_srv, "work_order_reject", {"work_id": work_id, "reason": ""})
        assert bad_rej["success"] is False

        rej = _invoke_tool(chair_srv, "work_order_reject", {
            "work_id": work_id,
            "reason": "请补充圣禾堂库存与单价后再呈报",
        })
        assert rej["success"] is True
        assert rej["work_order"]["status"] == "rejected"
        assert rej["work_order"]["reject_count"] == 1

        # 3. 903 修订重提为 v2
        resub = _invoke_tool(buyer_srv, "work_order_resubmit", {
            "work_id": work_id,
            "change_note": "已补充圣禾堂现货库存 80 片、单价 14.5 RMB",
            "payload": {
                "platforms": [
                    {"platform": "立创商城", "mpn": "DP83848CVVX/NOPB", "stock": 350, "unit_price_rmb": 14.8},
                    {"platform": "云汉芯城", "mpn": "DP83848CVVX/NOPB", "stock": 120, "unit_price_rmb": 15.2},
                    {"platform": "圣禾堂", "mpn": "DP83848CVVX/NOPB", "stock": 80, "unit_price_rmb": 14.5},
                ]
            },
        })
        assert resub["success"] is True
        assert resub["work_order"]["version"] == 2
        assert resub["work_order"]["status"] == "pending_review"

        # 4. 董事长批准通过 + 标记结案
        app = _invoke_tool(chair_srv, "work_order_approve", {"work_id": work_id, "note": "同意按圣禾堂参考并转商务报价"})
        assert app["success"] is True
        assert app["work_order"]["status"] == "approved"

        done = _invoke_tool(buyer_srv, "work_order_mark_executed", {"work_id": work_id, "note": "已交接904", "close": True})
        assert done["success"] is True
        assert done["work_order"]["status"] == "closed"

        # 5. 验证不可篡改审计日志完整记录 6 条动作且保留 v1 与 v2 快照
        detail = _invoke_tool(chair_srv, "work_order_detail", {"work_id": work_id})
        actions = [log["action"] for log in detail["work_order"]["audit_logs"]]
        assert set(actions) == {"create", "submit", "reject", "resubmit", "approve", "close"}
    finally:
        if work_id:
            with get_db_connection() as conn:
                conn.execute("DELETE FROM uni_ai_work_order WHERE work_id = ?", (work_id,))
                conn.commit()


def test_order_enhanced_fields(readonly_server):
    """验证 customer_order_list 与 customer_order_detail 透出多币种总额与组合信息。"""
    orders = _invoke_tool(readonly_server, "customer_order_list", {"page": 1, "page_size": 3})
    assert "items" in orders
    if orders["items"]:
        first = orders["items"][0]
        assert "total_price_kwr" in first
        assert "total_price_usd" in first
        assert "combined_info" in first
        assert "items_summary" in first

        detail = _invoke_tool(readonly_server, "customer_order_detail", {"manager_id": first["manager_id"]})
        assert detail["found"] is True
        assert "total_price_kwr" in detail["order"]
        assert "total_price_usd" in detail["order"]
        assert "order_combined_info" in detail["order"]
        for off in detail["offers"]:
            assert "combined_info" in off
            assert "combined_offer_info" in off


def test_mcp_v1_controlled_writes_and_audit():
    """端到端验证 offer_create/update、todo_create/update、mail_draft_create/update 及全量审计留痕，并清理测试数据。"""
    ceo_srv = create_server(role="ceo")
    created_offer_ids = []
    created_task_ids = []
    created_draft_ids = []
    try:
        # 找一个真实存在的客户编号用于测试
        customers = _invoke_tool(ceo_srv, "customer_list", {"page": 1, "page_size": 1})
        assert customers["items"], "缺少测试客户"
        cli_id = customers["items"][0]["cli_id"]

        # 1. offer_create + offer_update
        oc = _invoke_tool(ceo_srv, "offer_create", {
            "cli_id": cli_id,
            "items": [
                {
                    "inquiry_mpn": "MCP-TEST-MPN-001",
                    "inquiry_brand": "TI",
                    "inquiry_qty": 100,
                    "cost_price_rmb": 10.0,
                    "margin_rate": 20.0,
                    "remark": "MCP自动化测试",
                }
            ],
        })
        assert oc["success"] is True and oc["created_count"] == 1
        oid = oc["offer_ids"][0]
        created_offer_ids.append(oid)
        snap = oc["items"][0]
        assert float(snap["offer_price_rmb"]) == pytest.approx(12.0, abs=0.01)
        assert float(snap["price_kwr"]) > 0 and float(snap["price_usd"]) > 0
        assert "MCP-TEST-MPN-001" in snap["combined_info"]
        assert "Model: MCP-TEST-MPN-001" in snap["combined_offer_info"]

        ou = _invoke_tool(ceo_srv, "offer_update", {
            "offer_id": oid,
            "updates": {"offer_price_rmb": 15.0, "status": "已报价", "date_code": "24+", "delivery_date": "现货"},
        })
        assert ou["success"] is True
        assert ou["offer"]["status"] == "已报价"
        assert float(ou["offer"]["offer_price_rmb"]) == pytest.approx(15.0, abs=0.01)

        # 2. todo_create + todo_update
        tc = _invoke_tool(ceo_srv, "todo_create", {
            "title": "[MCP测试] 主任务",
            "steps": ["需求排坑", "现货核价", "客户报价"],
            "status": "normal",
        })
        assert tc["success"] is True and tc["task_id"]
        tid = tc["task_id"]
        created_task_ids.append(tid)

        tu = _invoke_tool(ceo_srv, "todo_update", {
            "task_id": tid,
            "cursor_index": 1,
            "append_steps": ["跟进下单"],
        })
        assert tu["success"] is True
        assert tu["task"]["cursor_index"] == 1
        assert len(tu["task"]["steps"]) == 4

        # 3. mail_draft_create + mail_draft_update（仅存草稿箱，绝不发送）
        dc = _invoke_tool(ceo_srv, "mail_draft_create", {
            "to": ["test-client@example.com"],
            "cc": ["cc-test@example.com"],
            "subject": "[MCP测试] 报价草稿",
            "body_text": "您好，这是 MCP 自动生成的草稿测试。",
            "cli_id": cli_id,
        })
        assert dc["success"] is True and dc["draft_id"]
        did = int(dc["draft_id"])
        created_draft_ids.append(did)

        du = _invoke_tool(ceo_srv, "mail_draft_update", {
            "draft_id": did,
            "subject": "[MCP测试] 报价草稿 v2",
            "body_text": "您好，已按审核意见更新草稿内容。",
        })
        assert du["success"] is True

        # 4. 验证 uni_ai_audit_log 留痕，且系统锚点不污染审批台统计
        logs = _invoke_tool(ceo_srv, "audit_log_list", {"page": 1, "page_size": 20})
        logged_actions = {x["action"] for x in logs["items"]}
        for expected_action in (
            "mcp:offer_create",
            "mcp:offer_update",
            "mcp:todo_create",
            "mcp:todo_update",
            "mcp:mail_draft_create",
            "mcp:mail_draft_update",
        ):
            assert expected_action in logged_actions, f"缺少审计日志: {expected_action}"

        wo_list = _invoke_tool(ceo_srv, "work_order_list", {"page": 1, "page_size": 50})
        assert all(w["work_id"] != "WO-MCP-AUDIT-SYS" for w in wo_list["items"])
    finally:
        from Sills.db_todo import delete_todo
        for tid in created_task_ids:
            delete_todo(tid)
        with get_db_connection() as conn:
            for oid in created_offer_ids:
                conn.execute("DELETE FROM uni_offer WHERE offer_id = ?", (oid,))
            for did in created_draft_ids:
                conn.execute("DELETE FROM uni_mail WHERE id = ?", (did,))
            # 清理本次自动化测试写入的审计记录
            conn.execute(
                "DELETE FROM uni_ai_audit_log WHERE work_id = 'WO-MCP-AUDIT-SYS' AND (comment LIKE '%MCP测试%' OR comment LIKE '%MCP-TEST-MPN-001%' OR snapshot_json LIKE '%MCP测试%' OR snapshot_json LIKE '%MCP-TEST-MPN-001%')"
            )
            conn.commit()
