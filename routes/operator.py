"""AI 系统操作员页面与 SSE 流式对话路由（/operator）。"""

from __future__ import annotations

import json
from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, StreamingResponse

from Sills.ai_operator import (
    create_operator_session,
    delete_operator_session,
    get_operator_job_status,
    get_operator_session,
    list_operator_engines,
    list_operator_sessions,
    stop_operator_chat,
    stream_operator_chat,
    subscribe_operator_job,
)
from Sills.ceo_image_store import (
    cleanup_expired_ceo_images,
    get_ceo_image_path,
    get_ceo_image_stats,
    save_ceo_attachment,
    save_ceo_image,
    set_image_retention_days,
)


def _require_admin(current_user: dict) -> None:
    if str(current_user.get("rule") or "") != "3":
        raise HTTPException(status_code=403, detail="仅管理员（董事长）可使用 AI 系统操作员")


def create_operator_router(templates, login_required) -> APIRouter:
    router = APIRouter()

    @router.get("/operator", response_class=HTMLResponse)
    async def operator_page(request: Request, current_user: dict = Depends(login_required)):
        """原独立 AI 操作员已整合至全生命周期跟单中心「CEO 指挥会话」，自动重定向兼容旧入口。"""
        _require_admin(current_user)
        return RedirectResponse(url="/case-center?tab=ceo", status_code=302)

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
        return {"success": True, "session": session, "active_job": get_operator_job_status(session_id)}

    @router.get("/api/operator/sessions/{session_id}/stream")
    async def api_operator_session_stream(session_id: str, after: int = 0, current_user: dict = Depends(login_required)):
        """断线重连 / 切页回来后的后台任务续流订阅接口。"""
        _require_admin(current_user)

        def event_stream():
            for ev in subscribe_operator_job(session_id, after=after):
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

    @router.post("/api/operator/upload-file")
    async def api_operator_upload_file(
        file: UploadFile = File(...),
        current_user: dict = Depends(login_required),
    ):
        """上传 AI CEO 对话附件（支持图片及 Excel/PDF/Word/文本/ZIP 等业务文件）。"""
        _require_admin(current_user)
        try:
            raw = await file.read()
            info = save_ceo_attachment(file.filename or "file", raw, file.content_type or "")
            return {"success": True, "attachment": info, "image": info}
        except ValueError as ve:
            return {"success": False, "message": str(ve)}
        except Exception as e:
            return {"success": False, "message": f"上传失败：{e}"}

    @router.get("/api/operator/file/{filename}")
    async def api_operator_get_file(filename: str, current_user: dict = Depends(login_required)):
        """下载/查看 AI CEO 聊天附件。"""
        _require_admin(current_user)
        p = get_ceo_image_path(filename)
        if not p:
            raise HTTPException(status_code=404, detail="文件不存在或已过期清理")
        return FileResponse(str(p), filename=p.name)

    @router.post("/api/operator/upload-image")
    async def api_operator_upload_image(
        file: UploadFile = File(...),
        current_user: dict = Depends(login_required),
    ):
        """上传 AI CEO 对话图片（保存到 uploads/ceo_chat/）。"""
        _require_admin(current_user)
        try:
            raw = await file.read()
            info = save_ceo_image(file.filename or "image.png", raw, file.content_type or "")
            return {"success": True, "image": info}
        except ValueError as ve:
            return {"success": False, "message": str(ve)}
        except Exception as e:
            return {"success": False, "message": f"上传失败：{e}"}

    @router.get("/api/operator/image/{filename}")
    async def api_operator_get_image(filename: str, current_user: dict = Depends(login_required)):
        """读取 AI CEO 聊天图片。"""
        _require_admin(current_user)
        p = get_ceo_image_path(filename)
        if not p:
            raise HTTPException(status_code=404, detail="图片不存在或已过期清理")
        return FileResponse(str(p))

    @router.get("/api/operator/settings")
    async def api_operator_settings_get(current_user: dict = Depends(login_required)):
        """获取 AI CEO 面板设置（图片保留时间与存储概览）。"""
        _require_admin(current_user)
        return {"success": True, **get_ceo_image_stats()}

    @router.post("/api/operator/settings")
    async def api_operator_settings_save(request: Request, current_user: dict = Depends(login_required)):
        """保存 AI CEO 图片保留天数（0 = 永久保留）。"""
        _require_admin(current_user)
        data = await request.json() if await request.body() else {}
        try:
            days = int(data.get("retention_days", 30))
        except Exception:
            return {"success": False, "message": "保留天数格式无效"}
        saved_days = set_image_retention_days(days)
        return {"success": True, "retention_days": saved_days, **get_ceo_image_stats()}

    @router.post("/api/operator/images/cleanup")
    async def api_operator_images_cleanup(current_user: dict = Depends(login_required)):
        """立即按当前保留时间清理过期聊天图片。"""
        _require_admin(current_user)
        res = cleanup_expired_ceo_images()
        return {"success": True, **res, **get_ceo_image_stats()}

    @router.post("/api/operator/chat")
    async def api_operator_chat(request: Request, current_user: dict = Depends(login_required)):
        """SSE 流式对话：实时输出工具调用过程与最终回复（支持附带图片）。"""
        _require_admin(current_user)
        data = await request.json()
        session_id = str(data.get("session_id") or "").strip()
        message = str(data.get("message") or "").strip()
        engine_key = str(data.get("engine_key") or "gemini_cli").strip()
        mode = str(data.get("mode") or "safe").strip()
        images = data.get("attachments") if isinstance(data.get("attachments"), list) else (
            data.get("images") if isinstance(data.get("images"), list) else []
        )

        def event_stream():
            for ev in stream_operator_chat(
                session_id=session_id,
                user_text=message,
                engine_key=engine_key,
                mode=mode,
                images=images,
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
