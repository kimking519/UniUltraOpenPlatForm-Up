"""供应商报价记录路由（页面 /supplier-quotes 与 API /api/supplier-quote/*）。"""

import asyncio
import io
from datetime import datetime
from urllib.parse import quote

import openpyxl
from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse

from Sills.db_supplier_quote import (
    add_supplier_quote,
    batch_delete_supplier_quotes,
    create_vendor_from_quote,
    delete_supplier_quote,
    get_screenshot_file_path,
    get_supplier_quote_by_id,
    list_supplier_quotes,
    search_offers_for_quote,
    select_supplier_quote,
    update_supplier_quote,
)
from Sills.db_vendor import get_all_vendors
from Sills.huoyan_service import apply_huoyan_result, check_supplier_on_huoyan
from Sills.supplier_quote_ocr import parse_supplier_quote_screenshot
from Sills.vendor_ocr import list_vision_accounts


def _can_edit(current_user: dict) -> bool:
    return str(current_user.get("rule") or "") in ("0", "2", "3")


def create_supplier_quote_router(templates, login_required):
    router = APIRouter()

    @router.get("/supplier-quotes", response_class=HTMLResponse)
    async def supplier_quotes_page(
        request: Request,
        offer_id: str = "",
        current_user: dict = Depends(login_required),
    ):
        return templates.TemplateResponse(
            "supplier_quotes.html",
            {
                "request": request,
                "user": current_user,
                "active_page": "supplier_quotes",
                "initial_offer_id": (offer_id or "").strip(),
            },
        )

    @router.get("/api/supplier-quote/list")
    async def api_supplier_quote_list(
        page: int = 1,
        page_size: int = 20,
        search: str = "",
        offer_id: str = "",
        source: str = "",
        is_selected: str = "",
        vendor_kind: str = "",
        start_date: str = "",
        end_date: str = "",
        current_user: dict = Depends(login_required),
    ):
        items, total = list_supplier_quotes(
            page=page,
            page_size=page_size,
            search_kw=search,
            offer_id=offer_id,
            source=source,
            is_selected=is_selected,
            vendor_kind=vendor_kind,
            start_date=start_date,
            end_date=end_date,
        )
        return {
            "success": True,
            "items": items,
            "total": total,
            "page": page,
            "page_size": page_size,
            "total_pages": max(1, (total + page_size - 1) // max(1, page_size)),
        }

    @router.get("/api/supplier-quote/detail")
    async def api_supplier_quote_detail(
        sq_id: str = "",
        current_user: dict = Depends(login_required),
    ):
        rec = get_supplier_quote_by_id(sq_id)
        if not rec:
            return {"success": False, "message": "未找到报价记录"}
        return {"success": True, "item": rec}

    @router.get("/api/supplier-quote/offer-search")
    async def api_supplier_quote_offer_search(
        kw: str = "",
        limit: int = 20,
        current_user: dict = Depends(login_required),
    ):
        items = search_offers_for_quote(kw=kw, limit=limit)
        return {"success": True, "items": items}

    @router.get("/api/supplier-quote/vendor-search")
    async def api_supplier_quote_vendor_search(
        kw: str = "",
        limit: int = 30,
        current_user: dict = Depends(login_required),
    ):
        q = (kw or "").strip().lower()
        all_vendors = get_all_vendors() or []
        matched = []
        for v in all_vendors:
            hay = " ".join(
                str(v.get(k) or "")
                for k in ("vendor_id", "vendor_name", "short_name", "contact_name", "qq", "phone")
            ).lower()
            if not q or q in hay:
                matched.append(
                    {
                        "vendor_id": str(v.get("vendor_id") or ""),
                        "vendor_name": str(v.get("vendor_name") or ""),
                        "short_name": str(v.get("short_name") or ""),
                        "contact_name": str(v.get("contact_name") or ""),
                        "qq": str(v.get("qq") or ""),
                        "phone": str(v.get("phone") or ""),
                        "address": str(v.get("address") or ""),
                        "vendor_level": str(v.get("vendor_level") or ""),
                        "blacklist_flag": str(v.get("blacklist_flag") or ""),
                    }
                )
        # 重要供应商（A/B）排在前面
        level_rank = {"A": 0, "B": 1, "C": 2}
        matched.sort(key=lambda x: (1 if x["blacklist_flag"] == "是" else 0, level_rank.get(x["vendor_level"], 9), x["vendor_name"]))
        return {"success": True, "items": matched[: max(1, min(60, int(limit or 30)))]}

    @router.post("/api/supplier-quote/add")
    async def api_supplier_quote_add(
        request: Request,
        current_user: dict = Depends(login_required),
    ):
        if not _can_edit(current_user):
            return {"success": False, "message": "无编辑权限"}
        try:
            data = await request.json()
        except Exception:
            data = {}
        created_by = str(current_user.get("emp_name") or current_user.get("emp_id") or "")
        ok, msg, sq_id = add_supplier_quote(data if isinstance(data, dict) else {}, created_by=created_by)
        if not ok:
            return {"success": False, "message": msg}
        also_select = bool(data.get("also_select")) if isinstance(data, dict) else False
        if also_select and sq_id:
            sel_res = select_supplier_quote(sq_id, auto_create_vendor=bool(data.get("auto_create_vendor")))
            return {
                "success": bool(sel_res.get("success")),
                "message": sel_res.get("message") or msg,
                "sq_id": sq_id,
                "selected": True,
            }
        return {"success": True, "message": msg, "sq_id": sq_id}

    @router.post("/api/supplier-quote/update")
    async def api_supplier_quote_update(
        request: Request,
        current_user: dict = Depends(login_required),
    ):
        if not _can_edit(current_user):
            return {"success": False, "message": "无编辑权限"}
        try:
            data = await request.json()
        except Exception:
            data = {}
        sq_id = str(data.get("sq_id") or "").strip() if isinstance(data, dict) else ""
        ok, msg = update_supplier_quote(sq_id, data if isinstance(data, dict) else {})
        return {"success": ok, "message": msg}

    @router.post("/api/supplier-quote/select")
    async def api_supplier_quote_select(
        request: Request,
        current_user: dict = Depends(login_required),
    ):
        if not _can_edit(current_user):
            return {"success": False, "message": "无编辑权限"}
        try:
            data = await request.json()
        except Exception:
            data = {}
        sq_id = str(data.get("sq_id") or "").strip() if isinstance(data, dict) else ""
        auto_create_vendor = bool(data.get("auto_create_vendor", False)) if isinstance(data, dict) else False
        return select_supplier_quote(sq_id, auto_create_vendor=auto_create_vendor)

    @router.post("/api/supplier-quote/create-vendor")
    async def api_supplier_quote_create_vendor(
        request: Request,
        current_user: dict = Depends(login_required),
    ):
        if not _can_edit(current_user):
            return {"success": False, "message": "无编辑权限"}
        try:
            data = await request.json()
        except Exception:
            data = {}
        sq_id = str(data.get("sq_id") or "").strip() if isinstance(data, dict) else ""
        ok, msg, vid = create_vendor_from_quote(sq_id)
        return {"success": ok, "message": msg, "vendor_id": vid}

    @router.post("/api/supplier-quote/delete")
    async def api_supplier_quote_delete(
        request: Request,
        current_user: dict = Depends(login_required),
    ):
        if not _can_edit(current_user):
            return {"success": False, "message": "无删除权限"}
        try:
            data = await request.json()
        except Exception:
            data = {}
        sq_id = str(data.get("sq_id") or "").strip() if isinstance(data, dict) else ""
        ok, msg = delete_supplier_quote(sq_id)
        return {"success": ok, "message": msg}

    @router.post("/api/supplier-quote/batch-delete")
    async def api_supplier_quote_batch_delete(
        request: Request,
        current_user: dict = Depends(login_required),
    ):
        if not _can_edit(current_user):
            return {"success": False, "message": "无删除权限"}
        try:
            data = await request.json()
        except Exception:
            data = {}
        sq_ids = data.get("sq_ids") if isinstance(data, dict) else []
        ok, msg, cnt = batch_delete_supplier_quotes(sq_ids or [])
        return {"success": ok, "message": msg, "deleted": cnt}

    @router.get("/api/supplier-quote/ai-agents")
    async def api_supplier_quote_ai_agents(current_user: dict = Depends(login_required)):
        """返回报价记录页左上角可选的已启用 AI Agent 列表。"""
        return {"success": True, "agents": list_vision_accounts()}

    @router.post("/api/supplier-quote/ocr-parse")
    async def api_supplier_quote_ocr_parse(
        image: UploadFile = File(...),
        account_id: str = Form(""),
        hint_mpn: str = Form(""),
        current_user: dict = Depends(login_required),
    ):
        """上传报价截图，保留 3 天并调用选定 AI Agent 识别供应商与报价字段。"""
        if not _can_edit(current_user):
            return {"success": False, "message": "无编辑权限"}
        raw = await image.read()
        if not raw:
            return {"success": False, "message": "上传的图片为空"}
        if len(raw) > 15 * 1024 * 1024:
            return {"success": False, "message": "图片超过 15MB 限制，请压缩后上传"}
        return await asyncio.to_thread(
            parse_supplier_quote_screenshot,
            raw,
            image.content_type or "image/jpeg",
            account_id or "",
            hint_mpn or "",
        )

    @router.get("/api/supplier-quote/screenshot/{filename}")
    async def api_supplier_quote_screenshot(
        filename: str,
        current_user: dict = Depends(login_required),
    ):
        """查看 3 天有效期内的报价截图原图。"""
        fp = get_screenshot_file_path(filename)
        if not fp:
            return HTMLResponse("截图不存在或已超过 3 天自动清理", status_code=404)
        return FileResponse(str(fp))

    @router.post("/api/supplier-quote/huoyan-check")
    async def api_supplier_quote_huoyan_check(
        request: Request,
        current_user: dict = Depends(login_required),
    ):
        """一键火眼：通过本机 ego-lite 访问 iczhenxin.com 查询供应商工商信息、风险与评论。"""
        try:
            data = await request.json()
        except Exception:
            data = {}
        payload = data if isinstance(data, dict) else {}
        return await asyncio.to_thread(
            check_supplier_on_huoyan,
            str(payload.get("sq_id") or "").strip(),
            str(payload.get("account_id") or "").strip(),
            str(payload.get("keyword") or "").strip(),
            str(payload.get("direct_url") or "").strip(),
        )

    @router.post("/api/supplier-quote/huoyan-apply")
    async def api_supplier_quote_huoyan_apply(
        request: Request,
        current_user: dict = Depends(login_required),
    ):
        """确认后将火眼核查得到的公司信息与风险评论备注写回报价记录。"""
        if not _can_edit(current_user):
            return {"success": False, "message": "无编辑权限"}
        try:
            data = await request.json()
        except Exception:
            data = {}
        return await asyncio.to_thread(apply_huoyan_result, data if isinstance(data, dict) else {})

    @router.get("/api/supplier-quote/export")
    async def api_supplier_quote_export(
        search: str = "",
        offer_id: str = "",
        source: str = "",
        is_selected: str = "",
        vendor_kind: str = "",
        start_date: str = "",
        end_date: str = "",
        current_user: dict = Depends(login_required),
    ):
        items, _ = list_supplier_quotes(
            page=1,
            page_size=2000,
            search_kw=search,
            offer_id=offer_id,
            source=source,
            is_selected=is_selected,
            vendor_kind=vendor_kind,
            start_date=start_date,
            end_date=end_date,
        )
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "报价记录"
        headers = [
            "报价记录ID", "关联报价编号", "客户名称", "客户地区", "客户信用", "客户对接人", "客户邮箱",
            "型号", "品牌", "成本单价(RMB)", "币种", "原币单价", "含税类型", "可供数量", "MOQ",
            "批号(DC)", "交期(LT)", "封装/包装", "供应商类型", "供应商编号",
            "供应商名称", "对接人", "QQ号", "联系电话", "企业地址",
            "QQ简介/签名", "来源", "选定状态", "选定时间", "备注", "录入人", "录入时间",
        ]
        ws.append(headers)
        for it in items:
            ws.append([
                it.get("sq_id", ""),
                it.get("offer_id", ""),
                it.get("offer_cli_name", ""),
                it.get("offer_cli_region", ""),
                it.get("offer_cli_credit", ""),
                it.get("offer_cli_contact", ""),
                it.get("offer_cli_email", ""),
                it.get("mpn", ""),
                it.get("brand", ""),
                it.get("cost_price_rmb", ""),
                it.get("currency", ""),
                it.get("orig_price", ""),
                it.get("tax_type", ""),
                it.get("quoted_qty", ""),
                it.get("moq", ""),
                it.get("date_code", ""),
                it.get("delivery_date", ""),
                it.get("packaging", ""),
                it.get("vendor_badge", ""),
                it.get("vendor_id", ""),
                it.get("display_vendor_name", ""),
                it.get("display_contact_name", ""),
                it.get("display_qq_no", ""),
                it.get("display_phone", ""),
                it.get("display_address", ""),
                it.get("qq_signature", ""),
                it.get("source", ""),
                "已选定" if it.get("is_selected") else "候选",
                it.get("selected_at", ""),
                it.get("remark", ""),
                it.get("created_by", ""),
                it.get("created_at", ""),
            ])

        buf = io.BytesIO()
        wb.save(buf)
        buf.seek(0)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        fname = quote(f"报价记录_{ts}.xlsx")
        return StreamingResponse(
            buf,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f"attachment; filename*=UTF-8''{fname}"},
        )

    return router
