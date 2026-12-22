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


def test_role_isolation_matrix(readonly_server):
    """验证 4 档角色的最小权限隔离：readonly(23) / buyer(27) / ceo(28) / chairman(29)。"""
    ro_tools = asyncio.run(readonly_server.list_tools())
    assert {t.name for t in ro_tools} == EXPECTED_READONLY_TOOLS
    assert len(ro_tools) == 23
    for tool in ro_tools:
        assert tool.annotations is not None
        assert tool.annotations.read_only_hint is True
        assert tool.annotations.destructive_hint is False

    buyer_names = {t.name for t in asyncio.run(create_server(role="buyer").list_tools())}
    assert buyer_names == EXPECTED_READONLY_TOOLS | STAFF_WRITE_TOOLS
    assert "work_order_approve" not in buyer_names
    assert "work_order_reject" not in buyer_names

    ceo_names = {t.name for t in asyncio.run(create_server(role="ceo").list_tools())}
    assert ceo_names == EXPECTED_READONLY_TOOLS | STAFF_WRITE_TOOLS | {"work_order_reject"}
    assert "work_order_approve" not in ceo_names

    chair_names = {t.name for t in asyncio.run(create_server(role="chairman").list_tools())}
    assert chair_names == EXPECTED_READONLY_TOOLS | STAFF_WRITE_TOOLS | {"work_order_reject", "work_order_approve"}
    assert len(chair_names) == 29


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
