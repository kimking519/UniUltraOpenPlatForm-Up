"""独立 AI 需求分析模块（支持任意粘贴文本 + 多张聊天截图视觉识别）。

复用现有 AI 大模型配置（Sills/ai_agent_config.py）与图片压缩工具（Sills/vendor_ocr.py），
输出与邮件详情 AI 分析完全一致的结构化结果，供报价订单新增弹窗一键带入。
"""

import base64
import json
import re
import time
import urllib.error
import urllib.request
from typing import Any

from Sills.ai_agent_config import (
    CONFIG_FILE,
    PROVIDER_CATALOG,
    call_active_ai_agent,
    list_enabled_ai_models,
    resolve_model_temperature,
)
from Sills.vendor_ocr import prepare_image_data_url

VISION_PROVIDERS = {"kimi", "kimi_code", "gemini_api", "gemini"}

REQUIREMENT_SYSTEM_PROMPT = (
    "你是 UniUltra 电子元器件外贸 ERP 系统的 AI 需求分析助手。"
    "我们面向韩国、欧美、日本等客户做电子元器件贸易，内部岗位编制为："
    "901 AI CEO / 902 需求与风控 / 903 寻源核价采购 / 904 商务报价与单证 / 905 财务核销 / 906 履约物流与售后 / 907 销售营销。"
    "客户可能通过微信、KakaoTalk、WhatsApp、邮件、Excel 表格或聊天截图发来询价/BOM/需求。"
    "系统已提供【客户档案与历史报价背景】，你必须结合该客户的地区/币种习惯、信用等级、备注要求与历史报价记录来分析本次需求（如是否有历史同型号报价可参考、客户对批号/交期/利润率/付款的特殊注意点、是否属于优质老客或高风险客户）。"
    "请用简洁专业中文分析用户提供的全部文本与截图内容，并严格返回合法 JSON 对象（不要加多余解释或 Markdown 代码块），字段如下：\n"
    "{\n"
    '  "intent": "需求类型（如：客户询价(RFQ)/BOM批量询价/正式订单(PO)/交期确认/替代料咨询/价格核对/其他）",\n'
    '  "priority": "紧急|高|普通|低",\n'
    '  "detected_client": "当前分析对应的客户名称",\n'
    '  "summary": "1-2句话结合客户背景总结本次需求的核心意思与商机判断",\n'
    '  "key_info": ["提取的关键信息：型号、品牌、数量、目标价、批号DC要求、交期、币种、标签/包装要求，以及与历史报价匹配的线索，没有则空数组"],\n'
    '  "inquiry_lines": ["逐条提取本次明确需要询价/报价的元器件明细。格式严格按「型号 品牌 数量」用单个空格分隔（型号务必完整保留后缀字符；数量仅保留纯数字不含单位和逗号，无法确定数量填 1；品牌未提及时写 未知；例如：LTM4644MPY#PBF ADI 70）。若无具体型号则返回空数组 []"],\n'
    '  "risks": ["结合客户信用/备注与物料特征给出排坑与风险提示：型号后缀不全、停产/长交期、批号DC要求严苛、目标价偏低、客户信用或历史问题等，没有则空数组"],\n'
    '  "recommended_role": "建议交办岗位（如：902 需求与风控 或 903 寻源核价采购）",\n'
    '  "suggestions": ["结合该客户特点给出具体下一步核价、加价策略与沟通回复建议（2-4条）"],\n'
    '  "ocr_text": "若提供了截图，简要还原截图里的原始文字/型号表格要点；未提供截图时返回空字符串"\n'
    "}"
)


def _build_customer_context(cli_id: str, cli_name_fallback: str = "") -> tuple[str, dict[str, Any]]:
    """通过数据操作层读取客户完整档案与近期历史报价，拼装成 AI 分析上下文。"""
    from Sills.db_cli import get_cli_list
    from Sills.db_offer import get_offer_list

    cid = str(cli_id or "").strip()
    cli_info: dict[str, Any] = {}
    if cid:
        try:
            rows, _ = get_cli_list(page=1, page_size=20, search_kw=cid)
            cli_info = next((r for r in rows if str(r.get("cli_id") or "").strip() == cid), None) or {}
        except Exception:
            cli_info = {}

    name = str(cli_info.get("cli_name") or cli_name_fallback or cid).strip()
    full_name = str(cli_info.get("cli_full_name") or "").strip()
    name_en = str(cli_info.get("cli_name_en") or "").strip()
    region = str(cli_info.get("region") or "").strip()
    credit = str(cli_info.get("credit_level") or "").strip()
    contact = str(cli_info.get("contact_name") or "").strip()
    email = str(cli_info.get("email") or cli_info.get("send_mail") or "").strip()
    remark = str(cli_info.get("remark") or "").strip()
    margin = str(cli_info.get("margin_rate") or "").strip()

    profile_lines = [f"- 客户编号: {cid}", f"- 客户简称: {name}"]
    if full_name:
        profile_lines.append(f"- 公司全称: {full_name}")
    if name_en:
        profile_lines.append(f"- 英文名: {name_en}")
    if region:
        profile_lines.append(f"- 国家/地区: {region}")
    if credit:
        profile_lines.append(f"- 信用等级: {credit}")
    if margin:
        profile_lines.append(f"- 预设加价/利润率: {margin}")
    if contact:
        profile_lines.append(f"- 联系人: {contact}")
    if email:
        profile_lines.append(f"- 邮箱: {email}")
    if remark:
        profile_lines.append(f"- 客户档案备注: {remark[:500]}")

    history_lines: list[str] = []
    if cid:
        try:
            offers, total_offers = get_offer_list(page=1, page_size=12, cli_id=cid)
            if total_offers:
                profile_lines.append(f"- 历史报价总条数: {total_offers} 条")
            for o in offers[:12]:
                mpn = str(o.get("inquiry_mpn") or o.get("quoted_mpn") or "").strip()
                brand = str(o.get("inquiry_brand") or o.get("quoted_brand") or "").strip()
                qty = o.get("inquiry_qty") or o.get("quoted_qty") or ""
                cost_p = o.get("cost_price_rmb") or ""
                offer_p = o.get("offer_price_rmb") or ""
                dc = str(o.get("date_code") or "").strip()
                lt = str(o.get("delivery_date") or "").strip()
                st = str(o.get("status") or "").strip()
                tr = str(o.get("is_transferred") or "").strip()
                dt = str(o.get("offer_date") or "")[:10]
                history_lines.append(
                    f"  * [{dt}] {mpn} | {brand} | 数量:{qty} | 成本RMB:{cost_p} | 报价RMB:{offer_p} | DC:{dc} | 交期:{lt} | 状态:{st} | 转单:{tr}"
                )
        except Exception:
            pass

    ctx = "【客户档案信息】:\n" + "\n".join(profile_lines)
    if history_lines:
        ctx += "\n\n【该客户近期历史报价（最近最多12条，供参考历史成交/报价习惯与同型号比对）】:\n" + "\n".join(history_lines)
    else:
        ctx += "\n\n【该客户近期历史报价】: 暂无历史报价记录（新客户或首次询价）"

    return ctx, {
        "cli_id": cid,
        "cli_name": name,
        "region": region,
        "credit_level": credit,
    }


def list_vision_accounts_for_req() -> list[dict[str, Any]]:
    """列出已启用且支持多模态视觉识别的 AI 账号（Kimi / Kimi Code / Gemini API）。"""
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            cfg = json.load(f)
    except Exception:
        cfg = {}

    out: list[dict[str, Any]] = []
    for a in cfg.get("accounts") or []:
        if not a.get("enabled"):
            continue
        p = str(a.get("provider") or "").strip().lower()
        if p not in VISION_PROVIDERS:
            continue
        if not str(a.get("api_key") or "").strip():
            continue
        model = str(a.get("model") or "").strip()
        name = str(a.get("name") or p).strip()
        out.append({
            "id": str(a.get("id") or ""),
            "provider": p,
            "model": model,
            "name": name,
            "label": f"{name}（{model}）" if model else name,
        })
    priority = {"kimi": 0, "kimi_code": 1, "gemini_api": 2, "gemini": 3}
    out.sort(key=lambda x: priority.get(x["provider"], 9))
    return out


def list_requirement_models() -> dict[str, Any]:
    """返回前端需求分析弹窗所需的文本模型列表与视觉模型列表。"""
    return {
        "text_models": list_enabled_ai_models(),
        "vision_models": list_vision_accounts_for_req(),
    }


def _normalize_image_data_urls(images: list[str], max_count: int = 6) -> list[str]:
    """将前端传入的 data URL / base64 图片压缩标准化，最多处理 max_count 张。"""
    result: list[str] = []
    for raw in (images or [])[:max_count]:
        s = str(raw or "").strip()
        if not s:
            continue
        mime = "image/jpeg"
        b64_part = s
        if s.startswith("data:"):
            m = re.match(r"^data:([^;]+);base64,(.+)$", s, re.S)
            if not m:
                continue
            mime = m.group(1).strip() or "image/jpeg"
            b64_part = m.group(2).strip()
        try:
            raw_bytes = base64.b64decode(b64_part)
        except Exception:
            continue
        if not raw_bytes:
            continue
        result.append(prepare_image_data_url(raw_bytes, mime=mime, max_side=2000))
    return result


def _call_vision_chat(
    account_summary: dict[str, Any],
    system_prompt: str,
    user_text: str,
    data_urls: list[str],
    timeout: int = 150,
) -> tuple[bool, str, dict[str, Any]]:
    """通过 OpenAI 兼容多模态接口调用视觉大模型（支持多张截图 + 附带文本）。"""
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            cfg = json.load(f)
    except Exception:
        cfg = {}

    acc_full = next(
        (a for a in (cfg.get("accounts") or []) if str(a.get("id") or "") == account_summary["id"]),
        None,
    ) or {}
    provider = account_summary["provider"]
    model = str(acc_full.get("model") or account_summary.get("model") or "").strip()
    api_key = str(acc_full.get("api_key") or "").strip()
    base_url = str(acc_full.get("base_url") or "").strip().rstrip("/")
    if not base_url:
        cat = PROVIDER_CATALOG.get(provider) or {}
        base_url = str(cat.get("default_base_url") or "").rstrip("/")
    if not base_url:
        base_url = "https://api.moonshot.cn/v1"
    endpoint = base_url if base_url.endswith("/chat/completions") else f"{base_url}/chat/completions"

    content_parts: list[dict[str, Any]] = [{"type": "text", "text": user_text}]
    for url in data_urls:
        content_parts.append({"type": "image_url", "image_url": {"url": url}})

    body: dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": content_parts},
        ],
        "max_tokens": 4096,
    }
    t = resolve_model_temperature(provider, model, 0.2)
    if t is not None:
        body["temperature"] = t

    req = urllib.request.Request(
        endpoint,
        data=json.dumps(body).encode("utf-8"),
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
            "User-Agent": "UniUltraERP/1.0",
        },
    )
    t0 = time.time()
    meta = {
        "provider": provider,
        "model": model,
        "account_name": account_summary.get("name") or provider,
        "mode": "vision",
        "image_count": len(data_urls),
    }
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
        obj = json.loads(raw)
        msg = ((obj.get("choices") or [{}])[0] or {}).get("message") or {}
        content = (msg.get("content") or "").strip()
        meta["elapsed_ms"] = int((time.time() - t0) * 1000)
        if not content:
            return False, "视觉大模型返回内容为空", meta
        return True, content, meta
    except urllib.error.HTTPError as e:
        err_body = ""
        try:
            err_body = e.read().decode("utf-8", errors="replace")[:400]
        except Exception:
            pass
        meta["elapsed_ms"] = int((time.time() - t0) * 1000)
        return False, f"视觉模型 HTTP {e.code}: {err_body or e.reason}", meta
    except Exception as e:
        meta["elapsed_ms"] = int((time.time() - t0) * 1000)
        return False, f"视觉模型调用失败: {e}", meta


def _parse_analysis_json(reply_text: str) -> dict[str, Any]:
    """解析 AI 返回的 JSON；若非严格 JSON 则降级保留纯文本摘要。"""
    analysis = None
    cleaned = (reply_text or "").strip()
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", cleaned)
    if fence:
        cleaned = fence.group(1).strip()
    candidates = [cleaned]
    if "{" in cleaned and "}" in cleaned:
        candidates.append(cleaned[cleaned.find("{"):cleaned.rfind("}") + 1])
    for cand in candidates:
        if not cand:
            continue
        try:
            parsed = json.loads(cand)
            if isinstance(parsed, dict):
                analysis = parsed
                break
        except Exception:
            continue

    if analysis is None:
        return {
            "intent": "AI 需求分析",
            "priority": "普通",
            "detected_client": "",
            "summary": reply_text,
            "key_info": [],
            "inquiry_lines": [],
            "risks": [],
            "recommended_role": "",
            "suggestions": [],
            "ocr_text": "",
        }

    # 标准化 inquiry_lines：确保每行按「型号 品牌 数量」单空格分隔
    raw_lines = analysis.get("inquiry_lines")
    if isinstance(raw_lines, str):
        raw_lines = [ln.strip() for ln in raw_lines.splitlines() if ln.strip()]
    elif isinstance(raw_lines, list):
        raw_lines = [str(ln).strip() for ln in raw_lines if str(ln).strip()]
    else:
        raw_lines = []

    cleaned_lines: list[str] = []
    for ln in raw_lines:
        norm = " ".join(ln.split())
        if norm:
            cleaned_lines.append(norm)

    analysis["inquiry_lines"] = cleaned_lines
    analysis.setdefault("intent", "客户询价(RFQ)")
    analysis.setdefault("priority", "普通")
    analysis.setdefault("detected_client", "")
    analysis.setdefault("summary", "")
    analysis.setdefault("key_info", [])
    analysis.setdefault("risks", [])
    analysis.setdefault("recommended_role", "")
    analysis.setdefault("suggestions", [])
    analysis.setdefault("ocr_text", "")
    return analysis


def analyze_requirement(
    raw_text: str = "",
    images: list[str] | None = None,
    cli_id: str = "",
    cli_name: str = "",
    source_channel: str = "社媒/粘贴",
    account_id: str = "",
    vision_account_id: str = "",
    followup: str = "",
    previous_analysis: dict[str, Any] | None = None,
    followup_history: list[str] | None = None,
) -> dict[str, Any]:
    """执行 AI 需求分析：必选客户（自动注入客户档案与历史报价），支持文本/截图及多轮追问重算。"""
    cid = str(cli_id or "").strip()
    if not cid:
        return {"success": False, "message": "请先选择客户，AI 需要结合客户档案与历史报价情况进行分析"}

    text_clean = (raw_text or "").strip()
    followup_clean = (followup or "").strip()
    prev_obj = previous_analysis if isinstance(previous_analysis, dict) else None
    hist_list = [str(x).strip() for x in (followup_history or []) if str(x).strip()]
    data_urls = _normalize_image_data_urls(images or [], max_count=6) if not followup_clean else []

    if not text_clean and not data_urls and not (followup_clean and prev_obj):
        return {"success": False, "message": "请粘贴需求文本或至少一张聊天截图"}

    customer_ctx, customer_brief = _build_customer_context(cid, cli_name_fallback=cli_name)

    user_parts = [
        f"需求来源渠道: {source_channel or '社媒/粘贴'}",
        customer_ctx,
    ]
    if text_clean:
        user_parts.append(f"【原始需求文本】:\n{text_clean[:5000]}")
    if data_urls:
        user_parts.append(
            f"【附带截图共 {len(data_urls)} 张】: 请仔细 OCR 识别图片中的全部元器件型号、品牌、数量、批号/交期要求与沟通要点，结合上方客户档案与文本合并去重分析。"
        )
    if followup_clean and prev_obj:
        prev_snapshot = {
            "intent": prev_obj.get("intent", ""),
            "priority": prev_obj.get("priority", ""),
            "summary": prev_obj.get("summary", ""),
            "key_info": prev_obj.get("key_info", []),
            "inquiry_lines": prev_obj.get("inquiry_lines", []),
            "risks": prev_obj.get("risks", []),
            "recommended_role": prev_obj.get("recommended_role", ""),
            "suggestions": prev_obj.get("suggestions", []),
        }
        prev_ocr = str(prev_obj.get("ocr_text") or "").strip()
        if prev_ocr:
            user_parts.append(f"【此前截图识别原文】:\n{prev_ocr[:2500]}")
        user_parts.append(
            "【上一轮 AI 分析结果（含用户已确认或微调的明细）】:\n"
            + json.dumps(prev_snapshot, ensure_ascii=False, indent=2)
        )
        if hist_list:
            hist_block = "\n".join(f"{i + 1}. {q}" for i, q in enumerate(hist_list[-8:]))
            user_parts.append(f"【历史追问记录】:\n{hist_block}")
        user_parts.append(
            f"【用户本轮追问 / 修正指令】:\n{followup_clean}\n\n"
            "请严格回应用户本轮追问与修正要求，在保留原始需求有效信息的前提下，重新输出完整的合法 JSON 分析结果（同步更新 summary、key_info、inquiry_lines、risks、suggestions 等字段）。"
        )

    user_prompt = "\n\n".join(user_parts)

    if data_urls:
        vision_accounts = list_vision_accounts_for_req()
        if not vision_accounts:
            return {
                "success": False,
                "message": "未配置可用的视觉大模型账号（支持 Kimi / Kimi Code / Gemini API），请在「系统设置 -> AI 大模型配置」中启用后再分析截图。",
            }
        chosen = None
        if vision_account_id:
            chosen = next((a for a in vision_accounts if a["id"] == vision_account_id), None)
        if chosen is None:
            chosen = vision_accounts[0]
        ok, reply_text, meta = _call_vision_chat(
            account_summary=chosen,
            system_prompt=REQUIREMENT_SYSTEM_PROMPT,
            user_text=user_prompt,
            data_urls=data_urls,
            timeout=150,
        )
    else:
        ok, reply_text, meta = call_active_ai_agent(
            system_prompt=REQUIREMENT_SYSTEM_PROMPT,
            user_prompt=user_prompt,
            max_tokens=3000,
            timeout=90,
            prefer_provider="agy",
            account_id=account_id,
        )

    if not ok:
        return {"success": False, "message": reply_text, "meta": meta}

    analysis = _parse_analysis_json(reply_text)
    if not analysis.get("detected_client"):
        analysis["detected_client"] = customer_brief.get("cli_name") or cli_name
    if followup_clean and prev_obj and not analysis.get("ocr_text") and prev_obj.get("ocr_text"):
        analysis["ocr_text"] = prev_obj.get("ocr_text")
    return {
        "success": True,
        "analysis": analysis,
        "customer": customer_brief,
        "meta": meta,
    }
