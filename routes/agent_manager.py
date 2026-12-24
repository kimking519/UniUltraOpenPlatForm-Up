"""AI 员工管理（专属 LLM + Timer 定时 + 手动分配 MCP 权限）与公司业务宪章路由。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse

from Sills.agent_scheduler import (
    get_running_agent_ids,
    is_scheduler_paused,
    set_scheduler_paused,
    trigger_agent_async,
)
from Sills.ai_agent_config import list_ai_agents
from Sills.db_agent_employee import (
    create_agent,
    delete_agent,
    get_agent,
    list_agent_run_logs,
    list_agents,
    update_agent,
)
from Sills.db_biz_capability import (
    DEPARTMENTS,
    create_capability,
    delete_capability,
    list_capabilities,
    update_capability,
)
from Sills.mcp_llm_bridge import get_mcp_tool_catalog


def create_agent_manager_router(templates, login_required) -> APIRouter:
    router = APIRouter()

    @router.get("/agents")
    async def agent_manager_page(request: Request, current_user: dict = Depends(login_required)):
        """AI 员工管理已合并至全生命周期跟单中心 Tab，自动跳转保持兼容。"""
        return RedirectResponse(url="/case-center?tab=agents", status_code=302)

    @router.get("/api/agents/overview")
    async def api_agents_overview(current_user: dict = Depends(login_required)):
        """一次返回：全部 AI 员工 + 可选 LLM 账号 + 分组 MCP 工具目录 + 调度器状态 + 公司业务宪章。"""
        llm_res = list_ai_agents()
        llm_accounts = [
            {
                "id": a.get("id"),
                "name": a.get("name"),
                "provider": a.get("provider"),
                "model": a.get("model"),
                "enabled": bool(a.get("enabled")),
            }
            for a in (llm_res.get("accounts") or [])
            if a.get("enabled")
        ]
        return {
            "success": True,
            "agents": list_agents(),
            "running_agent_ids": get_running_agent_ids(),
            "scheduler_paused": is_scheduler_paused(),
            "llm_accounts": llm_accounts,
            "mcp_groups": get_mcp_tool_catalog(),
            "departments": DEPARTMENTS,
            "capabilities": list_capabilities(),
        }

    @router.post("/api/agents/create")
    async def api_agents_create(request: Request, current_user: dict = Depends(login_required)):
        data = await request.json()
        if not str(data.get("name") or "").strip():
            return {"success": False, "message": "请填写 AI 员工名称"}
        ag = create_agent(data)
        return {"success": True, "agent": ag}

    @router.post("/api/agents/{agent_id}/update")
    async def api_agents_update(agent_id: str, request: Request, current_user: dict = Depends(login_required)):
        data = await request.json()
        ag = update_agent(agent_id, data)
        if not ag:
            return {"success": False, "message": "AI 员工不存在"}
        return {"success": True, "agent": ag}

    @router.delete("/api/agents/{agent_id}")
    async def api_agents_delete(agent_id: str, current_user: dict = Depends(login_required)):
        ok, msg = delete_agent(agent_id)
        return {"success": ok, "message": msg}

    @router.post("/api/agents/{agent_id}/run-now")
    async def api_agents_run_now(agent_id: str, current_user: dict = Depends(login_required)):
        ag = get_agent(agent_id)
        if not ag:
            return {"success": False, "message": "AI 员工不存在"}
        ok, msg = trigger_agent_async(agent_id, trigger_type="manual")
        return {"success": ok, "message": msg}

    @router.get("/api/agents/{agent_id}/logs")
    async def api_agents_logs(agent_id: str, limit: int = 30, current_user: dict = Depends(login_required)):
        return {"success": True, "logs": list_agent_run_logs(agent_id=agent_id, limit=limit)}

    @router.post("/api/agents/scheduler/toggle")
    async def api_agents_scheduler_toggle(request: Request, current_user: dict = Depends(login_required)):
        data = await request.json()
        paused = set_scheduler_paused(bool(data.get("paused")))
        return {"success": True, "scheduler_paused": paused}

    # ============ 公司业务宪章 & 动态能力边界 CRUD ============
    @router.post("/api/biz-capabilities/create")
    async def api_cap_create(request: Request, current_user: dict = Depends(login_required)):
        data = await request.json()
        if not str(data.get("title") or "").strip():
            return {"success": False, "message": "请填写能力名称"}
        cap = create_capability(
            dept_code=str(data.get("dept_code") or "0_ceo").strip(),
            title=str(data.get("title") or "").strip(),
            description=str(data.get("description") or "").strip(),
            boundary_note=str(data.get("boundary_note") or "").strip(),
            status=str(data.get("status") or "active").strip(),
            trigger_mode=str(data.get("trigger_mode") or "event").strip(),
            linked_mcp_tools=data.get("linked_mcp_tools") if isinstance(data.get("linked_mcp_tools"), list) else [],
            sort_order=int(data.get("sort_order") or 100),
        )
        return {"success": True, "capability": cap}

    @router.post("/api/biz-capabilities/{cap_id}/update")
    async def api_cap_update(cap_id: str, request: Request, current_user: dict = Depends(login_required)):
        data = await request.json()
        cap = update_capability(cap_id, data)
        if not cap:
            return {"success": False, "message": "能力项不存在"}
        return {"success": True, "capability": cap}

    @router.delete("/api/biz-capabilities/{cap_id}")
    async def api_cap_delete(cap_id: str, current_user: dict = Depends(login_required)):
        ok = delete_capability(cap_id)
        return {"success": ok, "message": "已删除" if ok else "能力项不存在"}

    return router
