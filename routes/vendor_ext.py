import urllib.parse
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import JSONResponse, Response

from Sills.db_vendor import (
    apply_ocr_supplier_and_buys,
    batch_import_vendor_text,
    build_vendor_template_xlsx,
    export_vendors_xlsx,
    import_vendor_file_bytes,
    save_vendor_full,
)


def _xlsx_response(data: bytes, filename: str) -> Response:
    quoted = urllib.parse.quote(filename)
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename=\"vendor.xlsx\"; filename*=UTF-8''{quoted}"},
    )


def create_vendor_ext_router(login_required) -> APIRouter:
    router = APIRouter(tags=["vendor-ext"])

    def can_write(user: dict) -> bool:
        return str((user or {}).get("rule") or "") in ("3", "0")

    @router.get("/api/vendor/template.xlsx")
    async def api_vendor_template(current_user: dict = Depends(login_required)):
        try:
            data = build_vendor_template_xlsx()
            return _xlsx_response(data, "供应商导入模板.xlsx")
        except Exception as e:
            return JSONResponse(content={"success": False, "message": f"生成模板失败：{e}"}, status_code=500)

    @router.get("/api/vendor/export.xlsx")
    async def api_vendor_export(current_user: dict = Depends(login_required)):
        try:
            data = export_vendors_xlsx()
            ts = datetime.now().strftime("%Y%m%d_%H%M%S")
            return _xlsx_response(data, f"全量供应商导出_{ts}.xlsx")
        except Exception as e:
            return JSONResponse(content={"success": False, "message": f"导出失败：{e}"}, status_code=500)

    @router.post("/api/vendor/save")
    async def api_vendor_save(request: Request, current_user: dict = Depends(login_required)):
        if not can_write(current_user):
            return {"success": False, "message": "无修改权限（需管理员）"}
        try:
            data = await request.json()
            ok, msg, vid = save_vendor_full(data or {})
            return {"success": ok, "message": msg, "vendor_id": vid}
        except Exception as e:
            return {"success": False, "message": f"保存异常：{e}"}

    @router.post("/api/vendor/import_file")
    async def api_vendor_import_file(file: UploadFile = File(...), current_user: dict = Depends(login_required)):
        if not can_write(current_user):
            return {"success": False, "message": "无导入权限（需管理员）"}
        try:
            raw = await file.read()
            if len(raw) > 15 * 1024 * 1024:
                return {"success": False, "message": "文件过大（超过 15MB）", "errors": []}
            return import_vendor_file_bytes(raw, file.filename or "import.xlsx")
        except Exception as e:
            return {"success": False, "message": f"文件解析失败：{e}", "errors": []}

    @router.post("/api/vendor/import_text")
    async def api_vendor_import_text(request: Request, current_user: dict = Depends(login_required)):
        if not can_write(current_user):
            return {"success": False, "message": "无导入权限（需管理员）"}
        try:
            body = await request.json()
            text = (body or {}).get("text") or ""
            cnt, errors = batch_import_vendor_text(text)
            return {
                "success": True,
                "success_count": cnt,
                "errors": errors,
                "message": f"成功处理 {cnt} 条，错误 {len(errors)} 条",
            }
        except Exception as e:
            return {"success": False, "message": f"文本导入失败：{e}", "errors": []}

    @router.post("/api/vendor/ocr_parse")
    async def api_vendor_ocr_parse(
        images: list[UploadFile] = File(...),
        account_id: str = Form(""),
        extra_hint: str = Form(""),
        current_user: dict = Depends(login_required),
    ):
        try:
            from Sills.vendor_ocr import list_vision_accounts, parse_vendor_screenshots, prepare_image_data_url
            from Sills.db_vendor import get_all_vendors

            prepared = []
            for f in (images or [])[:12]:
                raw = await f.read()
                if not raw:
                    continue
                if len(raw) > 15 * 1024 * 1024:
                    return {"success": False, "message": f"图片 {f.filename} 超过 15MB，请压缩后再试", "results": []}
                du = prepare_image_data_url(raw, f.content_type or "image/jpeg")
                prepared.append({"name": f.filename or f"截图{len(prepared)+1}", "data_url": du})

            if not prepared:
                return {"success": False, "message": "请至少上传或粘贴一张截图", "results": []}

            results = parse_vendor_screenshots(prepared, account_id=account_id.strip(), extra_hint=extra_hint)
            vendor_opts = [
                {"vendor_id": v["vendor_id"], "vendor_name": v["vendor_name"], "short_name": v.get("short_name") or ""}
                for v in get_all_vendors()
            ]
            return {"success": True, "results": results, "vendors": vendor_opts}
        except Exception as e:
            return JSONResponse(content={"success": False, "message": f"截图识别失败：{e}", "results": []}, status_code=200)

    @router.post("/api/vendor/ocr_apply")
    async def api_vendor_ocr_apply(request: Request, current_user: dict = Depends(login_required)):
        if not can_write(current_user):
            return {"success": False, "message": "无写入权限（需管理员）"}
        try:
            body: dict[str, Any] = await request.json()
            res = apply_ocr_supplier_and_buys(
                supplier_data=body.get("supplier") or {},
                target_vendor_id=body.get("target_vendor_id") or "",
                overwrite=bool(body.get("overwrite")),
                buy_ids=body.get("buy_ids") or [],
            )
            return res
        except Exception as e:
            return {"success": False, "message": f"写入失败：{e}"}

    return router
