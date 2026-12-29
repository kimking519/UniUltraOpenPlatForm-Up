"""8 大岗位 AI 员工任务编排与巡查执行层（全部严格走 MCP 网关）。

核心原则：
1. 每次调用 AI 员工前，实时注入「公司业务宪章(build_role_boundary_prompt)」+ 员工专属 system_prompt；
2. 所有工具调用 100% 经由 Sills/mcp_llm_bridge.py 按该员工已勾选的 MCP 白名单执行；
3. AI 只负责干活、查数、算账、起草与汇报，绝不代替董事长拍板或关闭订单；
4. 支持：董事长手动派发、打回重做(v1->v2)、邮件巡查初筛、员工 Timer 定时巡检。
"""

from __future__ import annotations

import json
import time
from datetime import datetime
from typing import Any, Optional

from Sills.db_agent_employee import (
    get_agent,
    get_agent_by_dept,
    list_agents,
    record_agent_run_finish,
    record_agent_run_start,
)
from Sills.db_biz_capability import build_role_boundary_prompt
from Sills.db_case import (
    add_case_task,
    append_case_event,
    find_case_by_mail_id,
    get_case_detail,
    update_case_fields,
)
from Sills.mcp_llm_bridge import invoke_mcp_tool_strict, run_agent_via_mcp


def _build_employee_system_prompt(agent_cfg: dict[str, Any]) -> str:
    dept_prompt = build_role_boundary_prompt(agent_cfg.get("dept_code") or "0_ceo")
    custom_prompt = (agent_cfg.get("system_prompt") or "").strip()
    tools = agent_cfg.get("allowed_mcp_tools") or []
    parts = [dept_prompt]
    if custom_prompt:
        parts.append(f"【本员工专属作业规范】\n{custom_prompt}")
    parts.append(
        "【MCP 工具使用说明】你只能调用已为你授权的 MCP 工具："
        + (", ".join(tools) if tools else "（当前未勾选任何 MCP 工具，仅可做纯文本分析汇报）")
        + "。请先调用相关 MCP 工具查实真实数据再出具简洁、结构化的中文汇报，绝不编造数据。"
    )
    return "\n\n".join(parts)


def dispatch_case_to_agent(
    case_id: str,
    agent_id: str,
    instruction: str = "",
    rework_task_id: str = "",
    reject_reason: str = "",
) -> dict[str, Any]:
    """由董事长将某笔跟单/专项派发给指定 AI 员工执行（或打回重做 v1 -> v2）。"""
    c = get_case_detail(case_id)
    if not c:
        return {"success": False, "message": f"未找到跟单 {case_id}"}
    if c.get("status") == "pending_review":
        return {"success": False, "message": "该跟单尚在待转区，需董事长点击「同意进入」后才可派发 AI 员工。"}
    agent = get_agent(agent_id)
    if not agent:
        return {"success": False, "message": f"未找到 AI 员工 {agent_id}"}
    if not int(agent.get("is_enabled") or 0):
        return {"success": False, "message": f"AI 员工「{agent['name']}」当前已停用，请先在员工管理中启用。"}

    # 若派发对象是 AI CEO（0_ceo），自动进入 CEO 自主拆解与调度下属员工引擎
    if (agent.get("dept_code") or "") == "0_ceo":
        return ceo_orchestrate_mission(
            case_id=case_id,
            mission_instruction=instruction or "请统筹分析本跟单当前进展，分配对应岗位员工完成必要工作并给出验收方法。",
            actor="chairman",
            rework_task_id=rework_task_id,
            reject_reason=reject_reason,
        )

    stages = c.get("stages") or []
    cur_stage_obj = next((s for s in stages if s.get("id") == c.get("stage")), {"label": c.get("stage") or "当前阶段"})
    stage_label = cur_stage_obj.get("label") or str(c.get("stage") or "")

    run_id = record_agent_run_start(agent_id, trigger_type="dispatch", case_id=case_id)
    if not rework_task_id:
        append_case_event(
            case_id=case_id,
            stage=stage_label,
            actor_role="chairman",
            agent_id=agent_id,
            event_type="dispatch",
            title=f"董事长派发给【{agent['name']}】",
            content=instruction or "请按本岗位职责处理并呈报验收。",
        )

    sys_prompt = _build_employee_system_prompt(agent)
    recent_events = (c.get("events") or [])[:8]
    events_summary = "\n".join(f"- [{e.get('stage')}] {e.get('title')}: {(e.get('content') or '')[:160]}" for e in recent_events)
    user_prompt = (
        f"【跟单编号】{c['case_id']}（类型：{c['case_type']}，当前阶段：{stage_label}）\n"
        f"【客户与订单】客户：{c.get('cli_name') or '未关联'} ({c.get('cli_id') or '-'}) ｜ 订单号：{c.get('order_no') or '未成交'}\n"
        f"【关联报价编号】{', '.join(c.get('offer_ids') or []) or '暂无'}\n"
        f"【需求标题】{c.get('title')}\n"
        f"【原始需求/聊天内容】\n{(c.get('raw_requirement') or '')[:1800]}\n"
        f"【近期时间轴】\n{events_summary or '无'}\n"
    )
    if instruction:
        user_prompt += f"\n【董事长本次派发批示（请重点执行）】\n{instruction}\n"
    if reject_reason:
        user_prompt += f"\n【董事长打回整改要求（请严格修正上一版问题）】\n{reject_reason}\n"
    user_prompt += "\n请调用你被授权的 MCP 工具完成作业，最后用简洁专业中文汇报本次完成内容与下一步建议（等待董事长验收）。"

    res = run_agent_via_mcp(agent, sys_prompt, user_prompt, max_rounds=6)
    mcps_used = list(dict.fromkeys(x["tool"] for x in (res.get("mcp_calls") or [])))
    summary_text = (res.get("content") or res.get("error") or "").strip()
    short_summary = summary_text[:450]

    record_agent_run_finish(
        run_id=run_id,
        agent_id=agent_id,
        status="success" if res.get("success") else "error",
        summary=short_summary,
        llm_account_name=res.get("llm_account_name") or "",
        llm_model=res.get("llm_model") or "",
        cases_processed=1,
        mcp_calls=res.get("mcp_calls") or [],
        detail={"case_id": case_id, "rework_task_id": rework_task_id},
        latency_ms=res.get("latency_ms") or 0,
    )

    if not res.get("success"):
        append_case_event(
            case_id=case_id,
            stage=stage_label,
            actor_role=agent.get("dept_code") or "agent",
            agent_id=agent_id,
            llm_model=res.get("llm_model") or "",
            event_type="agent_error",
            title=f"【{agent['name']}】执行失败",
            content=res.get("error") or "未知错误",
        )
        return {"success": False, "message": res.get("error") or "执行失败", "meta": res}

    # 更新已有打回任务（v2+）或新增一条待董事长验收任务（v1）
    if rework_task_id:
        refreshed = get_case_detail(case_id)
        tasks = list((refreshed or {}).get("tasks") or [])
        for t in tasks:
            if t.get("id") == rework_task_id:
                t["status"] = "pending_review"
                t["summary"] = short_summary
                t["detail"] = summary_text
                t["mcps"] = mcps_used
                t["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                ver = t.get("version", 2)
                break
        else:
            ver = 2
        update_case_fields(case_id, {"tasks": tasks})
        ev_title = f"【{agent['name']}】重做提交 v{ver}（待董事长验收）"
    else:
        task_obj = add_case_task(
            case_id=case_id,
            stage_label=stage_label,
            agent_id=agent_id,
            agent_name=agent["name"],
            summary=short_summary,
            mcps_used=mcps_used,
            instruction=instruction,
            status="pending_review",
            detail_text=summary_text,
        )
        ver = (task_obj or {}).get("version", 1)
        ev_title = f"【{agent['name']}】完成作业 v{ver}（待董事长验收）"

    append_case_event(
        case_id=case_id,
        stage=stage_label,
        actor_role=agent.get("dept_code") or "agent",
        agent_id=agent_id,
        llm_model=res.get("llm_model") or "",
        event_type="task_submitted",
        title=ev_title,
        content=summary_text[:1500],
        payload={"mcps": mcps_used, "latency_ms": res.get("latency_ms", 0)},
    )
    return {
        "success": True,
        "case_id": case_id,
        "agent_name": agent["name"],
        "mcps_used": mcps_used,
        "summary": short_summary,
        "latency_ms": res.get("latency_ms", 0),
    }


def approve_and_execute_case_task(
    case_id: str,
    task_id: str,
    actor: str = "chairman",
) -> dict[str, Any]:
    """董事长批准一条待执行任务（pending_approval）后，正式唤醒对应岗位 Agent 按 MCP 白名单执行。"""
    c = get_case_detail(case_id)
    if not c:
        return {"success": False, "message": f"未找到跟单 {case_id}"}
    if c.get("status") == "pending_review":
        return {"success": False, "message": "该跟单尚在待转区，请先点击「批准立项」进入正式跟单区，再批准执行任务。"}
    if c.get("status") == "closed":
        return {"success": False, "message": "该跟单已归档，无法执行任务"}

    tasks = list(c.get("tasks") or [])
    target = next((t for t in tasks if t.get("id") == task_id), None)
    if not target:
        return {"success": False, "message": f"未找到任务 {task_id}"}
    if target.get("status") != "pending_approval":
        return {"success": False, "message": f"该任务当前状态为 {target.get('status')}，无需重复批准执行"}

    agent_id = target.get("agent_id") or ""
    agent = get_agent(agent_id)
    if not agent:
        return {"success": False, "message": f"未找到指派的 AI 员工 {agent_id}"}
    if not int(agent.get("is_enabled") or 0):
        return {"success": False, "message": f"AI 员工「{agent['name']}」当前已停用，请先启用后再执行"}

    # 若该待执行任务归属 AI CEO，走 CEO 自主拆解与调度引擎
    if (agent.get("dept_code") or "") == "0_ceo":
        return ceo_orchestrate_mission(
            case_id=case_id,
            mission_instruction=target.get("instruction") or "请统筹处理本跟单任务并给出验收方法。",
            actor=actor,
            existing_task_id=task_id,
        )

    stage_label = target.get("stage") or ("专项" if c.get("case_type") == "ops" else "售前")
    instruction = target.get("instruction") or "请按本岗位职责处理并呈报验收。"

    target["status"] = "executing"
    target["approved_by"] = actor or "chairman"
    target["approved_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    target["updated_at"] = target["approved_at"]
    update_case_fields(case_id, {"tasks": tasks})

    append_case_event(
        case_id=case_id,
        stage=stage_label,
        actor_role="chairman",
        agent_id=agent_id,
        event_type="task_approved_run",
        title=f"董事长批准执行【{agent['name']}】任务",
        content=instruction,
        payload={"task_id": task_id},
    )

    run_id = record_agent_run_start(agent_id, trigger_type="approved_dispatch", case_id=case_id)
    sys_prompt = _build_employee_system_prompt(agent)
    recent_events = (c.get("events") or [])[:8]
    events_summary = "\n".join(f"- [{e.get('stage')}] {e.get('title')}: {(e.get('content') or '')[:160]}" for e in recent_events)
    user_prompt = (
        f"【跟单编号】{c['case_id']}（类型：{c['case_type']}，当前阶段：{stage_label}）\n"
        f"【客户与订单】客户：{c.get('cli_name') or '未关联'} ({c.get('cli_id') or '-'}) ｜ 订单号：{c.get('order_no') or '未成交'}\n"
        f"【关联报价编号】{', '.join(c.get('offer_ids') or []) or '暂无'}\n"
        f"【需求标题】{c.get('title')}\n"
        f"【原始需求/聊天内容】\n{(c.get('raw_requirement') or '')[:1800]}\n"
        f"【近期时间轴】\n{events_summary or '无'}\n"
        f"\n【董事长已批准执行的任务指令】\n{instruction}\n"
        "\n请调用你被授权的 MCP 工具完成作业，最后用简洁专业中文汇报本次完成内容与下一步建议（等待董事长验收）。"
    )

    res = run_agent_via_mcp(agent, sys_prompt, user_prompt, max_rounds=6)
    mcps_used = list(dict.fromkeys(x["tool"] for x in (res.get("mcp_calls") or [])))
    summary_text = (res.get("content") or res.get("error") or "").strip()
    short_summary = summary_text[:450]

    record_agent_run_finish(
        run_id=run_id,
        agent_id=agent_id,
        status="success" if res.get("success") else "error",
        summary=short_summary,
        llm_account_name=res.get("llm_account_name") or "",
        llm_model=res.get("llm_model") or "",
        cases_processed=1,
        mcp_calls=res.get("mcp_calls") or [],
        detail={"case_id": case_id, "task_id": task_id},
        latency_ms=res.get("latency_ms") or 0,
    )

    refreshed = get_case_detail(case_id)
    new_tasks = list((refreshed or {}).get("tasks") or [])
    for t in new_tasks:
        if t.get("id") == task_id:
            if res.get("success"):
                t["status"] = "pending_review"
                t["summary"] = short_summary
                t["detail"] = summary_text
                t["mcps"] = mcps_used
                t["last_error"] = ""
            else:
                # 失败时退回 pending_approval 并记录错误，方便董事长重试
                t["status"] = "pending_approval"
                t["last_error"] = res.get("error") or "执行失败"
            t["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            break
    update_case_fields(case_id, {"tasks": new_tasks})

    if not res.get("success"):
        append_case_event(
            case_id=case_id,
            stage=stage_label,
            actor_role=agent.get("dept_code") or "agent",
            agent_id=agent_id,
            llm_model=res.get("llm_model") or "",
            event_type="agent_error",
            title=f"【{agent['name']}】执行失败（已退回待批准）",
            content=res.get("error") or "未知错误",
        )
        return {"success": False, "message": res.get("error") or "执行失败", "case": get_case_detail(case_id)}

    append_case_event(
        case_id=case_id,
        stage=stage_label,
        actor_role=agent.get("dept_code") or "agent",
        agent_id=agent_id,
        llm_model=res.get("llm_model") or "",
        event_type="task_submitted",
        title=f"【{agent['name']}】完成作业 v{target.get('version', 1)}（待董事长验收）",
        content=summary_text[:1500],
        payload={"task_id": task_id, "mcps": mcps_used, "latency_ms": res.get("latency_ms", 0)},
    )
    return {
        "success": True,
        "case_id": case_id,
        "task_id": task_id,
        "agent_name": agent["name"],
        "mcps_used": mcps_used,
        "summary": short_summary,
        "case": get_case_detail(case_id),
    }


def delegate_subordinate_for_case(
    case_id: str,
    agent_id: str,
    instruction: str,
    reason: str = "",
) -> dict[str, Any]:
    """供 AI CEO（API Key 模式与 AGY CLI MCP 模式共用）调用：亲自指派下属 AI 员工执行子任务并写回时间轴。"""
    cid = str(case_id or "").strip()
    aid = str(agent_id or "").strip()
    c = get_case_detail(cid)
    if not c:
        return {"success": False, "error": f"未找到跟单 {cid}"}

    emp = get_agent(aid)
    if not emp:
        return {
            "success": False,
            "error": f"未找到员工 {aid}，请核对花名册；如果公司确实缺少该岗位，请调用 request_resource_from_chairman 向董事长申请增配人员。",
        }
    if not int(emp.get("is_enabled") or 0):
        return {
            "success": False,
            "error": f"员工「{emp['name']}({aid})」当前已停用，请调用 request_resource_from_chairman 向董事长申请启用该岗位。",
        }

    stages = c.get("stages") or []
    cur_stage_obj = next((s for s in stages if s.get("id") == c.get("stage")), {"label": c.get("stage") or "当前阶段"})
    stage_label = cur_stage_obj.get("label") or ("专项" if c.get("case_type") == "ops" else "售前")
    sub_inst = str(instruction or "").strip() or (c.get("title") or "请按跟单要求处理")

    append_case_event(
        case_id=cid,
        stage=stage_label,
        actor_role="0_ceo",
        agent_id=aid,
        event_type="ceo_delegate",
        title=f"AI CEO 分派给【{emp['name']}】",
        content=sub_inst + (f"\n（分工说明：{reason}）" if reason else ""),
    )
    emp_run_id = record_agent_run_start(aid, trigger_type="ceo_delegate", case_id=cid)
    emp_sys = _build_employee_system_prompt(emp)
    latest_case = get_case_detail(cid) or c
    recent_ev = (latest_case.get("events") or [])[:8]
    ev_txt = "\n".join(f"- [{e.get('stage')}] {e.get('title')}: {(e.get('content') or '')[:140]}" for e in recent_ev)
    emp_user = (
        f"【跟单编号】{latest_case['case_id']}（类型：{latest_case['case_type']}，阶段：{stage_label}）\n"
        f"【客户与订单】客户：{latest_case.get('cli_name') or '未关联'} ({latest_case.get('cli_id') or '-'}) ｜ 订单号：{latest_case.get('order_no') or '未成交'}\n"
        f"【关联报价编号】{', '.join(latest_case.get('offer_ids') or []) or '暂无'}\n"
        f"【需求标题】{latest_case.get('title')}\n"
        f"【原始需求】\n{(latest_case.get('raw_requirement') or '')[:1500]}\n"
        f"【近期处理记录】\n{ev_txt or '无'}\n"
        f"\n【AI CEO 给你分派的具体子任务】\n{sub_inst}\n"
        "\n请调用你已授权的 MCP 工具完成作业；如因缺少某项 MCP 工具导致部分动作无法完成，请明确说明缺少哪个工具。最后用简洁中文汇报完成结果。"
    )
    emp_res = run_agent_via_mcp(emp, emp_sys, emp_user, max_rounds=6)
    emp_mcps = list(dict.fromkeys(x["tool"] for x in (emp_res.get("mcp_calls") or [])))
    emp_text = (emp_res.get("content") or emp_res.get("error") or "").strip()
    record_agent_run_finish(
        run_id=emp_run_id,
        agent_id=aid,
        status="success" if emp_res.get("success") else "error",
        summary=emp_text[:450],
        llm_account_name=emp_res.get("llm_account_name") or "",
        llm_model=emp_res.get("llm_model") or "",
        cases_processed=1,
        mcp_calls=emp_res.get("mcp_calls") or [],
        detail={"case_id": cid, "delegated_by": "0_ceo"},
        latency_ms=emp_res.get("latency_ms") or 0,
    )
    append_case_event(
        case_id=cid,
        stage=stage_label,
        actor_role=emp.get("dept_code") or "agent",
        agent_id=aid,
        llm_model=emp_res.get("llm_model") or "",
        event_type="ceo_sub_done" if emp_res.get("success") else "agent_error",
        title=f"【{emp['name']}】{'完成 CEO 指派' if emp_res.get('success') else '执行异常'}",
        content=emp_text[:1500],
        payload={"mcps": emp_mcps, "latency_ms": emp_res.get("latency_ms", 0), "delegated_by": "0_ceo"},
    )
    return {
        "success": bool(emp_res.get("success")),
        "agent_id": aid,
        "agent_name": emp["name"],
        "dept_code": emp.get("dept_code") or "",
        "mcps_used": emp_mcps,
        "latency_ms": emp_res.get("latency_ms") or 0,
        "result": emp_text[:2200],
    }


def record_ceo_resource_request(
    case_id: str,
    request_type: str,
    target_role: str,
    missing_mcps: list[str] | None,
    reason: str,
    ceo_agent_id: str = "AGT-0-CEO",
) -> dict[str, Any]:
    """记录 AI CEO 向董事长提交的人员或 MCP 权限申请并写入跟单时间轴。"""
    cid = str(case_id or "").strip()
    c = get_case_detail(cid) or {}
    stages = c.get("stages") or []
    cur_stage_obj = next((s for s in stages if s.get("id") == c.get("stage")), {"label": c.get("stage") or "当前阶段"})
    stage_label = cur_stage_obj.get("label") or ("专项" if c.get("case_type") == "ops" else "售前")
    req_obj = {
        "request_type": request_type or "missing_mcp",
        "target_role": str(target_role or "").strip(),
        "missing_mcps": [str(x).strip() for x in (missing_mcps or []) if str(x).strip()],
        "reason": str(reason or "").strip(),
        "ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    mcp_part = f"；需开通 MCP：{', '.join(req_obj['missing_mcps'])}" if req_obj["missing_mcps"] else ""
    if cid:
        append_case_event(
            case_id=cid,
            stage=stage_label,
            actor_role="0_ceo",
            agent_id=ceo_agent_id or "AGT-0-CEO",
            event_type="resource_request",
            title=f"AI CEO 向董事长申请资源/权限（{req_obj['target_role'] or '团队配置'}）",
            content=f"{req_obj['reason']}{mcp_part}",
            payload=req_obj,
        )
    return {"success": True, "recorded": True, "request": req_obj, "message": "已登记资源/权限申请，将一并呈报董事长审批。"}


def ceo_orchestrate_mission(
    case_id: str,
    mission_instruction: str,
    actor: str = "chairman",
    rework_task_id: str = "",
    reject_reason: str = "",
    existing_task_id: str = "",
) -> dict[str, Any]:
    """董事长正式分派任务给 AI CEO 后，由 CEO 自主拆解任务、调度下属 AI 员工完成作业、留痕并给出董事长验收方法。"""
    c = get_case_detail(case_id)
    if not c:
        return {"success": False, "message": f"未找到跟单 {case_id}"}
    if c.get("status") == "pending_review":
        return {"success": False, "message": "该跟单尚在待转区，请先点击「批准立项」进入正式跟单区。"}
    if c.get("status") == "closed":
        return {"success": False, "message": "该跟单已归档，无法执行任务"}

    ceo_agent = get_agent_by_dept("0_ceo")
    if not ceo_agent:
        return {"success": False, "message": "未找到 AI CEO（0_ceo）岗位配置，请在 AI 员工管理中检查。"}

    stages = c.get("stages") or []
    cur_stage_obj = next((s for s in stages if s.get("id") == c.get("stage")), {"label": c.get("stage") or "当前阶段"})
    stage_label = cur_stage_obj.get("label") or ("专项" if c.get("case_type") == "ops" else "售前")
    instruction = (mission_instruction or "").strip() or "请统筹处理本跟单当前待办事项并给出验收方法。"

    all_agents = list_agents()
    subordinates = [a for a in all_agents if (a.get("dept_code") or "") != "0_ceo"]
    sub_map = {a["agent_id"]: a for a in subordinates}
    roster_lines = []
    for a in subordinates:
        st_txt = "在岗" if int(a.get("is_enabled") or 0) else "已停用"
        tools_txt = ", ".join(a.get("allowed_mcp_tools") or []) or "无已授权 MCP"
        roster_lines.append(
            f"- {a['agent_id']} | {a['name']}（{a.get('dept_code')}，{st_txt}）| 已授权 MCP: {tools_txt}"
        )

    run_id = record_agent_run_start(ceo_agent["agent_id"], trigger_type="ceo_orchestrate", case_id=case_id)
    append_case_event(
        case_id=case_id,
        stage=stage_label,
        actor_role="chairman",
        agent_id=ceo_agent["agent_id"],
        event_type="ceo_mission_start",
        title="董事长正式分派任务给【AI CEO】",
        content=instruction + (f"\n（打回整改要求：{reject_reason}）" if reject_reason else ""),
    )

    delegations: list[dict[str, Any]] = []
    resource_requests: list[dict[str, Any]] = []

    def _run_subordinate(agent_id: str, sub_instruction: str, reason: str = "") -> dict[str, Any]:
        emp = sub_map.get(agent_id)
        if not emp:
            return {
                "error": f"未找到员工 {agent_id}，请核对花名册；如果公司确实缺少该岗位，请调用 request_resource_from_chairman 向董事长申请增配人员。"
            }
        if not int(emp.get("is_enabled") or 0):
            return {
                "error": f"员工「{emp['name']}({agent_id})」当前已停用，请调用 request_resource_from_chairman 向董事长申请启用该岗位。"
            }
        sub_inst = (sub_instruction or "").strip() or instruction
        append_case_event(
            case_id=case_id,
            stage=stage_label,
            actor_role="0_ceo",
            agent_id=agent_id,
            event_type="ceo_delegate",
            title=f"AI CEO 分派给【{emp['name']}】",
            content=sub_inst + (f"\n（分工说明：{reason}）" if reason else ""),
        )
        emp_run_id = record_agent_run_start(agent_id, trigger_type="ceo_delegate", case_id=case_id)
        emp_sys = _build_employee_system_prompt(emp)
        latest_case = get_case_detail(case_id) or c
        recent_ev = (latest_case.get("events") or [])[:8]
        ev_txt = "\n".join(f"- [{e.get('stage')}] {e.get('title')}: {(e.get('content') or '')[:140]}" for e in recent_ev)
        emp_user = (
            f"【跟单编号】{latest_case['case_id']}（类型：{latest_case['case_type']}，阶段：{stage_label}）\n"
            f"【客户与订单】客户：{latest_case.get('cli_name') or '未关联'} ({latest_case.get('cli_id') or '-'}) ｜ 订单号：{latest_case.get('order_no') or '未成交'}\n"
            f"【关联报价编号】{', '.join(latest_case.get('offer_ids') or []) or '暂无'}\n"
            f"【需求标题】{latest_case.get('title')}\n"
            f"【原始需求】\n{(latest_case.get('raw_requirement') or '')[:1500]}\n"
            f"【近期处理记录】\n{ev_txt or '无'}\n"
            f"\n【AI CEO 给你分派的具体子任务】\n{sub_inst}\n"
            "\n请调用你已授权的 MCP 工具完成作业；如因缺少某项 MCP 工具导致部分动作无法完成，请明确说明缺少哪个工具。最后用简洁中文汇报完成结果。"
        )
        emp_res = run_agent_via_mcp(emp, emp_sys, emp_user, max_rounds=6)
        emp_mcps = list(dict.fromkeys(x["tool"] for x in (emp_res.get("mcp_calls") or [])))
        emp_text = (emp_res.get("content") or emp_res.get("error") or "").strip()
        record_agent_run_finish(
            run_id=emp_run_id,
            agent_id=agent_id,
            status="success" if emp_res.get("success") else "error",
            summary=emp_text[:450],
            llm_account_name=emp_res.get("llm_account_name") or "",
            llm_model=emp_res.get("llm_model") or "",
            cases_processed=1,
            mcp_calls=emp_res.get("mcp_calls") or [],
            detail={"case_id": case_id, "delegated_by": "0_ceo"},
            latency_ms=emp_res.get("latency_ms") or 0,
        )
        rec = {
            "agent_id": agent_id,
            "agent_name": emp["name"],
            "dept_code": emp.get("dept_code") or "",
            "instruction": sub_inst,
            "reason": reason,
            "success": bool(emp_res.get("success")),
            "mcps": emp_mcps,
            "summary": emp_text[:400],
            "detail": emp_text[:2000],
            "latency_ms": emp_res.get("latency_ms") or 0,
            "ts": datetime.now().strftime("%H:%M:%S"),
        }
        delegations.append(rec)
        append_case_event(
            case_id=case_id,
            stage=stage_label,
            actor_role=emp.get("dept_code") or "agent",
            agent_id=agent_id,
            llm_model=emp_res.get("llm_model") or "",
            event_type="ceo_sub_done" if emp_res.get("success") else "agent_error",
            title=f"【{emp['name']}】{'完成 CEO 指派' if emp_res.get('success') else '执行异常'}",
            content=emp_text[:1500],
            payload={"mcps": emp_mcps, "latency_ms": emp_res.get("latency_ms", 0), "delegated_by": "0_ceo"},
        )
        return {
            "success": bool(emp_res.get("success")),
            "agent_id": agent_id,
            "agent_name": emp["name"],
            "mcps_used": emp_mcps,
            "result": emp_text[:2200],
        }

    def _request_resource(request_type: str, target_role: str, missing_mcps: list[str], reason: str) -> dict[str, Any]:
        req_obj = {
            "request_type": request_type or "missing_mcp",
            "target_role": str(target_role or "").strip(),
            "missing_mcps": [str(x).strip() for x in (missing_mcps or []) if str(x).strip()],
            "reason": str(reason or "").strip(),
            "ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
        resource_requests.append(req_obj)
        mcp_part = f"；需开通 MCP：{', '.join(req_obj['missing_mcps'])}" if req_obj["missing_mcps"] else ""
        append_case_event(
            case_id=case_id,
            stage=stage_label,
            actor_role="0_ceo",
            agent_id=ceo_agent["agent_id"],
            event_type="resource_request",
            title=f"AI CEO 向董事长申请资源/权限（{req_obj['target_role'] or '团队配置'}）",
            content=f"{req_obj['reason']}{mcp_part}",
            payload=req_obj,
        )
        return {"success": True, "recorded": True, "message": "已登记资源/权限申请，将一并呈报董事长审批。"}

    ceo_extra_tools = [
        {
            "type": "function",
            "function": {
                "name": "delegate_to_employee",
                "description": "由 AI CEO 亲自指派一名在岗下属 AI 员工立刻执行子任务（严格按该员工 MCP 白名单作业），并实时返回其执行结果。严禁让董事长自己去分派。",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "agent_id": {"type": "string", "description": "下属员工 ID（来自花名册，如 AGT-2-SALES、AGT-4-BUY、AGT-5-FIN、AGT-6-TRACK）"},
                        "instruction": {"type": "string", "description": "给该员工的清晰具体作业指令"},
                        "reason": {"type": "string", "description": "简短分工说明（可选）"},
                    },
                    "required": ["agent_id", "instruction"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "request_resource_from_chairman",
                "description": "当公司缺少对应岗位员工、员工已停用、或某员工缺少完成任务所需的 MCP 工具权限时，向董事长提交资源/权限申请。",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "request_type": {"type": "string", "enum": ["missing_agent", "missing_mcp"], "description": "missing_agent=缺人/需启用岗位；missing_mcp=缺MCP工具权限"},
                        "target_role": {"type": "string", "description": "涉及的岗位名称或需新增的角色名"},
                        "missing_mcps": {"type": "array", "items": {"type": "string"}, "description": "缺少的 MCP 工具名称列表（如有）"},
                        "reason": {"type": "string", "description": "为什么需要该人员或权限，以及开通后能完成什么"},
                    },
                    "required": ["request_type", "target_role", "reason"],
                },
            },
        },
    ]

    def _ceo_extra_exec(t_name: str, t_args: dict[str, Any]) -> dict[str, Any]:
        if t_name == "delegate_to_employee":
            return _run_subordinate(
                agent_id=str(t_args.get("agent_id") or "").strip(),
                sub_instruction=str(t_args.get("instruction") or "").strip(),
                reason=str(t_args.get("reason") or "").strip(),
            )
        if t_name == "request_resource_from_chairman":
            return _request_resource(
                request_type=str(t_args.get("request_type") or "missing_mcp"),
                target_role=str(t_args.get("target_role") or ""),
                missing_mcps=t_args.get("missing_mcps") or [],
                reason=str(t_args.get("reason") or ""),
            )
        return {"error": f"未知编排工具 {t_name}"}

    ceo_sys_prompt_base = (
        _build_employee_system_prompt(ceo_agent)
        + "\n\n【AI CEO（小顾）统筹执行铁律（必须严格遵守）】\n"
        "1. **严格听令执行、严禁自作主张**：只做金董事长明确批示要求的事情，绝不擅自追加未要求的操作、不私自改动无关单据、不替董事长补填未经确认的价格或字段；遇缺信息或超出批示范围的情况，立即简短说明并请示董事长。\n"
        "2. 董事长只向你（小顾 / AI CEO）下达任务，绝不会亲自去给具体部门角色派活。\n"
        "3. 收到已批准任务后，你必须自己拆解步骤，调用 `delegate_to_employee` 亲自安排合适的下属 AI 员工依次完成（可调度 1~4 名角色协作）。**绝对禁止在回复中说“请董事长分派给 XXX 处理”**！\n"
        "4. 如果发现某个环节缺人（无对应岗位或已停用）或下属缺少完成任务所需的 MCP 工具，请调用 `request_resource_from_chairman` 明确向董事长提出人员或 MCP 授权要求，同时把现有条件能完成的部分先做完。\n"
        "5. 所有下属执行完毕后，请输出**极简明了**的中文最终汇报（结论先行、少废话），包含三块精炼结构：\n"
        "   - **一、结论与结果**（1~2 句话说清核心结果与关键单号/数字）\n"
        "   - **二、分工记录**（每个下属 1 行写清做了什么）\n"
        "   - **三、验收要点**（2~3 条可一眼核对的检查项；如有资源/MCP申请一并简述）\n"
    )
    try:
        from Sills import ai_memory as op_memory
        ceo_sys_prompt = op_memory.build_system_prompt(ceo_sys_prompt_base, instruction)
    except Exception:
        ceo_sys_prompt = ceo_sys_prompt_base
    recent_events = (c.get("events") or [])[:8]
    events_summary = "\n".join(f"- [{e.get('stage')}] {e.get('title')}: {(e.get('content') or '')[:140]}" for e in recent_events)
    ceo_user_prompt = (
        f"【跟单编号】{c['case_id']}（类型：{c['case_type']}，当前阶段：{stage_label}）\n"
        f"【客户与订单】客户：{c.get('cli_name') or '未关联'} ({c.get('cli_id') or '-'}) ｜ 订单号：{c.get('order_no') or '未成交'}\n"
        f"【关联报价编号】{', '.join(c.get('offer_ids') or []) or '暂无'}\n"
        f"【跟单标题】{c.get('title')}\n"
        f"【原始需求/上下文】\n{(c.get('raw_requirement') or '')[:1800]}\n"
        f"【近期时间轴】\n{events_summary or '无'}\n"
        f"\n【公司当前下属 AI 员工花名册与已授权 MCP】\n" + ("\n".join(roster_lines) or "暂无下属员工") + "\n"
        f"\n【董事长正式下达给你的任务】\n{instruction}\n"
        + (f"\n【董事长打回整改要求】\n{reject_reason}\n" if reject_reason else "")
        + "\n请立刻自行拆解并调度下属员工完成上述任务，最后按要求格式汇报并给出「董事长验收方法」。"
    )

    ceo_res = run_agent_via_mcp(
        ceo_agent,
        ceo_sys_prompt,
        ceo_user_prompt,
        max_rounds=8,
        extra_tools=ceo_extra_tools,
        extra_executor=_ceo_extra_exec,
    )
    ceo_mcps = list(dict.fromkeys(
        [x["tool"] for x in (ceo_res.get("mcp_calls") or []) if x.get("tool") not in ("delegate_to_employee", "request_resource_from_chairman")]
        + [m for d in delegations for m in (d.get("mcps") or [])]
    ))
    summary_text = (ceo_res.get("content") or ceo_res.get("error") or "").strip()
    short_summary = summary_text[:450]

    record_agent_run_finish(
        run_id=run_id,
        agent_id=ceo_agent["agent_id"],
        status="success" if ceo_res.get("success") else "error",
        summary=short_summary,
        llm_account_name=ceo_res.get("llm_account_name") or "",
        llm_model=ceo_res.get("llm_model") or "",
        cases_processed=1,
        mcp_calls=ceo_res.get("mcp_calls") or [],
        detail={"case_id": case_id, "delegations_count": len(delegations), "resource_requests": resource_requests},
        latency_ms=ceo_res.get("latency_ms") or 0,
    )

    if not ceo_res.get("success"):
        append_case_event(
            case_id=case_id,
            stage=stage_label,
            actor_role="0_ceo",
            agent_id=ceo_agent["agent_id"],
            llm_model=ceo_res.get("llm_model") or "",
            event_type="agent_error",
            title="【AI CEO】统筹执行异常",
            content=ceo_res.get("error") or "未知错误",
        )
        return {
            "success": False,
            "message": ceo_res.get("error") or "AI CEO 执行失败",
            "delegations": delegations,
            "resource_requests": resource_requests,
            "case": get_case_detail(case_id),
        }

    target_tid = existing_task_id or rework_task_id
    saved_task_id = target_tid
    if target_tid:
        refreshed = get_case_detail(case_id)
        tasks = list((refreshed or {}).get("tasks") or [])
        found = False
        for t in tasks:
            if t.get("id") == target_tid:
                t["status"] = "pending_review"
                t["agent_id"] = ceo_agent["agent_id"]
                t["agent_name"] = ceo_agent["name"]
                t["summary"] = short_summary
                t["detail"] = summary_text
                t["mcps"] = ceo_mcps
                t["delegations"] = delegations
                t["resource_requests"] = resource_requests
                t["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                found = True
                break
        if found:
            update_case_fields(case_id, {"tasks": tasks})
        else:
            target_tid = ""
    if not target_tid:
        task_obj = add_case_task(
            case_id=case_id,
            stage_label=stage_label,
            agent_id=ceo_agent["agent_id"],
            agent_name=ceo_agent["name"],
            summary=short_summary,
            mcps_used=ceo_mcps,
            instruction=instruction,
            status="pending_review",
            detail_text=summary_text,
        )
        saved_task_id = (task_obj or {}).get("id") or ""
        if saved_task_id:
            refreshed = get_case_detail(case_id)
            tasks = list((refreshed or {}).get("tasks") or [])
            for t in tasks:
                if t.get("id") == saved_task_id:
                    t["delegations"] = delegations
                    t["resource_requests"] = resource_requests
                    break
            update_case_fields(case_id, {"tasks": tasks})

    roles_used = "、".join(dict.fromkeys(d["agent_name"] for d in delegations)) or "AI CEO 亲自统筹"
    append_case_event(
        case_id=case_id,
        stage=stage_label,
        actor_role="0_ceo",
        agent_id=ceo_agent["agent_id"],
        llm_model=ceo_res.get("llm_model") or "",
        event_type="task_submitted",
        title=f"【AI CEO】统筹完成（调度：{roles_used} · 待董事长验收）",
        content=summary_text[:1800],
        payload={
            "task_id": saved_task_id,
            "mcps": ceo_mcps,
            "delegations": delegations,
            "resource_requests": resource_requests,
            "latency_ms": ceo_res.get("latency_ms", 0),
        },
    )
    return {
        "success": True,
        "case_id": case_id,
        "task_id": saved_task_id,
        "agent_name": ceo_agent["name"],
        "mcps_used": ceo_mcps,
        "delegations": delegations,
        "resource_requests": resource_requests,
        "summary": short_summary,
        "detail": summary_text,
        "latency_ms": ceo_res.get("latency_ms", 0),
        "case": get_case_detail(case_id),
    }


def run_mail_patrol_scan(trigger_type: str = "manual", limit: int = 15) -> dict[str, Any]:
    """只读巡查收件箱新邮件：不自动建单、不添加到待转区或任务表，仅汇总发现与建议供 AI CEO 聊天区汇报。"""
    agent = get_agent_by_dept("2_sales") or get_agent("AGT-2-SALES")
    if not agent or not int(agent.get("is_enabled") or 0):
        return {"success": False, "message": "2.销售/邮件巡查员工未启用", "created": 0, "candidates": [], "report_md": ""}

    allowed = agent.get("allowed_mcp_tools") or []
    run_id = record_agent_run_start(agent["agent_id"], trigger_type=trigger_type)
    t0 = time.time()
    mcp_calls: list[dict[str, Any]] = []

    res_list = invoke_mcp_tool_strict("mail_list", {"page": 1, "page_size": limit, "is_sent": 0}, allowed)
    mcp_calls.append({"tool": "mail_list", "args": {"page": 1, "page_size": limit, "is_sent": 0}, "ok": "error" not in res_list})
    if "error" in res_list:
        ms = int((time.time() - t0) * 1000)
        record_agent_run_finish(run_id, agent["agent_id"], "error", res_list["error"], mcp_calls=mcp_calls, latency_ms=ms)
        return {"success": False, "message": res_list["error"], "created": 0, "candidates": [], "report_md": ""}

    mails = res_list.get("items") or res_list.get("emails") or []
    cat_rules = [
        ("退货/售后", ("退货", "异常", "不良", "rma", "defect", "불량", "반품"), "建议优先核查批次与品质问题，向董事长请示售后方案"),
        ("付款/水单", ("付款", "水单", "remittance", "payment", "송금", "입금", "invoice", "pi"), "建议核对银行流水入账并更新订单付款状态"),
        ("下单/催单", ("下单", "发주", "발주", "order", "po", "납기", "催", "ship", "delivery"), "建议核对库存/交期，请示是否转客户订单或更新发货进度"),
        ("询价/报价", ("询价", "报价", "rfq", "quote", "견적", "문의", "見積", "在庫", "price"), "建议核价并起草报价单，请示董事长确认报价后回复"),
    ]
    all_biz_kws = tuple(kw for _, kws, _ in cat_rules for kw in kws)

    candidates: list[dict[str, Any]] = []
    for m in mails:
        mid = m.get("id")
        if not mid or find_case_by_mail_id(int(mid)):
            continue
        subj = str(m.get("subject") or "").strip()
        preview = str(m.get("content_preview") or "").strip()
        hay = (subj + " " + preview).lower()
        if not m.get("cli_id") and not any(kw in hay for kw in all_biz_kws):
            continue

        category = "客户往来"
        suggestion = "建议查阅邮件正文，按需决定是否跟进"
        for cat_name, kws, sug in cat_rules:
            if any(kw in hay for kw in kws):
                category = cat_name
                suggestion = sug
                break

        candidates.append({
            "mail_id": int(mid),
            "cli_id": str(m.get("cli_id") or ""),
            "sender": str(m.get("cli_name") or m.get("from_name") or m.get("from_addr") or "-"),
            "subject": subj[:90] or f"(无主题 #{mid})",
            "received_at": str(m.get("received_at") or "")[:16],
            "category": category,
            "suggestion": suggestion,
        })

    ms = int((time.time() - t0) * 1000)
    if candidates:
        rows_md = "\n".join(
            f"| #{c['mail_id']} | {c['sender']} | {c['category']} | {c['subject'].replace('|', '｜')} | {c['suggestion']} |"
            for c in candidates[:12]
        )
        report_md = (
            f"### 新邮件巡查报告（共扫描最近 {len(mails)} 封，发现 **{len(candidates)}** 封未建跟单的业务邮件）\n\n"
            f"> 已按您的要求**未自动创建任何任务或待转区跟单**，以下供您审阅：\n\n"
            f"| 邮件ID | 客户/发件人 | 分类 | 邮件主题 | 建议处理 |\n"
            f"| :--- | :--- | :--- | :--- | :--- |\n"
            f"{rows_md}\n\n"
            f"**请指示**：如需跟进其中某几封，直接告诉我邮件 ID（例如“把 #371736 建单并查现货价”），我先向您确认后再执行。"
        )
    else:
        report_md = (
            f"### 新邮件巡查报告\n\n"
            f"已巡查收件箱最近 **{len(mails)}** 封邮件，暂未发现遗漏的未建单客户业务邮件（无需新建任务）。"
        )

    summary = f"巡查最近 {len(mails)} 封邮件，发现 {len(candidates)} 封未入跟单的业务邮件（仅汇报建议，未自动建单）"
    record_agent_run_finish(
        run_id=run_id,
        agent_id=agent["agent_id"],
        status="success",
        summary=summary,
        cases_processed=len(candidates),
        mcp_calls=mcp_calls,
        latency_ms=ms,
    )
    return {
        "success": True,
        "created": 0,
        "found": len(candidates),
        "candidates": candidates,
        "summary": summary,
        "report_md": report_md,
    }


def run_agent_scheduled_job(agent_id: str, trigger_type: str = "timer") -> dict[str, Any]:
    """执行任意 AI 员工的一次定时/手动打卡作业（全部走 MCP 白名单）。"""
    agent = get_agent(agent_id)
    if not agent:
        return {"success": False, "message": "员工不存在"}
    if not int(agent.get("is_enabled") or 0):
        return {"success": False, "message": "员工已停用"}

    role_type = str(agent.get("role_type") or "custom").lower()
    # 2. 销售员工定时巡查收件箱新邮件
    if role_type == "sales" and trigger_type == "timer":
        return run_mail_patrol_scan(trigger_type="timer", limit=int((agent.get("config") or {}).get("patrol_batch_size") or 15))

    # 6. 跟单员定时运行 8 项标准体检（零幻觉 MCP 直调，省 Token 且 100% 准确）
    if role_type == "tracker":
        run_id = record_agent_run_start(agent_id, trigger_type=trigger_type)
        t0 = time.time()
        allowed = agent.get("allowed_mcp_tools") or []
        audit = invoke_mcp_tool_strict("case_tracker_audit", {}, allowed)
        ms = int((time.time() - t0) * 1000)
        if "error" in audit:
            record_agent_run_finish(run_id, agent_id, "error", audit["error"], mcp_calls=[{"tool": "case_tracker_audit", "ok": False}], latency_ms=ms)
            return {"success": False, "message": audit["error"]}
        warns = [f"{x['item']}: {x['detail']}" for x in (audit.get("checks") or []) if not x.get("passed")]
        summary = "8项全局体检全部绿灯通过！" if not warns else f"发现 {len(warns)} 项异常：" + "；".join(warns[:4])
        record_agent_run_finish(
            run_id=run_id,
            agent_id=agent_id,
            status="success",
            summary=summary,
            cases_processed=len(audit.get("checks") or []),
            mcp_calls=[{"tool": "case_tracker_audit", "args": {}, "ok": True, "latency_ms": ms}],
            detail=audit,
            latency_ms=ms,
        )
        return {"success": True, "summary": summary, "audit": audit}

    # 其他岗位（CEO / 营销 / 采购 / 财务 / 自定义员工）：通过 MCP-to-LLM 网关自主查数并汇报
    run_id = record_agent_run_start(agent_id, trigger_type=trigger_type)
    sys_prompt = _build_employee_system_prompt(agent)
    user_prompt = (
        f"现在是 {datetime.now().strftime('%Y-%m-%d %H:%M')}，请执行你的定时巡检/本职巡查任务。\n"
        "请通过你被授权的 MCP 工具查看当前需要关注的跟单、报价、订单或异常事项，"
        "用 3~5 条简明中文向董事长汇报当前进展与需要董事长拍板的事项（绝不越权执行最终决策）。"
    )
    res = run_agent_via_mcp(agent, sys_prompt, user_prompt, max_rounds=5)
    summary = (res.get("content") or res.get("error") or "").strip()[:500]
    record_agent_run_finish(
        run_id=run_id,
        agent_id=agent_id,
        status="success" if res.get("success") else "error",
        summary=summary,
        llm_account_name=res.get("llm_account_name") or "",
        llm_model=res.get("llm_model") or "",
        cases_processed=len(res.get("mcp_calls") or []),
        mcp_calls=res.get("mcp_calls") or [],
        latency_ms=res.get("latency_ms") or 0,
    )
    return {"success": bool(res.get("success")), "summary": summary, "mcp_calls": res.get("mcp_calls") or []}
