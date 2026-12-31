"""Unicorn Document Studio 页面与服务端 PDF 导出/归档路由。"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse


def _is_under_archive_root(path_str: str, root_dir: str) -> bool:
    try:
        real_target = os.path.abspath(path_str)
        real_root = os.path.abspath(root_dir)
        return os.path.commonpath([real_target, real_root]) == real_root
    except Exception:
        return False


def create_doc_studio_router(templates, login_required):
    router = APIRouter()

    @router.get("/doc-studio", response_class=HTMLResponse)
    async def doc_studio_page(
        request: Request,
        mode: str = "PI",
        source: str = "blank",
        ids: str = "",
        currency: str = "",
        lang: str = "",
        ship_notice: str = "",
        current_user: dict = Depends(login_required),
    ):
        from Sills.doc_studio import (
            DOC_MODE_DISPLAY,
            build_doc_payload_from_managers,
            build_doc_payload_from_offers,
            build_empty_payload,
            build_po_payload_from_buys,
            normalize_doc_mode,
        )

        norm_mode = normalize_doc_mode(mode, "PI")
        id_list = [x.strip() for x in str(ids or "").split(",") if x.strip()]
        curr = currency.strip().upper() if currency else None
        src = (source or "blank").strip().lower()

        try:
            if src == "offer" and id_list:
                payload = build_doc_payload_from_offers(id_list, doc_type=norm_mode, currency=curr, lang=lang)
            elif src == "order_manager" and id_list:
                payload = build_doc_payload_from_managers(
                    id_list,
                    doc_type=norm_mode,
                    currency=curr,
                    ship_notice=ship_notice,
                )
            elif src == "buy" and id_list:
                po_mode = norm_mode if norm_mode.startswith("PO_") else "PO_STANDARD"
                payload = build_po_payload_from_buys(id_list, po_variant=po_mode)
            else:
                payload = build_empty_payload(doc_type=norm_mode, currency=curr or "", lang=lang)
        except ValueError as e:
            from html import escape as _html_esc
            msg = _html_esc(str(e))
            err_html = f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>无法生成单据</title>
<style>
  body{{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;background:#F1F5F9;font-family:"Microsoft YaHei","PingFang SC",sans-serif;color:#0F172A;}}
  .card{{max-width:520px;background:#fff;border:1px solid #FECACA;border-top:4px solid #DC2626;border-radius:10px;padding:28px 32px;box-shadow:0 12px 32px rgba(15,23,42,.08);}}
  h2{{margin:0 0 12px;font-size:18px;color:#B91C1C;}}
  p{{margin:0 0 20px;font-size:14px;line-height:1.7;color:#334155;}}
  button{{padding:8px 18px;border:none;border-radius:6px;background:#0F172A;color:#fff;font-size:13.5px;cursor:pointer;}}
  button:hover{{background:#1E293B;}}
</style></head>
<body><div class="card"><h2>无法生成单据</h2><p>{msg}</p><button onclick="window.close()">关闭窗口</button></div></body></html>"""
            return HTMLResponse(content=err_html, status_code=400)

        if ship_notice:
            payload["ship_notice"] = ship_notice.strip().lower()

        payload_json = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
        page_title = f"Unicorn Document Studio — {DOC_MODE_DISPLAY.get(payload.get('mode', norm_mode), norm_mode)}"

        # 按 CSS/JS 文件修改时间生成版本号，彻底避免浏览器命中旧静态缓存导致新模板无样式
        from Sills.doc_studio import BASE_DIR
        css_p = os.path.join(BASE_DIR, "static", "css", "doc_studio.css")
        js_p = os.path.join(BASE_DIR, "static", "js", "doc_studio.js")
        css_ver = str(int(os.path.getmtime(css_p))) if os.path.isfile(css_p) else "1"
        js_ver = str(int(os.path.getmtime(js_p))) if os.path.isfile(js_p) else "1"

        return templates.TemplateResponse(
            "doc_studio.html",
            {
                "request": request,
                "user": current_user,
                "page_title": page_title,
                "initial_payload_json": payload_json,
                "css_ver": css_ver,
                "js_ver": js_ver,
            },
        )

    @router.get("/api/doc-studio/prefs")
    async def api_doc_studio_get_prefs(current_user: dict = Depends(login_required)):
        from Sills.doc_studio import load_studio_prefs
        return {"success": True, "prefs": load_studio_prefs()}

    @router.post("/api/doc-studio/prefs")
    async def api_doc_studio_save_prefs(request: Request, current_user: dict = Depends(login_required)):
        from Sills.doc_studio import save_studio_prefs
        data = await request.json()
        saved = save_studio_prefs(data if isinstance(data, dict) else {})
        return {"success": True, "prefs": saved}

    @router.post("/api/doc-studio/export-pdf")
    async def api_doc_studio_export_pdf(
        request: Request,
        current_user: dict = Depends(login_required),
    ):
        """接收工作台当前编辑后的 HTML 快照，服务端 Playwright 渲染 A4 PDF 并自动归档。"""
        from Sills.doc_studio import export_studio_html_to_pdf

        data = await request.json()
        html_content = str(data.get("html") or "")
        if not html_content.strip():
            return {"success": False, "message": "缺少待渲染的单据 HTML 内容"}

        doc_mode = str(data.get("doc_mode") or "PI")
        entity_name = str(data.get("entity_name") or "Unknown")
        doc_no = str(data.get("doc_no") or "")
        date_str = str(data.get("date") or "")
        currency = str(data.get("currency") or "KRW").strip().upper()
        qt_lang = str(data.get("qt_lang") or "KR").strip().upper()
        attach_to_order = bool(data.get("attach_to_order"))
        attach_manager_ids = data.get("manager_ids") if attach_to_order else None

        try:
            res = await asyncio.to_thread(
                export_studio_html_to_pdf,
                html_content=html_content,
                doc_mode=doc_mode,
                entity_name=entity_name,
                doc_no=doc_no,
                date_str=date_str,
                attach_manager_ids=attach_manager_ids,
                currency=currency,
                qt_lang=qt_lang,
            )
            pdf_path = res["pdf_path"]
            return {
                "success": True,
                "doc_mode": res["doc_mode"],
                "doc_no": res.get("doc_no", doc_no),
                "pdf_path": pdf_path,
                "output_dir": res["output_dir"],
                "file_name": res["file_name"],
                "size_bytes": res["size_bytes"],
                "attached_count": res["attached_count"],
                "download_url": f"/api/doc-studio/download?path={quote(pdf_path)}",
            }
        except Exception as e:
            return {"success": False, "message": f"PDF 导出失败: {str(e)}"}

    @router.get("/api/doc-studio/download")
    async def api_doc_studio_download(
        path: str,
        current_user: dict = Depends(login_required),
    ):
        from Sills.doc_studio import AUTO_ARCHIVE_ROOT

        if not path or not _is_under_archive_root(path, AUTO_ARCHIVE_ROOT):
            raise HTTPException(status_code=403, detail="禁止访问归档目录之外的文件")
        if not os.path.isfile(path):
            raise HTTPException(status_code=404, detail="PDF 文件不存在")
        fname = os.path.basename(path)
        return FileResponse(
            path,
            media_type="application/pdf",
            headers={
                "Content-Disposition": f"attachment; filename*=UTF-8''{quote(fname)}",
            },
        )

    @router.post("/api/doc-studio/open-folder")
    async def api_doc_studio_open_folder(
        request: Request,
        current_user: dict = Depends(login_required),
    ):
        from Sills.doc_studio import AUTO_ARCHIVE_ROOT

        data = await request.json()
        path = str(data.get("path") or "").strip()
        if not path or not _is_under_archive_root(path, AUTO_ARCHIVE_ROOT):
            return {"success": False, "message": "无效的归档路径"}
        norm_path = os.path.normpath(os.path.abspath(path)).replace('"', "")
        if os.path.isfile(norm_path):
            # Windows explorer.exe 要求 /select, 在引号外；传入 list 时若路径含空格（如 PROFORMA INVOICE_...）
            # Python list2cmdline 会把 "/select,..." 整体加引号，导致 explorer 回退打开「文档」目录
            subprocess.Popen(f'explorer.exe /select,"{norm_path}"')
            return {"success": True}
        if os.path.isdir(norm_path):
            subprocess.Popen(["explorer.exe", norm_path])
            return {"success": True}
        return {"success": False, "message": "目录或文件不存在"}

    @router.post("/api/order_manager/create-shipping-draft-krw")
    async def api_order_manager_create_shipping_draft_krw(
        request: Request,
        current_user: dict = Depends(login_required),
    ):
        """基于勾选的一个或多个客户订单生成韩语发货通知草稿（只保存草稿箱，绝不自动发送）。
        支持传入预览页修改后的最终 CI HTML：先按修改后的 HTML 渲染归档 PDF，再直接挂为草稿附件。
        """
        from Sills.doc_studio import export_studio_html_to_pdf
        from Sills.shipping_mail import create_krw_shipping_notice_draft

        data = await request.json()
        manager_ids = data.get("manager_ids") or []
        if not isinstance(manager_ids, list) or not manager_ids:
            return {"success": False, "message": "请先选择客户订单"}

        html_content = str(data.get("html") or "").strip()
        entity_name = str(data.get("entity_name") or "Unknown")
        doc_no = str(data.get("doc_no") or "")
        date_str = str(data.get("date") or "")
        currency = str(data.get("currency") or "KRW").strip().upper()
        attach_to_order = bool(data.get("attach_to_order"))

        def _run() -> dict:
            from Sills.db_order_manager import get_manager_by_id
            from Sills.shipping_mail import validate_shipping_notice_managers

            selected_mgrs = []
            for mid in manager_ids:
                mgr = get_manager_by_id(str(mid).strip())
                if mgr:
                    selected_mgrs.append(mgr)
            err_msg = validate_shipping_notice_managers(selected_mgrs)
            if err_msg:
                return {"success": False, "message": err_msg}

            ci_pdf_path = ""
            ci_file_name = ""
            ci_size = 0
            attached_order_count = 0
            if html_content:
                exp = export_studio_html_to_pdf(
                    html_content=html_content,
                    doc_mode="CI",
                    entity_name=entity_name,
                    doc_no=doc_no,
                    date_str=date_str,
                    attach_manager_ids=manager_ids if attach_to_order else None,
                    currency=currency,
                )
                ci_pdf_path = exp.get("pdf_path") or ""
                ci_file_name = exp.get("file_name") or ""
                ci_size = int(exp.get("size_bytes") or 0)
                attached_order_count = int(exp.get("attached_count") or 0)

            res = create_krw_shipping_notice_draft(
                manager_ids=manager_ids,
                ci_pdf_path=ci_pdf_path,
                ci_file_name=ci_file_name,
            )
            if ci_pdf_path:
                res["pdf_path"] = ci_pdf_path
                res["file_name"] = ci_file_name
                res["doc_no"] = exp.get("doc_no") or doc_no
                res["size_bytes"] = ci_size
                res["attached_order_count"] = attached_order_count
                res["download_url"] = f"/api/doc-studio/download?path={quote(ci_pdf_path)}"
            elif res.get("ci_pdf_path"):
                res["pdf_path"] = res["ci_pdf_path"]
                res["download_url"] = f"/api/doc-studio/download?path={quote(res['ci_pdf_path'])}"
            return res

        try:
            return await asyncio.to_thread(_run)
        except Exception as e:
            return {"success": False, "message": f"生成发货通知草稿失败: {str(e)}"}

    return router
