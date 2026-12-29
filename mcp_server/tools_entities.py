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
        sort_by: str = "hot",
    ) -> dict[str, Any]:
        """查询客户档案列表（只读，默认按星标置顶 is_pinned + 业务热度排序）。

        Args:
            page: 页码，从 1 开始。
            page_size: 每页条数，默认 20，最大 100。
            search_kw: 关键字（客户编号、客户名称、联系人、邮箱等）。
            sort_by: 排序方式（默认 'hot' 置顶+热度优先，可选 'id' / 'name'）。
        """
        from Sills.db_cli import get_cli_list

        p = clamp_page(page)
        ps = clamp_page_size(page_size)
        items, total = call_sills(get_cli_list, page=p, page_size=ps, search_kw=search_kw, sort_by=sort_by)
        return make_paged_response(items, total, p, ps)

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    def vendor_list(
        page: int = 1,
        page_size: int = 20,
        search_kw: str = "",
        blacklist: str = "",
    ) -> dict[str, Any]:
        """查询供应商档案列表（只读，返回含 blacklist_flag / blacklist_reason 风控字段；推荐供应商前请避开黑名单）。

        Args:
            page: 页码，从 1 开始。
            page_size: 每页条数，默认 20，最大 100。
            search_kw: 关键字（供应商编号、名称、联系人、备注等）。
            blacklist: 黑名单筛选（'1' 仅黑名单，'0' 仅正常非黑名单，空字符串不限）。
        """
        from Sills.db_vendor import get_vendor_list

        p = clamp_page(page)
        ps = clamp_page_size(page_size)
        items, total = call_sills(
            get_vendor_list,
            page=p,
            page_size=ps,
            search_kw=search_kw,
            blacklist=blacklist,
        )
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

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    def customer_profile_read(cli_id: str) -> dict[str, Any]:
        """读取指定客户的本地 Markdown 档案文档路径与内容（只读）。

        Args:
            cli_id: 客户编号，如 C001。
        """
        from Sills.customer_profile import get_customer_profile
        return call_sills(get_customer_profile, cli_id=cli_id)

    @mcp.tool()
    def customer_profile_update(cli_id: str, materials: str = "") -> dict[str, Any]:
        """使用 AI 创建或增量维护指定客户的本地 Markdown 档案文档，并自动回填 uni_cli.profile_doc_path。

        Args:
            cli_id: 客户编号，如 C001。
            materials: 新补充的客户资料、沟通偏好、包装/标签/账期要求等文本（可为空，为空时基于库内最新数据刷新）。
        """
        from Sills.customer_profile import build_or_update_customer_profile
        return call_sills(build_or_update_customer_profile, cli_id=cli_id, user_materials=materials)
