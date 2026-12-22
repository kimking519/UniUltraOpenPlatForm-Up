"""销售营销域只读 MCP 工具（支撑 907 销售营销专员主动找客户与开发信策划）。"""

from typing import Any

from mcp.server.mcpserver import MCPServer

from mcp_server.utils import (
    READ_ONLY_ANNOTATIONS,
    call_sills,
    clamp_page,
    clamp_page_size,
    make_paged_response,
    to_json_safe,
)


def register_marketing_tools(mcp: MCPServer) -> None:
    """向 MCPServer 注册销售营销相关的只读查询工具。"""

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    def prospect_list(
        page: int = 1,
        page_size: int = 20,
        search_kw: str = "",
        country: str = "",
        status: str = "",
        value_level: str = "",
    ) -> dict[str, Any]:
        """查询待开发潜在客户列表（uni_prospect，只读）。

        Args:
            page: 页码，从 1 开始。
            page_size: 每页条数，默认 20，最大 100。
            search_kw: 关键字（公司名、域名、主营业务等）。
            country: 国家筛选（可选）。
            status: 状态筛选（可选，如 pending）。
            value_level: 价值分级筛选（可选，如 1/2/3）。
        """
        from Sills.db_prospect import get_prospect_list

        p = clamp_page(page)
        ps = clamp_page_size(page_size)
        filters: dict[str, Any] = {}
        if country.strip():
            filters["country"] = country.strip()
        if status.strip():
            filters["status"] = status.strip()
        if value_level.strip():
            filters["value_level"] = value_level.strip()

        items, total = call_sills(
            get_prospect_list,
            page=p,
            page_size=ps,
            search_kw=search_kw.strip(),
            filters=filters or None,
        )
        return make_paged_response(items, total, p, ps)

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    def contact_list(
        page: int = 1,
        page_size: int = 20,
        search_kw: str = "",
        country: str = "",
        is_bounced: str = "",
    ) -> dict[str, Any]:
        """查询营销联系人列表（uni_contact，只读）。

        Args:
            page: 页码，从 1 开始。
            page_size: 每页条数，默认 20，最大 100。
            search_kw: 关键字（邮箱、姓名、公司、域名等）。
            country: 国家筛选（可选）。
            is_bounced: 是否退信（'0' 正常，'1' 退信，空字符串不限）。
        """
        from Sills.db_contact import get_contact_list

        p = clamp_page(page)
        ps = clamp_page_size(page_size)
        filters: dict[str, Any] = {}
        if country.strip():
            filters["country"] = country.strip()
        if is_bounced in ("0", "1"):
            filters["is_bounced"] = int(is_bounced)

        items, total = call_sills(
            get_contact_list,
            page=p,
            page_size=ps,
            search_kw=search_kw.strip(),
            filters=filters or None,
        )
        return make_paged_response(items, total, p, ps)

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    def email_template_list(emp_id: str = "") -> dict[str, Any]:
        """查询开发信与邮件模板列表（uni_email_template，只读）。

        Args:
            emp_id: 按创建员工工号筛选（可选）。
        """
        from Sills.db_email_template import get_template_list

        items = call_sills(get_template_list, emp_id=emp_id.strip() or None)
        safe_items = to_json_safe(items or [])
        return {
            "items": safe_items,
            "count": len(safe_items),
        }
