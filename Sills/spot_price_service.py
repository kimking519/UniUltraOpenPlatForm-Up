"""报价订单「最优现货价格」服务层（三平台国内现货优选与字段回写）。

规则与邮件详情 AI 分析中的现货推荐口径一致：
1. 查询立创(lcsc) / 云汉(ickey) / 圣禾堂(bomman) 国内现货、库存与阶梯价（复用 utils.price_engine.query_three_platforms）；
2. 选优排序：精确型号匹配优先于包含匹配 -> 需求数量对应阶梯单价低优先 -> 库存数量大优先；
3. 回写字段：
   - 最优现货供应商（平台名映射 uni_vendor.vendor_id） -> vendor_id（供应商）；
   - 现货库存数量 -> quoted_qty（报价数量）；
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


def _fetch_platform_map(mpns: list[str], force_refresh: bool = True) -> dict[str, dict[str, Any]]:
    from utils.price_engine import query_three_platforms
    out_map: dict[str, dict[str, Any]] = {}
    if not mpns:
        return out_map
    fetched = query_three_platforms(mpns, max(1, min(5, len(mpns))), force_refresh)
    for res in fetched or []:
        k = str(res.get("mpn") or "").strip().upper()
        if k:
            out_map[k] = res
    return out_map


def _round_brief(best: Optional[dict[str, Any]]) -> str:
    if not best:
        return "无有效现货"
    return f"{best['platform_label']} ¥{best['tier']['p_num']:.4g} / 库存{best['stock']}"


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


def verify_platforms_two_pass(mpns: list[str], req_qty_map: Optional[dict[str, Any]] = None) -> list[dict[str, Any]]:
    """供邮件 AI 分析使用：两轮实时抓取（均强制不走缓存），返回第2轮明细并附每行两轮核验结论 verify。"""
    import time

    cleaned: list[str] = []
    seen = set()
    for raw in (mpns or []):
        m = str(raw or "").strip()
        if m and m.upper() not in seen:
            seen.add(m.upper())
            cleaned.append(m)
        if len(cleaned) >= 5:
            break
    if not cleaned:
        return []

    qty_map = {}
    for k, v in (req_qty_map or {}).items():
        try:
            qty_map[str(k).strip().upper()] = int(v or 0)
        except (TypeError, ValueError):
            qty_map[str(k).strip().upper()] = 0

    pass1_map = _fetch_platform_map(cleaned, force_refresh=True)
    time.sleep(1.5)
    pass2_map = _fetch_platform_map(cleaned, force_refresh=True)

    items: list[dict[str, Any]] = []
    for m in cleaned:
        key = m.upper()
        r1 = pass1_map.get(key)
        r2 = pass2_map.get(key) or r1
        row = dict(r2) if isinstance(r2, dict) else {"mpn": m}
        row["mpn"] = row.get("mpn") or m

        b1 = select_best_spot(r1, qty_map.get(key, 0)) if r1 else None
        b2 = select_best_spot(r2, qty_map.get(key, 0)) if r2 else None
        passed, reason, final_price, final_stock = _check_two_pass_consistency(b1, b2)

        verify = {
            "passed": passed,
            "reason": reason,
            "pass1_brief": _round_brief(b1),
            "pass2_brief": _round_brief(b2),
        }
        if passed and b1 and b2:
            verify.update({
                "platform_label": b2["platform_label"],
                "matched_mpn": b2["mpn"],
                "unit_price": final_price,
                "stock": final_stock,
                "s1": b1["stock"],
                "s2": b2["stock"],
                "p1": b1["tier"]["p_num"],
                "p2": b2["tier"]["p_num"],
                "tier_qty_label": b2["tier"]["qty_label"],
                "dc": b2["dc"],
                "link": b2["link"],
            })
        row["verify"] = verify
        items.append(row)
    return items


def apply_best_spot_to_offers(offer_ids: list[str], force_refresh: bool = False) -> dict[str, Any]:
    """两轮实时核验模式：第1轮初查 + 第2轮复核（均强制不走缓存），一致性校验通过才谨慎落库。

    安全门槛（任一不满足则完全不改原报价数据）：
    1. 两轮均查到有效国内现货；
    2. 两轮最优供应商平台一致、匹配现货型号一致；
    3. 两轮单价相对差异 <= 2%；
    4. 两轮库存相对波动 <= 20%。
    通过后取值：成本单价取两轮较高值（保守不虚增利润），报价数量取两轮较低库存（保守不超卖）。
    """
    import time

    clean_ids: list[str] = []
    seen = set()
    for x in (offer_ids or []):
        s = str(x or "").strip()
        if s and s not in seen:
            seen.add(s)
            clean_ids.append(s)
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
        return {"success": True, "applied_count": 0, "total": len(results_empty), "results": results_empty}

    try:
        pass1_map = _fetch_platform_map(mpns, force_refresh=True)
        time.sleep(1.5)
        pass2_map = _fetch_platform_map(mpns, force_refresh=True)
    except Exception as e:
        return {"success": False, "message": f"两轮现货查询异常：{e}", "results": []}

    results_out: list[dict[str, Any]] = []
    for o in offers:
        oid = o["offer_id"]
        query_mpn = offer_query_mpn.get(oid) or ""
        base_item: dict[str, Any] = {
            "offer_id": oid, "query_mpn": query_mpn,
            "pass1_brief": "", "pass2_brief": "", "ok": False, "applied": False,
        }
        if not query_mpn:
            base_item.update({"pass1_brief": "-", "pass2_brief": "-", "message": "该行未填写型号，无法查现货"})
            results_out.append(base_item)
            continue

        req_qty = _parse_int(o.get("quoted_qty")) or _parse_int(o.get("inquiry_qty"))
        res1 = pass1_map.get(query_mpn.upper())
        res2 = pass2_map.get(query_mpn.upper())
        best1 = select_best_spot(res1, req_qty) if res1 else None
        best2 = select_best_spot(res2, req_qty) if res2 else None
        base_item["pass1_brief"] = _round_brief(best1)
        base_item["pass2_brief"] = _round_brief(best2)
        base_item.pop("best1", None)

        passed, reason, final_price, final_stock = _check_two_pass_consistency(best1, best2)
        if not passed:
            extra_tip = "（或触发平台验证码）" if (not best1 or not best2) else ""
            base_item["message"] = f"{reason}{extra_tip}，已保护原数据未写入"
            results_out.append(base_item)
            continue

        final_price = round(max(p1, p2), 4)
        final_stock = min(s1, s2)
        matched_mpn = m1
        plat_label = plat1
        model_diff = matched_mpn.strip().upper() != query_mpn.strip().upper()

        fields_to_write: dict[str, Any] = {
            "cost_price_rmb": final_price,
            "quoted_qty": final_stock,
        }
        warnings: list[str] = []

        vinfo = vendor_map.get(plat_label) or {}
        if vinfo.get("vendor_id"):
            fields_to_write["vendor_id"] = vinfo["vendor_id"]
        else:
            warnings.append(f"供应商表未找到「{plat_label}」，供应商列未写入")

        tier_txt = f"{best2['tier']['qty_label']}:{best2['tier']['price_label']}"
        dc = best2["dc"]
        if model_diff:
            fields_to_write["quoted_mpn"] = matched_mpn
            auto_line = (
                f"{AUTO_REMARK_PREFIX}两轮核验一致·实际型号 {matched_mpn}（与原型号 {query_mpn} 不一致，请核对后缀/参数差异！）"
                f"｜{plat_label}｜成本取高¥{final_price}｜库存取低{final_stock}｜阶梯 {tier_txt}｜DC {dc}"
            )
        else:
            if not str(o.get("quoted_mpn") or "").strip():
                fields_to_write["quoted_mpn"] = matched_mpn
            auto_line = (
                f"{AUTO_REMARK_PREFIX}两轮核验一致·{plat_label}精确匹配｜成本取高¥{final_price}（{p1:.4g}/{p2:.4g}）"
                f"｜库存取低{final_stock}（{s1}/{s2}）｜阶梯 {tier_txt}｜DC {dc}"
            )

        if req_qty > 0 and final_stock < req_qty:
            auto_line += f"｜⚠库存少于原需求{req_qty}"
            warnings.append(f"现货库存 {final_stock} 少于原需求数量 {req_qty}")

        fields_to_write["remark"] = merge_auto_remark(o.get("remark"), auto_line)

        try:
            ok, msg = update_offer(oid, fields_to_write)
        except Exception as e:
            ok, msg = False, str(e)

        if not ok:
            base_item.update({"message": f"数据库写入失败：{msg}"})
            results_out.append(base_item)
            continue

        base_item.update({
            "ok": True,
            "applied": True,
            "matched_mpn": matched_mpn,
            "model_diff": model_diff,
            "platform_label": plat_label,
            "vendor_id": fields_to_write.get("vendor_id", ""),
            "vendor_name": vinfo.get("vendor_name") or plat_label,
            "stock": final_stock,
            "quoted_qty": final_stock,
            "unit_price": final_price,
            "quoted_mpn_new": fields_to_write.get("quoted_mpn", ""),
            "remark_new": fields_to_write["remark"],
            "link": best2["link"],
            "warnings": warnings,
            "message": warnings[0] if warnings else "两轮核验一致，已按保守值写入",
        })
        results_out.append(base_item)

    ok_cnt = sum(1 for r in results_out if r.get("ok"))
    return {"success": True, "applied_count": ok_cnt, "total": len(results_out), "results": results_out}
