"""飞书机器人管理与主动推送 API 路由。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request


def create_feishu_router(login_required):
    router = APIRouter()

    @router.get("/api/feishu/config")
    async def api_feishu_get_config(current_user: dict = Depends(login_required)):
        from Sills.feishu_bridge import get_feishu_public_config, get_feishu_status
        return {
            "success": True,
            "config": get_feishu_public_config(),
            "status": get_feishu_status(),
        }

    @router.post("/api/feishu/config")
    async def api_feishu_save_config(request: Request, current_user: dict = Depends(login_required)):
        from Sills.feishu_bridge import (
            save_feishu_config,
            start_feishu_bridge,
            stop_feishu_bridge,
            get_feishu_public_config,
            get_feishu_status,
        )
        data = await request.json()
        cfg = save_feishu_config(data if isinstance(data, dict) else {})
        if cfg.get("enabled"):
            res = start_feishu_bridge(force_restart=True)
        else:
            res = stop_feishu_bridge()
        return {
            "success": True,
            "message": res.get("message") or "配置已保存",
            "config": get_feishu_public_config(),
            "status": get_feishu_status(),
        }

    @router.post("/api/feishu/reconnect")
    async def api_feishu_reconnect(current_user: dict = Depends(login_required)):
        from Sills.feishu_bridge import start_feishu_bridge, get_feishu_status
        res = start_feishu_bridge(force_restart=True)
        return {
            "success": bool(res.get("success")),
            "message": res.get("message") or "",
            "status": get_feishu_status(),
        }

    @router.post("/api/feishu/bind-latest")
    async def api_feishu_bind_latest(current_user: dict = Depends(login_required)):
        """一键将最近发过消息的飞书用户绑定为董事长白名单及默认推送目标。"""
        from Sills.feishu_bridge import (
            get_feishu_status,
            load_feishu_config,
            save_feishu_config,
            get_feishu_public_config,
        )
        st = get_feishu_status()
        open_id = (st.get("last_seen_open_id") or "").strip()
        chat_id = (st.get("last_seen_chat_id") or "").strip()
        if not open_id:
            return {
                "success": False,
                "message": "暂未检测到您的飞书消息，请先在飞书里给机器人发送任意一句话（如“你好”），再点一键绑定。",
            }
        cfg = load_feishu_config()
        allowed = list(cfg.get("allowed_open_ids") or [])
        if open_id not in allowed:
            allowed.append(open_id)
        save_feishu_config({
            "allowed_open_ids": allowed,
            "default_open_id": open_id,
            "default_chat_id": chat_id or cfg.get("default_chat_id") or "",
        })
        return {
            "success": True,
            "message": f"已绑定董事长 OpenID: {open_id}",
            "config": get_feishu_public_config(),
            "status": get_feishu_status(),
        }

    @router.post("/api/feishu/test-conn")
    async def api_feishu_test_conn(request: Request, current_user: dict = Depends(login_required)):
        """一键测试飞书 App ID / App Secret 凭证与机器人连通性（线程池执行，不阻塞主事件循环）。"""
        import asyncio
        from Sills.feishu_bridge import test_feishu_connection
        try:
            data = await request.json()
        except Exception:
            data = {}
        app_id = (data.get("app_id") or "") if isinstance(data, dict) else ""
        app_secret = (data.get("app_secret") or "") if isinstance(data, dict) else ""
        return await asyncio.to_thread(test_feishu_connection, app_id=app_id, app_secret=app_secret)

    @router.post("/api/feishu/test-push")
    async def api_feishu_test_push(request: Request, current_user: dict = Depends(login_required)):
        """发送一条测试主动推送消息到飞书。"""
        from Sills.feishu_bridge import send_feishu_proactive_message
        try:
            data = await request.json()
        except Exception:
            data = {}
        text = (data.get("text") or "").strip() if isinstance(data, dict) else ""
        title = (data.get("title") or "").strip() if isinstance(data, dict) else ""
        if not text:
            text = "董事长您好，我是 **AI CEO 小顾**。\n飞书主动推送通道测试成功！后续您可直接在这里给我发文字、截图或报价/PI 文件下达指令。"
        if not title:
            title = "AI CEO 小顾 · 飞书通道测试"
        return send_feishu_proactive_message(text=text, title=title)

    return router
