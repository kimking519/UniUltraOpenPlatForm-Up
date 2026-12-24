"""全生命周期跟单中心页面与 API 路由（/case-center 及 /api/case/*）。

支持：
- 订单跟单（order/rma）与非订单专项报表（ops）双轨管理；
- 社媒/人工/邮件随时录入 Case；
- 单笔 Case 自定义阶段节点加减、关联报价编号（offer_ids）加减；
- 董事长派发任务给任意 AI 员工（严格经 MCP 网关执行）、验收通过、打回重做(v1->v2)；
- 硬性三门禁关闭（全任务验收 + 跟单员 MCP 标准确认 + 财务 MCP 标准确认）；
- 邮件检测员一键巡查与跟单员 8 项全局体检。
"""

from __future__ import annotations

import threading
from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse

from Sills.case_agents import dispatch_case_to_agent, run_mail_patrol_scan
from Sills.db_agent_employee import list_agents
from Sills.db_case import (
    accept_case_task,
    append_case_event,
    approve_pending_case,
    close_case_strict,
    create_case,
    delete_case,
    find_case_by_mail_id,
    get_case_detail,
    get_case_stats,
    list_cases,
    reject_case_task,
    restore_case,
    update_case_fields,
)
from mcp_server.tools_case import _standard_tracker_audit_logic


def create_case_center_router(templates, login_required) -> APIRouter:
    router = APIRouter()

    @router.get("/case-center", response_class=HTMLResponse)
    async def case_center_page(request: Request, current_user: dict = Depends(login_required)):
        """全生命周期跟单中心主页面（升级替代原董事长审批台）。"""
        return templates.TemplateResponse(request, "case_center.html", {
            "request": request,
            "current_user": current_user,
            "active_page": "case_center",
        })

    @router.get("/api/case/stats")
    async def api_case_stats(current_user: dict = Depends(login_required)):
        return {"success": True, "stats": get_case_stats()}

    @router.get("/api/case/list")
    async def api_case_list(
        case_type: str = "",
        stage: str = "",
        status: str = "",
        search: str = "",
        finance_status: str = "",
        limit: int = 80,
        current_user: dict = Depends(login_required),
    ):
        items = list_cases(
            case_type=case_type,
            stage=stage,
            status=status,
            search=search,
            finance_status=finance_status,
            limit=limit,
        )
        return {"success": True, "items": items, "stats": get_case_stats()}

    @router.get("/api/case/global-audit")
    async def api_case_global_audit(current_user: dict = Depends(login_required)):
        """实时运行跟单员 8 项全局体检摘要。"""
        return {"success": True, "audit": _standard_tracker_audit_logic("")}

    @router.get("/api/case/agents-brief")
    async def api_case_agents_brief(current_user: dict = Depends(login_required)):
        """返回可供派发的在岗 AI 员工简表。"""
        return {"success": True, "agents": list_agents(enabled_only=True)}

    @router.get("/api/case/{case_id}")
    async def api_case_detail(case_id: str, current_user: dict = Depends(login_required)):
        c = get_case_detail(case_id)
        if not c:
            return {"success": False, "message": "跟单不存在"}
        return {"success": True, "case": c}

    @router.post("/api/case/intake")
    async def api_case_intake(request: Request, current_user: dict = Depends(login_required)):
        """社媒 / BOM / 人工 / 邮件 / 非订单专项随时录入 Case，并可选立即派发给首棒 AI 员工。"""
        data = await request.json()
        manual_flag = bool(data.get("manual_create", False))
        actor = current_user.get("emp_name") or "chairman"
        title = str(data.get("title") or "").strip()
        case_type = str(data.get("case_type") or "order").strip()
        source_channel = str(data.get("source_channel") or "微信").strip()
        source_mail_id = data.get("source_mail_id")
        if source_mail_id:
            try:
                source_mail_id = int(source_mail_id)
                existed = find_case_by_mail_id(source_mail_id)
                if existed:
                    if existed.get("status") == "pending_review" and manual_flag:
                        approve_pending_case(existed["case_id"], actor=actor)
                        return {
                            "success": True,
                            "case": get_case_detail(existed["case_id"]),
                            "existed": True,
                            "approved": True,
                            "message": f"该邮件原在待转区（{existed['case_id']}），已批准进入正式跟单区",
                        }
                    return {"success": True, "case": existed, "existed": True, "message": f"该邮件已在跟单 {existed['case_id']} 中"}
            except Exception:
                source_mail_id = None

        raw_req = str(data.get("raw_requirement") or "").strip()
        if not title:
            first_line = next((ln.strip() for ln in raw_req.splitlines() if ln.strip()), "")
            title = first_line[:60] or "新客户需求"

        offer_ids = data.get("offer_ids") if isinstance(data.get("offer_ids"), list) else []
        case_obj = create_case(
            title=title,
            case_type=case_type,
            source_channel=source_channel,
            source_mail_id=source_mail_id,
            cli_id=str(data.get("cli_id") or "").strip(),
            cli_name=str(data.get("cli_name") or "").strip(),
            contact_name=str(data.get("contact_name") or "").strip(),
            order_no=str(data.get("order_no") or "").strip(),
            raw_requirement=raw_req,
            offer_ids=[str(x).strip() for x in offer_ids if str(x).strip()],
            created_by=actor if manual_flag else (data.get("created_by") or "agent"),
            manual_create=manual_flag,
        )

        # 仅董事长手动创建并直接生成的 Case 才允许立即派发；待转区记录一律不自动派发
        dispatch_agent_id = str(data.get("dispatch_agent_id") or "").strip()
        dispatch_note = str(data.get("dispatch_note") or "").strip()
        dispatched = False
        if dispatch_agent_id and case_obj.get("status") == "active":
            dispatched = True
            threading.Thread(
                target=dispatch_case_to_agent,
                kwargs={
                    "case_id": case_obj["case_id"],
                    "agent_id": dispatch_agent_id,
                    "instruction": dispatch_note,
                },
                daemon=True,
            ).start()

        msg = "已创建并进入正式跟单" if manual_flag else "非手动创建，已放入待转区，等待董事长审核"
        return {"success": True, "case": case_obj, "dispatched": dispatched, "message": msg}

    @router.post("/api/case/{case_id}/update")
    async def api_case_update(case_id: str, request: Request, current_user: dict = Depends(login_required)):
        """更新单笔 Case 的当前阶段、自定义阶段列表(加减节点)、关联报价编号(加减)、订单号等。"""
        data = await request.json()
        c = get_case_detail(case_id)
        if not c:
            return {"success": False, "message": "跟单不存在"}

        allowed_keys = ("stage", "stages", "offer_ids", "order_no", "cli_id", "cli_name", "title", "raw_requirement", "priority")
        updates = {k: data[k] for k in allowed_keys if k in data}
        if not updates:
            return {"success": True, "case": c}

        updated = update_case_fields(case_id, updates)
        if "stage" in updates and updates["stage"] != c.get("stage"):
            stages = (updated or {}).get("stages") or []
            old_lbl = next((s["label"] for s in (c.get("stages") or []) if s["id"] == c.get("stage")), c.get("stage"))
            new_lbl = next((s["label"] for s in stages if s["id"] == updates["stage"]), updates["stage"])
            append_case_event(
                case_id=case_id,
                stage=new_lbl,
                actor_role="chairman",
                event_type="stage_change",
                title=f"董事长切换阶段：{old_lbl} → {new_lbl}",
            )
        if "offer_ids" in updates:
            append_case_event(
                case_id=case_id,
                stage="",
                actor_role="chairman",
                event_type="offer_link",
                title="更新关联报价编号",
                content="当前关联报价编号：" + (", ".join(updates["offer_ids"]) or "无"),
            )
        return {"success": True, "case": get_case_detail(case_id)}

    @router.post("/api/case/{case_id}/dispatch")
    async def api_case_dispatch(case_id: str, request: Request, current_user: dict = Depends(login_required)):
        """董事长派发任务给指定 AI 员工（严格通过 MCP 网关执行，返回结果待验收）。"""
        data = await request.json()
        agent_id = str(data.get("agent_id") or "").strip()
        instruction = str(data.get("instruction") or "").strip()
        if not agent_id:
            return {"success": False, "message": "请选择要派发的 AI 员工"}
        res = dispatch_case_to_agent(case_id=case_id, agent_id=agent_id, instruction=instruction)
        return {**res, "case": get_case_detail(case_id)}

    @router.post("/api/case/{case_id}/task/accept")
    async def api_case_task_accept(case_id: str, request: Request, current_user: dict = Depends(login_required)):
        data = await request.json()
        task_id = str(data.get("task_id") or "").strip()
        note = str(data.get("note") or "").strip()
        ok, msg = accept_case_task(case_id, task_id, note)
        return {"success": ok, "message": msg, "case": get_case_detail(case_id)}

    @router.post("/api/case/{case_id}/task/reject")
    async def api_case_task_reject(case_id: str, request: Request, current_user: dict = Depends(login_required)):
        """董事长打回任务并填写整改要求，自动重新触发原 AI 员工产出下一版本(v2+)。"""
        data = await request.json()
        task_id = str(data.get("task_id") or "").strip()
        reason = str(data.get("reason") or "").strip()
        if not reason:
            return {"success": False, "message": "请填写打回重做意见"}
        ok, msg, target = reject_case_task(case_id, task_id, reason)
        if not ok or not target:
            return {"success": False, "message": msg}
        res = dispatch_case_to_agent(
            case_id=case_id,
            agent_id=target.get("agent_id") or "",
            instruction=target.get("instruction") or "",
            rework_task_id=task_id,
            reject_reason=reason,
        )
        return {"success": res.get("success", False), "message": res.get("message") or "已重做并重新呈报验收", "case": get_case_detail(case_id)}

    @router.post("/api/case/{case_id}/note")
    async def api_case_note(case_id: str, request: Request, current_user: dict = Depends(login_required)):
        data = await request.json()
        content = str(data.get("content") or "").strip()
        if not content:
            return {"success": False, "message": "备注内容不能为空"}
        c = get_case_detail(case_id)
        if not c:
            return {"success": False, "message": "跟单不存在"}
        stages = c.get("stages") or []
        st_lbl = next((s["label"] for s in stages if s["id"] == c.get("stage")), c.get("stage") or "")
        append_case_event(
            case_id=case_id,
            stage=st_lbl,
            actor_role="chairman",
            event_type="manual_note",
            title=str(data.get("title") or "董事长跟进记录"),
            content=content,
        )
        return {"success": True, "case": get_case_detail(case_id)}

    @router.post("/api/case/{case_id}/split")
    async def api_case_split(case_id: str, request: Request, current_user: dict = Depends(login_required)):
        """部分成交拆分：从原询价 Case 拆出成交的报价编号组成独立成交订单 Case。"""
        data = await request.json()
        orig = get_case_detail(case_id)
        if not orig:
            return {"success": False, "message": "原跟单不存在"}
        split_offers = [str(x).strip() for x in (data.get("offer_ids") or []) if str(x).strip()]
        order_no = str(data.get("order_no") or "").strip()
        sub_title = str(data.get("title") or f"【部分成交拆分】{orig['title']}").strip()
        sub_case = create_case(
            title=sub_title,
            case_type="order",
            source_channel=orig.get("source_channel") or "manual",
            cli_id=orig.get("cli_id") or "",
            cli_name=orig.get("cli_name") or "",
            contact_name=orig.get("contact_name") or "",
            order_no=order_no,
            raw_requirement=orig.get("raw_requirement") or "",
            offer_ids=split_offers,
            stage="order",
            parent_case_id=case_id,
            created_by=current_user.get("emp_name") or "chairman",
            manual_create=True,
        )
        if split_offers:
            remain = [x for x in (orig.get("offer_ids") or []) if x not in set(split_offers)]
            update_case_fields(case_id, {"offer_ids": remain})
        append_case_event(
            case_id=case_id,
            stage="下单",
            actor_role="chairman",
            event_type="split",
            title=f"部分成交拆出子单 {sub_case['case_id']}",
            content=f"已拆出报价编号：{', '.join(split_offers) or '无'}，绑定订单号：{order_no or '待绑定'}",
        )
        return {"success": True, "sub_case": sub_case, "parent_case": get_case_detail(case_id)}

    @router.post("/api/case/{case_id}/approve")
    async def api_case_approve(case_id: str, current_user: dict = Depends(login_required)):
        """董事长审核同意：将待转区记录转入正式跟单区。"""
        if str(current_user.get("rule") or "") not in ("3", "0"):
            return {"success": False, "message": "仅管理员（董事长）可审批待转区记录"}
        ok, msg = approve_pending_case(case_id, actor=current_user.get("emp_name") or "chairman")
        return {"success": ok, "message": msg, "case": get_case_detail(case_id), "stats": get_case_stats()}

    @router.post("/api/case/{case_id}/delete")
    async def api_case_delete(case_id: str, current_user: dict = Depends(login_required)):
        """删除待转区记录（连同时间轴事件一并清理，仅限管理员）。"""
        if str(current_user.get("rule") or "") not in ("3", "0"):
            return {"success": False, "message": "仅管理员（董事长）可删除记录"}
        ok, msg = delete_case(case_id, actor=current_user.get("emp_name") or "chairman")
        return {"success": ok, "message": msg, "stats": get_case_stats()}

    @router.post("/api/case/{case_id}/close")
    async def api_case_close(case_id: str, request: Request, current_user: dict = Depends(login_required)):
        """董事长归档 Case（支持一键归档，必填归档原因备注）。"""
        c0 = get_case_detail(case_id)
        if c0 and c0.get("status") == "pending_review":
            return {"success": False, "message": "该记录尚在待转区，不能归档；如不跟进请直接点击「删除」。"}
        note = ""
        force = False
        try:
            data = await request.json()
            note = str(data.get("note") or "").strip()
            force = bool(data.get("force", False))
        except Exception:
            pass
        ok, msg = close_case_strict(case_id, note=note, force=force)
        return {"success": ok, "message": msg, "case": get_case_detail(case_id)}

    @router.post("/api/case/{case_id}/restore")
    async def api_case_restore(case_id: str, request: Request, current_user: dict = Depends(login_required)):
        """恢复已归档 Case 至正式跟单区（必须填写恢复原因）。"""
        reason = ""
        try:
            data = await request.json()
            reason = str(data.get("reason") or "").strip()
        except Exception:
            pass
        ok, msg = restore_case(case_id, reason=reason, actor=current_user.get("emp_name") or "chairman")
        return {"success": ok, "message": msg, "case": get_case_detail(case_id), "stats": get_case_stats()}

    @router.post("/api/case/patrol-mail")
    async def api_case_patrol_mail(current_user: dict = Depends(login_required)):
        """手动触发邮件检测员巡查收件箱新邮件（严格通过 MCP 执行）。"""
        return run_mail_patrol_scan(trigger_type="manual", limit=15)

    return router
