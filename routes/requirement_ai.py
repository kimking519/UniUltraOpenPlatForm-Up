"""独立 AI 需求分析路由（供询价记录新增弹窗等无邮件场景调用）。"""

import asyncio
import time
from fastapi import APIRouter, Depends, Request

from Sills.requirement_ai import analyze_requirement, list_requirement_models


def create_requirement_ai_router(login_required):
    router = APIRouter()

    @router.get("/api/ai/requirement-models")
    async def api_requirement_models(current_user: dict = Depends(login_required)):
        """返回可用的文本分析模型与多模态视觉模型列表"""
        data = list_requirement_models()
        return {"success": True, **data}

    @router.post("/api/ai/analyze-requirement")
    async def api_analyze_requirement(request: Request, current_user: dict = Depends(login_required)):
        """分析任意粘贴文本和/或聊天截图，结合客户档案与历史报价返回结构化需求分析（支持多轮追问）"""
        data = await request.json()
        raw_text = str(data.get("text") or "")
        images = data.get("images") if isinstance(data.get("images"), list) else []
        cli_id = str(data.get("cli_id") or "").strip()
        cli_name = str(data.get("cli_name") or "").strip()
        source_channel = str(data.get("source_channel") or "社媒/粘贴").strip()
        account_id = str(data.get("account_id") or "").strip()
        vision_account_id = str(data.get("vision_account_id") or "").strip()
        followup = str(data.get("followup") or "").strip()
        previous_analysis = data.get("previous_analysis") if isinstance(data.get("previous_analysis"), dict) else None
        followup_history = data.get("followup_history") if isinstance(data.get("followup_history"), list) else []

        return await asyncio.to_thread(
            analyze_requirement,
            raw_text,
            images,
            cli_id,
            cli_name,
            source_channel,
            account_id,
            vision_account_id,
            followup,
            previous_analysis,
            followup_history,
        )

    @router.post("/api/ai/requirement-spot-prices")
    async def api_requirement_spot_prices(request: Request, current_user: dict = Depends(login_required)):
        """查询需求分析提取型号的三平台国内现货与阶梯价参考（立创/云汉/圣禾堂）"""
        data = await request.json()
        mpns = data.get("mpns") or []
        req_qty_map = data.get("req_qty_map") if isinstance(data.get("req_qty_map"), dict) else {}
        if not isinstance(mpns, list) or not mpns:
            return {"success": False, "message": "缺少待查询型号", "items": []}

        from Sills.spot_price_service import verify_platforms_spot_once

        job_id = f"req_{int(time.time() * 1000)}"
        items = await asyncio.to_thread(
            verify_platforms_spot_once,
            mpns[:5],
            req_qty_map,
            True,
            job_id,
        )
        return {"success": True, "items": items}

    return router
