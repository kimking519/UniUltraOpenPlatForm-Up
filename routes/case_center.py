"""全生命周期跟单中心页面与 API 路由（/case-center 及 /api/case/*）。

支持：
- 订单跟单（order/rma）与非订单专项报表（ops）双轨管理；
- 社媒/人工/邮件随时录入 Case；
- 单笔 Case 自定义阶段节点加减、关联报价编号（offer_ids）加减；
- 董事长派发任务给任意 AI 员工（严格经 MCP 网关执行）、验收通过、打回重做(v1->v2)；
- 关闭/归档仅需董事长（管理员）同意，无需财务与跟单确认；
- 邮件检测员一键巡查与跟单员 8 项全局体检。
"""

from __future__ import annotations

import threading
from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse

from Sills.case_agents import approve_and_execute_case_task, ceo_orchestrate_mission, dispatch_case_to_agent, run_mail_patrol_scan
from Sills.db_agent_employee import get_agent, get_agent_by_dept, list_agents
from Sills.db_case import (
    accept_case_task,
    append_case_event,
    approve_pending_case,
    cancel_case_task,
    close_case_strict,
    create_case,
    delete_case,
    clear_pending_cases,
    find_case_by_mail_id,
    get_case_detail,
    get_case_stats,
    list_cases,
    propose_case_task,
    reject_case_task,
    restore_case,
    sanitize_offer_ids,
    update_case_fields,
    update_case_stage_by_actor,
)
from Sills.db_offer import extract_mpn_candidates, get_offers_by_ids, search_offers_for_link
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
        valid_offer_ids, invalid_offer_ids = sanitize_offer_ids(offer_ids)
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
            offer_ids=valid_offer_ids,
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
        if invalid_offer_ids:
            msg += f"（已忽略 {len(invalid_offer_ids)} 个库中不存在的编号：{', '.join(invalid_offer_ids[:5])}）"
        return {"success": True, "case": case_obj, "dispatched": dispatched, "message": msg, "invalid_offer_ids": invalid_offer_ids}

    @router.post("/api/case/{case_id}/update")
    async def api_case_update(case_id: str, request: Request, current_user: dict = Depends(login_required)):
        """更新单笔 Case 的当前阶段、自定义阶段列表(加减节点)、关联报价编号(加减)、订单号等。"""
        data = await request.json()
        c = get_case_detail(case_id)
        if not c:
            return {"success": False, "message": "跟单不存在"}

        allowed_keys = ("stage", "stages", "offer_ids", "order_no", "cli_id", "cli_name", "title", "raw_requirement", "priority")
        updates = {k: data[k] for k in allowed_keys if k in data}
        invalid_offer_ids = []
        if "offer_ids" in updates:
            updates["offer_ids"], invalid_offer_ids = sanitize_offer_ids(updates["offer_ids"])
        if not updates:
            return {"success": True, "case": c, "invalid_offer_ids": invalid_offer_ids}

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
        return {"success": True, "case": get_case_detail(case_id), "invalid_offer_ids": invalid_offer_ids}

    @router.post("/api/case/{case_id}/dispatch")
    async def api_case_dispatch(case_id: str, request: Request, current_user: dict = Depends(login_required)):
        """董事长下达任务（默认直达 AI CEO，由 CEO 自行拆解并调度下属角色完成，返回处理记录与验收方法）。"""
        data = await request.json()
        agent_id = str(data.get("agent_id") or "").strip()
        instruction = str(data.get("instruction") or "").strip()
        if not agent_id or agent_id in ("0_ceo", "ceo", "auto"):
            ceo_ag = get_agent_by_dept("0_ceo")
            if not ceo_ag:
                return {"success": False, "message": "未找到 AI CEO（0_ceo）岗位配置"}
            res = ceo_orchestrate_mission(
                case_id=case_id,
                mission_instruction=instruction,
                actor=current_user.get("emp_name") or "chairman",
            )
            return {**res, "case": get_case_detail(case_id)}
        res = dispatch_case_to_agent(case_id=case_id, agent_id=agent_id, instruction=instruction)
        return {**res, "case": get_case_detail(case_id)}

    @router.post("/api/case/{case_id}/ceo-execute")
    async def api_case_ceo_execute(case_id: str, request: Request, current_user: dict = Depends(login_required)):
        """董事长确认正式分派后，由 AI CEO 自主拆解任务、分配下属角色执行、记录处理过程并给出验收方法。"""
        if str(current_user.get("rule") or "") not in ("3", "0"):
            return {"success": False, "message": "仅管理员（董事长）可正式分派任务给 AI CEO"}
        data = await request.json()
        instruction = str(data.get("instruction") or "").strip()
        task_id = str(data.get("task_id") or "").strip()
        res = ceo_orchestrate_mission(
            case_id=case_id,
            mission_instruction=instruction,
            actor=current_user.get("emp_name") or "chairman",
            existing_task_id=task_id,
        )
        return {**res, "case": get_case_detail(case_id), "stats": get_case_stats()}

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

    @router.post("/api/case/{case_id}/task/propose")
    async def api_case_task_propose(case_id: str, request: Request, current_user: dict = Depends(login_required)):
        """生成一条待董事长批准执行的任务提案（pending_approval）。"""
        data = await request.json()
        agent_id = str(data.get("agent_id") or "").strip()
        instruction = str(data.get("instruction") or "").strip()
        reason = str(data.get("reason") or "").strip()
        ag = get_agent(agent_id)
        if not ag:
            return {"success": False, "message": f"未找到 AI 员工 {agent_id}"}
        ok, msg, task = propose_case_task(
            case_id=case_id,
            agent_id=ag["agent_id"],
            agent_name=ag["name"],
            instruction=instruction or "请按本岗位职责处理并呈报验收。",
            proposed_by=str(data.get("proposed_by") or "ceo"),
            reason=reason,
        )
        return {"success": ok, "message": msg, "task": task, "case": get_case_detail(case_id), "stats": get_case_stats()}

    @router.post("/api/case/{case_id}/task/approve-run")
    async def api_case_task_approve_run(case_id: str, request: Request, current_user: dict = Depends(login_required)):
        """董事长批准执行某条待审批任务（仅管理员可调用），批准后立即唤醒对应岗位 Agent 执行。"""
        if str(current_user.get("rule") or "") not in ("3", "0"):
            return {"success": False, "message": "仅董事长（管理员）可批准执行 AI 任务"}
        data = await request.json()
        task_id = str(data.get("task_id") or "").strip()
        if not task_id:
            return {"success": False, "message": "缺少 task_id"}
        res = approve_and_execute_case_task(
            case_id=case_id,
            task_id=task_id,
            actor=str(current_user.get("emp_name") or "chairman"),
        )
        res["stats"] = get_case_stats()
        return res

    @router.post("/api/case/{case_id}/task/cancel")
    async def api_case_task_cancel(case_id: str, request: Request, current_user: dict = Depends(login_required)):
        """董事长驳回取消待审批任务（仅管理员可调用）。"""
        if str(current_user.get("rule") or "") not in ("3", "0"):
            return {"success": False, "message": "仅董事长（管理员）可驳回待执行任务"}
        data = await request.json()
        task_id = str(data.get("task_id") or "").strip()
        reason = str(data.get("reason") or "").strip()
        ok, msg = cancel_case_task(
            case_id=case_id,
            task_id=task_id,
            reason=reason,
            actor=str(current_user.get("emp_name") or "chairman"),
        )
        return {"success": ok, "message": msg, "case": get_case_detail(case_id), "stats": get_case_stats()}

    @router.post("/api/case/{case_id}/stage")
    async def api_case_stage(case_id: str, request: Request, current_user: dict = Depends(login_required)):
        """快捷切换订单阶段（售前/发货/售后；专项无阶段自动拦截）。"""
        data = await request.json()
        stage = str(data.get("stage") or "").strip()
        reason = str(data.get("reason") or "").strip()
        ok, msg, updated = update_case_stage_by_actor(case_id=case_id, new_stage=stage, actor_role="chairman", reason=reason)
        return {"success": ok, "message": msg, "case": get_case_detail(case_id), "stats": get_case_stats()}

    @router.post("/api/case/{case_id}/delete")
    async def api_case_delete(case_id: str, current_user: dict = Depends(login_required)):
        """删除待转区记录（连同时间轴事件一并清理，仅限管理员）。"""
        if str(current_user.get("rule") or "") not in ("3", "0"):
            return {"success": False, "message": "仅管理员（董事长）可删除记录"}
        ok, msg = delete_case(case_id, actor=current_user.get("emp_name") or "chairman")
        return {"success": ok, "message": msg, "stats": get_case_stats()}

    @router.post("/api/cases/pending/clear")
    async def api_cases_pending_clear(current_user: dict = Depends(login_required)):
        """一键清空待转区全部待审记录（仅限管理员/董事长）。"""
        if str(current_user.get("rule") or "") not in ("3", "0"):
            return {"success": False, "message": "仅管理员（董事长）可清空待转区"}
        ok, msg, cleared = clear_pending_cases()
        return {"success": ok, "message": msg, "cleared": cleared, "stats": get_case_stats()}

    @router.post("/api/case/{case_id}/close")
    async def api_case_close(case_id: str, request: Request, current_user: dict = Depends(login_required)):
        """董事长（管理员）关闭或归档 Case：仅需董事长同意，无需财务/跟单审核；必填原因/备注。"""
        if str(current_user.get("rule") or "") not in ("3", "0"):
            return {"success": False, "message": "仅董事长（管理员）可关闭或归档 Case"}
        note = ""
        force = True
        action = "archive"
        try:
            data = await request.json()
            note = str(data.get("note") or "").strip()
            if "force" in data:
                force = bool(data.get("force"))
            action = str(data.get("action") or "archive").strip() or "archive"
        except Exception:
            pass
        ok, msg = close_case_strict(
            case_id,
            note=note,
            force=force,
            actor=str(current_user.get("emp_name") or "chairman"),
            action=action,
        )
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

    # ==================== 一键关联报价（选择器 / 智能推荐 / 反向转入） ====================

    @router.get("/api/case-offers/search")
    async def api_case_offers_search(
        mode: str = "search",
        keyword: str = "",
        case_id: str = "",
        days: int = 90,
        current_user: dict = Depends(login_required),
    ):
        """报价候选搜索：mode=search 关键词搜索 | client 本客户近期报价 | recommend 智能推荐（型号+客户）。"""
        days_safe = max(1, min(int(days or 90), 3650))
        if mode == "client":
            c = get_case_detail(case_id) if case_id else None
            cid = str(c.get("cli_id") or "") if c else ""
            cname = str(c.get("cli_name") or "") if c else ""
            if not cid and not cname:
                return {"success": True, "items": [], "cli_id": "", "cli_name": "", "hint": "本 Case 尚未绑定客户，请切换到「搜索报价」按型号或客户名查找。"}
            items = search_offers_for_link(cli_id=cid, cli_name=cname, days=days_safe, limit=80)
            return {"success": True, "items": items, "cli_id": cid, "cli_name": cname, "hint": f"本客户（{cname or cid}）近 {days_safe} 天报价"}

        if mode == "recommend":
            c = get_case_detail(case_id) if case_id else None
            if not c:
                return {"success": False, "message": "跟单不存在", "items": []}
            text = f"{c.get('title') or ''}\n{c.get('raw_requirement') or ''}"
            models = extract_mpn_candidates(text, max_n=12)
            models_u = {m.upper() for m in models}
            cid = str(c.get("cli_id") or "")
            cname = str(c.get("cli_name") or "").strip()

            m_items = search_offers_for_link(models=models, limit=80) if models else []
            c_items = search_offers_for_link(cli_id=cid, cli_name=cname, days=days_safe, limit=40) if (cid or cname) else []

            merged: dict[str, dict] = {}
            for it in m_items + c_items:
                if it["offer_id"] not in merged:
                    merged[it["offer_id"]] = dict(it)

            ranked = []
            for it in merged.values():
                mpn_u = it["mpn"].upper()
                mhit = mpn_u in models_u or any(mpn_u and m in mpn_u for m in models_u if len(m) >= 6)
                hit_model = it["mpn"] if mhit else next((m for m in models if mpn_u and m.upper() in mpn_u), "")
                chit = bool((cid and it["cli_id"] == cid) or (cname and len(cname) >= 2 and cname.lower() in it["cli_name"].lower()))
                score = (20 if mhit else 0) + (10 if chit else 0)
                if mhit and chit:
                    reason = f"同客户 + 型号命中({hit_model or it['mpn']})"
                elif mhit:
                    reason = f"型号命中({hit_model or it['mpn']})"
                else:
                    reason = f"同客户近 {days_safe} 天报价"
                it["reason"] = reason
                it["_score"] = score
                ranked.append(it)
            ranked.sort(key=lambda x: x["offer_date"], reverse=True)
            ranked.sort(key=lambda x: -x["_score"])
            for it in ranked:
                it.pop("_score", None)
            return {
                "success": True,
                "items": ranked[:60],
                "models_extracted": models,
                "cli_id": cid,
                "cli_name": cname,
            }

        items = search_offers_for_link(keyword=keyword, limit=80)
        return {"success": True, "items": items, "mode": "search"}

    @router.get("/api/case-offers/by-ids")
    async def api_case_offers_by_ids(ids: str = "", current_user: dict = Depends(login_required)):
        """批量按编号查报价详情并指出无效编号（用于粘贴校验与报价页预选预览）。"""
        import re
        raw_tokens = [x.strip() for x in re.split(r"[,，;；\s]+", ids or "") if x.strip()]
        seen = set()
        clean = []
        for t in raw_tokens:
            if t not in seen:
                seen.add(t)
                clean.append(t)
        found = get_offers_by_ids(clean)
        found_set = {x["offer_id"] for x in found}
        invalid = [t for t in clean if t not in found_set]
        return {"success": True, "items": found, "invalid_ids": invalid, "total_requested": len(clean)}

    @router.get("/api/case-offers/candidate-cases")
    async def api_case_offers_candidate_cases(
        cli_id: str = "",
        cli_name: str = "",
        current_user: dict = Depends(login_required),
    ):
        """报价页反向转入时返回候选进行中跟单 Case（同客户的排最前）。"""
        rows = list_cases(case_type="order", status="active", limit=80)
        cid = (cli_id or "").strip()
        cname = (cli_name or "").strip().lower()
        out = []
        for c in rows:
            same = bool((cid and c.get("cli_id") == cid) or (cname and len(cname) >= 2 and cname in (c.get("cli_name") or "").lower()))
            out.append({
                "case_id": c["case_id"],
                "title": c.get("title") or "",
                "cli_name": c.get("cli_name") or "",
                "order_no": c.get("order_no") or "",
                "stage": c.get("stage") or "",
                "offer_count": len(c.get("offer_ids") or []),
                "same_client": same,
            })
        out.sort(key=lambda x: not x["same_client"])
        return {"success": True, "items": out}

    @router.post("/api/case-offers/append")
    async def api_case_offers_append(request: Request, current_user: dict = Depends(login_required)):
        """把一批报价编号追加关联到指定 Case（自动去重、过滤无效编号、记录时间轴）。"""
        data = await request.json()
        case_id = str(data.get("case_id") or "").strip()
        c = get_case_detail(case_id)
        if not c:
            return {"success": False, "message": "目标跟单不存在或已被删除"}
        valid, invalid = sanitize_offer_ids(data.get("offer_ids") or [])
        merged = list(dict.fromkeys(list(c.get("offer_ids") or []) + valid))
        update_case_fields(case_id, {"offer_ids": merged})
        append_case_event(
            case_id=case_id,
            stage="",
            actor_role=current_user.get("emp_name") or "chairman",
            event_type="offer_link",
            title=f"一键关联报价（新增 {len(valid)} 条）",
            content=f"本次追加 {len(valid)} 条报价，当前共关联 {len(merged)} 条。报价编号：{', '.join(valid[:25])}" + (f" 等{len(valid)}个" if len(valid) > 25 else ""),
        )
        return {
            "success": True,
            "message": f"已关联 {len(valid)} 条报价到 {case_id}",
            "case": get_case_detail(case_id),
            "invalid_offer_ids": invalid,
        }

    @router.post("/api/case-offers/create-with-offers")
    async def api_case_offers_create_with_offers(request: Request, current_user: dict = Depends(login_required)):
        """从报价页勾选报价一键新建订单跟单 Case 并自动关联这些报价（手动创建，直接进正式区）。"""
        data = await request.json()
        valid, invalid = sanitize_offer_ids(data.get("offer_ids") or [])
        cli_id = str(data.get("cli_id") or "").strip()
        cli_name = str(data.get("cli_name") or "").strip()
        title = str(data.get("title") or "").strip()
        if not title:
            first_mpn = valid[0] if valid else ""
            if valid:
                found = get_offers_by_ids(valid[:1])
                first_mpn = found[0]["mpn"] if found else valid[0]
            title = f"{cli_name + ' · ' if cli_name else ''}{first_mpn or '新报价'}" + (f" 等{len(valid)}项报价" if len(valid) > 1 else "") + " 跟单"
        raw_req = str(data.get("raw_requirement") or "").strip()
        if not raw_req and valid:
            raw_req = f"由报价页一键转入跟单，初始关联 {len(valid)} 条报价：{', '.join(valid[:30])}" + (f" 等共{len(valid)}个" if len(valid) > 30 else "")
        case_obj = create_case(
            title=title,
            case_type="order",
            source_channel=str(data.get("source_channel") or "报价页转入"),
            cli_id=cli_id,
            cli_name=cli_name,
            raw_requirement=raw_req,
            offer_ids=valid,
            manual_create=True,
            created_by=current_user.get("emp_name") or "chairman",
        )
        append_case_event(
            case_id=case_obj["case_id"],
            stage="询价",
            actor_role=current_user.get("emp_name") or "chairman",
            event_type="offer_link",
            title=f"初始关联报价 {len(valid)} 条",
            content="报价编号：" + (", ".join(valid) if len(valid) <= 40 else ", ".join(valid[:40]) + f" 等共{len(valid)}个"),
        )
        return {
            "success": True,
            "message": f"已创建跟单 {case_obj['case_id']} 并关联 {len(valid)} 条报价",
            "case": get_case_detail(case_obj["case_id"]),
            "invalid_offer_ids": invalid,
        }

    @router.post("/api/local/open-path")
    async def api_local_open_path(request: Request, current_user: dict = Depends(login_required)):
        """一键打开本机文件或文件夹（仅允许本机回环访问，供 AI CEO 回复中的 file:/// 本地链接调用）。"""
        import os
        import re
        import shutil
        import subprocess
        from urllib.parse import unquote

        client_host = (request.client.host if request.client else "") or ""
        if client_host not in ("127.0.0.1", "::1", "localhost"):
            return {"success": False, "message": "安全限制：仅支持在部署本机一键打开本地路径"}

        data = await request.json()
        raw_path = str(data.get("path") or "").strip()
        if not raw_path:
            return {"success": False, "message": "路径不能为空"}

        # 解析行号锚点（如 #L123 或 #L123-L145）
        line_no = None
        m_line = re.search(r"#L(\d+)(?:-L?\d+)?$", raw_path, re.IGNORECASE)
        if m_line:
            line_no = int(m_line.group(1))
            raw_path = raw_path[:m_line.start()]
        elif "#" in raw_path:
            raw_path = raw_path.split("#", 1)[0]

        # 去掉 file:/// 前缀并 URL 解码
        if raw_path.lower().startswith("file:///"):
            fs_path = unquote(raw_path[8:])
        elif raw_path.lower().startswith("file://"):
            fs_path = unquote(raw_path[7:])
        else:
            fs_path = unquote(raw_path)

        fs_path = os.path.normpath(fs_path)
        if not os.path.exists(fs_path):
            return {"success": False, "message": f"本地路径不存在：{fs_path}"}

        try:
            # 带行号的代码文件优先尝试用 VS Code 精准定位到行
            if line_no and os.path.isfile(fs_path):
                code_bin = shutil.which("code") or shutil.which("code.cmd")
                if code_bin:
                    subprocess.Popen(
                        [code_bin, "--goto", f"{fs_path}:{line_no}"],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                    return {"success": True, "message": f"已在编辑器打开 {os.path.basename(fs_path)}:{line_no}"}
            if hasattr(os, "startfile"):
                os.startfile(fs_path)
            else:
                subprocess.Popen(["xdg-open", fs_path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return {"success": True, "message": f"已打开：{os.path.basename(fs_path) or fs_path}"}
        except Exception as e:
            return {"success": False, "message": f"打开失败：{e}"}

    return router
