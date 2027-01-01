"""最优现货价「预览对比 → 人工确认写回」服务层。

- run_spot_preview_batch：只查不写库（ego lite 浏览器，立创/云汉/圣禾堂），缓存平台明细供确认时防篡改使用；
- apply_spot_preview：用户勾选并指定平台后才写库，目标价格按缓存中的真实阶梯价重新计算，不信任前端传价；
- generate_spot_ai_advice：用右上角统一选择的 AI 对三平台对比给出简短参考建议（只建议，不执行写库）。
"""

import threading
import time
from typing import Any, Optional

from Sills.spot_price_service import (
    AUTO_REMARK_PREFIX,
    PLATFORMS,
    _fetch_target_offers,
    get_platform_vendor_map,
    merge_auto_remark,
    pick_tier_for_qty,
    verify_platforms_spot_once,
)

_PLAT_LABEL_TO_KEY = {label: key for key, label in PLATFORMS}
_PREVIEW_LOCK = threading.Lock()
_PREVIEWS: dict[str, dict[str, Any]] = {}
_PREVIEW_TTL_S = 30 * 60


def _parse_int(v: Any) -> int:
    try:
        return int(float(str(v or 0).replace(",", "").replace("+", "").strip()))
    except Exception:
        return 0


def _gc_previews() -> None:
    now = time.time()
    for k in list(_PREVIEWS.keys()):
        if now - float(_PREVIEWS[k].get("ts") or 0) > _PREVIEW_TTL_S:
            _PREVIEWS.pop(k, None)


def _trim_platform(d: Any) -> dict[str, Any]:
    if not isinstance(d, dict):
        return {"status": "error", "stock": None, "tiers": [], "tiers_text": "查询超时"}
    out = {
        "status": d.get("status") or "error",
        "mpn": d.get("mpn") or "",
        "match_type": d.get("match_type") or "",
        "spot_tag": d.get("spot_tag") or "",
        "brand": d.get("brand") or "",
        "stock": d.get("stock"),
        "dc": d.get("dc") or "-",
        "tiers": (d.get("tiers") or [])[:5] if isinstance(d.get("tiers"), list) else [],
        "tiers_text": d.get("tiers_text") or "",
        "link": d.get("link") or "",
        "search_url": d.get("search_url") or "",
    }
    return out


def _plan_for_platform(
    plat_data: dict[str, Any],
    platform_key: str,
    platform_label: str,
    req_qty: int,
    orig_qty: int,
    query_mpn: str,
) -> Optional[dict[str, Any]]:
    if not isinstance(plat_data, dict) or plat_data.get("status") != "ok":
        return None
    stock = _parse_int(plat_data.get("stock"))
    if stock <= 0:
        return None
    tier = pick_tier_for_qty(plat_data.get("tiers"), req_qty)
    if not tier:
        return None
    price = round(float(tier["p_num"]), 4)
    matched = str(plat_data.get("mpn") or query_mpn or "").strip()
    model_diff = matched.strip().upper() != str(query_mpn or "").strip().upper()
    qty_updated = orig_qty > 0 and stock < orig_qty
    return {
        "platform_key": platform_key,
        "platform_label": platform_label,
        "unit_price": price,
        "stock": stock,
        "dc": str(plat_data.get("dc") or "-"),
        "tier_qty_label": str(tier.get("qty_label") or ""),
        "matched_mpn": matched,
        "model_diff": model_diff,
        "orig_qty": orig_qty,
        "qty_updated": qty_updated,
        "new_qty": stock if qty_updated else orig_qty,
        "link": str(plat_data.get("link") or plat_data.get("search_url") or ""),
    }


def run_spot_preview_batch(offer_ids: Any, preview_id: str) -> dict[str, Any]:
    """实时查询一批（最多 5 条）报价的三平台现货，只展示不写库。"""
    if not isinstance(offer_ids, list) or not offer_ids:
        return {"success": False, "message": "请提供要查询的报价编号", "items": []}
    preview_id = str(preview_id or "").strip()
    if not preview_id or len(preview_id) > 64:
        preview_id = f"spprev_{int(time.time() * 1000)}"

    clean_ids: list[str] = []
    for x in offer_ids[:5]:
        s = str(x or "").strip()
        if s and s not in clean_ids:
            clean_ids.append(s)
    offers = _fetch_target_offers(clean_ids)
    if not offers:
        return {"success": False, "message": "未找到对应报价记录", "items": [], "preview_id": preview_id}

    mpns: list[str] = []
    query_of: dict[str, str] = {}
    req_qty_map: dict[str, int] = {}
    for o in offers:
        q = str(o.get("quoted_mpn") or o.get("inquiry_mpn") or "").strip()
        query_of[o["offer_id"]] = q
        if q and q.upper() not in req_qty_map:
            mpns.append(q)
            req_qty_map[q.upper()] = _parse_int(o.get("quoted_qty")) or _parse_int(o.get("inquiry_qty"))

    job_id = f"spp_prev_{int(time.time() * 1000)}"
    items = verify_platforms_spot_once(mpns, req_qty_map, True, job_id) if mpns else []
    by_mpn = {str(it.get("mpn") or "").upper(): it for it in items if isinstance(it, dict)}

    plat_key_by_label = dict(_PLAT_LABEL_TO_KEY)
    out_items: list[dict[str, Any]] = []
    cache_rows = {}

    for o in offers:
        oid = str(o["offer_id"])
        q_mpn = query_of.get(oid) or ""
        orig_qty = _parse_int(o.get("quoted_qty")) or _parse_int(o.get("inquiry_qty"))
        orig_cost = float(o.get("cost_price_rmb") or 0)
        p_rows = by_mpn.get(q_mpn.upper(), {}) if q_mpn else {}
        plats = {pk: _trim_platform(p_rows.get(pk)) for pk, _ in PLATFORMS}
        v = p_rows.get("verify") if isinstance(p_rows, dict) else None
        v = v if isinstance(v, dict) else {}

        rec = None
        reason = ""
        if v.get("passed"):
            pk = plat_key_by_label.get(str(v.get("platform_label") or ""), "")
            label = str(v.get("platform_label") or "")
            if not pk:
                for cand_k, cand_lbl in PLATFORMS:
                    if cand_lbl == label:
                        pk = cand_k
                        break
            if pk:
                rec = _plan_for_platform(plats[pk], pk, str(v.get("platform_label")), orig_qty, orig_qty, q_mpn)
                if rec:
                    rec["qty_updated"] = orig_qty > 0 and rec["stock"] < orig_qty
                    rec["new_qty"] = rec["stock"] if rec["qty_updated"] else orig_qty
        if not rec:
            reason = str(v.get("reason") or "三平台均未查到可用国内现货")

        out_item = {
            "offer_id": oid,
            "query_mpn": q_mpn,
            "inquiry_mpn": o.get("inquiry_mpn") or "",
            "quoted_mpn": o.get("quoted_mpn") or "",
            "orig_cost": orig_cost,
            "orig_qty": orig_qty,
            "sale_price": float(o.get("offer_price_rmb") or 0),
            "platforms": plats,
            "rec": rec,
            "reason": reason,
            "unverified_labels": v.get("unverified_labels") or [],
        }
        out_items.append(out_item)
        cache_rows[oid] = {
            "orig_qty": orig_qty,
            "query_mpn": q_mpn,
            "platforms": plats,
            "default_platform_key": rec["platform_key"] if rec else "",
        }

    with _PREVIEW_LOCK:
        _gc_previews()
        entry = _PREVIEWS.setdefault(preview_id, {"ts": time.time(), "rows": {}})
        entry["ts"] = time.time()
        entry["rows"].update(cache_rows)

    return {"success": True, "preview_id": preview_id, "items": out_items}


def apply_spot_preview(preview_id: str, selections: Any) -> dict[str, Any]:
    """按用户勾选与所选平台写回报价（只写被勾选行，未勾选行绝不改动）。"""
    preview_id = str(preview_id or "").strip()
    with _PREVIEW_LOCK:
        entry = _PREVIEWS.get(preview_id)
        cached_rows = dict(entry.get("rows") or {}) if entry else {}
    if not cached_rows:
        return {"success": False, "message": "预览缓存已过期，请重新查询后再确认写入"}
    if not isinstance(selections, list) or not selections:
        return {"success": False, "message": "未勾选任何要写回的报价"}

    sel_map: dict[str, str] = {}
    for s in selections:
        if not isinstance(s, dict):
            continue
        oid = str(s.get("offer_id") or "").strip()
        pk = str(s.get("platform_key") or "").strip()
        if oid in cached_rows and pk in dict(PLATFORMS):
            sel_map[oid] = pk
    if not sel_map:
        return {"success": False, "message": "所选平台无效或未包含在预览结果中"}

    offers = _fetch_target_offers(list(sel_map.keys()))
    vendor_map = get_platform_vendor_map()
    results_out: list[dict[str, Any]] = []

    for o in offers:
        oid = str(o["offer_id"])
        pk = sel_map.get(oid) or ""
        row_cache = cached_rows.get(oid) or {}
        orig_qty = _parse_int(o.get("quoted_qty"))
        orig_cost = float(o.get("cost_price_rmb") or 0)
        plan = _plan_for_platform(row_cache.get("platforms", {}).get(pk, {}), pk, dict(PLATFORMS)[pk], orig_qty, orig_qty, row_cache.get("query_mpn") or "")
        if not plan:
            results_out.append({"offer_id": oid, "ok": False, "applied": False, "message": "所选平台无可用现货，该行未改动"})
            continue

        final_price = plan["unit_price"]
        final_stock = plan["stock"]
        matched_mpn = plan["matched_mpn"]
        plat_label = plan["platform_label"]
        model_diff = plan["model_diff"]
        qty_updated = plan["qty_updated"]
        orig_quoted_qty = _parse_int(o.get("quoted_qty"))
        query_mpn = row_cache.get("query_mpn") or matched_mpn

        fields_to_write: dict[str, Any] = {"cost_price_rmb": final_price}
        if qty_updated:
            fields_to_write["quoted_qty"] = final_stock
        warnings: list[str] = []
        vinfo = vendor_map.get(plat_label) or {}
        if vinfo.get("vendor_id"):
            fields_to_write["vendor_id"] = vinfo["vendor_id"]
        else:
            warnings.append(f"供应商表未找到「{plat_label}」，供应商列未写入")

        tier_txt = f"{plan['tier_qty_label']}:{final_price}"
        dc = plan["dc"]
        if model_diff:
            auto_line = (
                f"{AUTO_REMARK_PREFIX}实时现货优选·平台匹配型号 {matched_mpn}（与原型号 {query_mpn} 不一致，报价型号保持原型号不变）"
                f"｜{plat_label}｜单价¥{final_price}｜库存{final_stock}｜阶梯 {tier_txt}｜DC {dc}"
            )
        else:
            auto_line = (
                f"{AUTO_REMARK_PREFIX}实时现货优选·{plat_label}精确匹配｜单价¥{final_price}"
                f"｜库存{final_stock}｜阶梯 {tier_txt}｜DC {dc}"
            )
        if qty_updated:
            auto_line += f"｜报价数量已按库存下调({orig_quoted_qty}→{final_stock})"
        fields_to_write["remark"] = merge_auto_remark(o.get("remark"), auto_line)

        from Sills.db_offer import update_offer
        try:
            ok, msg = update_offer(oid, fields_to_write)
        except Exception as e:
            ok, msg = False, str(e)

        item = {"offer_id": oid, "ok": False, "applied": False, "unit_price": final_price, "message": ""}
        if not ok:
            item["message"] = f"数据库写入失败：{msg}"
            results_out.append(item)
            continue

        item.update({
            "ok": True,
            "applied": True,
            "model_diff": model_diff,
            "platform_label": plat_label,
            "vendor_id": fields_to_write.get("vendor_id", ""),
            "vendor_name": vinfo.get("vendor_name") or plat_label,
            "stock": final_stock,
            "orig_quoted_qty": orig_quoted_qty,
            "qty_updated": qty_updated,
            "quoted_qty": final_stock if qty_updated else orig_quoted_qty,
            "quoted_mpn_new": "",
            "remark_new": fields_to_write["remark"],
            "link": plan["link"],
            "warnings": warnings,
            "message": (f"报价数量已按库存下调 {orig_quoted_qty} → {final_stock}" if qty_updated else f"库存充足，报价数量 {orig_quoted_qty} 保持不变") + ("；" + "；".join(warnings) if warnings else ""),
        })
        results_out.append(item)

    applied_count = sum(1 for r in results_out if r.get("applied"))
    return {"success": True, "applied_count": applied_count, "total": len(results_out), "results": results_out}


def generate_spot_ai_advice(items: Any, account_id: str) -> dict[str, Any]:
    """使用右上角选择的 AI 对三平台现货对比给参考建议（只读建议）。"""
    if not isinstance(items, list) or not items:
        return {"success": False, "message": "暂无对比数据可供 AI 分析"}
    compact = []
    for it in items[:30]:
        if not isinstance(it, dict):
            continue
        plats = it.get("platforms") or {}
        pbrief = {}
        for pk in ("lcsc", "ickey", "bomman"):
            p = plats.get(pk) or {}
            if p.get("status") == "ok":
                tier = pick_tier_for_qty(p.get("tiers"), _parse_int(it.get("orig_qty"))) or {}
                pbrief[pk] = {
                    "库存": p.get("stock"),
                    "匹配单价": tier.get("p_num") or tier.get("price_label"),
                    "DC": p.get("dc"),
                    "型号": p.get("mpn"),
                }
            else:
                pbrief[pk] = p.get("status") or "无货/未查到"
        rec = it.get("rec") or {}
        compact.append({
            "型号": it.get("query_mpn"),
            "报价数量": it.get("orig_qty"),
            "原成本价": it.get("orig_cost"),
            "三平台": pbrief,
            "系统优选": f"{rec.get('platform_label', '')} ¥{rec.get('unit_price', '')}" if rec else "无",
        })

    from Sills.ai_agent_config import call_active_ai_agent
    system_prompt = (
        "你是电子元器件采购报价分析师。请根据给定的三平台现货对比明细，用简洁中文给出 3~5 条要点建议："
        "哪些型号值得按推荐写回（价格优势/库存充足）、哪些型号有明显后缀差异或库存不足需谨慎、整体成本较原成本价大致升降。"
        "禁止输出冗长表格或逐字复述，结尾提醒最终是否改价由用户人工决定。"
    )
    import json as _json
    ok, text, meta = call_active_ai_agent(
        system_prompt=system_prompt,
        user_prompt=_json.dumps(compact, ensure_ascii=False),
        account_id=str(account_id or "").strip(),
        prefer_provider="",
        allow_tools=False,
        timeout=60,
        max_tokens=700,
    )
    if ok:
        return {"success": True, "reply": text, "meta": {k: meta.get(k) for k in ("account_name", "model", "latency_ms") if meta.get(k)}}
    return {"success": False, "message": text or "AI 分析失败"}
