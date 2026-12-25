"""报价订单「最优现货价格」服务层（三平台国内现货优选与字段回写）。

规则与邮件详情 AI 分析中的现货推荐口径一致：
1. 查询立创(lcsc) / 云汉(ickey) / 圣禾堂(bomman) 国内现货、库存与阶梯价（复用 utils.price_engine.query_three_platforms）；
2. 选优排序：精确型号匹配优先于包含匹配 -> 需求数量对应阶梯单价低优先 -> 库存数量大优先；
3. 回写字段：
   - 最优现货供应商（平台名映射 uni_vendor.vendor_id） -> vendor_id（供应商）；
   - 现货库存仅在小于原报价数量时下调报价数量（否则不改报价数量）；
   - 对应阶梯单价 -> cost_price_rmb（成本价，不触发报价 RMB 重算）；
   - 匹配型号与原型号不一致 -> quoted_mpn 写入实际匹配型号，备注写入「型号 + 差异核对提示」；
   - 备注采用前缀行合并，自动更新旧的「【最优现货】」行，保留用户手写备注。
"""

from __future__ import annotations

from typing import Any, Optional

from Sills.base import get_db_connection
from Sills.db_offer import update_offer

PLATFORMS = [
    ("lcsc", "立创"),
    ("ickey", "云汉"),
    ("bomman", "圣禾堂"),
]

AUTO_REMARK_PREFIX = "【最优现货】"

import threading
import time

_PROGRESS_LOCK = threading.Lock()
_SPOT_PROGRESS: dict[str, dict[str, Any]] = {}


def set_spot_progress(job_id: str, **fields: Any) -> None:
    if not job_id:
        return
    now = time.time()
    with _PROGRESS_LOCK:
        stale = [k for k, v in _SPOT_PROGRESS.items() if now - float(v.get("updated_at") or 0) > 3600]
        for k in stale:
            _SPOT_PROGRESS.pop(k, None)
        cur = _SPOT_PROGRESS.get(job_id) or {}
        cur.update(fields)
        cur["updated_at"] = now
        _SPOT_PROGRESS[job_id] = cur


def get_spot_progress(job_id: str) -> dict[str, Any]:
    with _PROGRESS_LOCK:
        return dict(_SPOT_PROGRESS.get(job_id) or {})


def _parse_int(val: Any) -> int:
    s = str(val or "0").replace(",", "")
    digits = "".join(ch for ch in s if ch.isdigit())
    try:
        return int(digits) if digits else 0
    except ValueError:
        return 0


def _parse_float(val: Any) -> float:
    s = str(val or "").replace(",", "")
    num = "".join(ch for ch in s if ch.isdigit() or ch == ".")
    try:
        return float(num) if num else 0.0
    except ValueError:
        return 0.0


def pick_tier_for_qty(tiers: Any, req_qty: int) -> Optional[dict[str, Any]]:
    """与邮件详情 pickPlatformTierForQty 完全一致的阶梯价选档逻辑。"""
    if not isinstance(tiers, list) or not tiers:
        return None
    parsed = []
    for t in tiers:
        if not isinstance(t, dict):
            continue
        q_raw = str(t.get("qty") or "1")
        q_num = _parse_int(q_raw) or 1
        p_num = _parse_float(t.get("price"))
        if p_num > 0:
            parsed.append({
                "qty_label": str(t.get("qty") or f"{q_num}+"),
                "q_num": q_num,
                "price_label": str(t.get("price") or p_num),
                "p_num": p_num,
            })
    if not parsed:
        return None
    parsed.sort(key=lambda x: x["q_num"])
    target_qty = req_qty if req_qty > 0 else 1
    chosen = parsed[0]
    for item in parsed:
        if item["q_num"] <= target_qty:
            chosen = item
        else:
            break
    return chosen


def select_best_spot(mpn_result: dict[str, Any], req_qty: int) -> Optional[dict[str, Any]]:
    """按邮件推荐优先级选出唯一最优现货平台。"""
    if not mpn_result:
        return None
    candidates: list[dict[str, Any]] = []
    for key, label in PLATFORMS:
        d = mpn_result.get(key)
        if not isinstance(d, dict) or d.get("status") != "ok":
            continue
        stock = _parse_int(d.get("stock"))
        if stock <= 0:
            continue
        tier = pick_tier_for_qty(d.get("tiers"), req_qty)
        if not tier:
            continue
        candidates.append({
            "platform_key": key,
            "platform_label": label,
            "stock": stock,
            "mpn": str(d.get("mpn") or mpn_result.get("mpn") or "").strip(),
            "brand": str(d.get("brand") or ""),
            "match_type": str(d.get("match_type") or "exact"),
            "dc": str(d.get("dc") or "-"),
            "spot_tag": str(d.get("spot_tag") or "国内现货"),
            "link": str(d.get("link") or d.get("search_url") or ""),
            "tier": tier,
            "sufficient": (stock >= req_qty) if req_qty > 0 else True,
        })
    if not candidates:
        return None

    def sort_key(c: dict[str, Any]):
        exact_rank = 0 if c["match_type"] == "exact" else 1
        return (exact_rank, c["tier"]["p_num"], -c["stock"])

    sufficient = [c for c in candidates if c["sufficient"]]
    pool = sorted(sufficient, key=sort_key) if sufficient else sorted(candidates, key=sort_key)
    return pool[0]


def get_platform_vendor_map() -> dict[str, dict[str, str]]:
    """从 uni_vendor 读取立创/云汉/圣禾堂真实 vendor_id（不硬编码 ID）。"""
    result: dict[str, dict[str, str]] = {}
    names = [label for _, label in PLATFORMS]
    placeholders = ",".join(["?"] * len(names))
    with get_db_connection() as conn:
        rows = conn.execute(
            f"SELECT vendor_id, vendor_name FROM uni_vendor WHERE vendor_name IN ({placeholders})",
            tuple(names),
        ).fetchall()
    found_by_name = {str(dict(r).get("vendor_name")): str(dict(r).get("vendor_id")) for r in rows}
    for label in names:
        if label in found_by_name:
            result[label] = {"vendor_id": found_by_name[label], "vendor_name": label}
    return result


def _fetch_target_offers(offer_ids: list[str]) -> list[dict[str, Any]]:
    if not offer_ids:
        return []
    ph = ",".join(["?"] * len(offer_ids))
    sql = f"""
        SELECT offer_id, inquiry_mpn, quoted_mpn, quoted_qty, inquiry_qty, cost_price_rmb,
               offer_price_rmb, price_kwr, vendor_id, remark
        FROM uni_offer WHERE offer_id IN ({ph})
    """
    with get_db_connection() as conn:
        rows = conn.execute(sql, tuple(offer_ids)).fetchall()
    found = {str(dict(r)["offer_id"]): dict(r) for r in rows}
    return [found[x] for x in offer_ids if x in found]


def merge_auto_remark(existing_remark: Any, auto_line: str) -> str:
    """保留用户手写备注，去掉旧的自动比价行后追加最新一行。"""
    raw = str(existing_remark or "")
    user_lines = [
        ln.strip()
        for ln in raw.replace("\r\n", "\n").split("\n")
        if ln.strip() and not ln.strip().startswith(AUTO_REMARK_PREFIX)
    ]
    user_lines.append(auto_line)
    return "\n".join(user_lines)


def _fetch_platform_map(mpns: list[str], force_refresh: bool = True, manual_verify: bool = False, job_id: str = "") -> dict[str, dict[str, Any]]:
    from utils.price_engine import query_three_platforms
    out_map: dict[str, dict[str, Any]] = {}
    if not mpns:
        return out_map
    fetched = query_three_platforms(mpns, max(1, min(5, len(mpns))), force_refresh, manual_verify=manual_verify, job_id=job_id)
    for res in fetched or []:
        k = str(res.get("mpn") or "").strip().upper()
        if k:
            out_map[k] = res
    return out_map


def _round_brief(best: Optional[dict[str, Any]]) -> str:
    if not best:
        return "无有效现货"
    return f"{best['platform_label']} ¥{best['tier']['p_num']:.4g} / 库存{best['stock']}"


def _incomplete_platforms(*res_dicts: Optional[dict[str, Any]]) -> list[tuple[str, str]]:
    """返回在任一轮中处于 captcha（滑块/验证码）或 error（异常/超时）或未返回数据的平台列表 (标签, 搜索链接)。

    注意：status='no_stock' 代表已成功查询并确认无货，属于正常比价信息，不算未核验完成。
    """
    bad: list[tuple[str, str]] = []
    for key, label in PLATFORMS:
        incomplete_flag = False
        link = ""
        for r in res_dicts:
            d = (r or {}).get(key) if isinstance(r, dict) else None
            if not isinstance(d, dict):
                incomplete_flag = True
                continue
            st = str(d.get("status") or "")
            if st in ("captcha", "error"):
                incomplete_flag = True
            if not link:
                link = str(d.get("search_url") or d.get("link") or "")
        if incomplete_flag:
            bad.append((label, link))
    return bad


def _check_two_pass_consistency(best1: Optional[dict[str, Any]], best2: Optional[dict[str, Any]]) -> tuple[bool, str, float, int]:
    """两轮选优一致性安全判定，返回 (是否通过, 原因, 保守成本单价, 保守库存数量)。"""
    if not best1 or not best2:
        missing_txt = "两轮均未查到可用现货"
        if best1 and not best2:
            missing_txt = "复核无现货"
        elif best2 and not best1:
            missing_txt = "初查无现货"
        return False, f"{missing_txt}（或触发平台验证码）", 0.0, 0

    p1, p2 = float(best1["tier"]["p_num"]), float(best2["tier"]["p_num"])
    s1, s2 = int(best1["stock"]), int(best2["stock"])
    plat1, plat2 = best1["platform_label"], best2["platform_label"]
    m1, m2 = best1["mpn"], best2["mpn"]

    if plat1 != plat2:
        return False, f"两次最优供应商不一致（初查{plat1} / 复核{plat2}）", 0.0, 0
    if m1.strip().upper() != m2.strip().upper():
        return False, f"两次匹配现货型号不一致（{m1} / {m2}）", 0.0, 0

    price_diff_pct = abs(p1 - p2) / max(p1, p2, 1e-9) * 100.0
    if price_diff_pct > 2.0:
        return False, f"两次单价波动 {price_diff_pct:.2f}%（¥{p1:.4g} → ¥{p2:.4g}）超过 2% 安全阈值", 0.0, 0

    stock_vol_pct = abs(s1 - s2) / max(max(s1, s2), 1) * 100.0
    if stock_vol_pct > 20.0:
        return False, f"两次库存波动 {stock_vol_pct:.1f}%（{s1} → {s2}）超过 20% 安全阈值", 0.0, 0

    return True, "两轮核验一致", round(max(p1, p2), 4), min(s1, s2)


def verify_platforms_spot_once(mpns: list[str], req_qty_map: Optional[dict[str, Any]] = None, manual_verify: bool = False, job_id: str = "") -> list[dict[str, Any]]:
    """供邮件 AI 分析使用：单次实时抓取（强制不走缓存），按最优现货口径直接给出推荐结论 verify。"""
    cleaned: list[str] = []
    seen = set()
    for raw_m in (mpns or []):
        m = str(raw_m or "").strip()
        if m and m.upper() not in seen:
            seen.add(m.upper())
            cleaned.append(m)
        if len(cleaned) >= 5:
            break
    if not cleaned:
        return []

    qty_map: dict[str, int] = {}
    for k, v in (req_qty_map or {}).items():
        try:
            qty_map[str(k).strip().upper()] = int(v or 0)
        except (TypeError, ValueError):
            qty_map[str(k).strip().upper()] = 0

    res_map = _fetch_platform_map(cleaned, force_refresh=True, manual_verify=manual_verify, job_id=job_id)

    items: list[dict[str, Any]] = []
    for m in cleaned:
        key = m.upper()
        r = res_map.get(key)
        row = dict(r) if isinstance(r, dict) else {"mpn": m}
        row["mpn"] = row.get("mpn") or m

        best = select_best_spot(r, qty_map.get(key, 0)) if r else None
        incomplete = _incomplete_platforms(r)
        inc_labels = [lbl for lbl, _ in incomplete]
        link_fallback = incomplete[0][1] if incomplete else ""

        verify: dict[str, Any] = {
            "mode": "single",
            "passed": bool(best),
            "pass1_brief": _round_brief(best),
            "pass2_brief": "-",
            "unverified_labels": inc_labels,
        }
        if best:
            verify.update({
                "reason": "实时现货优选",
                "platform_label": best["platform_label"],
                "matched_mpn": best["mpn"],
                "unit_price": float(best["tier"]["p_num"]),
                "stock": int(best["stock"]),
                "p1": best["tier"]["p_num"],
                "p2": best["tier"]["p_num"],
                "s1": best["stock"],
                "s2": best["stock"],
                "tier_qty_label": best["tier"]["qty_label"],
                "dc": best["dc"],
                "link": best["link"],
            })
        else:
            if inc_labels:
                verify["reason"] = f"未查到完整可用现货（{'、'.join(inc_labels)} 触发验证码/抓取异常），请人工核对现货页"
                verify["link"] = link_fallback
            else:
                verify["reason"] = "立创/云汉/圣禾堂实时查询均未找到可用国内现货"
                verify["link"] = (r or {}).get("bomman", {}).get("search_url", "") if isinstance(r, dict) else ""
        row["verify"] = verify
        items.append(row)
    return items


def verify_platforms_two_pass(mpns: list[str], req_qty_map: Optional[dict[str, Any]] = None, manual_verify: bool = False, job_id: str = "") -> list[dict[str, Any]]:
    """兼容旧调用入口：已改为单次实时现货优选，不再重复抓取第二轮。"""
    return verify_platforms_spot_once(mpns, req_qty_map, manual_verify, job_id)


def apply_best_spot_to_offers(offer_ids: list[str], force_refresh: bool = False, manual_verify: bool = False, job_id: str = "", progress_done_base: int = 0, progress_total_all: int = 0) -> dict[str, Any]:
    """单次实时现货优选并落库（不做第二轮重复校验）：

    - 单次强制不走缓存查询立创/云汉/圣禾堂，按「精确型号优先 -> 阶梯单价低优先 -> 库存大优先」选出最优平台；
    - 成本单价写该最优平台对应阶梯单价（不改报价售价），供应商写最优平台映射的 vendor_id；
    - 报价数量仅在现货库存小于当前报价数量时下调为库存数量，否则不修改报价数量；
    - 匹配型号与原型号不一致时写入报价型号并在备注加差异提示；查不到现货则不改动原数据。
    """
    import time

    clean_ids: list[str] = []
    seen = set()
    for x in (offer_ids or []):
        s_id = str(x or "").strip()
        if s_id and s_id not in seen:
            seen.add(s_id)
            clean_ids.append(s_id)
    clean_ids = clean_ids[:5]
    if not clean_ids:
        return {"success": False, "message": "缺少有效的报价编号", "results": []}

    offers = _fetch_target_offers(clean_ids)
    if not offers:
        return {"success": False, "message": "未找到对应报价记录", "results": []}

    vendor_map = get_platform_vendor_map()

    mpns: list[str] = []
    offer_query_mpn: dict[str, str] = {}
    for o in offers:
        target = str(o.get("inquiry_mpn") or o.get("quoted_mpn") or "").strip()
        offer_query_mpn[o["offer_id"]] = target
        if target and target.upper() not in [m.upper() for m in mpns] and len(mpns) < 5:
            mpns.append(target)

    if not mpns:
        results_empty = [
            {"offer_id": o["offer_id"], "ok": False, "applied": False, "query_mpn": "", "pass1_brief": "-", "pass2_brief": "-", "message": "该行未填写型号，无法查现货"}
            for o in offers
        ]
        return {"success": True, "applied_count": 0, "total": len(results_empty), "results": results_empty, "query_s": 0.0}

    try:
        set_spot_progress(job_id, stage="现货价格实时查询中（立创/云汉/圣禾堂）", pass_stage="pass1", done=progress_done_base, total=progress_total_all or len(offers), batch_size=len(offers))
        _tq = time.time()
        res_map = _fetch_platform_map(mpns, force_refresh=True, manual_verify=manual_verify, job_id=job_id)
        query_s = round(time.time() - _tq, 1)
    except Exception as e:
        return {"success": False, "message": f"现货查询异常：{e}", "results": []}

    set_spot_progress(job_id, stage="最优现货选优与写回中", pass_stage="write", done=progress_done_base, total=progress_total_all or len(offers), batch_size=len(offers))
    results_out: list[dict[str, Any]] = []

    def _push(item: dict[str, Any]) -> None:
        results_out.append(item)
        set_spot_progress(job_id, done=progress_done_base + len(results_out), applied=sum(1 for x in results_out if x.get("applied")))

    for o in offers:
        oid = o["offer_id"]
        query_mpn = offer_query_mpn.get(oid) or ""
        base_item: dict[str, Any] = {
            "offer_id": oid, "query_mpn": query_mpn, "matched_mpn": "",
            "pass1_brief": "-", "pass2_brief": "-", "ok": False, "applied": False,
        }
        if not query_mpn:
            base_item["message"] = "该行未填写型号，无法查现货"
            _push(base_item)
            continue

        req_qty = _parse_int(o.get("quoted_qty")) or _parse_int(o.get("inquiry_qty"))
        res = res_map.get(query_mpn.upper())
        best = select_best_spot(res, req_qty) if res else None
        incomplete = _incomplete_platforms(res)
        inc_names = "、".join(lbl for lbl, _ in incomplete)

        if not best:
            base_item["pass1_brief"] = "未查到可用现货"
            if incomplete:
                base_item["message"] = f"未查到可用现货（{inc_names} 触发验证码/抓取异常），未改动原数据"
                base_item["link"] = incomplete[0][1]
                base_item["incomplete_platforms"] = [lbl for lbl, _ in incomplete]
            else:
                base_item["message"] = "三平台均未查到可用国内现货，未改动原数据"
                base_item["link"] = ((res or {}).get("bomman") or {}).get("search_url", "") if isinstance(res, dict) else ""
            _push(base_item)
            continue

        final_price = round(float(best["tier"]["p_num"]), 4)
        final_stock = int(best["stock"])
        matched_mpn = best["mpn"] or query_mpn
        plat_label = best["platform_label"]
        model_diff = matched_mpn.strip().upper() != query_mpn.strip().upper()

        orig_quoted_qty = _parse_int(o.get("quoted_qty"))
        qty_updated = final_stock < orig_quoted_qty
        fields_to_write: dict[str, Any] = {"cost_price_rmb": final_price}
        if qty_updated:
            fields_to_write["quoted_qty"] = final_stock

        warnings: list[str] = []
        if inc_names:
            warnings.append(f"{inc_names}未完成核验，已基于成功查询到的平台选优")

        vinfo = vendor_map.get(plat_label) or {}
        if vinfo.get("vendor_id"):
            fields_to_write["vendor_id"] = vinfo["vendor_id"]
        else:
            warnings.append(f"供应商表未找到「{plat_label}」，供应商列未写入")

        tier_txt = f"{best['tier']['qty_label']}:{best['tier']['price_label']}"
        dc = best["dc"]
        if model_diff:
            fields_to_write["quoted_mpn"] = matched_mpn
            auto_line = (
                f"{AUTO_REMARK_PREFIX}实时现货优选·实际型号 {matched_mpn}（与原型号 {query_mpn} 不一致，请核对后缀/参数差异！）"
                f"｜{plat_label}｜单价¥{final_price}｜库存{final_stock}｜阶梯 {tier_txt}｜DC {dc}"
            )
        else:
            if not str(o.get("quoted_mpn") or "").strip():
                fields_to_write["quoted_mpn"] = matched_mpn
            auto_line = (
                f"{AUTO_REMARK_PREFIX}实时现货优选·{plat_label}精确匹配｜单价¥{final_price}"
                f"｜库存{final_stock}｜阶梯 {tier_txt}｜DC {dc}"
            )

        if qty_updated:
            auto_line += f"｜报价数量已按库存下调({orig_quoted_qty}→{final_stock})"

        fields_to_write["remark"] = merge_auto_remark(o.get("remark"), auto_line)

        try:
            ok, msg = update_offer(oid, fields_to_write)
        except Exception as e:
            ok, msg = False, str(e)

        base_item["pass1_brief"] = _round_brief(best)
        base_item["matched_mpn"] = matched_mpn
        if not ok:
            base_item["message"] = f"数据库写入失败：{msg}"
            _push(base_item)
            continue

        base_item.update({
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
            "unit_price": final_price,
            "quoted_mpn_new": fields_to_write.get("quoted_mpn", ""),
            "remark_new": fields_to_write["remark"],
            "link": best["link"],
            "warnings": warnings,
            "message": (f"报价数量已按库存下调 {orig_quoted_qty} → {final_stock}" if qty_updated else f"库存充足，报价数量 {orig_quoted_qty} 保持不变") + ("；" + "；".join(warnings) if warnings else ""),
        })
        _push(base_item)

    ok_cnt = sum(1 for r in results_out if r.get("ok"))
    return {"success": True, "applied_count": ok_cnt, "total": len(results_out), "results": results_out, "query_s": query_s}
