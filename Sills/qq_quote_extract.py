"""QQ 供应商报价 AI 提取与 ERP 询价记录回填服务。

全部数据库操作通过 Sills 数据操作层（db_offer / db_vendor）完成，不写原始 SQL。
"""

import json
import re
from typing import Any

from Sills.ai_agent_config import call_active_ai_agent
from Sills.db_offer import get_offer_list, update_offer
from Sills.db_vendor import get_all_vendors, save_vendor_full


def _extract_json_block(text: str) -> dict[str, Any]:
    raw = str(text or "").strip()
    if not raw:
        return {}
    # 剥离 ```json ... ``` 代码块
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


def _match_vendor_candidates(peer_name: str, ai_vendor_name: str, profile: dict[str, Any] | None = None) -> list[dict[str, str]]:
    """从供应商表中精准匹配最可能的供应商（优先按 QQ 号、企业电话、企业简称/名称匹配，返回前 8 个候选）。"""
    try:
        all_vendors = get_all_vendors() or []
    except Exception:
        return []

    prof = profile if isinstance(profile, dict) else {}
    prof_qq = re.sub(r"\D", "", str(prof.get("qq_no") or ""))
    prof_phone = re.sub(r"\D", "", str(prof.get("phone") or ""))
    prof_company = str(prof.get("company") or "").strip()

    tokens = []
    for raw in (prof_company, ai_vendor_name, peer_name):
        s = str(raw or "").strip()
        if not s:
            continue
        if s.lower() not in tokens:
            tokens.append(s.lower())
        for part in re.split(r"[-—–_/|·\s]+", s):
            p = part.strip().lower()
            if len(p) >= 2 and p not in tokens:
                tokens.append(p)

    scored: list[tuple[int, dict[str, str]]] = []
    for v in all_vendors:
        vid = str(v.get("vendor_id") or "").strip()
        vname = str(v.get("vendor_name") or "").strip()
        vshort = str(v.get("short_name") or "").strip()
        vqq = re.sub(r"\D", "", str(v.get("qq") or ""))
        vphone = re.sub(r"\D", "", str(v.get("phone") or ""))
        if not vid or not vname:
            continue
        vn_low = vname.lower()
        vs_low = vshort.lower()
        score = 0
        if prof_qq and vqq and prof_qq == vqq:
            score = max(score, 200)
        if prof_phone and len(prof_phone) >= 7 and vphone and (prof_phone in vphone or vphone in prof_phone):
            score = max(score, 160)
        for idx, tok in enumerate(tokens):
            if tok == vn_low or (vs_low and tok == vs_low):
                score = max(score, 100 - idx * 5)
            elif tok in vn_low or vn_low in tok or (vs_low and (tok in vs_low or vs_low in tok)):
                score = max(score, 70 - idx * 5)
        if score > 0:
            scored.append((score, {"vendor_id": vid, "vendor_name": vname}))

    scored.sort(key=lambda x: x[0], reverse=True)
    return [item for _, item in scored[:8]]


def _find_candidate_offers(model: str, offer_id: str = "") -> list[dict[str, Any]]:
    """查找可回填的询价记录行（优先精确 offer_id，再按型号取最新 8 条）。"""
    seen: set[str] = set()
    out: list[dict[str, Any]] = []

    def _append_rows(rows: list[dict[str, Any]]):
        for r in rows or []:
            oid = str(r.get("offer_id") or "").strip()
            if not oid or oid in seen:
                continue
            seen.add(oid)
            out.append({
                "offer_id": oid,
                "offer_date": str(r.get("offer_date") or ""),
                "cli_name": str(r.get("cli_name") or ""),
                "inquiry_mpn": str(r.get("inquiry_mpn") or ""),
                "quoted_mpn": str(r.get("quoted_mpn") or ""),
                "quoted_qty": r.get("quoted_qty") or r.get("inquiry_qty") or "",
                "cost_price_rmb": r.get("cost_price_rmb"),
                "date_code": str(r.get("date_code") or ""),
                "delivery_date": str(r.get("delivery_date") or ""),
                "vendor_id": str(r.get("vendor_id") or ""),
                "vendor_name": str(r.get("vendor_name") or ""),
                "is_transferred": str(r.get("is_transferred") or ""),
            })

    oid_clean = str(offer_id or "").strip()
    if oid_clean:
        try:
            rows, _ = get_offer_list(page=1, page_size=5, search_kw=oid_clean)
            exact = [r for r in rows if str(r.get("offer_id") or "").strip() == oid_clean]
            _append_rows(exact or rows)
        except Exception:
            pass

    mpn_clean = str(model or "").strip()
    if mpn_clean:
        try:
            rows, _ = get_offer_list(page=1, page_size=10, search_kw=mpn_clean)
            _append_rows(rows)
        except Exception:
            pass

    return out[:10]


def extract_qq_quote_with_ai(
    raw_text: str,
    peer_name: str = "",
    model: str = "",
    offer_id: str = "",
    account_id: str = "",
    profile: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """调用当前启用的 AI 模型从 QQ 聊天记录与资料卡中提取供应商最新报价信息。"""
    text = str(raw_text or "").strip()
    prof = profile if isinstance(profile, dict) else {}
    if not text and not any(prof.values()):
        return {"success": False, "message": "聊天记录与资料卡均为空，无法提取报价"}

    prof_lines = []
    if prof.get("company"):
        prof_lines.append(f"企业简称：{prof['company']}")
    if prof.get("nickname"):
        prof_lines.append(f"昵称：{prof['nickname']}")
    if prof.get("qq_no"):
        prof_lines.append(f"QQ号：{prof['qq_no']}")
    if prof.get("phone"):
        prof_lines.append(f"企业电话：{prof['phone']}")
    if prof.get("address"):
        prof_lines.append(f"企业地址：{prof['address']}")
    if prof.get("signature"):
        prof_lines.append(f"简介/签名：{prof['signature']}")
    prof_block = ("\n--- QQ 资料卡 ---\n" + "\n".join(prof_lines)) if prof_lines else ""

    system_prompt = (
        "你是电子元器件采购报价提取助手。请从提供的 QQ 聊天记录与资料卡中，提取**供应商（对方）针对当前型号的最新有效报价**，"
        "严格输出一个 JSON 对象，不要输出其他解释文字。字段如下：\n"
        "{\n"
        '  "has_quote": true/false,\n'
        '  "cost_price_rmb": 数字或null（人民币未税或含税单价，去掉单位如元/块/RMB，若只有外币请注明在remark）,\n'
        '  "date_code": 字符串（批号/DC，如 "25+"、"24+"、"3年内"，无则空字符串）,\n'
        '  "delivery_date": 字符串（交期/LT，如 "现货"、"1~3days"、"3-5天"，无则空字符串）,\n'
        '  "quoted_qty": 整数或null（供应商报的可供数量/库存数量）,\n'
        '  "tax_type": 字符串（如 "未税"、"含税13%"、"含税普票"，未提及默认 "未税"）,\n'
        '  "packaging": 字符串（封装或包装，如 "编带"、"盘装"、"原装整包"，无则空字符串）,\n'
        '  "vendor_name": 字符串（供应商公司名或简称，优先取资料卡企业简称）,\n'
        '  "contact_name": 字符串（对接人姓名，如 "杨小姐"、"张工"，无则空字符串）,\n'
        '  "remark": 字符串（简短备注，如含税13%/未税/原装/散新/最小起订量等，不超过60字）,\n'
        '  "summary": 字符串（一句话概括提取依据，不超过50字）\n'
        "}\n"
        "如果对方回复无货、停产或尚未报价，请将 has_quote 设为 false，并在 summary 说明原因。"
    )
    user_prompt = (
        f"当前询价型号：{model or '未知'}\n"
        f"QQ 对方名称：{peer_name or '未知'}"
        f"{prof_block}\n"
        f"--- QQ 近期聊天记录 ---\n{text[-3000:]}"
    )

    ok, ai_text, meta = call_active_ai_agent(
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        account_id=str(account_id or "").strip(),
        prefer_provider="",
        allow_tools=False,
        timeout=45,
    )
    if not ok:
        return {"success": False, "message": f"AI 提取失败：{ai_text or '模型无响应'}"}

    parsed = _extract_json_block(ai_text)
    if not parsed:
        return {"success": False, "message": "AI 返回格式异常，请重试", "raw_ai": ai_text[:300]}

    # 规范化字段
    cost_val = parsed.get("cost_price_rmb")
    try:
        cost_num = float(cost_val) if cost_val not in (None, "", "null") else None
    except (TypeError, ValueError):
        cost_num = None

    qty_val = parsed.get("quoted_qty")
    try:
        qty_num = int(float(qty_val)) if qty_val not in (None, "", "null") else None
    except (TypeError, ValueError):
        qty_num = None

    ai_vendor_name = str(parsed.get("vendor_name") or prof.get("company") or peer_name or "").strip()
    ai_contact_name = str(parsed.get("contact_name") or "").strip()
    if not ai_contact_name and prof.get("nickname"):
        parts = [p.strip() for p in re.split(r"[/\-—–|]+", str(prof.get("nickname"))) if p.strip()]
        if len(parts) >= 2:
            ai_contact_name = parts[0] if (prof.get("company") and prof["company"] in parts[-1]) else parts[-1]

    vendors = _match_vendor_candidates(peer_name, ai_vendor_name, prof)
    offers = _find_candidate_offers(model, offer_id)

    return {
        "success": True,
        "extracted": {
            "has_quote": bool(parsed.get("has_quote", cost_num is not None)),
            "cost_price_rmb": cost_num,
            "date_code": str(parsed.get("date_code") or "").strip(),
            "delivery_date": str(parsed.get("delivery_date") or "").strip(),
            "quoted_qty": qty_num,
            "tax_type": str(parsed.get("tax_type") or "未税").strip() or "未税",
            "packaging": str(parsed.get("packaging") or "").strip(),
            "vendor_name": ai_vendor_name,
            "contact_name": ai_contact_name,
            "remark": str(parsed.get("remark") or "").strip(),
            "summary": str(parsed.get("summary") or "").strip(),
        },
        "profile": prof,
        "peer_name": peer_name,
        "vendors": vendors,
        "offers": offers,
        "model_used": (meta or {}).get("model") or "",
    }


def apply_qq_quote_to_offer(payload: dict[str, Any]) -> dict[str, Any]:
    """将用户确认后的 QQ 供应商报价回填到指定 ERP 报价行（uni_offer），可选自动新建供应商入库。"""
    offer_id = str(payload.get("offer_id") or "").strip()
    if not offer_id:
        return {"success": False, "message": "请选择要回填的 ERP 报价单编号"}

    update_data: dict[str, Any] = {}
    cost_raw = payload.get("cost_price_rmb")
    if cost_raw not in (None, ""):
        try:
            update_data["cost_price_rmb"] = float(cost_raw)
        except (TypeError, ValueError):
            return {"success": False, "message": "成本价格式不正确"}

    dc = str(payload.get("date_code") or "").strip()
    if dc:
        update_data["date_code"] = dc

    lt = str(payload.get("delivery_date") or "").strip()
    if lt:
        update_data["delivery_date"] = lt

    vid = str(payload.get("vendor_id") or "").strip()
    created_vendor_msg = ""
    if not vid and payload.get("auto_create_vendor"):
        vp = payload.get("vendor_profile") if isinstance(payload.get("vendor_profile"), dict) else {}
        vname = str(vp.get("vendor_name") or vp.get("company") or vp.get("nickname") or "").strip()
        if vname:
            v_ok, v_msg, new_vid = save_vendor_full({
                "vendor_name": vname,
                "short_name": str(vp.get("company") or vname).strip()[:40],
                "contact_name": str(vp.get("contact_name") or "").strip(),
                "qq": str(vp.get("qq_no") or "").strip(),
                "phone": str(vp.get("phone") or "").strip(),
                "address": str(vp.get("address") or "").strip(),
                "source": "QQ资料卡自动抓取",
                "remark": str(vp.get("signature") or "").strip()[:200],
            })
            if v_ok and new_vid:
                vid = new_vid
                created_vendor_msg = f"（已自动新建供应商 {new_vid} · {vname}）"

    if vid:
        update_data["vendor_id"] = vid

    remark = str(payload.get("remark") or "").strip()
    if remark:
        update_data["remark"] = remark

    if not update_data:
        return {"success": False, "message": "请至少填写一项要回填的字段"}

    ok, msg = update_offer(offer_id, update_data, manual=True)
    return {
        "success": bool(ok),
        "message": (f"{msg}{created_vendor_msg}") if ok else (msg or "回填失败"),
        "offer_id": offer_id,
        "vendor_id": vid,
        "updated_fields": list(update_data.keys()),
    }


def save_qq_quote_record(payload: dict[str, Any], also_select: bool = False, created_by: str = "") -> dict[str, Any]:
    """将 QQ 抓取的供应商报价写入报价记录列表（uni_supplier_quote），可选是否同时选定并回填到 uni_offer。"""
    from Sills.db_supplier_quote import add_supplier_quote, select_supplier_quote

    vp = payload.get("vendor_profile") if isinstance(payload.get("vendor_profile"), dict) else {}
    record_data = {
        "offer_id": payload.get("offer_id"),
        "mpn": payload.get("mpn") or payload.get("model") or "",
        "brand": payload.get("brand") or "",
        "cost_price_rmb": payload.get("cost_price_rmb"),
        "currency": payload.get("currency") or "RMB",
        "orig_price": payload.get("orig_price"),
        "tax_type": payload.get("tax_type") or "未税",
        "quoted_qty": payload.get("quoted_qty"),
        "moq": payload.get("moq") or "",
        "date_code": payload.get("date_code") or "",
        "delivery_date": payload.get("delivery_date") or "",
        "packaging": payload.get("packaging") or "",
        "vendor_id": payload.get("vendor_id") or "",
        "vendor_name": vp.get("vendor_name") or vp.get("company") or vp.get("nickname") or "",
        "contact_name": vp.get("contact_name") or "",
        "qq_no": vp.get("qq_no") or "",
        "qq_nickname": vp.get("nickname") or "",
        "phone": vp.get("phone") or "",
        "address": vp.get("address") or "",
        "qq_signature": vp.get("signature") or "",
        "source": "QQ抓取",
        "raw_chat_snippet": payload.get("raw_chat_snippet") or "",
        "remark": payload.get("remark") or "",
    }
    ok, msg, sq_id = add_supplier_quote(record_data, created_by=created_by)
    if not ok or not sq_id:
        return {"success": False, "message": msg or "存入报价记录失败"}

    if also_select:
        sel = select_supplier_quote(sq_id, auto_create_vendor=bool(payload.get("auto_create_vendor", False)))
        return {
            "success": bool(sel.get("success")),
            "message": sel.get("message") or msg,
            "sq_id": sq_id,
            "offer_id": str(payload.get("offer_id") or ""),
            "vendor_id": sel.get("vendor_id") or "",
            "selected": True,
        }

    return {
        "success": True,
        "message": f"{msg}（已存入候选比价列表）",
        "sq_id": sq_id,
        "offer_id": str(payload.get("offer_id") or ""),
        "selected": False,
    }
