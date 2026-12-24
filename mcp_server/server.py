"""UniUltraOpenPlatForm MCP 服务入口（stdio 模式，支持按岗位 --role 权限隔离）。

启动方式:
    # 严格只读模式（默认，23 个只读查询工具）
    python mcp_server/server.py

    # AI CEO 模式（23 只读 + 工单立案/提交/重提/执行 + 内部打回，无最终批准权）
    python mcp_server/server.py --role ceo

    # AI 职能岗位模式（marketing / demand / buyer / sales / finance / fulfillment）
    python mcp_server/server.py --role buyer

    # 董事长模式（全部 29 工具，含批准与打回裁决权）
    python mcp_server/server.py --role chairman
"""

import argparse
import os
import sys

# 确保从任意工作目录启动时均可正确导入项目根目录、读取 .env 并连接到 PostgreSQL
_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)
if os.getcwd() != _PROJECT_ROOT:
    os.chdir(_PROJECT_ROOT)

from mcp.server.mcpserver import MCPServer

from mcp_server.tools_case import register_case_tools
from mcp_server.tools_entities import register_entity_tools
from mcp_server.tools_finance import register_finance_tools
from mcp_server.tools_governance import register_governance_tools
from mcp_server.tools_mail_todo import register_mail_todo_tools
from mcp_server.tools_marketing import register_marketing_tools
from mcp_server.tools_sales import register_sales_tools
from mcp_server.utils import call_sills, ensure_project_root

VALID_ROLES = (
    "readonly",
    "ceo",
    "demand",
    "buyer",
    "sales",
    "finance",
    "fulfillment",
    "marketing",
    "warehouse",
    "tracker",
    "dev",
    "chairman",
    "full",
)


def create_server(role: str = "readonly") -> MCPServer:
    """创建并按角色权限注册工具的 MCPServer 实例。"""
    ensure_project_root()
    normalized_role = (role or "readonly").strip().lower()
    if normalized_role not in VALID_ROLES:
        raise ValueError(f"不支持的 MCP 角色: {role}，可选: {', '.join(VALID_ROLES)}")

    # 确保治理表与 901~907 虚拟员工已初始化（stdout 重定向至 stderr）
    from Sills.db_ai_governance import init_ai_governance_tables
    call_sills(init_ai_governance_tables)

    server_name = "uniultra-readonly" if normalized_role == "readonly" else f"uniultra-{normalized_role}"
    mcp = MCPServer(
        name=server_name,
        instructions=(
            f"UniUltraOpenPlatForm ERP MCP 服务（当前角色模式: {normalized_role}）。"
            "提供报价订单、客户订单、采购记录、银行流水与收款台账、汇率、"
            "客户/供应商/员工档案、营销线索、邮件中心、总控制台任务及 AI 工单审批治理能力。"
            "严格遵循最小权限隔离：AI 岗位仅可提交草稿工单，最终批准权归董事长。"
        ),
    )
    register_sales_tools(mcp, role=normalized_role)
    register_finance_tools(mcp)
    register_entity_tools(mcp)
    register_mail_todo_tools(mcp, role=normalized_role)
    register_marketing_tools(mcp)
    register_governance_tools(mcp, role=normalized_role)
    register_case_tools(mcp, role=normalized_role)
    return mcp


def _parse_role_from_cli() -> str:
    parser = argparse.ArgumentParser(description="UniUltraOpenPlatForm MCP Server")
    parser.add_argument(
        "--role",
        default=os.environ.get("UNIULTRA_MCP_ROLE", "readonly"),
        choices=VALID_ROLES,
        help="角色权限模式（默认 readonly）",
    )
    args, _ = parser.parse_known_args()
    return args.role


mcp = create_server(role=os.environ.get("UNIULTRA_MCP_ROLE", "readonly"))


if __name__ == "__main__":
    cli_role = _parse_role_from_cli()
    active_server = mcp if cli_role == os.environ.get("UNIULTRA_MCP_ROLE", "readonly") else create_server(role=cli_role)
    active_server.run(transport="stdio")
