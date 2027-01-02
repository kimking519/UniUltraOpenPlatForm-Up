"""报价记录截图 AI 识别服务（复用 vendor_ocr 视觉通道，截图仅保留 3 天）。"""

import json
import re
from typing import Any

from Sills.db_supplier_quote import save_quote_screenshot
from Sills.qq_quote_extract import _match_vendor_candidates
from Sills.vendor_ocr import _post_vision, list_vision_accounts, prepare_image_data_url

SQ_OCR_PROMPT = """你是电子元器件采购报价截图识别助手。请仔细识别这张供应商报价截图（可能是 QQ/微信聊天记录、QQ资料卡、Excel报价表或邮件截图），提取以下字段并严格只输出一个合法 JSON 对象（不要输出 Markdown 代码块标记或解释文字）：
{
  "mpn": "产品型号（完整后缀，识别不出留空字符串）",
  "brand": "品牌（如 TI / ST / MURATA，识别不出留空）",
  "cost_price_rmb": 数字或null（人民币单价，若图中仅外币则留null并填到orig_price和currency）,
  "currency": "币种 RMB/USD/HKD/KRW/JPY（默认 RMB）",
  "orig_price": 数字或null（非RMB原币单价，否则null）,
  "tax_type": "未税 / 含税13% / 含税普票 / 含税专票（未提及默认 未税）",
  "quoted_qty": 整数或null（供应商可供数量/库存数量）,
  "moq": "最小起订量（如 100 / 整盘，无则空字符串）",
  "date_code": "批号/DC（如 25+ / 24+ / 3年内，无则空字符串）",
  "delivery_date": "交期/LT（如 现货 / 1~3days / 3-5天，无则空字符串）",
  "packaging": "封装或包装（如 编带 / 盘装 / 原装，无则空字符串）",
  "vendor_name": "供应商公司名或企业简称（不要把采购方 UniUltra / 独角兽 误当供应商）",
  "contact_name": "供应商对接人姓名/称呼（如 杨小姐 / 张工）",
  "qq_no": "供应商 QQ 号（纯数字字符串，无则空字符串）",
  "qq_nickname": "供应商 QQ/微信昵称",
  "phone": "供应商电话或手机（无则空字符串）",
  "address": "供应商企业地址（无则空字符串）",
  "qq_signature": "供应商 QQ 简介/签名（无则空字符串）",
  "remark": "简短备注（含税说明、货态、付款条件等，不超过80字）",
  "summary": "一句话概括识别结果（不超过50字）"
}
规则：
1. 识别不出的字段一律返回 "" 或 null，严禁编造价格、QQ号或电话。
2. cost_price_rmb 和 orig_price 必须是不带货币符号和逗号的纯数字。
"""


def _parse_json_obj(text: str) -> dict[str, Any]:
    raw = str(text or "").strip()
    if not raw:
        return {}
    m = re.search(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", raw, re.IGNORECASE)
    if m:
        raw = m.group(1)
    else:
        s = raw.find("{")
        e = raw.rfind("}")
        if s >= 0 and e > s:
            raw = raw[s : e + 1]
    try:
        obj = json.loads(raw)
        return obj if isinstance(obj, dict) else {}
    except Exception:
        return {}


def _load_account(account_id: str = "") -> dict[str, Any] | None:
    try:
        cfg = json.load(open("config/ai_agents.json", encoding="utf-8"))
    except Exception:
        return None
    accounts = [a for a in (cfg.get("accounts") or []) if a.get("enabled")]
    aid = str(account_id or "").strip()
    if aid:
        for a in accounts:
            if str(a.get("id") or "") == aid:
                return a
    # 回退到第一个可用视觉账号
    vis = list_vision_accounts()
    if vis:
        first_id = str(vis[0].get("id") or "")
        for a in accounts:
            if str(a.get("id") or "") == first_id:
                return a
    return accounts[0] if accounts else None


def parse_supplier_quote_screenshot(
    raw_bytes: bytes,
    content_type: str = "image/jpeg",
    account_id: str = "",
    hint_mpn: str = "",
) -> dict[str, Any]:
    """保存截图（3天自动过期）并调用指定 AI Agent 识别供应商报价字段。"""
    if not raw_bytes:
        return {"success": False, "message": "请上传有效的图片文件"}

    ext = "jpg"
    ct = (content_type or "").lower()
    if "png" in ct:
        ext = "png"
    elif "webp" in ct:
        ext = "webp"
    saved_name = save_quote_screenshot(raw_bytes, ext=ext)

    account = _load_account(account_id)
    if not account:
        return {
            "success": False,
            "message": "未找到可用的 AI Agent 账号，请先在设置中配置并启用",
            "screenshot_path": saved_name,
        }

    data_url = prepare_image_data_url(raw_bytes, content_type or "image/jpeg")
    hint_block = f"\n当前关联询价型号参考：{hint_mpn.strip()}（若截图中有明确型号仍以截图为准）" if str(hint_mpn or "").strip() else ""
    try:
        raw_out = _post_vision(account, SQ_OCR_PROMPT + hint_block, [data_url], timeout=120)
    except Exception as e:
        return {
            "success": False,
            "message": f"AI 识别失败：{e}",
            "screenshot_path": saved_name,
        }

    parsed = _parse_json_obj(raw_out)
    if not parsed:
        return {
            "success": False,
            "message": "AI 未返回有效 JSON 格式，请更换图片或切换 Agent 重试",
            "screenshot_path": saved_name,
            "raw_ai": str(raw_out)[:300],
        }

    def _f(v):
        if v in (None, "", "null"):
            return None
        try:
            return float(str(v).replace(",", "").strip())
        except Exception:
            return None

    def _i(v):
        if v in (None, "", "null"):
            return None
        try:
            return int(float(str(v).replace(",", "").strip()))
        except Exception:
            return None

    extracted = {
        "mpn": str(parsed.get("mpn") or "").strip(),
        "brand": str(parsed.get("brand") or "").strip(),
        "cost_price_rmb": _f(parsed.get("cost_price_rmb")),
        "currency": (str(parsed.get("currency") or "RMB").strip() or "RMB").upper(),
        "orig_price": _f(parsed.get("orig_price")),
        "tax_type": str(parsed.get("tax_type") or "未税").strip() or "未税",
        "quoted_qty": _i(parsed.get("quoted_qty")),
        "moq": str(parsed.get("moq") or "").strip(),
        "date_code": str(parsed.get("date_code") or "").strip(),
        "delivery_date": str(parsed.get("delivery_date") or "").strip(),
        "packaging": str(parsed.get("packaging") or "").strip(),
        "vendor_name": str(parsed.get("vendor_name") or "").strip(),
        "contact_name": str(parsed.get("contact_name") or "").strip(),
        "qq_no": str(parsed.get("qq_no") or "").strip(),
        "qq_nickname": str(parsed.get("qq_nickname") or "").strip(),
        "phone": str(parsed.get("phone") or "").strip(),
        "address": str(parsed.get("address") or "").strip(),
        "qq_signature": str(parsed.get("qq_signature") or "").strip(),
        "remark": str(parsed.get("remark") or "").strip(),
        "summary": str(parsed.get("summary") or "").strip(),
    }

    profile = {
        "company": extracted["vendor_name"],
        "nickname": extracted["qq_nickname"],
        "qq_no": extracted["qq_no"],
        "phone": extracted["phone"],
    }
    vendors = _match_vendor_candidates(extracted["qq_nickname"], extracted["vendor_name"], profile)

    return {
        "success": True,
        "extracted": extracted,
        "vendors": vendors,
        "screenshot_path": saved_name,
        "screenshot_url": f"/api/supplier-quote/screenshot/{saved_name}",
        "model_used": f"{account.get('name') or account.get('provider')} ({account.get('model') or ''})",
    }
