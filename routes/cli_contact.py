"""客户联系人 / 客户邮箱库路由与 API（/cli-contacts）。"""

from __future__ import annotations

import asyncio
import io
import re
from datetime import datetime
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, StreamingResponse


def _strip_html_to_text(html_str: str) -> str:
    text = re.sub(r"<br\s*/?>", "\n", str(html_str or ""), flags=re.IGNORECASE)
    text = re.sub(r"</(p|div|tr|li|h[1-6])>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", "", text)
    text = text.replace("&nbsp;", " ").replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def create_cli_contact_router(templates, login_required):
    router = APIRouter()

    @router.get("/cli-contacts", response_class=HTMLResponse)
    async def cli_contacts_page(
        request: Request,
        cli_id: str = "",
        current_user: dict = Depends(login_required),
    ):
        from Sills.ai_agent_config import list_enabled_ai_models
        from Sills.ai_cli_contact_enricher import ENRICHABLE_FIELDS
        from Sills.db_cli import get_cli_list
        from Sills.db_cli_contact import ensure_cli_contact_table
        from Sills.db_email_account import get_account_list
        from Sills.db_email_template import get_template_list

        ensure_cli_contact_table()
        cli_list_raw, _ = get_cli_list(page=1, page_size=5000)
        cli_list = [
            {
                "cli_id": str(c.get("cli_id") or ""),
                "cli_name": str(c.get("cli_name") or ""),
                "cli_name_en": str(c.get("cli_name_en") or ""),
                "region": str(c.get("region") or "").replace("\t", "").strip(),
                "credit_level": str(c.get("credit_level") or "").replace("\t", "").strip(),
            }
            for c in (cli_list_raw or [])
        ]
        region_options = sorted({c["region"] for c in cli_list if c["region"]}, key=lambda x: x.lower())
        credit_options = sorted({c["credit_level"].upper() for c in cli_list if c["credit_level"]})
        acc_res = get_account_list()
        accounts = acc_res[0] if isinstance(acc_res, tuple) else (acc_res or [])
        tpl_res = get_template_list()
        tpls = tpl_res[0] if isinstance(tpl_res, tuple) else (tpl_res or [])
        ai_models = list_enabled_ai_models()

        return templates.TemplateResponse(
            "cli_contacts.html",
            {
                "request": request,
                "active_page": "cli_contacts",
                "current_user": current_user,
                "cli_list": cli_list,
                "region_options": region_options,
                "credit_options": credit_options,
                "init_cli_id": cli_id.strip(),
                "email_accounts": accounts,
                "email_templates": tpls,
                "ai_models": ai_models,
                "ai_enrich_fields": ENRICHABLE_FIELDS,
            },
        )

    @router.get("/api/cli-contacts/list")
    async def api_cli_contacts_list(
        cli_id: str = "",
        region: str = "",
        credit_level: str = "",
        search: str = "",
        is_key: str = "",
        is_pi: str = "",
        lang: str = "",
        role_tag: str = "",
        mail_opt_in: str = "",
        status: str = "",
        page: int = 1,
        page_size: int = 50,
        current_user: dict = Depends(login_required),
    ):
        from Sills.db_cli_contact import list_cli_contacts

        items, total, stats = await asyncio.to_thread(
            list_cli_contacts,
            cli_id=cli_id,
            region=region,
            credit_level=credit_level,
            search_kw=search,
            is_key=is_key,
            is_pi=is_pi,
            lang=lang,
            role_tag=role_tag,
            mail_opt_in=mail_opt_in,
            status=status,
            page=page,
            page_size=min(200, max(10, int(page_size or 50))),
        )
        return {"success": True, "items": items, "total": total, "stats": stats}

    @router.post("/api/cli-contacts/add")
    async def api_cli_contacts_add(request: Request, current_user: dict = Depends(login_required)):
        from Sills.db_cli_contact import add_cli_contact

        data = await request.json()
        replace_pi = bool(data.get("replace_pi"))
        ok, res = await asyncio.to_thread(add_cli_contact, data, replace_pi)
        if not ok:
            if isinstance(res, dict):
                return {"success": False, **res}
            return {"success": False, "message": str(res)}
        return {"success": True, "data": res, "message": "添加成功"}

    @router.post("/api/cli-contacts/update/{contact_id}")
    async def api_cli_contacts_update(contact_id: int, request: Request, current_user: dict = Depends(login_required)):
        from Sills.db_cli_contact import update_cli_contact

        data = await request.json()
        replace_pi = bool(data.get("replace_pi"))
        ok, res = await asyncio.to_thread(update_cli_contact, contact_id, data, replace_pi)
        if not ok:
            if isinstance(res, dict):
                return {"success": False, **res}
            return {"success": False, "message": str(res)}
        return {"success": True, "message": str(res)}

    @router.post("/api/cli-contacts/set-pi/{contact_id}")
    async def api_cli_contacts_set_pi(contact_id: int, request: Request, current_user: dict = Depends(login_required)):
        from Sills.db_cli_contact import set_cli_pi_recipient

        data = await request.json()
        enabled = bool(data.get("enabled", True))
        replace_pi = bool(data.get("replace_pi"))
        ok, res = await asyncio.to_thread(set_cli_pi_recipient, contact_id, enabled, replace_pi)
        if not ok:
            if isinstance(res, dict):
                return {"success": False, **res}
            return {"success": False, "message": str(res)}
        return {"success": True, "message": "已更新 PI 收件人"}

    @router.post("/api/cli-contacts/delete/{contact_id}")
    async def api_cli_contacts_delete(contact_id: int, current_user: dict = Depends(login_required)):
        from Sills.db_cli_contact import delete_cli_contact

        ok, msg = await asyncio.to_thread(delete_cli_contact, contact_id)
        return {"success": ok, "message": msg}

    @router.post("/api/cli-contacts/batch")
    async def api_cli_contacts_batch(request: Request, current_user: dict = Depends(login_required)):
        from Sills.db_cli_contact import batch_update_cli_contacts

        data = await request.json()
        ids = data.get("ids") or []
        action = str(data.get("action") or "").strip()
        ok, msg = await asyncio.to_thread(batch_update_cli_contacts, ids, action)
        return {"success": ok, "message": msg}

    @router.post("/api/cli-contacts/sync-cli")
    async def api_cli_contacts_sync_cli(current_user: dict = Depends(login_required)):
        from Sills.db_cli_contact import sync_from_uni_cli

        res = await asyncio.to_thread(sync_from_uni_cli)
        return {
            "success": True,
            **res,
            "message": f"已从客户表同步新增 {res['added']} 条联系人（跳过已存在 {res['skipped']} 条）",
        }

    @router.post("/api/cli-contacts/scan-inbox")
    async def api_cli_contacts_scan_inbox(request: Request, current_user: dict = Depends(login_required)):
        from Sills.db_cli_contact import scan_inbox_for_cli_contacts

        data = await request.json() if request.headers.get("content-length") not in (None, "0") else {}
        cli_id = str((data or {}).get("cli_id") or "").strip()
        include_sent = bool((data or {}).get("include_sent", True))
        res = await asyncio.to_thread(scan_inbox_for_cli_contacts, cli_id=cli_id, include_sent=include_sent)
        return {"success": True, **res}

    @router.post("/api/cli-contacts/import-scanned")
    async def api_cli_contacts_import_scanned(request: Request, current_user: dict = Depends(login_required)):
        from Sills.db_cli_contact import batch_import_scanned_contacts

        data = await request.json()
        items = data.get("items") or []
        res = await asyncio.to_thread(batch_import_scanned_contacts, items)
        res["message"] = f"导入完成：新增 {res['added']} 条，同步更新 {res['updated']} 条"
        return res

    @router.post("/api/cli-contacts/preview-send")
    async def api_cli_contacts_preview_send(request: Request, current_user: dict = Depends(login_required)):
        from Sills.db_cli_contact import get_cli_contacts_by_ids, render_contact_template

        data = await request.json()
        ids = data.get("ids") or []
        subject_tpl = str(data.get("subject") or "")
        body_tpl = str(data.get("body_html") or "")

        contacts = await asyncio.to_thread(get_cli_contacts_by_ids, ids)
        previews = []
        for c in contacts[:30]:
            previews.append(
                {
                    "id": c["id"],
                    "cli_name": c.get("cli_name") or "",
                    "email": c.get("email") or "",
                    "contact_name": c.get("name_en") or c.get("contact_name") or "",
                    "position": c.get("position") or "",
                    "lang": c.get("lang") or "KR",
                    "mail_opt_in": int(c.get("mail_opt_in") or 0),
                    "subject": render_contact_template(subject_tpl, c),
                    "body_html": render_contact_template(body_tpl, c),
                }
            )
        return {"success": True, "count": len(contacts), "previews": previews}

    @router.post("/api/cli-contacts/create-drafts")
    async def api_cli_contacts_create_drafts(request: Request, current_user: dict = Depends(login_required)):
        """为选中的重点客户联系人逐一生成邮件中心草稿（动态替换变量，绝不自动发送）。"""
        from Sills.db_cli_contact import get_cli_contacts_by_ids, render_contact_template
        from Sills.db_mail import get_mail_config, save_draft

        data = await request.json()
        ids = data.get("ids") or []
        subject_tpl = str(data.get("subject") or "").strip()
        body_tpl = str(data.get("body_html") or "").strip()
        cc_addr = str(data.get("cc_addr") or "").strip()
        skip_opt_out = bool(data.get("skip_opt_out", True))

        if not ids:
            return {"success": False, "message": "请先选择联系人"}
        if not subject_tpl or not body_tpl:
            return {"success": False, "message": "请填写邮件标题与正文内容"}

        def _run() -> dict[str, Any]:
            contacts = get_cli_contacts_by_ids(ids)
            if not contacts:
                return {"success": False, "message": "未找到所选联系人"}
            acc = get_mail_config() or {}
            account_id = acc.get("id")
            created_ids: list[int] = []
            skipped = 0
            for c in contacts:
                if skip_opt_out and (int(c.get("mail_opt_in") or 0) == 0 or c.get("status") != "active"):
                    skipped += 1
                    continue
                subj = render_contact_template(subject_tpl, c)
                html = render_contact_template(body_tpl, c)
                plain = _strip_html_to_text(html)
                did = save_draft(
                    to_addr=c["email"],
                    cc_addr=cc_addr,
                    subject=subj,
                    content=plain,
                    html_content=html,
                    account_id=account_id,
                )
                if did:
                    created_ids.append(int(did))
            return {
                "success": True,
                "created_count": len(created_ids),
                "skipped_count": skipped,
                "first_draft_id": created_ids[0] if created_ids else None,
                "message": f"已为 {len(created_ids)} 位客户联系人生成邮件草稿" + (f"（已跳过 {skipped} 位停用/禁发）" if skipped else ""),
            }

        return await asyncio.to_thread(_run)

    @router.post("/api/cli-contacts/create-task")
    async def api_cli_contacts_create_task(request: Request, current_user: dict = Depends(login_required)):
        """为选中的重点客户联系人创建动态个性化发送任务（复用现有 EmailSenderWorker 队列）。"""
        from Sills.db_cli_contact import get_cli_contacts_by_ids, mark_cli_contacts_sent, render_contact_template
        from Sills.db_email_task import get_active_task, start_task
        from Sills.db_email_task_item import create_ai_marketing_task, save_task_items
        from Sills.email_sender import start_email_worker

        data = await request.json()
        ids = data.get("ids") or []
        task_name = str(data.get("task_name") or "").strip()
        account_ids = [str(x).strip() for x in (data.get("account_ids") or []) if str(x).strip()]
        subject_tpl = str(data.get("subject") or "").strip()
        body_tpl = str(data.get("body_html") or "").strip()
        send_interval = max(1, int(data.get("send_interval") or 5))
        skip_days = max(1, int(data.get("skip_days") or 7))
        skip_enabled = 1 if data.get("skip_enabled", True) else 0
        start_now = bool(data.get("start_now", False))

        if not ids:
            return {"success": False, "message": "请先选择联系人"}
        if not task_name:
            return {"success": False, "message": "请填写任务名称"}
        if not account_ids:
            return {"success": False, "message": "请选择至少一个发件人账号"}
        if not subject_tpl or not body_tpl:
            return {"success": False, "message": "请填写邮件标题与正文内容"}

        def _run() -> dict[str, Any]:
            contacts = get_cli_contacts_by_ids(ids)
            eligible = [c for c in contacts if int(c.get("mail_opt_in") or 0) == 1 and c.get("status") == "active"]
            skipped = len(contacts) - len(eligible)
            if not eligible:
                return {"success": False, "message": "所选联系人均已关闭发信开关或为非有效状态"}

            ok, task_id_or_err = create_ai_marketing_task(
                task_name=task_name,
                account_ids=account_ids,
                subject_tpl=subject_tpl,
                body_tpl=body_tpl,
                meta={"source": "cli_contacts", "contact_count": len(eligible)},
                total_count=len(eligible),
                send_interval=send_interval,
                skip_enabled=skip_enabled,
                skip_days=skip_days,
                daily_limit_per_account=1800,
            )
            if not ok:
                return {"success": False, "message": f"创建任务失败：{task_id_or_err}"}

            task_id = task_id_or_err
            task_items = []
            for c in eligible:
                task_items.append(
                    {
                        "cli_id": c.get("cli_id") or "",
                        "contact_id": f"CC{c['id']}",
                        "email": c["email"],
                        "company_name": c.get("cli_full_name") or c.get("cli_name") or "",
                        "contact_name": c.get("name_en") or c.get("contact_name") or "",
                        "region": c.get("region") or "",
                        "language": (c.get("lang") or "KR").lower(),
                        "subject": render_contact_template(subject_tpl, c),
                        "body_html": render_contact_template(body_tpl, c),
                        "quality_status": "pass",
                        "review_status": "approved",
                    }
                )
            save_task_items(task_id, task_items, replace=True)

            started = False
            start_note = ""
            if start_now:
                active = get_active_task()
                if active and active.get("task_id") != task_id:
                    start_note = f"（当前有运行中任务 {active.get('task_name')}，新任务已保存为待启动，可在开发信任务管理页手动启动）"
                else:
                    s_ok, s_msg = start_task(task_id)
                    if s_ok:
                        start_email_worker(task_id)
                        started = True
                        mark_cli_contacts_sent([c["email"] for c in eligible])
                    else:
                        start_note = f"（任务已创建，启动提示：{s_msg}）"

            return {
                "success": True,
                "task_id": task_id,
                "eligible_count": len(eligible),
                "skipped_count": skipped,
                "started": started,
                "message": (
                    f"已创建精准发送任务（{len(eligible)} 人）"
                    + ("并立即启动限速发送" if started else "，可在「开发信任务管理」查看并启动")
                    + (f"；已过滤 {skipped} 位禁发/停用" if skipped else "")
                    + start_note
                ),
            }

        return await asyncio.to_thread(_run)

    @router.get("/api/cli-contacts/export")
    async def api_cli_contacts_export(current_user: dict = Depends(login_required)):
        """全量导出所有客户联系人的全部字段为 Excel (.xlsx)。"""
        from Sills.db_cli_contact import export_all_cli_contacts_excel

        xlsx_bytes = await asyncio.to_thread(export_all_cli_contacts_excel)
        fname = f"客户联系人全量_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
        return StreamingResponse(
            io.BytesIO(xlsx_bytes),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(fname)}"},
        )

    @router.post("/api/cli-contacts/ai-enrich/start")
    async def api_cli_contacts_ai_enrich_start(request: Request, current_user: dict = Depends(login_required)):
        """启动后台 AI 自动匹配任务（可选模型、可选字段、可选是否覆盖已有值）。"""
        from Sills.ai_cli_contact_enricher import start_enrich_job

        data = await request.json()
        ids = data.get("ids") or []
        fields = data.get("fields") or []
        account_id = str(data.get("account_id") or "").strip()
        overwrite = bool(data.get("overwrite", False))
        auto_pick_missing = bool(data.get("auto_pick_missing", False))
        cli_id = str(data.get("cli_id") or "").strip()
        limit = 0 if data.get("limit") is None else int(data.get("limit"))
        auto_save = bool(data.get("auto_save", False))
        mode = str(data.get("mode") or "mail").strip()

        ok, msg, job_id = await asyncio.to_thread(
            start_enrich_job,
            contact_ids=ids,
            fields=fields,
            account_id=account_id,
            overwrite=overwrite,
            auto_pick_missing=auto_pick_missing,
            cli_id=cli_id,
            limit=limit,
            auto_save=auto_save,
            mode=mode,
        )
        return {"success": ok, "message": msg, "job_id": job_id or ""}

    @router.get("/api/cli-contacts/ai-enrich/status/{job_id}")
    async def api_cli_contacts_ai_enrich_status(job_id: str, since: int = 0, current_user: dict = Depends(login_required)):
        from Sills.ai_cli_contact_enricher import get_enrich_job

        job = get_enrich_job(job_id, since=since)
        if not job:
            return {"success": False, "message": "匹配任务不存在或已过期"}
        return {"success": True, **job}

    @router.post("/api/cli-contacts/ai-enrich/stop/{job_id}")
    async def api_cli_contacts_ai_enrich_stop(job_id: str, current_user: dict = Depends(login_required)):
        from Sills.ai_cli_contact_enricher import stop_enrich_job

        ok = stop_enrich_job(job_id)
        return {"success": ok, "message": "已发送中止信号" if ok else "任务已结束"}

    @router.post("/api/cli-contacts/ai-enrich/apply")
    async def api_cli_contacts_ai_enrich_apply(request: Request, current_user: dict = Depends(login_required)):
        from Sills.ai_cli_contact_enricher import apply_enriched_updates

        data = await request.json()
        items = data.get("items") or []
        return await asyncio.to_thread(apply_enriched_updates, items)

    return router
