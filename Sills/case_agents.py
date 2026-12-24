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


def run_mail_patrol_scan(trigger_type: str = "manual", limit: int = 12) -> dict[str, Any]:
    """邮件检测员巡查（严格通过 MCP 工具 mail_list + case_create_from_intake 执行，零绕过）。

    模式 A：邮件同步后轻量初筛 + 手动点击「立即巡查新邮件」按钮。
    只把尚未入跟单且含客户询价/订单/催单/付款/售后关键词的新邮件自动立项，绝不擅自回复。
    """
    agent = get_agent_by_dept("2_sales") or get_agent("AGT-2-SALES")
    if not agent or not int(agent.get("is_enabled") or 0):
        return {"success": False, "message": "2.销售/邮件巡查员工未启用", "created": 0}

    allowed = agent.get("allowed_mcp_tools") or []
    run_id = record_agent_run_start(agent["agent_id"], trigger_type=trigger_type)
    t0 = time.time()
    mcp_calls: list[dict[str, Any]] = []

    res_list = invoke_mcp_tool_strict("mail_list", {"page": 1, "page_size": limit, "is_sent": 0}, allowed)
    mcp_calls.append({"tool": "mail_list", "args": {"page": 1, "page_size": limit, "is_sent": 0}, "ok": "error" not in res_list})
    if "error" in res_list:
        ms = int((time.time() - t0) * 1000)
        record_agent_run_finish(run_id, agent["agent_id"], "error", res_list["error"], mcp_calls=mcp_calls, latency_ms=ms)
        return {"success": False, "message": res_list["error"], "created": 0}

    mails = res_list.get("items") or res_list.get("emails") or []
    biz_keywords = ("询价", "报价", "rfq", "quote", "견적", "문의", "발주", "order", "po", "見積", "在庫", "付款", "水单", "退货", "异常", "납기", "催")
    created_cases = []
    for m in mails:
        mid = m.get("id")
        if not mid or find_case_by_mail_id(int(mid)):
            continue
        subj = str(m.get("subject") or "")
        preview = str(m.get("content_preview") or "")
        hay = (subj + " " + preview).lower()
        # 仅当邮件关联了已知客户或包含明确业务关键词时自动立项，过滤垃圾广告
        if not m.get("cli_id") and not any(kw in hay for kw in biz_keywords):
            continue
        c_res = invoke_mcp_tool_strict(
            "case_create_from_intake",
            {
                "title": subj[:120] or f"新邮件需求 #{mid}",
                "case_type": "order",
                "source_channel": "邮件",
                "source_mail_id": int(mid),
                "cli_id": str(m.get("cli_id") or ""),
                "cli_name": str(m.get("cli_name") or m.get("from_name") or m.get("from_addr") or ""),
                "raw_requirement": f"发件人: {m.get('from_name') or ''} <{m.get('from_addr') or ''}>\n主题: {subj}\n\n{preview[:1200]}",
            },
            allowed,
        )
        mcp_calls.append({"tool": "case_create_from_intake", "args": {"source_mail_id": int(mid)}, "ok": "error" not in c_res})
        if "case_id" in c_res:
            created_cases.append(c_res["case_id"])

    ms = int((time.time() - t0) * 1000)
    summary = f"巡查收件箱最近 {len(mails)} 封邮件，自动新建 {len(created_cases)} 笔到「待转区」（需董事长同意后才进入正式跟单）" + (f"：{', '.join(created_cases[:5])}" if created_cases else "（无新增遗漏）")
    record_agent_run_finish(
        run_id=run_id,
        agent_id=agent["agent_id"],
        status="success",
        summary=summary,
        cases_processed=len(created_cases),
        mcp_calls=mcp_calls,
        latency_ms=ms,
    )
    return {"success": True, "created": len(created_cases), "case_ids": created_cases, "summary": summary}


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
