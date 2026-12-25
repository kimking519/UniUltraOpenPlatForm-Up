"""总控制台「跟单 8 项全局体检 · 一键系统测试」独立 API 路由。"""

from __future__ import annotations

from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse

from Sills.tracker_health_check import (
    CHECK_MAP,
    export_check_csv,
    get_check_detail,
    run_global_health_check,
)


def create_health_check_router(login_required) -> APIRouter:
    router = APIRouter()

    @router.get("/api/health-check/run")
    def api_health_check_run(
        low_margin_pct: float = 5.0,
        quote_days: int = 90,
        current_user: dict = Depends(login_required),
    ):
        """一键系统测试：实时运行全部体检项并返回摘要（支持报价范围统计天数配置；low_margin_pct 参数仅为兼容保留已忽略）。"""
        try:
            return run_global_health_check(force_refresh=True, cfg={"low_margin_pct": low_margin_pct, "quote_days": quote_days})
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"系统测试执行失败：{e}")

    @router.get("/api/health-check/detail/{item_key}")
    def api_health_check_detail(
        item_key: str,
        run_id: str = "",
        page: int = 1,
        page_size: int = 50,
        q: str = "",
        current_user: dict = Depends(login_required),
    ):
        """点击某项后拉取具体哪些记录有问题、问题原因及每条怎么修改。"""
        if item_key not in CHECK_MAP:
            raise HTTPException(status_code=404, detail=f"未知体检项: {item_key}")
        try:
            return get_check_detail(item_key, run_id=run_id, page=page, page_size=page_size, q=q)
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"加载体检详情失败：{e}")

    @router.get("/api/health-check/export/{item_key}")
    def api_health_check_export(
        item_key: str,
        run_id: str = "",
        q: str = "",
        current_user: dict = Depends(login_required),
    ):
        """导出某体检项的问题记录与修改方法清单 CSV。"""
        if item_key not in CHECK_MAP:
            raise HTTPException(status_code=404, detail=f"未知体检项: {item_key}")
        csv_text, filename = export_check_csv(item_key, run_id=run_id, q=q)
        ascii_fallback = filename.replace("health_check", "hc")
        disposition = f"attachment; filename=\"{ascii_fallback}\"; filename*=UTF-8''{quote(filename)}"
        return StreamingResponse(
            iter([("\ufeff" + csv_text).encode("utf-8")]),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": disposition},
        )

    return router
