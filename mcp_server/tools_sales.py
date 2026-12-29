"""销售与采购域 MCP 工具（报价订单读写、客户订单增强读、采购管理只读）。"""

import re
from typing import Any, Optional

from mcp.server.mcpserver import MCPServer

from mcp_server.utils import (
    GOVERNANCE_WRITE_ANNOTATIONS,
    READ_ONLY_ANNOTATIONS,
    call_sills,
    clamp_page,
    clamp_page_size,
    make_paged_response,
    to_json_safe,
)

# 报价写入授权角色（901 CEO / 902 需求风控 / 903 寻源采购 / 904 商务单证 + 董事长）
OFFER_WRITE_ROLES = frozenset({"ceo", "demand", "buyer", "sales", "chairman", "full"})

ROLE_DEFAULT_EMP_ID = {
    "ceo": "901",
    "demand": "902",
    "buyer": "903",
    "sales": "904",
    "finance": "905",
    "fulfillment": "906",
    "marketing": "907",
    "chairman": "000",
    "full": "000",
}


def _enrich_order_with_offer_summary(order: dict[str, Any], offers: list[dict[str, Any]]) -> dict[str, Any]:
    """为客户订单主对象补充整单多币种总额与格式化组合信息。"""
    enriched = dict(order or {})
    total_kwr = 0.0
    total_usd = 0.0
    total_jpy = 0.0
    combined_lines = []
    combined_offer_lines = []
    items_summary = []

    for o in offers or []:
        qty = int(o.get("quoted_qty") or o.get("inquiry_qty") or 0)
        pk = float(o.get("price_kwr") or 0.0)
        pu = float(o.get("price_usd") or 0.0)
        pj = float(o.get("price_jpy") or 0.0)
        total_kwr += pk * qty
        total_usd += pu * qty
        total_jpy += pj * qty
        c_info = (o.get("combined_info") or "").strip()
        co_info = (o.get("combined_offer_info") or "").strip()
        if c_info:
            combined_lines.append(c_info)
        if co_info:
            combined_offer_lines.append(co_info)
        items_summary.append({
            "offer_id": o.get("offer_id", ""),
            "quoted_mpn": o.get("quoted_mpn") or o.get("inquiry_mpn") or "",
            "quoted_brand": o.get("quoted_brand") or o.get("inquiry_brand") or "",
            "quoted_qty": qty,
            "offer_price_rmb": float(o.get("offer_price_rmb") or 0.0),
            "price_kwr": pk,
            "price_usd": pu,
            "price_jpy": pj,
            "combined_info": c_info,
            "combined_offer_info": co_info,
        })

    if not enriched.get("total_price_kwr"):
        enriched["total_price_kwr"] = round(total_kwr, 1)
    if not enriched.get("total_price_usd"):
        enriched["total_price_usd"] = round(total_usd, 3)
    if not enriched.get("total_price_jpy"):
        enriched["total_price_jpy"] = round(total_jpy, 2)

    enriched["combined_info"] = "\n".join(combined_lines)
    enriched["combined_offer_info"] = "\n".join(combined_offer_lines)
    enriched["order_combined_info"] = "\n".join(combined_lines)
    enriched["items_summary"] = items_summary
    return enriched


def register_sales_tools(mcp: MCPServer, role: str = "readonly") -> None:
    """向 MCPServer 实例注册销售与采购相关的只读查询与受控报价写入工具。"""
    normalized_role = (role or "readonly").strip().lower()
    default_emp_id = ROLE_DEFAULT_EMP_ID.get(normalized_role, "901")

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
            is_transferred: 是否已转客户订单（'已转' 或 '1' 表示已转，'未转' 或 '0' 表示未转，空字符串不限）。
            status: 报价状态筛选。
        """
        from Sills.db_offer import get_offer_list

        p = clamp_page(page)
        ps = clamp_page_size(page_size)
        norm_tr = (is_transferred or "").strip()
        if norm_tr == "1":
            norm_tr = "已转"
        elif norm_tr == "0":
            norm_tr = "未转"
        items, total = call_sills(
            get_offer_list,
            page=p,
            page_size=ps,
            search_kw=search_kw,
            start_date=start_date,
            end_date=end_date,
            cli_id=cli_id,
            is_transferred=norm_tr,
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
        from Sills.db_order_manager import get_manager_list, get_manager_offers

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
        enriched_items = []
        for item in items or []:
            mid = item.get("manager_id")
            offers = call_sills(get_manager_offers, mid) if mid else []
            enriched_items.append(_enrich_order_with_offer_summary(item, offers))
        return make_paged_response(enriched_items, total, p, ps)

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    def customer_order_detail(
        manager_id: str = "",
        customer_order_no: str = "",
    ) -> dict[str, Any]:
        """查询单个客户订单完整详情（主表含订单币种 currency 默认 KRW + 报价明细 + 关联银行流水 + 附件列表，只读）。

        Args:
            manager_id: 客户订单内部 ID（与 customer_order_no 二选一，优先使用）。
            customer_order_no: 客户订单号（如 UNI-C001-2026122901 或旧格式 UNI2026020602）。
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
        enriched_order = _enrich_order_with_offer_summary(order, offers)

        return to_json_safe({
            "found": True,
            "order": enriched_order,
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
        vendor_id: str = "",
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
            vendor_id: 供应商编号筛选（可选，如 V001）。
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
            vendor_id=vendor_id,
        )
        return make_paged_response(items, total, p, ps)

    # ===== 受控报价写入工具（仅 901/902/903/904 及董事长角色开放，全量审计留痕，无删除接口） =====
    if normalized_role in OFFER_WRITE_ROLES:

        @mcp.tool(annotations=GOVERNANCE_WRITE_ANNOTATIONS)
        def offer_create(
            cli_id: str,
            items: list[dict[str, Any]],
            emp_id: str = "",
            status: str = "询价中",
        ) -> dict[str, Any]:
            """批量或单条录入报价订单（受控写入，自动按推荐汇率补算多币种与组合信息并写入审计日志）。

            Args:
                cli_id: 客户编号（必填，如 C071）。
                items: 报价明细数组（必填），每项必填 inquiry_mpn、inquiry_brand、inquiry_qty；
                    可选 quoted_mpn、quoted_brand、quoted_qty、cost_price_rmb、margin_rate、
                    offer_price_rmb、price_kwr、price_usd、price_jpy、target_price_rmb、
                    date_code（默认 '3년내'）、delivery_date（默认 '1~3day'）、platform、vendor_id、status、remark、quote_id、offer_date。
                emp_id: 录入员工号（可选，默认当前 AI 岗位工号）。
                status: 默认报价状态（默认 '询价中'；单条 item 内的 status 优先）。
            """
            from Sills.db_ai_governance import record_mcp_audit_log
            from Sills.db_offer import add_offer, get_offer_by_id

            cid = (cli_id or "").strip()
            if not cid:
                return {"success": False, "error": "cli_id 不能为空"}
            if not isinstance(items, list) or len(items) == 0:
                return {"success": False, "error": "items 必须为非空列表"}

            actor = (emp_id or default_emp_id).strip() or default_emp_id
            created_ids: list[str] = []
            snapshots: list[dict[str, Any]] = []
            errors: list[dict[str, Any]] = []

            for idx, raw_item in enumerate(items):
                if not isinstance(raw_item, dict):
                    errors.append({"index": idx, "error": "明细项必须为字典对象"})
                    continue
                mpn = str(raw_item.get("inquiry_mpn") or "").strip()
                brand = str(raw_item.get("inquiry_brand") or "").strip()
                qty = raw_item.get("inquiry_qty")
                if not mpn or not brand or qty in (None, ""):
                    errors.append({"index": idx, "error": "缺少必填字段 inquiry_mpn / inquiry_brand / inquiry_qty"})
                    continue

                payload = dict(raw_item)
                payload["cli_id"] = cid
                if not payload.get("status"):
                    payload["status"] = status or "询价中"
                if not str(payload.get("date_code") or "").strip():
                    payload["date_code"] = "3년내"
                if not str(payload.get("delivery_date") or "").strip():
                    payload["delivery_date"] = "1~3day"

                ok, msg = call_sills(add_offer, payload, actor)
                if not ok:
                    errors.append({"index": idx, "inquiry_mpn": mpn, "error": msg})
                    continue

                m_oid = re.search(r"报价单\s+([^\s]+)\s+创建成功", str(msg))
                if not m_oid:
                    m_oid = re.search(r"\b([A-Za-z0-9_-]{6,})\b", str(msg))
                oid = m_oid.group(1) if m_oid else ""
                if oid:
                    created_ids.append(oid)
                    snap = call_sills(get_offer_by_id, oid)
                    if snap:
                        snapshots.append(snap)

            call_sills(
                record_mcp_audit_log,
                actor_emp_id=actor,
                tool_name="offer_create",
                target_id=",".join(created_ids),
                payload={"cli_id": cid, "item_count": len(items), "created_ids": created_ids, "errors": errors},
                comment=f"录入报价 {len(created_ids)}/{len(items)} 条（客户 {cid}）",
            )

            return to_json_safe({
                "success": len(created_ids) > 0 and len(errors) == 0,
                "created_count": len(created_ids),
                "offer_ids": created_ids,
                "items": snapshots,
                "errors": errors,
            })

        @mcp.tool(annotations=GOVERNANCE_WRITE_ANNOTATIONS)
        def offer_update(
            offer_id: str,
            updates: dict[str, Any],
            emp_id: str = "",
        ) -> dict[str, Any]:
            """按 offer_id 回填/更新报价单（成本、报价、交期、D/C、状态、备注等），自动重算多币种与组合信息并写审计日志。
            【锁定规则】：已转订单（is_transferred='已转' 或已关联 uni_order）的报价单仅允许修改 remark（备注）与 vendor_id（供应商），修改其他任何字段将被底层拦截拒绝。

            Args:
                offer_id: 报价编号（必填）。
                updates: 要更新的字段字典（支持 cost_price_rmb、margin_rate、offer_price_rmb、
                    price_kwr、price_usd、price_jpy、quoted_mpn、quoted_brand、quoted_qty、
                    date_code、delivery_date、platform、vendor_id、status、target_price_rmb、remark 等）。
                emp_id: 操作员工号（可选，默认当前 AI 岗位工号）。
            """
            from Sills.db_ai_governance import record_mcp_audit_log
            from Sills.db_offer import get_offer_by_id, update_offer

            oid = (offer_id or "").strip()
            if not oid:
                return {"success": False, "error": "offer_id 不能为空"}
            if not isinstance(updates, dict) or len(updates) == 0:
                return {"success": False, "error": "updates 必须为非空字典"}

            existing = call_sills(get_offer_by_id, oid)
            if not existing:
                return {"success": False, "error": f"未找到报价单: {oid}"}

            data = dict(updates)
            if "offer_price_rmb" not in data and ("cost_price_rmb" in data or "margin_rate" in data):
                if data.get("margin_rate") not in (None, ""):
                    cost_val = float(data.get("cost_price_rmb", existing.get("cost_price_rmb") or 0) or 0)
                    margin_val = float(data.get("margin_rate") or 0)
                    if cost_val > 0:
                        data["offer_price_rmb"] = round(cost_val * (1 + margin_val / 100.0), 4)
            data.pop("margin_rate", None)

            ok, msg = call_sills(update_offer, oid, data)
            latest = call_sills(get_offer_by_id, oid) if ok else None

            actor = (emp_id or default_emp_id).strip() or default_emp_id
            call_sills(
                record_mcp_audit_log,
                actor_emp_id=actor,
                tool_name="offer_update",
                target_id=oid,
                payload={"offer_id": oid, "updates": updates, "success": ok},
                comment=f"更新报价单 {oid}: {msg}",
            )

            return to_json_safe({
                "success": bool(ok),
                "message": msg,
                "offer_id": oid,
                "offer": latest,
            })
