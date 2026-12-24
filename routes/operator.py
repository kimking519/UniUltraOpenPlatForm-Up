"""AI 系统操作员页面与 SSE 流式对话路由（/operator）。"""

from __future__ import annotations

import json
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, StreamingResponse

from Sills.ai_operator import (
    create_operator_session,
    delete_operator_session,
    get_operator_session,
    list_operator_engines,
    list_operator_sessions,
    stop_operator_chat,
    stream_operator_chat,
)


def _require_admin(current_user: dict) -> None:
    if str(current_user.get("rule") or "") != "3":
        raise HTTPException(status_code=403, detail="仅管理员（董事长）可使用 AI 系统操作员")


def create_operator_router(templates, login_required) -> APIRouter:
    router = APIRouter()

    @router.get("/operator", response_class=HTMLResponse)
    async def operator_page(request: Request, current_user: dict = Depends(login_required)):
        """类 Gemini 风格的 AI 系统操作员页面。"""
        _require_admin(current_user)
        return templates.TemplateResponse(request, "operator.html", {
            "request": request,
            "current_user": current_user,
            "active_page": "operator",
        })

    @router.get("/api/operator/status")
    async def api_operator_status(current_user: dict = Depends(login_required)):
        """返回所有可用引擎（Gemini CLI / AGY CLI / Kimi / DeepSeek / 通义 / Gemini API）与 MCP 状态。"""
        _require_admin(current_user)
        return {"success": True, **list_operator_engines()}

    @router.get("/api/operator/sessions")
    async def api_operator_sessions_list(current_user: dict = Depends(login_required)):
        _require_admin(current_user)
        return {"success": True, "items": list_operator_sessions()}

    @router.post("/api/operator/sessions")
    async def api_operator_sessions_create(request: Request, current_user: dict = Depends(login_required)):
        _require_admin(current_user)
        data = await request.json() if await request.body() else {}
        session = create_operator_session(
            title=str(data.get("title") or "新对话"),
            engine_key=str(data.get("engine_key") or "gemini_cli"),
            mode=str(data.get("mode") or "safe"),
        )
        return {"success": True, "session": session}

    @router.get("/api/operator/sessions/{session_id}")
    async def api_operator_session_detail(session_id: str, current_user: dict = Depends(login_required)):
        _require_admin(current_user)
        session = get_operator_session(session_id)
        if not session:
            raise HTTPException(status_code=404, detail="会话不存在")
        return {"success": True, "session": session}

    @router.delete("/api/operator/sessions/{session_id}")
    async def api_operator_session_delete(session_id: str, current_user: dict = Depends(login_required)):
        _require_admin(current_user)
        ok = delete_operator_session(session_id)
        return {"success": ok}

    @router.post("/api/operator/stop")
    async def api_operator_stop(request: Request, current_user: dict = Depends(login_required)):
        _require_admin(current_user)
        data = await request.json()
        sid = str(data.get("session_id") or "").strip()
        stopped = stop_operator_chat(sid)
        return {"success": True, "stopped": stopped}

    @router.post("/api/operator/chat")
    async def api_operator_chat(request: Request, current_user: dict = Depends(login_required)):
        """SSE 流式对话：实时输出工具调用过程与最终回复。"""
        _require_admin(current_user)
        data = await request.json()
        session_id = str(data.get("session_id") or "").strip()
        message = str(data.get("message") or "").strip()
        engine_key = str(data.get("engine_key") or "gemini_cli").strip()
        mode = str(data.get("mode") or "safe").strip()

        def event_stream():
            for ev in stream_operator_chat(
                session_id=session_id,
                user_text=message,
                engine_key=engine_key,
                mode=mode,
            ):
                yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"

        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    return router
