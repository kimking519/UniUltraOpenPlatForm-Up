"""基础档案域只读 MCP 工具（客户、供应商、员工）。"""

from typing import Any

from mcp.server.mcpserver import MCPServer

from mcp_server.utils import (
    READ_ONLY_ANNOTATIONS,
    call_sills,
    clamp_page,
    clamp_page_size,
    make_paged_response,
)


def register_entity_tools(mcp: MCPServer) -> None:
    """向 MCPServer 实例注册客户、供应商、员工相关的只读查询工具。"""

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    def customer_list(
        page: int = 1,
        page_size: int = 20,
        search_kw: str = "",
    ) -> dict[str, Any]:
        """查询客户档案列表（只读）。

        Args:
            page: 页码，从 1 开始。
            page_size: 每页条数，默认 20，最大 100。
            search_kw: 关键字（客户编号、客户名称、联系人、邮箱等）。
        """
        from Sills.db_cli import get_cli_list

        p = clamp_page(page)
        ps = clamp_page_size(page_size)
        items, total = call_sills(get_cli_list, page=p, page_size=ps, search_kw=search_kw)
        return make_paged_response(items, total, p, ps)

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    def vendor_list(
        page: int = 1,
        page_size: int = 20,
        search_kw: str = "",
    ) -> dict[str, Any]:
        """查询供应商档案列表（只读）。

        Args:
            page: 页码，从 1 开始。
            page_size: 每页条数，默认 20，最大 100。
            search_kw: 关键字（供应商编号、名称、联系人、备注等）。
        """
        from Sills.db_vendor import get_vendor_list

        p = clamp_page(page)
        ps = clamp_page_size(page_size)
        items, total = call_sills(get_vendor_list, page=p, page_size=ps, search_kw=search_kw)
        return make_paged_response(items, total, p, ps)

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    def employee_list(
        page: int = 1,
        page_size: int = 20,
        search: str = "",
    ) -> dict[str, Any]:
        """查询员工列表（只读，已自动剔除密码等敏感字段）。

        Args:
            page: 页码，从 1 开始。
            page_size: 每页条数，默认 20，最大 100。
            search: 关键字（员工编号、账号、姓名等）。
        """
        from Sills.db_emp import get_emp_list

        p = clamp_page(page)
        ps = clamp_page_size(page_size)
        items, total = call_sills(get_emp_list, page=p, page_size=ps, search=search)
        # make_paged_response 内部通过 to_json_safe(strip_sensitive=True) 自动移除 password 等敏感字段
        return make_paged_response(items, total, p, ps)
