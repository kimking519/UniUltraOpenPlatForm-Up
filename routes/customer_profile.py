"""客户本地 Markdown 档案文档 API 路由（/api/cli/{cli_id}/profile*）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Request, UploadFile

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
from Sills.db_mail_core import (
    get_unread_inbox_count,
    mark_all_emails_read,
    suggest_customer_mail_recipients,
)
from Sills.mail_sent_filter import (
    get_sent_filter_config,
    get_sent_restore_status,
    set_sent_filter_config,
    start_restore_inbox_contacts_sent_mails,
    stop_restore_inbox_contacts_sent_mails,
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

    @router.post("/api/mail/compose/open-attachment")
    async def api_mail_compose_open_attachment(
        file: UploadFile = File(...),
        current_user: dict = Depends(login_required),
    ):
        """将写邮件界面已选附件写入临时预览目录并用本机默认程序打开（不污染下载目录）。"""
        import os
        import re
        import tempfile
        from pathlib import Path

        raw_name = os.path.basename(file.filename or "attachment")
        safe_name = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", raw_name).strip("._ ") or "attachment"
        preview_dir = Path(tempfile.gettempdir()) / "uni_mail_compose_preview"
        preview_dir.mkdir(parents=True, exist_ok=True)
        dest = preview_dir / safe_name
        data = await file.read()
        try:
            dest.write_bytes(data)
        except PermissionError:
            # 若同名文件正被 Excel/Word 打开占用，换一个带时间戳的临时名
            from datetime import datetime
            stem = dest.stem
            suf = dest.suffix
            dest = preview_dir / f"{stem}_{datetime.now().strftime('%H%M%S')}{suf}"
            dest.write_bytes(data)

        try:
            if hasattr(os, "startfile"):
                os.startfile(str(dest))
                return {"success": True, "path": str(dest), "message": f"已打开 {safe_name}"}
            return {"success": False, "message": "当前系统不支持本地打开"}
        except Exception as exc:
            return {"success": False, "message": f"打开失败：{exc}"}

    @router.get("/api/mail/unread-count")
    async def api_mail_unread_count(
        account_id: int | None = None,
        current_user: dict = Depends(login_required),
    ):
        cnt = get_unread_inbox_count(account_id=account_id)
        return {"success": True, "unread_count": cnt}

    @router.post("/api/mail/mark-all-read")
    async def api_mail_mark_all_read(
        request: Request,
        current_user: dict = Depends(login_required),
    ):
        data = await request.json() if await request.body() else {}
        acc_raw = data.get("account_id")
        acc_id = int(acc_raw) if acc_raw not in (None, "", 0, "0") else None
        updated = mark_all_emails_read(account_id=acc_id)
        remaining = get_unread_inbox_count(account_id=acc_id)
        return {
            "success": True,
            "updated_count": updated,
            "unread_count": remaining,
            "message": f"已将 {updated} 封未读邮件标记为已读",
        }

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

    @router.post("/api/mail/restore-inbox-sent/stop")
    async def api_mail_restore_inbox_sent_stop(current_user: dict = Depends(login_required)):
        return stop_restore_inbox_contacts_sent_mails()

    @router.get("/api/mail/contact-aliases")
    async def api_mail_contact_aliases_get(current_user: dict = Depends(login_required)):
        from Sills.db_mail_core import get_mail_contact_aliases
        aliases = get_mail_contact_aliases()
        items = [{"email": k, "name": v} for k, v in sorted(aliases.items(), key=lambda x: x[0])]
        return {"success": True, "aliases": aliases, "items": items}

    @router.post("/api/mail/contact-aliases")
    async def api_mail_contact_aliases_set(request: Request, current_user: dict = Depends(login_required)):
        from Sills.db_mail_core import set_mail_contact_alias
        data = await request.json() if await request.body() else {}
        return set_mail_contact_alias(
            email_addr=str(data.get("email") or ""),
            display_name=str(data.get("name") or ""),
        )

    @router.delete("/api/mail/contact-aliases")
    async def api_mail_contact_aliases_delete(
        email: str = "",
        request: Request = None,
        current_user: dict = Depends(login_required),
    ):
        from Sills.db_mail_core import set_mail_contact_alias
        target = (email or "").strip()
        if not target and request is not None:
            try:
                body = await request.json()
                target = str((body or {}).get("email") or "").strip()
            except Exception:
                pass
        return set_mail_contact_alias(email_addr=target, display_name="")

    return router
