"""AI 虚拟组织治理、工单流转、审批与打回 MCP 工具（与董事长审批台实时同库同步）。"""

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

# 角色代码 -> 默认绑定工号映射
ROLE_TO_EMP_ID = {
    "chairman": "000",
    "full": "000",
    "ceo": "901",
    "demand": "902",
    "buyer": "903",
    "sales": "904",
    "finance": "905",
    "fulfillment": "906",
    "marketing": "907",
}

STAFF_WRITE_ROLES = frozenset({"ceo", "demand", "buyer", "sales", "finance", "fulfillment", "marketing", "chairman", "full"})
REJECT_ALLOWED_ROLES = frozenset({"ceo", "chairman", "full"})
APPROVE_ALLOWED_ROLES = frozenset({"chairman", "full"})


def register_governance_tools(mcp: MCPServer, role: str = "readonly") -> None:
    """向 MCPServer 按角色权限注册工单查询与受控流转工具。"""
    normalized_role = (role or "readonly").strip().lower()
    default_actor = ROLE_TO_EMP_ID.get(normalized_role, "901")

    # ---------- 1. 只读查询工具（所有角色可用） ----------

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    def work_order_list(
        page: int = 1,
        page_size: int = 20,
        status: str = "",
        biz_stage: str = "",
        owner_emp_id: str = "",
        cli_id: str = "",
        search_kw: str = "",
    ) -> dict[str, Any]:
        """查询 AI 业务工单列表（只读）。

        Args:
            page: 页码，从 1 开始。
            page_size: 每页条数，默认 20，最大 100。
            status: 状态筛选（working/pending_review/approved/rejected/executed/closed）。
            biz_stage: 业务阶段筛选（marketing/inquiry/sourcing/quote/pi/finance/fulfillment/rma）。
            owner_emp_id: 责任岗位工号（901~907）。
            cli_id: 客户编号。
            search_kw: 关键字（工单号、标题、摘要、关联单号、客户名）。
        """
        from Sills.db_ai_governance import get_work_order_list

        p = clamp_page(page)
        ps = clamp_page_size(page_size)
        items, total = call_sills(
            get_work_order_list,
            page=p,
            page_size=ps,
            status=status.strip(),
            biz_stage=biz_stage.strip(),
            owner_emp_id=owner_emp_id.strip(),
            cli_id=cli_id.strip(),
            search_kw=search_kw.strip(),
        )
        return make_paged_response(items, total, p, ps)

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    def work_order_detail(work_id: str) -> dict[str, Any]:
        """查询单个工单完整详情及不可篡改审计/打回时间轴（只读）。

        Args:
            work_id: 工单编号（如 WO-20261222-ABCD）。
        """
        from Sills.db_ai_governance import get_work_order_detail

        detail = call_sills(get_work_order_detail, work_id.strip())
        if not detail:
            return {"found": False, "error": f"未找到工单: {work_id}"}
        return {"found": True, "work_order": to_json_safe(detail)}

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    def work_order_stats() -> dict[str, Any]:
        """获取董事长审批台各状态工单统计计数（待审批/被打回/已批准/作业中/高频打回预警，只读）。"""
        from Sills.db_ai_governance import get_work_order_stats

        return to_json_safe(call_sills(get_work_order_stats))

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    def audit_log_list(
        work_id: str = "",
        actor_emp_id: str = "",
        action: str = "",
        page: int = 1,
        page_size: int = 50,
    ) -> dict[str, Any]:
        """查询不可篡改操作与打回审计日志（只读）。

        Args:
            work_id: 按工单号筛选（可选）。
            actor_emp_id: 按操作员工工号筛选（可选，如 000/901~907）。
            action: 按动作类型筛选（create/submit/resubmit/approve/reject/execute/close）。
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

    # ---------- 2. 岗位工单提交与修订工具（非 readonly 角色开放） ----------

    if normalized_role in STAFF_WRITE_ROLES:
        @mcp.tool(annotations=GOVERNANCE_WRITE_ANNOTATIONS)
        def work_order_create(
            title: str,
            biz_stage: str,
            owner_emp_id: str = "",
            created_by: str = "",
            ref_type: str = "",
            ref_id: str = "",
            cli_id: str = "",
            priority: int = 2,
            summary: str = "",
            basis_text: str = "",
            payload: Optional[dict[str, Any]] = None,
            submit_immediately: bool = False,
            comment: str = "",
        ) -> dict[str, Any]:
            """立案创建 AI 业务工单（可选直接提交呈批），强制记录审计日志。

            Args:
                title: 工单标题。
                biz_stage: 业务阶段（marketing/inquiry/sourcing/quote/pi/finance/fulfillment/rma）。
                owner_emp_id: 责任岗位工号（901~907，不填则默认当前角色工号）。
                created_by: 发起人工号（不填则默认当前角色工号）。
                ref_type: 关联业务类型（mail/offer/order_manager/buy/bank_tx/prospect）。
                ref_id: 关联业务 ID。
                cli_id: 关联客户编号。
                priority: 优先级 1(紧急)/2(普通)/3(低)。
                summary: 呈报核心结论摘要。
                basis_text: 数据依据与风控排坑提示（如立创/云汉/圣禾堂各平台现货价量）。
                payload: 结构化草稿明细字典（如 {"items": [...]}）。
                submit_immediately: True 时立案并直接提交待董事长审批。
                comment: 立案/提交说明。
            """
            from Sills.db_ai_governance import create_work_order

            ok, msg, detail = call_sills(
                create_work_order,
                title=title,
                biz_stage=biz_stage,
                owner_emp_id=owner_emp_id.strip() or default_actor,
                created_by=created_by.strip() or default_actor,
                ref_type=ref_type,
                ref_id=ref_id,
                cli_id=cli_id,
                priority=priority,
                summary=summary,
                basis_text=basis_text,
                payload=payload,
                submit_immediately=submit_immediately,
                comment=comment,
            )
            return to_json_safe({"success": ok, "message": msg, "work_order": detail})

        @mcp.tool(annotations=GOVERNANCE_WRITE_ANNOTATIONS)
        def work_order_submit(
            work_id: str,
            summary: str = "",
            basis_text: str = "",
            payload: Optional[dict[str, Any]] = None,
            comment: str = "",
            actor_emp_id: str = "",
        ) -> dict[str, Any]:
            """将作业中工单提交呈请董事长审批（working -> pending_review）。

            Args:
                work_id: 工单编号。
                summary: 核心结论摘要。
                basis_text: 数据依据与风控提示。
                payload: 结构化草稿数据。
                comment: 呈报说明。
                actor_emp_id: 提交人工号（默认当前角色工号）。
            """
            from Sills.db_ai_governance import submit_work_order

            ok, msg, detail = call_sills(
                submit_work_order,
                work_id=work_id,
                actor_emp_id=actor_emp_id.strip() or default_actor,
                summary=summary,
                basis_text=basis_text,
                payload=payload,
                comment=comment,
            )
            return to_json_safe({"success": ok, "message": msg, "work_order": detail})

        @mcp.tool(annotations=GOVERNANCE_WRITE_ANNOTATIONS)
        def work_order_resubmit(
            work_id: str,
            change_note: str,
            summary: str = "",
            basis_text: str = "",
            payload: Optional[dict[str, Any]] = None,
            actor_emp_id: str = "",
        ) -> dict[str, Any]:
            """被打回工单修订后重新呈批（rejected -> pending_review，版本号自动 +1，保留历史快照）。

            Args:
                work_id: 工单编号。
                change_note: 必填！明确说明按打回批示做了哪些修改（v1 -> v2 差异）。
                summary: 修订后的核心结论摘要。
                basis_text: 修订后的数据依据。
                payload: 修订后的结构化草稿数据。
                actor_emp_id: 提交人工号（默认当前角色工号）。
            """
            from Sills.db_ai_governance import resubmit_work_order

            ok, msg, detail = call_sills(
                resubmit_work_order,
                work_id=work_id,
                actor_emp_id=actor_emp_id.strip() or default_actor,
                change_note=change_note,
                summary=summary,
                basis_text=basis_text,
                payload=payload,
            )
            return to_json_safe({"success": ok, "message": msg, "work_order": detail})

        @mcp.tool(annotations=GOVERNANCE_WRITE_ANNOTATIONS)
        def work_order_mark_executed(
            work_id: str,
            note: str = "",
            close: bool = False,
            actor_emp_id: str = "",
        ) -> dict[str, Any]:
            """标记已批准工单为已执行（executed）或结案归档（closed）。

            Args:
                work_id: 工单编号。
                note: 执行结果说明。
                close: True 时直接结案归档。
                actor_emp_id: 执行人工号（默认当前角色工号）。
            """
            from Sills.db_ai_governance import mark_work_order_executed

            ok, msg, detail = call_sills(
                mark_work_order_executed,
                work_id=work_id,
                actor_emp_id=actor_emp_id.strip() or default_actor,
                note=note,
                close=close,
            )
            return to_json_safe({"success": ok, "message": msg, "work_order": detail})

    # ---------- 3. 打回返工工具（仅董事长与 901 AI CEO 内部复核可用） ----------

    if normalized_role in REJECT_ALLOWED_ROLES:
        @mcp.tool(annotations=GOVERNANCE_WRITE_ANNOTATIONS)
        def work_order_reject(
            work_id: str,
            reason: str,
            actor_emp_id: str = "",
        ) -> dict[str, Any]:
            """打回工单返工（必填打回批示，累计打回次数 +1，退回原责任岗位）。

            Args:
                work_id: 工单编号。
                reason: 必填！打回原因与具体修改批示。
                actor_emp_id: 打回人工号（董事长为 000，AI CEO 内部打回为 901）。
            """
            from Sills.db_ai_governance import reject_work_order

            ok, msg, detail = call_sills(
                reject_work_order,
                work_id=work_id,
                reason=reason,
                actor_emp_id=actor_emp_id.strip() or default_actor,
            )
            return to_json_safe({"success": ok, "message": msg, "work_order": detail})

    # ---------- 4. 最终批准工具（仅董事长角色开放，AI 岗位严禁自批） ----------

    if normalized_role in APPROVE_ALLOWED_ROLES:
        @mcp.tool(annotations=GOVERNANCE_WRITE_ANNOTATIONS)
        def work_order_approve(
            work_id: str,
            note: str = "",
            actor_emp_id: str = "000",
        ) -> dict[str, Any]:
            """董事长批准工单通过（pending_review -> approved）。

            Args:
                work_id: 工单编号。
                note: 审批批示（可选）。
                actor_emp_id: 审批人工号，默认 000（董事长）。
            """
            from Sills.db_ai_governance import approve_work_order

            ok, msg, detail = call_sills(
                approve_work_order,
                work_id=work_id,
                actor_emp_id=actor_emp_id.strip() or "000",
                note=note,
            )
            return to_json_safe({"success": ok, "message": msg, "work_order": detail})
