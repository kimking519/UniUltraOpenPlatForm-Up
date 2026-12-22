"""财务与银行流水域只读 MCP 工具（银行流水、未匹配水单、订单收款台账、汇率）。"""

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


def register_finance_tools(mcp: MCPServer) -> None:
    """向 MCPServer 实例注册银行流水与汇率相关的只读查询工具。"""

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    def bank_transaction_list(
        page: int = 1,
        page_size: int = 20,
        start_date: str = "",
        end_date: str = "",
        transaction_type: str = "",
        is_matched: str = "",
        payer_name: str = "",
        min_amount: str = "",
        max_amount: str = "",
        import_batch: str = "",
    ) -> dict[str, Any]:
        """查询银行流水列表（只读）。

        Args:
            page: 页码，从 1 开始。
            page_size: 每页条数，默认 20，最大 100。
            start_date: 开始日期（YYYY-MM-DD）。
            end_date: 结束日期（YYYY-MM-DD）。
            transaction_type: 交易类型（如 收入/支出）。
            is_matched: 是否已关联客户订单（'1' 已关联，'0' 未关联，空字符串不限）。
            payer_name: 付款方/对方户名关键字。
            min_amount: 最小金额筛选。
            max_amount: 最大金额筛选。
            import_batch: 导入批次号筛选。
        """
        from Sills.db_bank_transaction import get_transaction_list

        p = clamp_page(page)
        ps = clamp_page_size(page_size)
        items, total = call_sills(
            get_transaction_list,
            page=p,
            page_size=ps,
            start_date=start_date,
            end_date=end_date,
            transaction_type=transaction_type,
            is_matched=is_matched,
            payer_name=payer_name,
            min_amount=min_amount,
            max_amount=max_amount,
            import_batch=import_batch,
        )
        return make_paged_response(items, total, p, ps)

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    def bank_unmatched_list(limit: int = 50) -> dict[str, Any]:
        """查询尚未关联客户订单的银行流水列表（只读）。

        Args:
            limit: 返回条数上限，默认 50，最大 100。
        """
        from Sills.db_bank_transaction import get_unmatched_transactions

        safe_limit = clamp_page_size(limit, default=50)
        items = call_sills(get_unmatched_transactions, limit=safe_limit)
        safe_items = to_json_safe(items or [])
        return {
            "items": safe_items,
            "count": len(safe_items),
            "limit": safe_limit,
        }

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    def bank_ledger_by_transaction(transaction_id: str) -> dict[str, Any]:
        """查询某条银行流水关联的客户订单收款台账（只读）。

        Args:
            transaction_id: 银行流水记录 ID。
        """
        from Sills.db_bank_ledger import get_ledger_by_transaction

        tid = (transaction_id or "").strip()
        if not tid:
            return {"transaction_id": "", "ledgers": [], "count": 0, "error": "transaction_id 不能为空"}

        ledgers = call_sills(get_ledger_by_transaction, tid)
        safe_ledgers = to_json_safe(ledgers or [])
        return {
            "transaction_id": tid,
            "ledgers": safe_ledgers,
            "count": len(safe_ledgers),
        }

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    def bank_ledger_summary(
        manager_id: str = "",
        customer_order_no: str = "",
    ) -> dict[str, Any]:
        """查询某个客户订单的收款台账汇总与付款进度（只读）。

        Args:
            manager_id: 客户订单内部 ID（与 customer_order_no 二选一）。
            customer_order_no: 客户订单号（如 UNI2026020602）。
        """
        from Sills.db_bank_ledger import get_ledger_summary
        from Sills.db_order_manager import get_manager_by_order_no

        mid = (manager_id or "").strip()
        order_no = (customer_order_no or "").strip()
        if not mid and order_no:
            order = call_sills(get_manager_by_order_no, order_no)
            if not order:
                return {"found": False, "error": f"未找到客户订单: {order_no}"}
            mid = order.get("manager_id") or ""

        if not mid:
            return {"found": False, "error": "必须提供 manager_id 或 customer_order_no 之一"}

        summary = call_sills(get_ledger_summary, mid)
        result = to_json_safe(summary or {})
        result["found"] = True
        result["manager_id"] = mid
        return result

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    def exchange_rates_get(history_limit: int = 10) -> dict[str, Any]:
        """获取当前最新推荐汇率（KRW/USD/JPY）以及最近的历史汇率记录（只读）。

        Args:
            history_limit: 返回的历史汇率记录条数，默认 10，最大 50。
        """
        from Sills.base import get_exchange_rates
        from Sills.db_daily import get_daily_list

        krw, usd, jpy = call_sills(get_exchange_rates)
        safe_limit = clamp_page_size(history_limit, default=10, maximum=50)
        history_items, total = call_sills(get_daily_list, page=1, page_size=safe_limit)
        return to_json_safe({
            "current_rates": {
                "krw": krw,
                "usd": usd,
                "jpy": jpy,
                "description": {
                    "krw": "1 RMB 兑换的 KRW 数量",
                    "usd": "1 USD 兑换的 RMB 数量",
                    "jpy": "1 RMB 兑换的 JPY 数量",
                },
            },
            "recent_history": history_items,
            "history_total": total,
        })
