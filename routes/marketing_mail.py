"""老客户 AI 个性化营销邮件路由模块（单轮 MVP）。

接口一览：
- GET  /api/marketing-mail/presets                获取默认骨架模板、已启用 AI 模型、HTML 签名状态
- GET  /api/marketing-mail/audience               筛选老客户收件人池并统计档案/历史覆盖率
- POST /api/marketing-mail/sample-preview         Step 2：自动抽 5 封代表性老客户试跑样本
- POST /api/marketing-mail/generate               Step 3：创建任务并启动后台并发生成 + 6道自动质检
- GET  /api/marketing-mail/{task_id}/progress     轮询生成进度与三态分流统计
- POST /api/marketing-mail/{task_id}/stop-generate 中止后台生成
- GET  /api/marketing-mail/{task_id}/items        分页查看自动通过/预警/跳过/已发送草稿列表
- POST /api/marketing-mail/item/{item_id}/fallback 单条预警改用安全兜底模板并放行
- POST /api/marketing-mail/item/{item_id}/rewrite  单条 AI 重写并重新质检
- POST /api/marketing-mail/item/{item_id}/update   单条手动修改或放行/跳过
- POST /api/marketing-mail/{task_id}/warnings/fallback-all 全部预警一键改用安全模板并放行
- POST /api/marketing-mail/{task_id}/warnings/skip-all     全部预警一键跳过不发
- POST /api/marketing-mail/{task_id}/start-send   放行并启动 EmailSenderWorker 限速发送
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from Sills.ai_agent_config import list_enabled_ai_models
from Sills.ai_marketing_email import (
    DEFAULT_SKELETONS,
    apply_safe_fallback_to_all_warnings,
    apply_safe_fallback_to_item,
    generate_sample_preview,
    get_batch_generation_status,
    rewrite_single_item,
    start_batch_generation,
    stop_batch_generation,
)
from Sills.db_email_task import get_active_task, start_task
from Sills.db_email_task_item import (
    bulk_skip_warnings,
    get_approved_task_items,
    get_task_item_stats,
    get_task_items,
    list_old_customer_recipients,
    update_task_item,
)
from Sills.db_mail_sync import get_signature
from Sills.email_sender import start_email_worker


def create_marketing_mail_router(login_required):
    router = APIRouter()

    @router.get("/api/marketing-mail/presets")
    async def api_marketing_presets(current_user: dict = Depends(login_required)):
        sig = get_signature()
        return {
            "success": True,
            "skeletons": DEFAULT_SKELETONS,
            "models": list_enabled_ai_models(),
            "has_signature": bool(sig and sig.strip()),
        }

    @router.get("/api/marketing-mail/audience")
    async def api_marketing_audience(
        region: str = "",
        has_profile_only: int = 0,
        has_history_only: int = 0,
        search_kw: str = "",
        limit: int = 500,
        current_user: dict = Depends(login_required),
    ):
        data = list_old_customer_recipients(
            region=region,
            has_profile_only=bool(has_profile_only),
            has_history_only=bool(has_history_only),
            search_kw=search_kw,
            limit=min(1000, max(1, int(limit or 500))),
        )
        return {"success": True, **data}

    @router.post("/api/marketing-mail/sample-preview")
    async def api_marketing_sample_preview(request: Request, current_user: dict = Depends(login_required)):
        data = await request.json()
        return generate_sample_preview(data if isinstance(data, dict) else {})

    @router.post("/api/marketing-mail/generate")
    async def api_marketing_generate(request: Request, current_user: dict = Depends(login_required)):
        data = await request.json()
        ok, msg, task_id = start_batch_generation(data if isinstance(data, dict) else {})
        return {"success": ok, "message": msg, "task_id": task_id or ""}

    @router.get("/api/marketing-mail/{task_id}/progress")
    async def api_marketing_progress(task_id: str, current_user: dict = Depends(login_required)):
        return {"success": True, **get_batch_generation_status(task_id)}

    @router.post("/api/marketing-mail/{task_id}/stop-generate")
    async def api_marketing_stop_generate(task_id: str, current_user: dict = Depends(login_required)):
        ok = stop_batch_generation(task_id)
        return {"success": ok, "message": "已发送中止信号" if ok else "当前没有运行中的生成任务"}

    @router.get("/api/marketing-mail/{task_id}/items")
    async def api_marketing_items(
        task_id: str,
        status: str = "",
        search_kw: str = "",
        page: int = 1,
        page_size: int = 50,
        current_user: dict = Depends(login_required),
    ):
        items, total = get_task_items(
            task_id=task_id,
            status_filter=status,
            search_kw=search_kw,
            page=page,
            page_size=min(200, max(1, int(page_size or 50))),
        )
        return {
            "success": True,
            "items": items,
            "total": total,
            "stats": get_task_item_stats(task_id),
        }

    @router.post("/api/marketing-mail/item/{item_id}/fallback")
    async def api_marketing_item_fallback(item_id: str, current_user: dict = Depends(login_required)):
        ok, msg, item = apply_safe_fallback_to_item(item_id)
        stats = get_task_item_stats(item["task_id"]) if item else {}
        return {"success": ok, "message": msg, "item": item, "stats": stats}

    @router.post("/api/marketing-mail/item/{item_id}/rewrite")
    async def api_marketing_item_rewrite(item_id: str, request: Request, current_user: dict = Depends(login_required)):
        data = await request.json()
        extra = str((data or {}).get("instruction") or "").strip()
        ok, msg, item = rewrite_single_item(item_id, extra_instruction=extra)
        stats = get_task_item_stats(item["task_id"]) if item else {}
        return {"success": ok, "message": msg, "item": item, "stats": stats}

    @router.post("/api/marketing-mail/item/{item_id}/update")
    async def api_marketing_item_update(item_id: str, request: Request, current_user: dict = Depends(login_required)):
        data = await request.json()
        ok = update_task_item(item_id, data if isinstance(data, dict) else {})
        return {"success": ok, "message": "已更新" if ok else "更新失败"}

    @router.post("/api/marketing-mail/{task_id}/warnings/fallback-all")
    async def api_marketing_warnings_fallback_all(task_id: str, current_user: dict = Depends(login_required)):
        cnt = apply_safe_fallback_to_all_warnings(task_id)
        return {
            "success": True,
            "count": cnt,
            "message": f"已将 {cnt} 封预警邮件切换为安全兜底模板并放行",
            "stats": get_task_item_stats(task_id),
        }

    @router.post("/api/marketing-mail/{task_id}/warnings/skip-all")
    async def api_marketing_warnings_skip_all(task_id: str, current_user: dict = Depends(login_required)):
        cnt = bulk_skip_warnings(task_id)
        return {
            "success": True,
            "count": cnt,
            "message": f"已将 {cnt} 封预警邮件标记为跳过不发",
            "stats": get_task_item_stats(task_id),
        }

    @router.post("/api/marketing-mail/{task_id}/start-send")
    async def api_marketing_start_send(task_id: str, current_user: dict = Depends(login_required)):
        active = get_active_task()
        if active and active.get("task_id") != task_id:
            return {"success": False, "message": f"当前已有正在运行的邮件任务：{active.get('task_name')}，请先等待或暂停"}
        approved = get_approved_task_items(task_id, failed_only=False)
        if not approved:
            return {"success": False, "message": "没有已放行（approved）的邮件可供发送"}
        ok, msg = start_task(task_id)
        if not ok:
            return {"success": False, "message": msg}
        start_email_worker(task_id)
        return {
            "success": True,
            "message": f"已启动限速发送（共 {len(approved)} 封已放行邮件），可在「任务管理」实时查看进度",
            "approved_count": len(approved),
        }

    return router
