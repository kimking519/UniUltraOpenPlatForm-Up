"""询价记录右键「AI询价」相关本机路由（QQ 插件采集 + 三平台现货预览确认）。"""

import asyncio

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response

from Sills.qq_collect_history import (
    UNIADD_HTML_PATH,
    get_latest_collect_result,
    get_qq_collect_record,
    list_qq_collect_history,
)
from Sills.qq_collect_service import (
    get_qq_collect_status,
    list_available_agents,
    submit_qq_collect,
)
from Sills.wpa_precheck import precheck_qqs
from Sills.win_topmost import set_uniqq_topmost
from Sills.qq_focus import focus_qq_main_window
from Sills.qq_quote_extract import (
    apply_qq_quote_to_offer,
    extract_qq_quote_with_ai,
    save_qq_quote_record,
)

_CORS_PRECHECK = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "POST, OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type",
}
from Sills.spot_preview_service import (
    apply_spot_preview,
    generate_spot_ai_advice,
    run_spot_preview_batch,
)


def _is_local_request(request: Request) -> bool:
    host = (request.client.host if request.client else "") or ""
    return host in ("127.0.0.1", "::1", "localhost")


def create_qq_collect_router(login_required):
    router = APIRouter()

    @router.get("/api/offer/qq-collect/agents")
    async def api_qq_collect_agents(request: Request, current_user: dict = Depends(login_required)):
        if not _is_local_request(request):
            return {"success": False, "message": "该功能仅允许在本机访问"}
        data = list_available_agents()
        return {"success": True, **data}

    @router.post("/api/offer/qq-collect")
    async def api_qq_collect_submit(request: Request, current_user: dict = Depends(login_required)):
        if not _is_local_request(request):
            return {"success": False, "message": "该功能仅允许在本机访问"}
        try:
            data = await request.json()
        except Exception:
            data = {}
        return submit_qq_collect(
            data.get("source"),
            data.get("mpn"),
            data.get("account_id"),
            data.get("filters"),
            inquiry=data.get("inquiry"),
        )

    @router.get("/api/offer/qq-collect-status")
    async def api_qq_collect_status(request: Request, job_id: str = "", current_user: dict = Depends(login_required)):
        job = get_qq_collect_status(job_id)
        if not job:
            return {"success": False, "message": "未找到该任务或本地结果文件"}
        return {"success": True, "job": job}

    @router.options("/api/uniqq/precheck")
    async def api_uniqq_precheck_options():
        return Response(status_code=200, headers=_CORS_PRECHECK)

    @router.post("/api/uniqq/precheck")
    async def api_uniqq_precheck(request: Request, current_user: dict = Depends(login_required)):
        if not _is_local_request(request):
            return JSONResponse(status_code=403, content={"success": False, "message": "该功能仅允许在本机访问"}, headers=_CORS_PRECHECK)
        try:
            data = await request.json()
        except Exception:
            data = {}
        qqs = data.get("qqs") if isinstance(data, dict) else []
        items = await asyncio.to_thread(precheck_qqs, qqs or [], 8.0)
        ok_cnt = sum(1 for it in items if it.get("ok") is True)
        no_cnt = sum(1 for it in items if it.get("ok") is False)
        unk_cnt = len(items) - ok_cnt - no_cnt
        return JSONResponse(
            content={"success": True, "items": items, "ok_count": ok_cnt, "no_count": no_cnt, "unknown_count": unk_cnt},
            headers=_CORS_PRECHECK,
        )

    @router.options("/api/uniqq/window-topmost")
    async def api_uniqq_topmost_options():
        return Response(status_code=200, headers=_CORS_PRECHECK)

    @router.post("/api/uniqq/window-topmost")
    async def api_uniqq_window_topmost(request: Request, current_user: dict = Depends(login_required)):
        if not _is_local_request(request):
            return JSONResponse(status_code=403, content={"success": False, "message": "仅允许本机调用"}, headers=_CORS_PRECHECK)
        try:
            data = await request.json()
        except Exception:
            data = {}
        topmost = bool(data.get("topmost", True)) if isinstance(data, dict) else True
        model = str(data.get("model") or "") if isinstance(data, dict) else ""
        res = await asyncio.to_thread(set_uniqq_topmost, topmost, model)
        res["topmost"] = topmost
        return JSONResponse(content=res, headers=_CORS_PRECHECK)

    @router.options("/api/uniqq/focus-qq")
    async def api_uniqq_focus_qq_options():
        return Response(status_code=200, headers=_CORS_PRECHECK)

    @router.post("/api/uniqq/focus-qq")
    async def api_uniqq_focus_qq(request: Request, current_user: dict = Depends(login_required)):
        if not _is_local_request(request):
            return JSONResponse(status_code=403, content={"success": False, "message": "仅允许本机调用"}, headers=_CORS_PRECHECK)
        res = await asyncio.to_thread(focus_qq_main_window)
        return JSONResponse(content=res, headers=_CORS_PRECHECK)

    @router.post("/api/uniqq/extract-quote")
    async def api_uniqq_extract_quote(request: Request, current_user: dict = Depends(login_required)):
        """从 QQ 聊天记录中由 AI 提取供应商报价，并匹配候选 ERP 报价行与供应商。"""
        if not _is_local_request(request):
            return JSONResponse(status_code=403, content={"success": False, "message": "仅允许本机调用"}, headers=_CORS_PRECHECK)
        try:
            data = await request.json()
        except Exception:
            data = {}
        res = await asyncio.to_thread(
            extract_qq_quote_with_ai,
            data.get("raw_text") or "",
            data.get("peer_name") or "",
            data.get("model") or "",
            data.get("offer_id") or "",
            data.get("account_id") or "",
            data.get("profile") if isinstance(data.get("profile"), dict) else None,
        )
        return JSONResponse(content=res, headers=_CORS_PRECHECK)

    @router.post("/api/uniqq/apply-quote")
    async def api_uniqq_apply_quote(request: Request, current_user: dict = Depends(login_required)):
        """人工确认后将 QQ 供应商报价回填到 ERP 询价记录。"""
        if not _is_local_request(request):
            return JSONResponse(status_code=403, content={"success": False, "message": "仅允许本机调用"}, headers=_CORS_PRECHECK)
        if str(current_user.get("rule") or "") not in ("3", "0", "2"):
            return JSONResponse(status_code=403, content={"success": False, "message": "无修改权限"}, headers=_CORS_PRECHECK)
        try:
            data = await request.json()
        except Exception:
            data = {}
        res = await asyncio.to_thread(apply_qq_quote_to_offer, data if isinstance(data, dict) else {})
        return JSONResponse(content=res, headers=_CORS_PRECHECK)

    @router.options("/api/uniqq/save-quote-record")
    async def api_uniqq_save_quote_record_options():
        return Response(status_code=200, headers=_CORS_PRECHECK)

    @router.post("/api/uniqq/save-quote-record")
    async def api_uniqq_save_quote_record(request: Request, current_user: dict = Depends(login_required)):
        """将 QQ 抓取的供应商报价写入「报价记录列表」(uni_supplier_quote)，可选是否立即选定回填到询价记录。"""
        if not _is_local_request(request):
            return JSONResponse(status_code=403, content={"success": False, "message": "仅允许本机调用"}, headers=_CORS_PRECHECK)
        if str(current_user.get("rule") or "") not in ("3", "0", "2"):
            return JSONResponse(status_code=403, content={"success": False, "message": "无修改权限"}, headers=_CORS_PRECHECK)
        try:
            data = await request.json()
        except Exception:
            data = {}
        payload = data if isinstance(data, dict) else {}
        also_select = bool(payload.get("also_select", False))
        created_by = str(current_user.get("emp_name") or current_user.get("emp_id") or "")
        res = await asyncio.to_thread(save_qq_quote_record, payload, also_select, created_by)
        return JSONResponse(content=res, headers=_CORS_PRECHECK)

    @router.get("/uniqq/qq-session-tool.html")
    async def uniqq_tool_page(current_user: dict = Depends(login_required)):
        """同源提供 UniQQ 单文件工具页，供独立宿主窗口（pywebview 子窗口或浏览器窗口）打开。"""
        if not UNIADD_HTML_PATH.is_file():
            return PlainTextResponse(f"未找到 UniQQ 页面文件：{UNIADD_HTML_PATH}", status_code=404)
        return FileResponse(str(UNIADD_HTML_PATH), media_type="text/html")

    @router.get("/api/offer/qq-collect-history")
    async def api_qq_collect_history(request: Request, limit: int = 50, mpn: str = "", current_user: dict = Depends(login_required)):
        if not _is_local_request(request):
            return {"success": False, "message": "该功能仅允许在本机访问"}
        items = list_qq_collect_history(limit=limit, mpn=mpn)
        return {"success": True, "items": items}

    @router.get("/api/offer/qq-collect-latest")
    async def api_qq_collect_latest(request: Request, source: str = "ic", mpn: str = "", days: float = 3, current_user: dict = Depends(login_required)):
        if not _is_local_request(request):
            return {"success": False, "message": "该功能仅允许在本机访问"}
        item = get_latest_collect_result(source, mpn, days=days)
        if not item:
            return {"success": True, "found": False}
        return {"success": True, "found": True, "item": item}

    @router.get("/api/offer/qq-collect-record")
    async def api_qq_collect_record(request: Request, job_id: str = "", current_user: dict = Depends(login_required)):
        if not _is_local_request(request):
            return {"success": False, "message": "该功能仅允许在本机访问"}
        rec = get_qq_collect_record(job_id)
        if not rec:
            return {"success": False, "message": "未找到该批采集记录（或已被同型号更新批次替代）"}
        return {"success": True, "record": rec}

    @router.post("/api/offer/spot-preview")
    async def api_spot_preview(request: Request, current_user: dict = Depends(login_required)):
        """最优现货价三平台对比预览（只查不写库，ego lite 执行）。"""
        if not _is_local_request(request):
            return {"success": False, "message": "该功能仅允许在本机访问"}
        try:
            data = await request.json()
        except Exception:
            data = {}
        return await asyncio.to_thread(
            run_spot_preview_batch,
            data.get("offer_ids") or [],
            data.get("preview_id") or "",
        )

    @router.post("/api/offer/spot-apply-preview")
    async def api_spot_apply_preview(request: Request, current_user: dict = Depends(login_required)):
        """人工勾选确认后才写回报价（价格按服务端缓存的阶梯价重新计算）。"""
        if not _is_local_request(request):
            return {"success": False, "message": "该功能仅允许在本机访问"}
        if str(current_user.get("rule") or "") not in ("3", "0"):
            return {"success": False, "message": "无修改权限，仅管理员可操作"}
        try:
            data = await request.json()
        except Exception:
            data = {}
        return await asyncio.to_thread(
            apply_spot_preview,
            data.get("preview_id") or "",
            data.get("selections") or [],
        )

    @router.post("/api/offer/spot-ai-advice")
    async def api_spot_ai_advice(request: Request, current_user: dict = Depends(login_required)):
        """调用右上角统一选择的 AI 给出三平台对比建议（纯建议不改价）。"""
        if not _is_local_request(request):
            return {"success": False, "message": "该功能仅允许在本机访问"}
        try:
            data = await request.json()
        except Exception:
            data = {}
        return await asyncio.to_thread(
            generate_spot_ai_advice,
            data.get("items") or [],
            data.get("account_id") or "",
        )

    return router
