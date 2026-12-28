"""客户本地 Markdown 档案文档 API 路由（/api/cli/{cli_id}/profile*）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from Sills.ai_agent_config import list_ai_agents
from Sills.customer_profile import (
    DEFAULT_QUOTE_ARCHIVE_DIR,
    build_or_update_customer_profile,
    ensure_cli_profile_column,
    get_batch_profile_status,
    get_customer_profile,
    start_batch_customer_profiles,
    stop_batch_customer_profiles,
)
from Sills.db_mail_core import suggest_customer_mail_recipients
from Sills.mail_sent_filter import (
    get_sent_filter_config,
    get_sent_restore_status,
    set_sent_filter_config,
    start_restore_inbox_contacts_sent_mails,
)


def create_customer_profile_router(login_required) -> APIRouter:
    ensure_cli_profile_column()
    router = APIRouter()

    @router.get("/api/cli/profile/ai-models")
    async def api_cli_profile_ai_models(current_user: dict = Depends(login_required)):
        info = list_ai_agents() or {}
        accounts = [
            {
                "id": a.get("id"),
                "name": a.get("name") or a.get("provider_label") or a.get("provider"),
                "provider": a.get("provider"),
                "model": a.get("model") or "",
                "label": f"{a.get('name') or a.get('provider')} ({a.get('model') or a.get('provider')})",
            }
            for a in (info.get("accounts") or [])
            if a.get("enabled")
        ]
        return {
            "success": True,
            "default_id": info.get("default_id") or "",
            "default_source_dir": DEFAULT_QUOTE_ARCHIVE_DIR,
            "models": accounts,
        }

    @router.post("/api/cli/profile/batch-start")
    async def api_cli_profile_batch_start(request: Request, current_user: dict = Depends(login_required)):
        data = await request.json() if await request.body() else {}
        source_dir = str(data.get("source_dir") or DEFAULT_QUOTE_ARCHIVE_DIR).strip()
        cli_ids = data.get("cli_ids") if isinstance(data.get("cli_ids"), list) else None
        skip_existing = bool(data.get("skip_existing", True))
        account_id = str(data.get("account_id") or "").strip() or None
        enable_web_research = bool(data.get("enable_web_research", False))
        return start_batch_customer_profiles(
            source_dir=source_dir,
            cli_ids=cli_ids,
            skip_existing=skip_existing,
            account_id=account_id,
            enable_web_research=enable_web_research,
        )

    @router.get("/api/cli/profile/batch-status")
    async def api_cli_profile_batch_status(current_user: dict = Depends(login_required)):
        return {"success": True, "state": get_batch_profile_status()}

    @router.post("/api/cli/profile/batch-stop")
    async def api_cli_profile_batch_stop(current_user: dict = Depends(login_required)):
        return {"success": True, "state": stop_batch_customer_profiles()}

    @router.post("/api/cli/{cli_id}/pin")
    async def api_cli_toggle_pin(cli_id: str, request: Request, current_user: dict = Depends(login_required)):
        from Sills.db_cli import toggle_cli_pin
        data = await request.json() if await request.body() else {}
        is_pinned = data.get("is_pinned") if "is_pinned" in data else None
        ok, msg, new_val = toggle_cli_pin(cli_id, is_pinned=is_pinned)
        return {"success": ok, "message": msg, "cli_id": cli_id, "is_pinned": new_val}

    @router.get("/api/cli/{cli_id}/profile")
    async def api_cli_profile_get(cli_id: str, current_user: dict = Depends(login_required)):
        return get_customer_profile(cli_id)

    @router.post("/api/cli/{cli_id}/profile/ai-update")
    async def api_cli_profile_ai_update(cli_id: str, request: Request, current_user: dict = Depends(login_required)):
        data = await request.json() if await request.body() else {}
        materials = str(data.get("materials") or "").strip()
        account_id = str(data.get("account_id") or "").strip() or None
        source_dir = str(data.get("source_dir") or DEFAULT_QUOTE_ARCHIVE_DIR).strip()
        enable_web_research = bool(data.get("enable_web_research", False))
        return build_or_update_customer_profile(
            cli_id=cli_id,
            user_materials=materials,
            account_id=account_id,
            source_dir=source_dir,
            enable_web_research=enable_web_research,
        )

    @router.get("/api/mail/recipient-suggest")
    async def api_mail_recipient_suggest(
        q: str = "",
        cli_id: str = "",
        current_email: str = "",
        limit: int = 20,
        current_user: dict = Depends(login_required),
    ):
        items = suggest_customer_mail_recipients(
            q=q,
            cli_id=cli_id,
            current_email=current_email,
            limit=limit,
        )
        return {"success": True, "items": items}

    @router.get("/api/mail/sent-filter-config")
    async def api_mail_sent_filter_get(current_user: dict = Depends(login_required)):
        return {"success": True, "config": get_sent_filter_config()}

    @router.post("/api/mail/sent-filter-config")
    async def api_mail_sent_filter_set(request: Request, current_user: dict = Depends(login_required)):
        data = await request.json() if await request.body() else {}
        cfg = set_sent_filter_config(
            enabled=bool(data.get("enabled", True)),
            include_cli_table=bool(data.get("include_cli_table", True)),
        )
        return {"success": True, "config": cfg}

    @router.post("/api/mail/restore-inbox-sent")
    async def api_mail_restore_inbox_sent(request: Request, current_user: dict = Depends(login_required)):
        data = await request.json() if await request.body() else {}
        days = int(data.get("days", 180) or 0)
        include_cli = bool(data.get("include_cli_table", True))
        return start_restore_inbox_contacts_sent_mails(days=days, include_cli_table=include_cli)

    @router.get("/api/mail/restore-inbox-sent/status")
    async def api_mail_restore_inbox_sent_status(current_user: dict = Depends(login_required)):
        return {"success": True, "state": get_sent_restore_status()}

    return router
