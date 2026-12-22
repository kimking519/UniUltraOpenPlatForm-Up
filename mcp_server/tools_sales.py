"""销售与采购域只读 MCP 工具（报价订单、客户订单、采购管理）。"""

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


def register_sales_tools(mcp: MCPServer) -> None:
    """向 MCPServer 实例注册销售与采购相关的只读查询工具。"""

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    def offer_list(
        page: int = 1,
        page_size: int = 20,
        search_kw: str = "",
        start_date: str = "",
        end_date: str = "",
        cli_id: str = "",
        is_transferred: str = "",
        status: str = "",
    ) -> dict[str, Any]:
        """查询报价订单列表（只读）。

        Args:
            page: 页码，从 1 开始。
            page_size: 每页条数，默认 20，最大 100。
            search_kw: 关键字（型号、品牌、报价编号、客户名等）。
            start_date: 开始日期（YYYY-MM-DD）。
            end_date: 结束日期（YYYY-MM-DD）。
            cli_id: 客户编号筛选（如 C001）。
            is_transferred: 是否已转客户订单（'1' 已转，'0' 未转，空字符串不限）。
            status: 报价状态筛选。
        """
        from Sills.db_offer import get_offer_list

        p = clamp_page(page)
        ps = clamp_page_size(page_size)
        items, total = call_sills(
            get_offer_list,
            page=p,
            page_size=ps,
            search_kw=search_kw,
            start_date=start_date,
            end_date=end_date,
            cli_id=cli_id,
            is_transferred=is_transferred,
            status=status,
        )
        return make_paged_response(items, total, p, ps)

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    def customer_order_list(
        page: int = 1,
        page_size: int = 20,
        search_kw: str = "",
        cli_id: str = "",
        start_date: str = "",
        end_date: str = "",
        is_paid: str = "",
        is_finished: str = "",
        has_ledger: str = "",
    ) -> dict[str, Any]:
        """查询客户订单列表（只读）。

        Args:
            page: 页码，从 1 开始。
            page_size: 每页条数，默认 20，最大 100。
            search_kw: 关键字（客户订单号、客户名、报价型号等）。
            cli_id: 客户编号筛选。
            start_date: 开始日期（YYYY-MM-DD）。
            end_date: 结束日期（YYYY-MM-DD）。
            is_paid: 付款状态（'1' 已付款，'0' 未付款，空字符串不限）。
            is_finished: 完结状态（'1' 已完结，'0' 未完结，空字符串不限）。
            has_ledger: 水单关联状态（'1' 已关联流水，'0' 未关联流水，空字符串不限）。
        """
        from Sills.db_order_manager import get_manager_list

        p = clamp_page(page)
        ps = clamp_page_size(page_size)
        items, total = call_sills(
            get_manager_list,
            page=p,
            page_size=ps,
            search_kw=search_kw,
            cli_id=cli_id,
            start_date=start_date,
            end_date=end_date,
            is_paid=is_paid,
            is_finished=is_finished,
            has_ledger=has_ledger,
        )
        return make_paged_response(items, total, p, ps)

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    def customer_order_detail(
        manager_id: str = "",
        customer_order_no: str = "",
    ) -> dict[str, Any]:
        """查询单个客户订单完整详情（主表 + 报价明细 + 关联银行流水 + 附件列表，只读）。

        Args:
            manager_id: 客户订单内部 ID（与 customer_order_no 二选一，优先使用）。
            customer_order_no: 客户订单号（如 UNI2026020602）。
        """
        from Sills.db_bank_ledger import get_ledger_by_manager
        from Sills.db_order_manager import (
            get_attachments,
            get_manager_by_id,
            get_manager_by_order_no,
            get_manager_offers,
        )

        mid = (manager_id or "").strip()
        order_no = (customer_order_no or "").strip()
        if not mid and not order_no:
            return {"found": False, "error": "必须提供 manager_id 或 customer_order_no 之一"}

        order = (
            call_sills(get_manager_by_id, mid)
            if mid
            else call_sills(get_manager_by_order_no, order_no)
        )
        if not order:
            return {
                "found": False,
                "error": f"未找到客户订单: {mid or order_no}",
            }

        resolved_id = order.get("manager_id") or mid
        offers = call_sills(get_manager_offers, resolved_id)
        ledgers, total_received = call_sills(get_ledger_by_manager, resolved_id)
        attachments = call_sills(get_attachments, resolved_id)

        return to_json_safe({
            "found": True,
            "order": order,
            "offers": offers,
            "offer_count": len(offers or []),
            "ledgers": ledgers,
            "total_received": total_received,
            "attachments": attachments,
        })

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    def buy_list(
        page: int = 1,
        page_size: int = 20,
        search_kw: str = "",
        order_id: str = "",
        start_date: str = "",
        end_date: str = "",
        cli_id: str = "",
        is_shipped: str = "",
    ) -> dict[str, Any]:
        """查询采购记录列表（只读）。

        Args:
            page: 页码，从 1 开始。
            page_size: 每页条数，默认 20，最大 100。
            search_kw: 关键字（型号、供应商、采购编号等）。
            order_id: 关联销售订单 ID。
            start_date: 开始日期（YYYY-MM-DD）。
            end_date: 结束日期（YYYY-MM-DD）。
            cli_id: 客户编号筛选。
            is_shipped: 是否已发货（'1' 已发货，'0' 未发货，空字符串不限）。
        """
        from Sills.db_buy import get_buy_list

        p = clamp_page(page)
        ps = clamp_page_size(page_size)
        items, total = call_sills(
            get_buy_list,
            page=p,
            page_size=ps,
            search_kw=search_kw,
            order_id=order_id,
            start_date=start_date,
            end_date=end_date,
            cli_id=cli_id,
            is_shipped=is_shipped,
        )
        return make_paged_response(items, total, p, ps)
