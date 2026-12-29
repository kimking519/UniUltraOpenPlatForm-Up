"""数据中心 · 系统性能健康度 API 路由（/api/datacenter/perf/* 与 /api/perf/jank）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request

from Sills.perf_monitor import (
    clear_perf_stats,
    get_perf_snapshot,
    record_frontend_janks,
    set_perf_config,
)


def create_perf_health_router(login_required) -> APIRouter:
    router = APIRouter()

    @router.get("/api/datacenter/perf/snapshot")
    async def api_perf_snapshot(force: int = 0, current_user: dict = Depends(login_required)):
        if str(current_user.get("rule") or "") != "3":
            raise HTTPException(status_code=403, detail="仅管理员可查看系统性能健康度")
        return get_perf_snapshot(force_sample=bool(force))

    @router.post("/api/datacenter/perf/config")
    async def api_perf_config(request: Request, current_user: dict = Depends(login_required)):
        if str(current_user.get("rule") or "") != "3":
            raise HTTPException(status_code=403, detail="仅管理员可修改性能采集配置")
        data = await request.json() if await request.body() else {}
        enabled = data.get("enabled") if "enabled" in data else None
        interval_sec = data.get("interval_sec") if "interval_sec" in data else None
        cfg = set_perf_config(enabled=enabled, interval_sec=interval_sec)
        return {"success": True, "config": cfg}

    @router.post("/api/datacenter/perf/clear")
    async def api_perf_clear(current_user: dict = Depends(login_required)):
        if str(current_user.get("rule") or "") != "3":
            raise HTTPException(status_code=403, detail="仅管理员可清空性能统计")
        clear_perf_stats()
        return {"success": True}

    @router.post("/api/perf/jank")
    async def api_perf_jank_report(request: Request, current_user: dict = Depends(login_required)):
        """接收前端 PerformanceObserver('longtask') 低频批量上报的卡顿事件。"""
        try:
            data = await request.json()
        except Exception:
            return {"success": False, "accepted": 0}
        events = data.get("events") if isinstance(data, dict) else None
        if not isinstance(events, list):
            return {"success": False, "accepted": 0}
        accepted = record_frontend_janks(events)
        return {"success": True, "accepted": accepted}

    return router
