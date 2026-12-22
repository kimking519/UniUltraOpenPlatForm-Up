"""董事长审批台页面与 API 路由（与 MCP 治理工具共享 uni_ai_work_order / uni_ai_audit_log）。"""

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse

from Sills.ai_work_order_runner import (
    dispatch_work_order_async,
    get_running_status,
    is_ai_employee,
)
from Sills.db_ai_governance import (
    AI_VIRTUAL_EMPLOYEES,
    STAGE_LABELS,
    STATUS_LABELS,
    approve_work_order,
    create_work_order,
    get_audit_logs,
    get_work_order_detail,
    get_work_order_list,
    get_work_order_stats,
    mark_work_order_executed,
    reject_work_order,
)


def create_approval_router(templates, login_required) -> APIRouter:
    """创建董事长审批台路由集合。"""
    router = APIRouter()

    @router.get("/approval", response_class=HTMLResponse)
    async def approval_page(request: Request, current_user: dict = Depends(login_required)):
        """董事长审批台页面。"""
        roles = [
            {"emp_id": r[0], "department": r[1], "position": r[2], "emp_name": r[3]}
            for r in AI_VIRTUAL_EMPLOYEES
        ]
        return templates.TemplateResponse(request, "approval.html", {
            "request": request,
            "current_user": current_user,
            "active_page": "approval",
            "stage_labels": STAGE_LABELS,
            "status_labels": STATUS_LABELS,
            "ai_roles": roles,
        })

    @router.get("/api/approval/stats")
    async def api_approval_stats(current_user: dict = Depends(login_required)):
        """获取审批台各状态统计计数。"""
        return {"success": True, "stats": get_work_order_stats()}

    @router.get("/api/approval/list")
    async def api_approval_list(
        page: int = 1,
        page_size: int = 20,
        status: str = "",
        biz_stage: str = "",
        owner_emp_id: str = "",
        cli_id: str = "",
        search_kw: str = "",
        current_user: dict = Depends(login_required),
    ):
        """分页获取 AI 业务工单列表。"""
        items, total = get_work_order_list(
            page=page,
            page_size=page_size,
            status=status,
            biz_stage=biz_stage,
            owner_emp_id=owner_emp_id,
            cli_id=cli_id,
            search_kw=search_kw,
        )
        return {
            "success": True,
            "items": items,
            "total": total,
            "page": page,
            "page_size": page_size,
        }

    @router.get("/api/approval/detail/{work_id}")
    async def api_approval_detail(work_id: str, current_user: dict = Depends(login_required)):
        """获取单个工单详情与完整审计时间轴。"""
        detail = get_work_order_detail(work_id)
        if not detail:
            return {"success": False, "message": f"未找到工单: {work_id}"}
        return {"success": True, "data": detail}

    @router.post("/api/approval/create")
    async def api_approval_create(request: Request, current_user: dict = Depends(login_required)):
        """董事长或管理员在网页端直接派发工单给 AI CEO 或指定岗位。"""
        data = await request.json()
        actor_id = str(current_user.get("emp_id") or "000")
        ok, msg, detail = create_work_order(
            title=data.get("title", ""),
            biz_stage=data.get("biz_stage", "inquiry"),
            owner_emp_id=data.get("owner_emp_id", "901"),
            created_by=actor_id,
            ref_type=data.get("ref_type", ""),
            ref_id=data.get("ref_id", ""),
            cli_id=data.get("cli_id", ""),
            priority=int(data.get("priority") or 2),
            summary=data.get("summary", ""),
            basis_text=data.get("basis_text", ""),
            payload=data.get("payload"),
            submit_immediately=bool(data.get("submit_immediately", False)),
            comment=data.get("comment", ""),
        )
        ai_dispatched = False
        dispatch_msg = ""
        auto_dispatch = bool(data.get("auto_dispatch", True))
        if ok and detail and auto_dispatch and detail.get("status") == "working" and is_ai_employee(detail.get("owner_emp_id", "")):
            ai_dispatched, dispatch_msg = dispatch_work_order_async(detail["work_id"], trigger="create")
            if ai_dispatched:
                msg = f"{msg}；{dispatch_msg}"
        return {
            "success": ok,
            "message": msg,
            "data": detail,
            "ai_dispatched": ai_dispatched,
            "dispatch_message": dispatch_msg,
        }

    @router.post("/api/approval/approve")
    async def api_approval_approve(request: Request, current_user: dict = Depends(login_required)):
        """一键批准工单通过。"""
        data = await request.json()
        actor_id = str(current_user.get("emp_id") or "000")
        ok, msg, detail = approve_work_order(
            work_id=data.get("work_id", ""),
            actor_emp_id=actor_id,
            note=data.get("note", ""),
        )
        return {"success": ok, "message": msg, "data": detail}

    @router.post("/api/approval/reject")
    async def api_approval_reject(request: Request, current_user: dict = Depends(login_required)):
        """一键打回工单返工（必填打回批示）。"""
        data = await request.json()
        actor_id = str(current_user.get("emp_id") or "000")
        ok, msg, detail = reject_work_order(
            work_id=data.get("work_id", ""),
            reason=data.get("reason", ""),
            actor_emp_id=actor_id,
        )
        ai_dispatched = False
        dispatch_msg = ""
        auto_dispatch = bool(data.get("auto_dispatch", True))
        if ok and detail and auto_dispatch and is_ai_employee(detail.get("owner_emp_id", "")):
            ai_dispatched, dispatch_msg = dispatch_work_order_async(detail["work_id"], trigger="reject")
            if ai_dispatched:
                msg = f"{msg}；{dispatch_msg}"
        return {
            "success": ok,
            "message": msg,
            "data": detail,
            "ai_dispatched": ai_dispatched,
            "dispatch_message": dispatch_msg,
        }

    @router.post("/api/approval/dispatch")
    async def api_approval_dispatch(request: Request, current_user: dict = Depends(login_required)):
        """手动唤醒（或重试）AGY+MCP 领取并办理指定工单。"""
        data = await request.json()
        work_id = str(data.get("work_id") or "").strip()
        ok, msg = dispatch_work_order_async(work_id, trigger="manual")
        return {"success": ok, "message": msg}

    @router.get("/api/approval/running")
    async def api_approval_running(current_user: dict = Depends(login_required)):
        """查询当前正在通过 AGY+MCP 办理的工单与最近执行结果。"""
        return {"success": True, **get_running_status()}

    @router.post("/api/approval/to-todo")
    async def api_approval_to_todo(request: Request, current_user: dict = Depends(login_required)):
        """将审批台工单（例如需董事长 QQ 实盘询价或亲自跟进的事项）一键推送到「我的待办」。"""
        from Sills.db_todo import add_todo

        data = await request.json()
        work_id = str(data.get("work_id") or "").strip()
        detail = get_work_order_detail(work_id)
        if not detail:
            return {"success": False, "message": f"未找到工单: {work_id}"}

        custom_note = str(data.get("note") or "").strip()
        todo_title = f"[{detail['work_id']}] {detail.get('title') or '审批台转入事项'}"
        steps = []
        if custom_note:
            steps.append(custom_note)
        if detail.get("summary"):
            first_line = str(detail["summary"]).strip().splitlines()[0][:120]
            if first_line:
                steps.append(f"摘要: {first_line}")
        steps.append("完成后回董事长审批台签字/结案")

        ok, msg, task = add_todo(
            title=todo_title,
            status="not_started",
            is_urgent=(int(detail.get("priority") or 2) == 1),
            steps=steps,
        )
        return {"success": ok, "message": msg if not ok else f"已转入「我的待办」：{todo_title}", "data": task}

    @router.post("/api/approval/execute")
    async def api_approval_execute(request: Request, current_user: dict = Depends(login_required)):
        """标记工单已执行或直接结案归档。"""
        data = await request.json()
        actor_id = str(current_user.get("emp_id") or "000")
        ok, msg, detail = mark_work_order_executed(
            work_id=data.get("work_id", ""),
            actor_emp_id=actor_id,
            note=data.get("note", ""),
            close=bool(data.get("close", False)),
        )
        return {"success": ok, "message": msg, "data": detail}

    @router.get("/api/approval/logs")
    async def api_approval_logs(
        work_id: str = "",
        actor_emp_id: str = "",
        action: str = "",
        page: int = 1,
        page_size: int = 50,
        current_user: dict = Depends(login_required),
    ):
        """分页查询审计与打回日志。"""
        items, total = get_audit_logs(
            work_id=work_id,
            actor_emp_id=actor_emp_id,
            action=action,
            page=page,
            page_size=page_size,
        )
        return {"success": True, "items": items, "total": total}

    return router
