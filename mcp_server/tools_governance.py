"""MCP 操作审计日志只读工具（旧董事长审批台工单工具已由全生命周期跟单中心 tools_case.py 替代）。"""

from typing import Any

from mcp.server.mcpserver import MCPServer

from mcp_server.utils import (
    READ_ONLY_ANNOTATIONS,
    call_sills,
    clamp_page,
    clamp_page_size,
    make_paged_response,
)


def register_governance_tools(mcp: MCPServer, role: str = "readonly") -> None:
    """向 MCPServer 注册不可篡改审计日志查询工具。"""

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    def audit_log_list(
        work_id: str = "",
        actor_emp_id: str = "",
        action: str = "",
        page: int = 1,
        page_size: int = 50,
    ) -> dict[str, Any]:
        """查询不可篡改 MCP 操作审计日志（只读）。

        Args:
            work_id: 按锚点/单号筛选（可选）。
            actor_emp_id: 按操作员工工号筛选（可选）。
            action: 按动作类型筛选（可选）。
            page: 页码。
            page_size: 每页条数，最大 100。
        """
        from Sills.db_ai_governance import get_audit_logs

        p = clamp_page(page)
        ps = clamp_page_size(page_size, default=50)
        items, total = call_sills(
            get_audit_logs,
            work_id=work_id.strip(),
            actor_emp_id=actor_emp_id.strip(),
            action=action.strip(),
            page=p,
            page_size=ps,
        )
        return make_paged_response(items, total, p, ps)
