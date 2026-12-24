"""跟单 8 项全局体检独立引擎（只读查库，绝不修改业务数据）。

供以下三处共用，保证口径完全一致：
1. 总控制台顶部「跟单 8 项全局体检 · 一键系统测试」功能区（/api/health-check/*）；
2. 跟单中心原全局体检接口与 MCP case_tracker_audit 全局体检（全局分支统一委托到这里）；
3. 跟单员 AI 员工定时体检（通过 MCP case_tracker_audit 间接调用）。

每项检查返回：
- 摘要信息（passed / count / category / rule_desc / how_to_fix）
- 具体异常记录列表（record_id / summary_fields / reason / fix / links），支持分页、关键词过滤与 CSV 导出。
"""

from __future__ import annotations

import calendar
import csv
import io
import time
import uuid
from collections import OrderedDict
from datetime import date, datetime, timedelta
from typing import Any, Callable, Optional
from urllib.parse import quote

from Sills.base import get_db_connection

MAX_RECORDS_PER_CHECK = 3000
_CACHE_MAX_SNAPSHOTS = 3

# run_id -> {"created_at": float, "report": dict, "records_map": dict[str, list[dict]]}
_SNAPSHOT_CACHE: "OrderedDict[str, dict[str, Any]]" = OrderedDict()


def _to_date(val: Any) -> Optional[date]:
    if val is None:
        return None
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, date):
        return val
    s = str(val).strip()[:10]
    try:
        return datetime.strptime(s, "%Y-%m-%d").date()
    except ValueError:
        return None


def _to_datetime(val: Any) -> Optional[datetime]:
    if val is None:
        return None
    if isinstance(val, datetime):
        return val
    s = str(val).strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(s[:19], fmt)
        except ValueError:
            continue
    return None


def _next_month_end(d: date) -> date:
    y, m = (d.year + 1, 1) if d.month == 12 else (d.year, d.month + 1)
    return date(y, m, calendar.monthrange(y, m)[1])


def _s(val: Any) -> str:
    return "" if val is None else str(val).strip()


def _f(val: Any) -> float:
    try:
        return float(val or 0)
    except (TypeError, ValueError):
        return 0.0


def _num_str(val: Any, decimals: int = 2) -> str:
    n = _f(val)
    if n == int(n):
        return f"{int(n):,}"
    return f"{n:,.{decimals}f}"


def _quote_url(base: str, param: str, value: str) -> str:
    v = _s(value)
    if not v:
        return base
    return f"{base}?{param}={quote(v, safe='')}"


def _rec(
    record_id: Any,
    title: str,
    fields: list[dict[str, Any]],
    reason: str,
    fix: str,
    links: list[dict[str, str]],
    search_extra: str = "",
) -> dict[str, Any]:
    parts = [record_id, title, search_extra]
    for f in fields:
        parts.append(str(f.get("label", "")))
        parts.append(str(f.get("value", "")))
    return {
        "record_id": _s(record_id),
        "title": _s(title),
        "fields": fields,
        "reason": reason,
        "fix": fix,
        "links": links,
        "search_text": " ".join(p for p in parts if p).lower(),
    }


def _fld(label: str, value: Any, missing: bool = False) -> dict[str, Any]:
    v = _s(value)
    return {"label": label, "value": v, "missing": missing or not v}


# ==================== 8 项检查构建函数 ====================


def _build_c1_untransferred(cur, today: date, cfg: Optional[dict[str, Any]] = None) -> list[dict[str, Any]]:
    cur.execute(
        """
        SELECT o.offer_id, o.offer_date, o.status, o.is_transferred, o.cli_id, c.cli_name,
               COALESCE(NULLIF(o.quoted_mpn, ''), o.inquiry_mpn, '') AS mpn,
               o.quoted_qty, o.offer_price_rmb, o.created_at
        FROM uni_offer o
        LEFT JOIN uni_cli c ON c.cli_id = o.cli_id
        WHERE COALESCE(o.status, '询价中') = '询价中'
        ORDER BY o.created_at DESC
        LIMIT ?
        """,
        (MAX_RECORDS_PER_CHECK + 1,),
    )
    rows = cur.fetchall()
    records = []
    for r in rows[:MAX_RECORDS_PER_CHECK]:
        offer_id = _s(r["offer_id"])
        mpn = _s(r["mpn"]) or "(未填型号)"
        status = _s(r["status"]) or "询价中"
        cdt = _to_datetime(r["created_at"])
        days = (datetime.now() - cdt).days if cdt else 0
        created_str = cdt.strftime("%Y-%m-%d") if cdt else _s(r["offer_date"])
        cli_id = _s(r["cli_id"])
        fields = [
            _fld("报价编号", offer_id),
            _fld("报价日期", _s(r["offer_date"]) or created_str),
            _fld("客户", r["cli_name"] or cli_id or "未绑定客户", missing=not (r["cli_name"] or cli_id)),
            _fld("型号", mpn),
            _fld("报价(RMB)", _num_str(r["offer_price_rmb"]) if r["offer_price_rmb"] is not None else "-"),
            _fld("报价状态(status)", status),
            _fld("是否已转订单", _s(r["is_transferred"]) or "未转"),
        ]
        reason = f"这条报价在报价表中的报价状态（status）仍是「{status}」（录入/报价日期 {created_str}，{days} 天前），属于尚未正式完成报价的状态。"
        fix_parts = []
        if not cli_id:
            fix_parts.append(f"① 先补客户：该记录未绑定客户编号（cli_id），去报价管理编辑 {offer_id} 补上客户；")
        fix_parts.append(
            "按实际业务处理报价状态（status）：① 价格已经报给客户了 → 去报价管理列表直接点击该行的状态徽标（或在编辑里）改成「已报价」；"
            "② 没货源/停产无货 → 改成「缺货」；③ 还没找好价格 → 先核成本定价，确认报价后改为「已报价」。"
        )
        records.append(_rec(
            offer_id,
            mpn,
            fields,
            reason,
            " ".join(fix_parts),
            [
                {"label": "去报价改状态", "url": _quote_url("/offer", "search", offer_id), "primary": True},
            ],
        ))
    return records


def _build_c2_transferred_no_order(cur, today: date, cfg: Optional[dict[str, Any]] = None) -> list[dict[str, Any]]:
    cur.execute(
        """
        SELECT o.offer_id, o.offer_date, o.cli_id, c.cli_name, o.manager_id,
               COALESCE(NULLIF(o.quoted_mpn, ''), o.inquiry_mpn, '') AS mpn, o.created_at
        FROM uni_offer o
        LEFT JOIN uni_cli c ON c.cli_id = o.cli_id
        WHERE o.offer_id LIKE ?
          AND COALESCE(o.is_transferred, '未转') = '已转'
          AND NOT EXISTS (SELECT 1 FROM uni_order ord WHERE ord.offer_id = o.offer_id)
        ORDER BY o.created_at DESC
        LIMIT ?
        """,
        ("O%", MAX_RECORDS_PER_CHECK + 1),
    )
    rows = cur.fetchall()
    records = []
    for r in rows[:MAX_RECORDS_PER_CHECK]:
        offer_id = _s(r["offer_id"])
        mpn = _s(r["mpn"]) or "(未填型号)"
        cli_label = r["cli_name"] or r["cli_id"] or "-"
        mgr_id = _s(r["manager_id"])
        fields = [
            _fld("报价编号", offer_id),
            _fld("型号", mpn),
            _fld("客户", cli_label),
            _fld("报价日期", r["offer_date"] or (str(r["created_at"])[:10] if r["created_at"] else "")),
            _fld("报价标记", "已转"),
            _fld("管理器ID", mgr_id or "未填写"),
        ]
        reason = f"系统内报价 {offer_id}（O 开头）已被标记为「已转」，但销售订单表（uni_order）中找不到任何 order.offer_id = '{offer_id}' 的关联订单。"
        fix = (
            f"① 点击「去报价核对」打开该报价（编号 {offer_id}），核对客户、备注和是否确实成交；"
            f"② 若只是误把状态点成了「已转」（如备注只写已报价）→ 在报价列表把「是否已转」改回「未转」，不需要补建订单；"
            f"③ 若确实已成交且走的是在线转单流程 → 去「销售订单」核对对应订单并把关联报价(offer_id)填为 {offer_id}。"
            f"注意：回填前确认不会触发按当前汇率重算 KRW，若涉及历史特殊价请优先核实金额。"
        )
        records.append(_rec(
            offer_id,
            mpn,
            fields,
            reason,
            fix,
            [
                {"label": "去报价核对", "url": _quote_url("/offer", "search", offer_id), "primary": True},
                {"label": "去查订单", "url": _quote_url("/order", "search", mpn if mpn != "(未填型号)" else "")},
            ],
        ))
    return records


def _build_c3_order_no_buy(cur, today: date, cfg: Optional[dict[str, Any]] = None) -> list[dict[str, Any]]:
    cur.execute(
        """
        SELECT ord.order_id, ord.order_no, ord.order_date, ord.offer_id, ord.inquiry_mpn,
               ord.cli_id, c.cli_name
        FROM uni_order ord
        LEFT JOIN uni_cli c ON c.cli_id = ord.cli_id
        WHERE COALESCE(ord.is_finished, 0) = 0
          AND NOT EXISTS (SELECT 1 FROM uni_buy b WHERE b.order_id = ord.order_id)
        ORDER BY ord.order_date DESC
        LIMIT ?
        """,
        (MAX_RECORDS_PER_CHECK + 1,),
    )
    rows = cur.fetchall()
    records = []
    for r in rows[:MAX_RECORDS_PER_CHECK]:
        order_id = _s(r["order_id"])
        order_no = _s(r["order_no"]) or order_id
        mpn = _s(r["inquiry_mpn"]) or "-"
        fields = [
            _fld("订单ID", order_id),
            _fld("订单号", order_no),
            _fld("型号", mpn),
            _fld("客户", r["cli_name"] or r["cli_id"] or "-"),
            _fld("下单日期", r["order_date"]),
            _fld("关联报价", r["offer_id"] or "未关联"),
        ]
        reason = f"订单 {order_no} 尚未完结（is_finished=0），但采购表（uni_buy）里没有任何 order_id = '{order_id}' 的采购单。"
        fix = (
            f"① 若需要向供应商采购 → 点击「去订单处理」找到该订单执行「转采购」，或去采购管理新增采购单并把关联订单选为 {order_no}；"
            f"② 若使用自有库存/现货直发（本来就不需要采购）→ 属于正常业务模式，此项仅作提示，可忽略并正常推进完结。"
        )
        records.append(_rec(
            order_id,
            mpn,
            fields,
            reason,
            fix,
            [
                {"label": "去订单处理", "url": _quote_url("/order", "search", order_id), "primary": True},
                {"label": "去建采购", "url": _quote_url("/buy", "order_id", order_id)},
            ],
        ))
    return records


def _build_c4_income_unmatched(cur, today: date, cfg: Optional[dict[str, Any]] = None) -> list[dict[str, Any]]:
    cur.execute(
        """
        SELECT bt.transaction_id, bt.transaction_time, bt.transaction_no, bt.payer_name,
               bt.currency, bt.transaction_amount, bt.remark_text, bt.transaction_detail
        FROM uni_bank_transaction bt
        WHERE bt.transaction_type = '收入'
          AND (bt.transaction_amount - COALESCE((
              SELECT SUM(bl.allocation_amount) FROM uni_bank_ledger bl
              WHERE bl.transaction_id = bt.transaction_id
          ), 0)) > 0.01
        ORDER BY bt.transaction_time DESC
        LIMIT ?
        """,
        (MAX_RECORDS_PER_CHECK + 1,),
    )
    rows = cur.fetchall()
    ids = [r["transaction_id"] for r in rows]
    alloc_map: dict[Any, float] = {}
    if ids:
        placeholders = ",".join(["?"] * len(ids))
        cur.execute(
            f"SELECT transaction_id, COALESCE(SUM(allocation_amount), 0) AS alloc FROM uni_bank_ledger WHERE transaction_id IN ({placeholders}) GROUP BY transaction_id",
            tuple(ids),
        )
        for a in cur.fetchall():
            alloc_map[a["transaction_id"]] = _f(a["alloc"])

    records = []
    for r in rows[:MAX_RECORDS_PER_CHECK]:
        tid = r["transaction_id"]
        amt = _f(r["transaction_amount"])
        allocated = alloc_map.get(tid, 0.0)
        diff = amt - allocated
        cur_code = _s(r["currency"]) or "RMB"
        payer = _s(r["payer_name"]) or "(未填付款方)"
        ttime = str(r["transaction_time"] or "")[:16]
        remark = _s(r["remark_text"]) or _s(r["transaction_detail"])
        fields = [
            _fld("流水ID", tid),
            _fld("交易时间", ttime),
            _fld("付款方", payer),
            _fld("交易金额", f"{cur_code} {_num_str(amt)}"),
            _fld("已匹配台账", f"{cur_code} {_num_str(allocated)}"),
            _fld("未匹配差额", f"{cur_code} {_num_str(diff)}"),
        ]
        reason = f"这笔收入 {cur_code} {_num_str(amt)} 中，只有 {cur_code} {_num_str(allocated)} 分摊到了台账，剩余 {cur_code} {_num_str(diff)} 没有对应到客户订单。"
        fix = (
            f"① 点击「去银行流水处理」打开银行流水页（可搜索付款方「{payer}」或流水号 {r['transaction_no'] or tid} 定位）；"
            f"② 点击该流水的「匹配/分摊」，选择客户对应的订单管理器（PI/合同）并填入分摊金额保存；"
            f"③ 如果差额是手续费少付或分笔付款的尾款，先与客户对账确认尾款是否后续补付，再决定是否部分核销。"
        )
        records.append(_rec(
            tid,
            payer,
            fields,
            reason,
            fix,
            [{"label": "去银行流水处理", "url": "/bank", "primary": True}],
            search_extra=f"{r['transaction_no']} {remark}",
        ))
    return records


def _build_c5_buy_unshipped(cur, today: date, cfg: Optional[dict[str, Any]] = None) -> list[dict[str, Any]]:
    cur.execute(
        """
        SELECT b.buy_id, b.buy_date, b.order_id, b.vendor_id, v.vendor_name,
               b.buy_mpn, b.buy_qty, b.is_source_confirmed, b.is_ordered, b.is_instock, b.is_shipped,
               ord.order_no
        FROM uni_buy b
        LEFT JOIN uni_order ord ON ord.order_id = b.order_id
        LEFT JOIN uni_vendor v ON v.vendor_id = b.vendor_id
        WHERE COALESCE(b.is_shipped, 0) = 0
        ORDER BY b.buy_date DESC
        LIMIT ?
        """,
        (MAX_RECORDS_PER_CHECK + 1,),
    )
    rows = cur.fetchall()
    records = []
    for r in rows[:MAX_RECORDS_PER_CHECK]:
        buy_id = _s(r["buy_id"])
        bdate = _to_date(r["buy_date"])
        days = (today - bdate).days if bdate else 0
        confirmed = bool(r["is_source_confirmed"])
        ordered = bool(r["is_ordered"])
        instock = bool(r["is_instock"])
        if not confirmed:
            stage_txt = "第1步：货源未确认"
            next_tip = f"先与供应商确认货源、价格和批号后勾选「货源确认」"
        elif not ordered:
            stage_txt = "第2步：未标记已订购"
            next_tip = "确认已向供应商下单后勾选「已订购」"
        elif not instock:
            stage_txt = "第3步：已订购未入库"
            next_tip = f"货物已到仓库验收后勾选「已入库」，再到货前可催供应商交货"
        else:
            stage_txt = "第4步：已入库未发货"
            next_tip = "打包交给物流发出后勾选「已发货」"
        order_no = _s(r["order_no"]) or _s(r["order_id"]) or "未关联订单"
        fields = [
            _fld("采购单号", buy_id),
            _fld("关联订单", order_no),
            _fld("型号", r["buy_mpn"] or "-"),
            _fld("供应商", r["vendor_name"] or r["vendor_id"] or "-"),
            _fld("采购数量", _num_str(r["buy_qty"])),
            _fld("当前卡点", stage_txt),
        ]
        reason = f"采购单 {buy_id} 目前停在「{stage_txt}」（is_shipped=0），距采购下单日期已过去约 {days} 天。"
        fix = (
            f"① 点击「去采购处理」直达该采购单，{next_tip}，把系统状态推进到与实物进度一致；"
            f"② 若实物其实早已发货只是漏改状态 → 直接补勾「已发货」；"
            f"③ 若供应商确实还没交货 → 属于正常在途跟进，联系供应商催货即可，不要虚报节点。"
        )
        records.append(_rec(
            buy_id,
            _s(r["buy_mpn"]) or buy_id,
            fields,
            reason,
            fix,
            [{"label": "去采购处理", "url": _quote_url("/buy", "search", buy_id), "primary": True}],
        ))
    return records


def _build_c6_cli_missing(cur, today: date, cfg: Optional[dict[str, Any]] = None) -> list[dict[str, Any]]:
    cur.execute(
        """
        SELECT cli_id, cli_name, cli_full_name, email, region
        FROM uni_cli
        WHERE COALESCE(TRIM(cli_full_name), '') = '' OR COALESCE(TRIM(email), '') = ''
        ORDER BY cli_id
        LIMIT ?
        """,
        (MAX_RECORDS_PER_CHECK + 1,),
    )
    rows = cur.fetchall()
    records = []
    for r in rows[:MAX_RECORDS_PER_CHECK]:
        cid = _s(r["cli_id"])
        missing = []
        if not _s(r["cli_full_name"]):
            missing.append("客户全称(cli_full_name)")
        if not _s(r["email"]):
            missing.append("联系邮箱(email)")
        fields = [
            _fld("客户编号", cid),
            _fld("客户简称", r["cli_name"]),
            _fld("公司全称", r["cli_full_name"], missing=not _s(r["cli_full_name"])),
            _fld("邮箱", r["email"], missing=not _s(r["email"])),
            _fld("国家/区域", r["region"]),
        ]
        reason = f"客户档案缺少关键字段：{'、'.join(missing)}。这会导致开 PI/CI 无正式抬头，或发报价/对账邮件时无法发送。"
        fix = (
            f"① 点击「去客户表修改」直达客户页（已按客户编号 {cid} 自动搜索）；"
            f"② 点击该客户的「编辑」，把缺失的{'、'.join(missing)}填写完整（全称用于单据抬头，邮箱用于收发报价单）；"
            f"③ 保存后重新运行系统测试，本项即可消除该条提醒。"
        )
        records.append(_rec(
            cid,
            r["cli_name"] or cid,
            fields,
            reason,
            fix,
            [{"label": "去客户表修改", "url": _quote_url("/cli", "search", cid), "primary": True}],
        ))
    return records


def _build_c7_shipment_due_close(cur, today: date, cfg: Optional[dict[str, Any]] = None) -> list[dict[str, Any]]:
    records = []
    today_str = today.strftime("%Y-%m-%d")

    cur.execute(
        """
        SELECT case_id, title, cli_name, order_no, stage, auto_close_after
        FROM uni_case
        WHERE COALESCE(status, '') NOT IN ('closed', 'archived')
          AND auto_close_after IS NOT NULL
          AND auto_close_after <= ?
        ORDER BY auto_close_after ASC
        LIMIT ?
        """,
        (today_str, MAX_RECORDS_PER_CHECK + 1),
    )
    for r in cur.fetchall()[:MAX_RECORDS_PER_CHECK]:
        cid = _s(r["case_id"])
        due_s = str(r["auto_close_after"] or "")[:10]
        fields = [
            _fld("来源类型", "跟单中心 Case"),
            _fld("Case编号", cid),
            _fld("关联订单", r["order_no"] or "-"),
            _fld("客户", r["cli_name"] or "-"),
            _fld("当前阶段", r["stage"] or "-"),
            _fld("观察截止日", due_s),
        ]
        reason = f"跟单约定的客户使用观察截止日（{due_s}，即发货后下月底）已经过了，但这条跟单仍未关闭归档。"
        fix = (
            f"① 先联系客户确认这批货使用是否正常；"
            f"② 若客户反馈质量问题 → 不要直接关单，去跟单中心（Case Center）为该客户建立 RMA 售后单跟进；"
            f"③ 若客户无异常 → 去跟单中心打开 {cid}，确认所有任务已验收、跟单确认与财务确认（三门禁）齐全后执行关闭归档。"
        )
        records.append(_rec(
            cid,
            _s(r["title"]) or cid,
            fields,
            reason,
            fix,
            [{"label": "去跟单中心处理", "url": "/case-center", "primary": True}],
        ))

    cur.execute(
        """
        SELECT o.order_id, o.order_no, o.inquiry_mpn, o.order_date, c.cli_name,
               MAX(b.buy_date) AS last_buy_date
        FROM uni_order o
        LEFT JOIN uni_cli c ON c.cli_id = o.cli_id
        JOIN uni_buy b ON b.order_id = o.order_id
        WHERE COALESCE(o.is_finished, 0) = 0
          AND NOT EXISTS (
              SELECT 1 FROM uni_buy b2 WHERE b2.order_id = o.order_id AND COALESCE(b2.is_shipped, 0) = 0
          )
        GROUP BY o.order_id, o.order_no, o.inquiry_mpn, o.order_date, c.cli_name
        LIMIT ?
        """,
        (MAX_RECORDS_PER_CHECK + 1,),
    )
    for r in cur.fetchall()[:MAX_RECORDS_PER_CHECK]:
        bd = _to_date(r["last_buy_date"])
        if not bd:
            continue
        deadline = _next_month_end(bd)
        if today <= deadline:
            continue
        oid = _s(r["order_id"])
        ono = _s(r["order_no"]) or oid
        fields = [
            _fld("来源类型", "销售订单"),
            _fld("订单号", ono),
            _fld("型号", r["inquiry_mpn"] or "-"),
            _fld("客户", r["cli_name"] or "-"),
            _fld("最近采购日期", bd.strftime("%Y-%m-%d")),
            _fld("观察期截止(次月底)", deadline.strftime("%Y-%m-%d")),
        ]
        reason = (
            f"订单 {ono} 的关联采购均已发货（按最近采购日期 {bd.strftime('%Y-%m-%d')} 推算，"
            f"客户使用观察期至 {deadline.strftime('%Y-%m-%d')} 已满），但订单仍是未完结状态（is_finished=0）。"
        )
        fix = (
            f"① 先确认客户收到货物后至下月底的使用情况是否无异常；"
            f"② 若有退货/质量反馈 → 转去处理 RMA 售后或把退货状态登记清楚；"
            f"③ 若确认使用无异常 → 点击「去订单完结」打开订单，核对无误后将订单状态改为「已完成(is_finished=1)」"
            f"（若已在跟单中心建单，同时在跟单中心归档对应 Case）。"
        )
        records.append(_rec(
            oid,
            _s(r["inquiry_mpn"]) or ono,
            fields,
            reason,
            fix,
            [{"label": "去订单完结", "url": _quote_url("/order", "search", oid), "primary": True}],
        ))
    return records[:MAX_RECORDS_PER_CHECK]


def _build_c8_rma_pending(cur, today: date, cfg: Optional[dict[str, Any]] = None) -> list[dict[str, Any]]:
    records = []
    cur.execute(
        """
        SELECT o.order_id, o.order_no, o.inquiry_mpn, o.order_date, o.return_status, c.cli_name
        FROM uni_order o
        LEFT JOIN uni_cli c ON c.cli_id = o.cli_id
        WHERE COALESCE(o.return_status, '正常') NOT IN ('正常', '', '无', '0', '已完成', '已完结')
        ORDER BY o.order_date DESC
        LIMIT ?
        """,
        (MAX_RECORDS_PER_CHECK + 1,),
    )
    for r in cur.fetchall()[:MAX_RECORDS_PER_CHECK]:
        oid = _s(r["order_id"])
        ono = _s(r["order_no"]) or oid
        rst = _s(r["return_status"]) or "未知"
        fields = [
            _fld("来源类型", "订单退货标记"),
            _fld("订单号", ono),
            _fld("型号", r["inquiry_mpn"] or "-"),
            _fld("客户", r["cli_name"] or "-"),
            _fld("退货状态", rst),
        ]
        reason = f"订单 {ono} 的退货状态（return_status）被标为「{rst}」，不属于正常/已完结状态，说明售后流程尚未闭环。"
        fix = (
            f"① 点击「去订单处理」搜索该订单，核对退货原因（{rst}）；"
            f"② 按 RMA 闭环推进：客户退回 → 我方/仓库收货确认 → 供应商换货或退款 → 财务核对退款流水（银行流水分摊核销）；"
            f"③ 全部处理完毕后，在订单编辑里把退货状态（return_status）改回「正常」（或「已完结」）。"
        )
        records.append(_rec(
            oid,
            _s(r["inquiry_mpn"]) or ono,
            fields,
            reason,
            fix,
            [{"label": "去订单处理", "url": _quote_url("/order", "search", oid), "primary": True}],
        ))

    cur.execute(
        """
        SELECT case_id, title, cli_name, order_no, stage, status
        FROM uni_case
        WHERE case_type = 'rma' AND COALESCE(status, '') NOT IN ('closed', 'archived')
        ORDER BY updated_at DESC
        LIMIT ?
        """,
        (MAX_RECORDS_PER_CHECK + 1,),
    )
    for r in cur.fetchall()[:MAX_RECORDS_PER_CHECK]:
        cid = _s(r["case_id"])
        fields = [
            _fld("来源类型", "RMA 售后 Case"),
            _fld("Case编号", cid),
            _fld("关联订单", r["order_no"] or "-"),
            _fld("客户", r["cli_name"] or "-"),
            _fld("当前阶段", r["stage"] or "-"),
        ]
        reason = f"跟单中心存在一条未关闭的 RMA 售后跟单（当前阶段 {r['stage'] or '-'}），尚未处理完结归档。"
        fix = (
            f"① 去跟单中心切换到「老单售后(RMA)」找到 {cid}；"
            f"② 检查供应商协商结果、退款银行流水是否已入账并由财务核验确认；"
            f"③ 确认客户退款/换货已完成且任务全部验收通过后，在跟单中心关闭归档此 RMA 单。"
        )
        records.append(_rec(
            cid,
            _s(r["title"]) or cid,
            fields,
            reason,
            fix,
            [{"label": "去跟单中心处理", "url": "/case-center", "primary": True}],
        ))
    return records[:MAX_RECORDS_PER_CHECK]


# ==================== 第一批新增 8 项检查构建函数 ====================


def _build_offer_price_zero(cur, today: date, cfg: Optional[dict[str, Any]] = None) -> list[dict[str, Any]]:
    cur.execute(
        """
        SELECT o.offer_id, o.offer_date, o.cli_id, c.cli_name, o.status,
               COALESCE(NULLIF(o.quoted_mpn, ''), o.inquiry_mpn, '') AS mpn,
               o.offer_price_rmb, o.cost_price_rmb
        FROM uni_offer o
        LEFT JOIN uni_cli c ON c.cli_id = o.cli_id
        WHERE COALESCE(o.offer_price_rmb, 0) <= 0
          AND COALESCE(o.price_kwr, 0) <= 0
          AND COALESCE(o.price_usd, 0) <= 0
          AND COALESCE(o.price_jpy, 0) <= 0
        ORDER BY o.created_at DESC
        LIMIT ?
        """,
        (MAX_RECORDS_PER_CHECK + 1,),
    )
    records = []
    for r in cur.fetchall()[:MAX_RECORDS_PER_CHECK]:
        oid = _s(r["offer_id"])
        price = _f(r["offer_price_rmb"])
        cost = _f(r["cost_price_rmb"])
        status = _s(r["status"]) or "询价中"
        fields = [
            _fld("报价编号", oid),
            _fld("型号", r["mpn"] or "-"),
            _fld("客户", r["cli_name"] or r["cli_id"] or "-"),
            _fld("报价日期", r["offer_date"]),
            _fld("报价RMB", _num_str(price), missing=price <= 0),
            _fld("报价状态", status),
        ]
        reason = f"报价 {oid} 的报价单价（offer_price_rmb）为 {price}（0 或未填写），报价单状态为「{status}」。"
        fix = (
            f"① 点击「去报价补价」按编号 {oid} 搜索打开该报价，点击 RMB 报价单价或编辑填入真实报价单价；"
            f"② 若补价后需要显示韩元价，请同步核对 KRW 列是否已正确生成（不要误改无关历史价）；"
            f"③ 若这是纯询价占位行暂不报价，可保持原状态并备注原因，本条作知情提醒。"
        )
        records.append(_rec(
            oid,
            _s(r["mpn"]) or oid,
            fields,
            reason,
            fix,
            [{"label": "去报价补价", "url": _quote_url("/offer", "search", oid), "primary": True}],
        ))
    return records


def _build_offer_cost_zero(cur, today: date, cfg: Optional[dict[str, Any]] = None) -> list[dict[str, Any]]:
    cur.execute(
        """
        SELECT o.offer_id, o.offer_date, o.cli_id, c.cli_name, o.status,
               COALESCE(NULLIF(o.quoted_mpn, ''), o.inquiry_mpn, '') AS mpn,
               o.offer_price_rmb, o.cost_price_rmb
        FROM uni_offer o
        LEFT JOIN uni_cli c ON c.cli_id = o.cli_id
        WHERE COALESCE(o.offer_price_rmb, 0) > 0 AND COALESCE(o.cost_price_rmb, 0) <= 0
        ORDER BY o.created_at DESC
        LIMIT ?
        """,
        (MAX_RECORDS_PER_CHECK + 1,),
    )
    records = []
    for r in cur.fetchall()[:MAX_RECORDS_PER_CHECK]:
        oid = _s(r["offer_id"])
        price = _f(r["offer_price_rmb"])
        fields = [
            _fld("报价编号", oid),
            _fld("型号", r["mpn"] or "-"),
            _fld("客户", r["cli_name"] or r["cli_id"] or "-"),
            _fld("报价RMB", _num_str(price)),
            _fld("成本RMB", _num_str(_f(r["cost_price_rmb"])), missing=True),
            _fld("报价状态", _s(r["status"]) or "-"),
        ]
        reason = f"报价 RMB 单价有值（{price}），但成本价（cost_price_rmb）为 0 或未填。系统算毛利时会把成本按 0 处理，算出 100% 虚高毛利，干扰利润判断。"
        fix = (
            f"① 点击「去补成本」找到 {oid} 编辑/行内填入真实采购成本价(RMB)；"
            f"② 改成本价时不要顺带覆盖已谈好的外币售价（如历史 KRW）；"
            f"③ 若确实是免成本样品/赠送单，在备注写明「样品/赠送无成本」，避免财务误判为真实高毛利。"
        )
        records.append(_rec(
            oid,
            _s(r["mpn"]) or oid,
            fields,
            reason,
            fix,
            [{"label": "去补成本", "url": _quote_url("/offer", "search", oid), "primary": True}],
        ))
    return records


def _build_offer_no_customer(cur, today: date, cfg: Optional[dict[str, Any]] = None) -> list[dict[str, Any]]:
    cur.execute(
        """
        SELECT o.offer_id, o.offer_date, o.quote_id, o.cli_id, o.status,
               COALESCE(NULLIF(o.quoted_mpn, ''), o.inquiry_mpn, '') AS mpn,
               o.offer_price_rmb
        FROM uni_offer o
        LEFT JOIN uni_quote q ON q.quote_id = o.quote_id
        WHERE COALESCE(o.cli_id, q.cli_id) IS NULL
        ORDER BY o.created_at DESC
        LIMIT ?
        """,
        (MAX_RECORDS_PER_CHECK + 1,),
    )
    records = []
    for r in cur.fetchall()[:MAX_RECORDS_PER_CHECK]:
        oid = _s(r["offer_id"])
        qid = _s(r["quote_id"])
        fields = [
            _fld("报价编号", oid),
            _fld("型号", r["mpn"] or "-"),
            _fld("报价日期", r["offer_date"]),
            _fld("报价RMB", _num_str(r["offer_price_rmb"]) if r["offer_price_rmb"] is not None else "-"),
            _fld("关联询价单", qid or "无"),
            _fld("客户(cli_id)", "", missing=True),
        ]
        reason = f"报价 {oid} 自身未填客户（cli_id 为空），其关联询价单（{qid or '无'}）也没有客户编号。后续点「转订单」会因「无法确定客户 ID」失败。"
        fix = (
            f"① 点击「去绑定客户」打开报价 {oid}；"
            f"② 点击编辑，在客户下拉框选择该报价对应的真实客户保存（若未录过该客户，先去客户表建档）；"
            f"③ 补好客户后本条异常自动消除，也可正常转订单。"
        )
        records.append(_rec(
            oid,
            _s(r["mpn"]) or oid,
            fields,
            reason,
            fix,
            [{"label": "去绑定客户", "url": _quote_url("/offer", "search", oid), "primary": True}],
        ))
    return records


def _build_offer_krw_zero(cur, today: date, cfg: Optional[dict[str, Any]] = None) -> list[dict[str, Any]]:
    cur.execute(
        """
        SELECT o.offer_id, o.offer_date, o.cli_id, c.cli_name, o.status,
               COALESCE(NULLIF(o.quoted_mpn, ''), o.inquiry_mpn, '') AS mpn,
               o.offer_price_rmb, o.price_kwr
        FROM uni_offer o
        LEFT JOIN uni_cli c ON c.cli_id = o.cli_id
        WHERE COALESCE(o.price_kwr, 0) <= 0 AND COALESCE(o.offer_price_rmb, 0) > 0
        ORDER BY o.created_at DESC
        LIMIT ?
        """,
        (MAX_RECORDS_PER_CHECK + 1,),
    )
    records = []
    for r in cur.fetchall()[:MAX_RECORDS_PER_CHECK]:
        oid = _s(r["offer_id"])
        price_rmb = _f(r["offer_price_rmb"])
        fields = [
            _fld("报价编号", oid),
            _fld("型号", r["mpn"] or "-"),
            _fld("客户", r["cli_name"] or r["cli_id"] or "-"),
            _fld("报价RMB", _num_str(price_rmb)),
            _fld("报价KRW", _num_str(r["price_kwr"]), missing=True),
            _fld("报价日期", r["offer_date"]),
        ]
        reason = f"报价 RMB 为 {price_rmb}，但韩元报价（price_kwr）为 0 或为空。若直接生成韩文报价单，对应行可能显示 0 韩元。"
        fix = (
            f"① 若这是要发韩文报价的新单 → 点「去补KRW」打开 {oid}，手动填入核好的韩元单价保存；"
            f"② 若这是历史老报价、当时未使用韩元报价或 KRW 有特殊约定 → 不要为了清零而按今日汇率强刷历史价，可在备注注明原因后忽略本提醒。"
        )
        records.append(_rec(
            oid,
            _s(r["mpn"]) or oid,
            fields,
            reason,
            fix,
            [{"label": "去补KRW", "url": _quote_url("/offer", "search", oid), "primary": True}],
        ))
    return records


def _build_buy_no_vendor(cur, today: date, cfg: Optional[dict[str, Any]] = None) -> list[dict[str, Any]]:
    cur.execute(
        """
        SELECT b.buy_id, b.buy_date, b.order_id, b.buy_mpn, b.buy_qty, b.vendor_id,
               v.vendor_name, ord.order_no
        FROM uni_buy b
        LEFT JOIN uni_order ord ON ord.order_id = b.order_id
        LEFT JOIN uni_vendor v ON v.vendor_id = b.vendor_id
        WHERE COALESCE(TRIM(b.vendor_id), '') = '' OR v.vendor_id IS NULL
        ORDER BY b.buy_date DESC
        LIMIT ?
        """,
        (MAX_RECORDS_PER_CHECK + 1,),
    )
    records = []
    for r in cur.fetchall()[:MAX_RECORDS_PER_CHECK]:
        bid = _s(r["buy_id"])
        vid = _s(r["vendor_id"])
        fields = [
            _fld("采购单号", bid),
            _fld("型号", r["buy_mpn"] or "-"),
            _fld("关联订单", r["order_no"] or r["order_id"] or "-"),
            _fld("采购数量", _num_str(r["buy_qty"])),
            _fld("供应商", vid if vid else "", missing=not vid or not r["vendor_name"]),
            _fld("采购日期", r["buy_date"]),
        ]
        reason = (
            f"采购单 {bid} 未填供应商编号（vendor_id 为空）。"
            if not vid else
            f"采购单 {bid} 填的供应商编号（{vid}）在供应商表 uni_vendor 中不存在。"
        )
        fix = (
            f"① 点击「去补供应商」打开采购页（按单号 {bid} 搜索），编辑该采购单选择对应的供应商保存（如立创 V003 / 云汉 V002 / 圣禾堂 V004 或实际供货商）；"
            f"② 如果是历史线下已结清采购单不想逐条补，可保持现状，本项仅作供应商台账完整性提醒。"
        )
        records.append(_rec(
            bid,
            _s(r["buy_mpn"]) or bid,
            fields,
            reason,
            fix,
            [{"label": "去补供应商", "url": _quote_url("/buy", "search", bid), "primary": True}],
        ))
    return records


def _build_order_loss(cur, today: date, cfg: Optional[dict[str, Any]] = None) -> list[dict[str, Any]]:
    cur.execute(
        """
        SELECT o.order_id, o.order_no, o.order_date, o.inquiry_mpn, o.price_rmb,
               o.cost_price_rmb, o.is_finished, c.cli_name
        FROM uni_order o
        LEFT JOIN uni_cli c ON c.cli_id = o.cli_id
        WHERE COALESCE(o.price_rmb, 0) > 0 AND COALESCE(o.cost_price_rmb, 0) > o.price_rmb
        ORDER BY o.order_date DESC
        LIMIT ?
        """,
        (MAX_RECORDS_PER_CHECK + 1,),
    )
    records = []
    for r in cur.fetchall()[:MAX_RECORDS_PER_CHECK]:
        oid = _s(r["order_id"])
        ono = _s(r["order_no"]) or oid
        price = _f(r["price_rmb"])
        cost = _f(r["cost_price_rmb"])
        loss = cost - price
        margin_pct = (price - cost) / price * 100.0 if price > 0 else 0
        fields = [
            _fld("订单号", ono),
            _fld("型号", r["inquiry_mpn"] or "-"),
            _fld("客户", r["cli_name"] or "-"),
            _fld("售价RMB", _num_str(price)),
            _fld("成本RMB", _num_str(cost)),
            _fld("单件亏损", f"-{_num_str(loss)}"),
            _fld("毛利率", f"{margin_pct:.2f}%"),
        ]
        reason = f"订单售价 RMB {_num_str(price)} 低于成本价 RMB {_num_str(cost)}，每卖 1 件账面亏 RMB {_num_str(loss)}（毛利率 {margin_pct:.2f}%）。"
        fix = (
            f"① 点击「去订单核对」搜索 {oid}，核对是成本价填高了还是销售单价填低了；"
            f"② 若只是改单价字段有误，单独修正那个字段即可，注意不要让系统顺带按新汇率把 KRW 售价重算掉；"
            f"③ 若确实是含税/运费口径差异或特批亏本清货单，核对属实后在备注写明原因即可知情保留。"
        )
        records.append(_rec(
            oid,
            _s(r["inquiry_mpn"]) or ono,
            fields,
            reason,
            fix,
            [{"label": "去订单核对", "url": _quote_url("/order", "search", oid), "primary": True}],
        ))
    return records


def _build_income_over_allocated(cur, today: date, cfg: Optional[dict[str, Any]] = None) -> list[dict[str, Any]]:
    cur.execute(
        """
        SELECT bt.transaction_id, bt.transaction_time, bt.transaction_no, bt.payer_name,
               bt.currency, bt.transaction_amount,
               (SELECT COALESCE(SUM(bl.allocation_amount), 0) FROM uni_bank_ledger bl
                WHERE bl.transaction_id = bt.transaction_id) AS alloc_sum
        FROM uni_bank_transaction bt
        WHERE bt.transaction_type = '收入'
          AND ((SELECT COALESCE(SUM(bl.allocation_amount), 0) FROM uni_bank_ledger bl
                WHERE bl.transaction_id = bt.transaction_id) - bt.transaction_amount) > 0.01
        ORDER BY bt.transaction_time DESC
        LIMIT ?
        """,
        (MAX_RECORDS_PER_CHECK + 1,),
    )
    records = []
    for r in cur.fetchall()[:MAX_RECORDS_PER_CHECK]:
        amt = _f(r["transaction_amount"])
        alloc = _f(r["alloc_sum"])
        over = alloc - amt
        cur_code = _s(r["currency"]) or "RMB"
        payer = _s(r["payer_name"]) or "(未填付款方)"
        fields = [
            _fld("流水ID", r["transaction_id"]),
            _fld("交易时间", str(r["transaction_time"] or "")[:16]),
            _fld("付款方", payer),
            _fld("流水到账", f"{cur_code} {_num_str(amt)}"),
            _fld("已分摊合计", f"{cur_code} {_num_str(alloc)}"),
            _fld("超额金额", f"{cur_code} {_num_str(over)}"),
        ]
        reason = f"这笔流水实际到账只有 {cur_code} {_num_str(amt)}，但台账分配合计达到了 {cur_code} {_num_str(alloc)}，超额多分配了 {cur_code} {_num_str(over)}。"
        fix = (
            f"① 去「银行流水」页按流水号 {r['transaction_no'] or r['transaction_id']} 或付款方「{payer}」找到此笔流水；"
            f"② 打开它的台账分摊记录，删掉重复分摊的那条台账记录（或把分摊金额改小），使「已分摊合计 ≤ 流水到账金额」；"
            f"③ 保存后核对被多挂订单的回款金额是否恢复正常。"
        )
        records.append(_rec(
            r["transaction_id"],
            payer,
            fields,
            reason,
            fix,
            [{"label": "去银行流水处理", "url": "/bank", "primary": True}],
        ))
    return records


CURRENCY_LABELS = {1: "USD 美元", 2: "KRW 韩元", 3: "JPY 日元", 4: "EUR 欧元"}


def _build_exchange_rate_stale(cur, today: date, cfg: Optional[dict[str, Any]] = None) -> list[dict[str, Any]]:
    cur.execute(
        "SELECT currency_code, MAX(record_date) AS max_date FROM uni_daily GROUP BY currency_code"
    )
    latest_map = {}
    for r in cur.fetchall():
        try:
            code = int(r["currency_code"])
        except (TypeError, ValueError):
            continue
        latest_map[code] = r["max_date"]

    records = []
    for code, label in CURRENCY_LABELS.items():
        raw_d = latest_map.get(code)
        last_date = _to_date(raw_d)
        gap = (today - last_date).days if last_date else 9999
        cur.execute(
            "SELECT exchange_rate, original_rate FROM uni_daily WHERE currency_code = ? ORDER BY record_date DESC LIMIT 1",
            (code,),
        )
        rate_row = cur.fetchone() or {}
        if last_date is not None and gap <= 3:
            continue
        fields = [
            _fld("币种", label),
            _fld("最新汇率日期", last_date.strftime("%Y-%m-%d") if last_date else "无记录", missing=not last_date or gap > 3),
            _fld("间隔天数", f"{gap} 天"),
            _fld("最新比例后汇率", _num_str(rate_row.get("exchange_rate"), 4)),
            _fld("原始汇率", _num_str(rate_row.get("original_rate"), 4)),
        ]
        reason = f"{label} 的基准汇率（uni_daily）最近一次记录日期为 {last_date.strftime('%Y-%m-%d') if last_date else '无'}，距今已 {gap} 天（超过 3 天阈值），报价换算可能还在用旧汇率。" if last_date else f"{label} 在汇率表 uni_daily 中没有任何汇率记录，外币换算会回退到默认兜底汇率。"
        fix = (
            f"① 点击「去更新汇率」打开汇率管理（/daily），点击「刷新最新汇率」或在列表手工录入 {label} 今天的汇率；"
            f"② 更新后汇率缓存会自动清除，新报价换算立即使用新汇率；"
            f"③ 注意：更新汇率只影响后续新报价换算，不会自动改动已保存的历史报价（这正是保护历史成交价的设计）。"
        )
        records.append(_rec(
            f"EXR-{code}",
            label,
            fields,
            reason,
            fix,
            [{"label": "去更新汇率", "url": "/daily", "primary": True}],
        ))
    return records


# ==================== 第二批补全 11 项检查构建函数 ====================


def _build_offer_loss(cur, today: date, cfg: Optional[dict[str, Any]] = None) -> list[dict[str, Any]]:
    cfg = cfg or {}
    days = int(cfg.get("quote_days", 90) or 0)
    sql = """
        SELECT o.offer_id, o.offer_date, c.cli_name, o.cli_id, o.status,
               COALESCE(NULLIF(o.quoted_mpn, ''), o.inquiry_mpn, '') AS mpn,
               o.offer_price_rmb, o.cost_price_rmb, o.created_at
        FROM uni_offer o
        LEFT JOIN uni_cli c ON c.cli_id = o.cli_id
        WHERE COALESCE(o.offer_price_rmb, 0) > 0 AND COALESCE(o.cost_price_rmb, 0) > o.offer_price_rmb
    """
    params: list[Any] = []
    if days > 0:
        sql += " AND o.created_at >= ?"
        params.append(datetime.now() - timedelta(days=days))
    sql += " ORDER BY o.created_at DESC LIMIT ?"
    params.append(MAX_RECORDS_PER_CHECK + 1)
    cur.execute(sql, tuple(params))
    scope_txt = f"近 {days} 天" if days > 0 else "全部历史"
    records = []
    for r in cur.fetchall()[:MAX_RECORDS_PER_CHECK]:
        oid = _s(r["offer_id"])
        price = _f(r["offer_price_rmb"])
        cost = _f(r["cost_price_rmb"])
        margin = (price - cost) / price * 100.0 if price > 0 else 0
        fields = [
            _fld("报价编号", oid),
            _fld("型号", r["mpn"] or "-"),
            _fld("客户", r["cli_name"] or r["cli_id"] or "-"),
            _fld("报价RMB", _num_str(price)),
            _fld("成本RMB", _num_str(cost)),
            _fld("毛利率", f"{margin:.2f}%"),
            _fld("报价状态", r["status"] or "-"),
        ]
        reason = f"{scope_txt}报价 {oid} 报价单价 RMB {_num_str(price)} 低于成本价 RMB {_num_str(cost)}（毛利率 {margin:.2f}%）。"
        fix = (
            f"① 点「去报价核对」打开 {oid}，确认是否成本价填错或报价单价漏改；"
            f"② 若只是录入错误，单独修正错误单价字段（注意检查 KRW 列是否需同步调整）；"
            f"③ 若为特批引流/清货价，备注说明原因后忽略即可。"
        )
        records.append(_rec(
            oid,
            _s(r["mpn"]) or oid,
            fields,
            reason,
            fix,
            [{"label": "去报价核对", "url": _quote_url("/offer", "search", oid), "primary": True}],
        ))
    return records


def _build_offer_low_margin(cur, today: date, cfg: Optional[dict[str, Any]] = None) -> list[dict[str, Any]]:
    cfg = cfg or {}
    pct = float(cfg.get("low_margin_pct", 5.0) or 5.0)
    days = int(cfg.get("quote_days", 90) or 0)
    sql = """
        SELECT o.offer_id, o.offer_date, c.cli_name, o.cli_id, o.status,
               COALESCE(NULLIF(o.quoted_mpn, ''), o.inquiry_mpn, '') AS mpn,
               o.offer_price_rmb, o.cost_price_rmb
        FROM uni_offer o
        LEFT JOIN uni_cli c ON c.cli_id = o.cli_id
        WHERE o.offer_price_rmb > 0 AND o.cost_price_rmb > 0 AND o.offer_price_rmb >= o.cost_price_rmb
          AND (o.offer_price_rmb - o.cost_price_rmb) / o.offer_price_rmb < ?
    """
    params: list[Any] = [pct / 100.0]
    if days > 0:
        sql += " AND o.created_at >= ?"
        params.append(datetime.now() - timedelta(days=days))
    sql += " ORDER BY o.created_at DESC LIMIT ?"
    params.append(MAX_RECORDS_PER_CHECK + 1)
    cur.execute(sql, tuple(params))
    scope_txt = f"近 {days} 天" if days > 0 else "全部历史"
    records = []
    for r in cur.fetchall()[:MAX_RECORDS_PER_CHECK]:
        oid = _s(r["offer_id"])
        price = _f(r["offer_price_rmb"])
        cost = _f(r["cost_price_rmb"])
        margin = (price - cost) / price * 100.0 if price > 0 else 0
        fields = [
            _fld("报价编号", oid),
            _fld("型号", r["mpn"] or "-"),
            _fld("客户", r["cli_name"] or r["cli_id"] or "-"),
            _fld("报价RMB", _num_str(price)),
            _fld("成本RMB", _num_str(cost)),
            _fld("毛利率", f"{margin:.2f}%"),
        ]
        reason = f"{scope_txt}报价 {oid} 毛利率为 {margin:.2f}%，低于设定的 {pct:g}% 预警阈值（不含亏本单，亏本单另列一项）。"
        fix = (
            f"① 点「去报价调价」查看 {oid}，确认是否还有加价空间或能否换更便宜的货源；"
            f"② 若认为该型号本身就是薄利多销的常规料，可点模块顶部调整「低毛利阈值%」或勾选「只看未通过」过滤管理，无需强行改价。"
        )
        records.append(_rec(
            oid,
            _s(r["mpn"]) or oid,
            fields,
            reason,
            fix,
            [{"label": "去报价调价", "url": _quote_url("/offer", "search", oid), "primary": True}],
        ))
    return records


def _build_order_low_margin(cur, today: date, cfg: Optional[dict[str, Any]] = None) -> list[dict[str, Any]]:
    cfg = cfg or {}
    pct = float(cfg.get("low_margin_pct", 5.0) or 5.0)
    cur.execute(
        """
        SELECT o.order_id, o.order_no, o.order_date, o.inquiry_mpn, o.price_rmb,
               o.cost_price_rmb, o.is_finished, c.cli_name
        FROM uni_order o
        LEFT JOIN uni_cli c ON c.cli_id = o.cli_id
        WHERE o.price_rmb > 0 AND o.cost_price_rmb > 0 AND o.price_rmb >= o.cost_price_rmb
          AND (o.price_rmb - o.cost_price_rmb) / o.price_rmb < ?
          AND COALESCE(o.is_finished, 0) = 0
        ORDER BY o.order_date DESC
        LIMIT ?
        """,
        (pct / 100.0, MAX_RECORDS_PER_CHECK + 1),
    )
    records = []
    for r in cur.fetchall()[:MAX_RECORDS_PER_CHECK]:
        oid = _s(r["order_id"])
        price = _f(r["price_rmb"])
        cost = _f(r["cost_price_rmb"])
        margin = (price - cost) / price * 100.0 if price > 0 else 0
        fields = [
            _fld("订单号", _s(r["order_no"]) or oid),
            _fld("型号", r["inquiry_mpn"] or "-"),
            _fld("客户", r["cli_name"] or "-"),
            _fld("售价RMB", _num_str(price)),
            _fld("成本RMB", _num_str(cost)),
            _fld("毛利率", f"{margin:.2f}%"),
        ]
        reason = f"未完结订单毛利率为 {margin:.2f}%，低于设定的 {pct:g}% 红线（薄利跟单中，注意控制杂费与汇率损耗）。"
        fix = (
            f"① 点「去订单查看」核对 {oid} 的成本与售价口径是否准确（是否含税、含运费）；"
            f"② 若口径无误属于薄利单，跟单中注意物流/结汇成本不要超支，也可调整顶部阈值过滤。"
        )
        records.append(_rec(
            oid,
            _s(r["inquiry_mpn"]) or oid,
            fields,
            reason,
            fix,
            [{"label": "去订单查看", "url": _quote_url("/order", "search", oid), "primary": True}],
        ))
    return records


def _build_cli_dup_contact(cur, today: date, cfg: Optional[dict[str, Any]] = None) -> list[dict[str, Any]]:
    records = []
    for field, label in (("email", "邮箱"), ("domain", "域名")):
        cur.execute(
            f"SELECT LOWER(TRIM({field})) AS k FROM uni_cli WHERE COALESCE(TRIM({field}), '') <> '' GROUP BY 1 HAVING COUNT(*) > 1 LIMIT 200"
        )
        keys = [_s(r["k"]) for r in cur.fetchall()]
        for k in keys:
            cur.execute(
                f"SELECT cli_id, cli_name, cli_full_name, {field} AS v FROM uni_cli WHERE LOWER(TRIM({field})) = ? ORDER BY cli_id",
                (k,),
            )
            members = cur.fetchall()
            member_ids = ", ".join(_s(m["cli_id"]) for m in members)
            member_desc = "；".join(f"{m['cli_id']}({_s(m['cli_name']) or '-'})" for m in members)
            fields = [
                _fld("重复类型", f"重复{label}"),
                _fld(f"相同{label}", k),
                _fld("涉及客户编号", member_ids),
                _fld("档案数量", len(members)),
            ]
            reason = f"有 {len(members)} 条客户档案共用同一个{label}「{k}」：{member_desc}。容易造成客户归属混淆、开发信发重或回款挂错客户。"
            fix = (
                f"① 点击「去客户表核对」按该{label}搜索出这几条客户（{member_ids}）；"
                f"② 若其实是同一家公司重复建档：把历史业务尽量归并到一个客户编号下，多余档案可清理；"
                f"③ 若确实是不同部门/不同主体共用一个公共邮箱（如采购部共用 info 邮箱）：属于合理共用，在客户备注里注明关系后忽略本提醒即可。"
            )
            records.append(_rec(
                f"{label}:{k}",
                member_desc,
                fields,
                reason,
                fix,
                [{"label": "去客户表核对", "url": _quote_url("/cli", "search", k), "primary": True}],
            ))
    return records


def _build_dup_order_offer(cur, today: date, cfg: Optional[dict[str, Any]] = None) -> list[dict[str, Any]]:
    cur.execute(
        """
        SELECT offer_id, COUNT(*) AS c FROM uni_order
        WHERE COALESCE(TRIM(offer_id), '') <> ''
        GROUP BY offer_id HAVING COUNT(*) > 1 ORDER BY c DESC LIMIT 200
        """
    )
    groups = cur.fetchall()
    records = []
    for g in groups:
        oid = _s(g["offer_id"])
        cur.execute("SELECT order_id, order_no, order_date, price_rmb, is_finished FROM uni_order WHERE offer_id = ? ORDER BY created_at", (oid,))
        ords = cur.fetchall()
        ids_txt = ", ".join(_s(o["order_id"]) for o in ords)
        fields = [
            _fld("报价编号", oid),
            _fld("重复订单数", len(ords)),
            _fld("关联订单ID列表", ids_txt),
        ]
        reason = f"报价 {oid} 在订单表中对应了 {len(ords)} 张销售订单（{ids_txt}），会导致销售额和利润被重复计算。"
        fix = (
            f"① 核对列出的订单（{ids_txt}）是不是重复转单产生的重复单；"
            f"② 保留真实执行的那一张（且优先保留有采购/回款记录的那张），其余多余订单确认无采购引用后去订单管理删除，或解除多余订单的 offer_id 关联。"
        )
        first_id = _s(ords[0]["order_id"]) if ords else ""
        records.append(_rec(
            oid,
            f"{len(ords)} 张订单共用同一报价",
            fields,
            reason,
            fix,
            [
                {"label": "去订单处理", "url": _quote_url("/order", "search", first_id), "primary": True},
                {"label": "查报价", "url": _quote_url("/offer", "search", oid)},
            ],
        ))
    return records


def _build_order_bad_offer_ref(cur, today: date, cfg: Optional[dict[str, Any]] = None) -> list[dict[str, Any]]:
    cur.execute(
        """
        SELECT o.order_id, o.order_no, o.order_date, o.offer_id, o.inquiry_mpn, c.cli_name
        FROM uni_order o
        LEFT JOIN uni_cli c ON c.cli_id = o.cli_id
        WHERE COALESCE(TRIM(o.offer_id), '') <> ''
          AND NOT EXISTS (SELECT 1 FROM uni_offer off WHERE off.offer_id = o.offer_id)
        ORDER BY o.created_at DESC LIMIT ?
        """,
        (MAX_RECORDS_PER_CHECK + 1,),
    )
    records = []
    for r in cur.fetchall()[:MAX_RECORDS_PER_CHECK]:
        oid = _s(r["order_id"])
        fields = [
            _fld("订单ID", oid),
            _fld("订单号", r["order_no"] or oid),
            _fld("失效报价编号", r["offer_id"], missing=True),
            _fld("型号", r["inquiry_mpn"] or "-"),
            _fld("客户", r["cli_name"] or "-"),
        ]
        reason = f"订单 {oid} 填写的关联报价编号「{r['offer_id']}」在报价表中不存在（报价可能已被删除）。"
        fix = f"去订单管理编辑该订单，把「关联报价(offer_id)」改为真实存在的报价编号，若无需关联则清空该字段，然后保存。"
        records.append(_rec(
            oid,
            _s(r["inquiry_mpn"]) or oid,
            fields,
            reason,
            fix,
            [{"label": "去订单修正", "url": _quote_url("/order", "search", oid), "primary": True}],
        ))
    return records


def _build_order_bad_cli_ref(cur, today: date, cfg: Optional[dict[str, Any]] = None) -> list[dict[str, Any]]:
    cur.execute(
        """
        SELECT o.order_id, o.order_no, o.order_date, o.cli_id, o.inquiry_mpn
        FROM uni_order o
        WHERE COALESCE(TRIM(o.cli_id), '') = ''
           OR NOT EXISTS (SELECT 1 FROM uni_cli c WHERE c.cli_id = o.cli_id)
        ORDER BY o.created_at DESC LIMIT ?
        """,
        (MAX_RECORDS_PER_CHECK + 1,),
    )
    records = []
    for r in cur.fetchall()[:MAX_RECORDS_PER_CHECK]:
        oid = _s(r["order_id"])
        cid = _s(r["cli_id"])
        fields = [
            _fld("订单ID", oid),
            _fld("订单号", r["order_no"] or oid),
            _fld("型号", r["inquiry_mpn"] or "-"),
            _fld("客户编号", cid or "未填写", missing=True),
        ]
        reason = f"订单 {oid} 的客户编号（cli_id）{'为空' if not cid else f'「{cid}」在客户表中不存在'}，无法正常归属客户。"
        fix = f"去订单管理编辑该订单，选择真实存在的客户；若客户档案被误删，先在客户表恢复/重建该客户档案。"
        records.append(_rec(
            oid,
            _s(r["inquiry_mpn"]) or oid,
            fields,
            reason,
            fix,
            [{"label": "去订单改客户", "url": _quote_url("/order", "search", oid), "primary": True}],
        ))
    return records


def _build_buy_bad_order_ref(cur, today: date, cfg: Optional[dict[str, Any]] = None) -> list[dict[str, Any]]:
    cur.execute(
        """
        SELECT b.buy_id, b.buy_date, b.order_id, b.buy_mpn, b.buy_qty
        FROM uni_buy b
        WHERE COALESCE(TRIM(b.order_id), '') = ''
           OR NOT EXISTS (SELECT 1 FROM uni_order o WHERE o.order_id = b.order_id)
        ORDER BY b.buy_date DESC LIMIT ?
        """,
        (MAX_RECORDS_PER_CHECK + 1,),
    )
    records = []
    for r in cur.fetchall()[:MAX_RECORDS_PER_CHECK]:
        bid = _s(r["buy_id"])
        oid = _s(r["order_id"])
        fields = [
            _fld("采购单号", bid),
            _fld("型号", r["buy_mpn"] or "-"),
            _fld("采购数量", _num_str(r["buy_qty"])),
            _fld("订单ID引用", oid or "未填写", missing=True),
            _fld("采购日期", r["buy_date"]),
        ]
        reason = f"采购单 {bid} 的关联订单（order_id）{'为空' if not oid else f'指向了不存在的订单「{oid}」'}，采购成本无法归属到销售订单。"
        fix = f"去采购管理编辑采购单 {bid}，在「关联订单」下拉框中选择对应的有效订单（或输入正确订单号），让成本与订单对应上。"
        records.append(_rec(
            bid,
            _s(r["buy_mpn"]) or bid,
            fields,
            reason,
            fix,
            [{"label": "去采购关联订单", "url": _quote_url("/buy", "search", bid), "primary": True}],
        ))
    return records


def _build_order_finished_no_buy(cur, today: date, cfg: Optional[dict[str, Any]] = None) -> list[dict[str, Any]]:
    cur.execute(
        """
        SELECT o.order_id, o.order_no, o.order_date, o.inquiry_mpn, c.cli_name
        FROM uni_order o
        LEFT JOIN uni_cli c ON c.cli_id = o.cli_id
        WHERE COALESCE(o.is_finished, 0) = 1
          AND NOT EXISTS (SELECT 1 FROM uni_buy b WHERE b.order_id = o.order_id)
        ORDER BY o.order_date DESC LIMIT ?
        """,
        (MAX_RECORDS_PER_CHECK + 1,),
    )
    records = []
    for r in cur.fetchall()[:MAX_RECORDS_PER_CHECK]:
        oid = _s(r["order_id"])
        fields = [
            _fld("订单ID", oid),
            _fld("订单号", r["order_no"] or oid),
            _fld("型号", r["inquiry_mpn"] or "-"),
            _fld("客户", r["cli_name"] or "-"),
            _fld("完结状态", "已完结"),
        ]
        reason = f"订单 {oid} 已标记完结（is_finished=1），但系统里没有对应的采购单（uni_buy）记录。"
        fix = "① 若该订单是自有库存现货直发、不需要外购 → 属正常流程，忽略即可；② 若实际有外购只是漏登记采购 → 去采购管理补录对应采购单。"
        records.append(_rec(
            oid,
            _s(r["inquiry_mpn"]) or oid,
            fields,
            reason,
            fix,
            [{"label": "去订单核对", "url": _quote_url("/order", "search", oid), "primary": True}],
        ))
    return records


def _build_manager_ledger_gap(cur, today: date, cfg: Optional[dict[str, Any]] = None) -> list[dict[str, Any]]:
    cur.execute(
        """
        SELECT m.manager_id, m.customer_order_no, m.order_date, m.is_finished,
               m.total_price_rmb, cl.cli_name,
               COALESCE((SELECT SUM(bl.allocation_amount) FROM uni_bank_ledger bl
                         WHERE bl.manager_id = m.manager_id), 0) AS paid_sum
        FROM uni_order_manager m
        LEFT JOIN uni_cli cl ON cl.cli_id = m.cli_id
        WHERE COALESCE(m.total_price_rmb, 0) > 0
          AND (m.total_price_rmb - COALESCE((
              SELECT SUM(bl.allocation_amount) FROM uni_bank_ledger bl
              WHERE bl.manager_id = m.manager_id
          ), 0)) > 0.01
        ORDER BY m.order_date DESC LIMIT ?
        """,
        (MAX_RECORDS_PER_CHECK + 1,),
    )
    records = []
    for r in cur.fetchall()[:MAX_RECORDS_PER_CHECK]:
        mid = _s(r["manager_id"])
        pono = _s(r["customer_order_no"]) or mid
        total = _f(r["total_price_rmb"])
        paid = _f(r["paid_sum"])
        gap = total - paid
        fields = [
            _fld("管理器ID", mid),
            _fld("客户PO/单号", pono),
            _fld("客户", r["cli_name"] or "-"),
            _fld("管理器汇总RMB", _num_str(total)),
            _fld("台账已分摊RMB", _num_str(paid)),
            _fld("差额RMB", _num_str(gap)),
            _fld("完结标记", "已完结" if r["is_finished"] else "未完结"),
        ]
        reason = f"客户订单管理器 {pono} 汇总金额为 RMB {_num_str(total)}，但银行台账分摊合计只有 RMB {_num_str(paid)}，尚有差额 RMB {_num_str(gap)} 未对账匹配。"
        fix = (
            f"① 点击「去客户订单核对」打开管理器 {pono} 查看关联订单与水单状态；"
            f"② 去银行流水检查该客户是否有一笔回款未做分摊，或差额是否属于运费/手续费/汇率尾差；"
            f"③ 注意管理器汇总取自关联报价口径，历史特殊价单若汇总本身有偏差，先核实实际应收金额，不要盲目按汇总数字补钱。"
        )
        records.append(_rec(
            mid,
            pono,
            fields,
            reason,
            fix,
            [
                {"label": "去客户订单核对", "url": _quote_url("/order_manager", "search", pono), "primary": True},
                {"label": "去银行流水", "url": "/bank"},
            ],
        ))
    return records


def _build_case_closed_gate_audit(cur, today: date, cfg: Optional[dict[str, Any]] = None) -> list[dict[str, Any]]:
    cur.execute(
        """
        SELECT case_id, title, cli_name, order_no, finance_confirmed, tracker_confirmed, updated_at
        FROM uni_case
        WHERE status = 'closed'
          AND (COALESCE(finance_confirmed, 0) = 0 OR COALESCE(tracker_confirmed, 0) = 0)
        ORDER BY updated_at DESC LIMIT ?
        """,
        (MAX_RECORDS_PER_CHECK + 1,),
    )
    records = []
    for r in cur.fetchall()[:MAX_RECORDS_PER_CHECK]:
        cid = _s(r["case_id"])
        missing = []
        if not r["tracker_confirmed"]:
            missing.append("跟单员 MCP 确认")
        if not r["finance_confirmed"]:
            missing.append("财务 MCP 确认")
        cur.execute(
            "SELECT title, content, created_at FROM uni_case_event WHERE case_id = ? AND event_type = 'closed' ORDER BY event_id DESC LIMIT 1",
            (cid,),
        )
        ev = cur.fetchone() or {}
        fields = [
            _fld("Case编号", cid),
            _fld("客户", r["cli_name"] or "-"),
            _fld("未满足门禁", "、".join(missing)),
            _fld("关闭时间", str(ev.get("created_at") or r["updated_at"] or "")[:16]),
            _fld("关闭说明", _s(ev.get("content"))[:60] or "-"),
        ]
        reason = f"该 Case 已通过「一键归档」强制关闭（未走完整三门禁：缺 {'、'.join(missing)}），属于管理员主动强归的知情留痕记录，非程序故障。"
        fix = "此条仅作审计复查参考，通常无需修改。点开「关闭说明」可回看当时填写的一键归档原因（如客户取消、线下完结等）。以后希望严格三门禁流转的订单，走正常验收关单即可。"
        records.append(_rec(
            cid,
            _s(r["title"]) or cid,
            fields,
            reason,
            fix,
            [{"label": "去跟单中心查看", "url": "/case-center", "primary": True}],
        ))
    return records


CHECK_GROUPS: list[dict[str, str]] = [
    {"key": "all", "label": "全部指标"},
    {"key": "quote", "label": "报价与客户资料"},
    {"key": "order_buy", "label": "订单与采购"},
    {"key": "finance", "label": "资金与汇率"},
    {"key": "delivery", "label": "交付与门禁审计"},
]

CHECK_DEFS: list[dict[str, Any]] = [
    {
        "key": "inquiry_backlog",
        "index": 1,
        "group": "quote",
        "short_name": "未报价积压",
        "item": "询价未报价积压核查（status 为询价中）",
        "category": "followup",
        "rule_desc": "直接查 uni_offer 表中报价状态字段 status 为「询价中」（含 status 为空视同未报价）的全部报价记录，不看是否已转订单（is_transferred）。",
        "how_to_fix": "只针对还没完成报价（status=询价中）的单：已经报给客户价格的去报价页点状态徽标改成「已报价」；缺货的改成「缺货」；还没核好价的先定价再改状态。注意：「已报价但客户还没下单（is_transferred=未转）」不再算入本项。",
        "action_label": "去报价管理",
        "action_url": "/offer",
        "builder": _build_c1_untransferred,
    },
    {
        "key": "offer_price_zero",
        "index": 2,
        "group": "quote",
        "short_name": "报价金额缺失",
        "item": "报价金额缺失核查（各币种价格均为0）",
        "category": "data",
        "rule_desc": "报价表 uni_offer 中 RMB 报价 <=0，且韩元 price_kwr、美元 price_usd、日元 price_jpy 也全部 <=0（含未填）的记录；已填外币价只是 RMB 列未填的记录不算缺失。",
        "how_to_fix": "报价单价为 0 时无法直接发客户报价。点详情逐条去报价管理补填真实 RMB 报价单价，并确认 KRW 列是否同步合理；纯占位未报价行可备注说明。",
        "action_label": "去报价管理",
        "action_url": "/offer",
        "builder": _build_offer_price_zero,
    },
    {
        "key": "offer_cost_zero",
        "index": 3,
        "group": "quote",
        "short_name": "成本未填虚高",
        "item": "有报价但未填成本价（利润虚高）核查",
        "category": "data",
        "rule_desc": "报价单价 offer_price_rmb > 0，但成本价 cost_price_rmb <= 0 或空的报价记录。",
        "how_to_fix": "成本为 0 会让系统算出 100% 虚高毛利。去报价页给这 16 条补真实采购成本价即可；改成本时注意不要顺带把已谈好的 KRW 售价改掉。赠送样品在备注注明。",
        "action_label": "去报价管理",
        "action_url": "/offer",
        "builder": _build_offer_cost_zero,
    },
    {
        "key": "offer_no_customer",
        "index": 4,
        "group": "quote",
        "short_name": "报价无客户",
        "item": "报价未绑定客户核查（含询价单回退）",
        "category": "data",
        "rule_desc": "报价 cli_id 为空，且其关联询价单（uni_quote）也未提供客户（COALESCE(offer.cli_id, quote.cli_id) 为空）。",
        "how_to_fix": "没有客户的报价在转订单时会因「无法确定客户 ID」失败。点「去绑定客户」打开该报价，编辑选择对应客户保存即可。",
        "action_label": "去报价管理",
        "action_url": "/offer",
        "builder": _build_offer_no_customer,
    },
    {
        "key": "offer_krw_zero",
        "index": 5,
        "group": "quote",
        "short_name": "报价KRW为0",
        "item": "报价有RMB但KRW为0核查",
        "category": "warn",
        "rule_desc": "报价单价 offer_price_rmb > 0，但韩元单价 price_kwr <= 0 或为空的报价记录。",
        "how_to_fix": "准备发韩文报价的新单，去报价页手动补上韩元单价；历史老单若当时没填 KRW 或有特殊汇率约定，不要为清零而按今日汇率强刷历史价，确认后忽略即可。",
        "action_label": "去报价管理",
        "action_url": "/offer",
        "builder": _build_offer_krw_zero,
    },
    {
        "key": "cli_missing_fields",
        "index": 6,
        "group": "quote",
        "short_name": "客户字段缺失",
        "item": "客户关键字段缺失核查（全称/邮箱）",
        "category": "data",
        "rule_desc": "客户表（uni_cli）中公司全称（cli_full_name）或邮箱（email）为空。",
        "how_to_fix": "点进该检查项后直接点每条记录的「去客户表修改」（会自动按客户编号搜索），在客户编辑弹窗里补全「公司全称」和「邮箱」保存即可，改完重新测试立即消除。",
        "action_label": "去客户表",
        "action_url": "/cli",
        "builder": _build_c6_cli_missing,
    },
    {
        "key": "transferred_missing_order",
        "index": 7,
        "group": "order_buy",
        "short_name": "系统报价断链",
        "item": "系统报价已转未关联订单核查（仅 O 开头报价）",
        "category": "data",
        "rule_desc": "只检查 offer_id 以 O 开头的系统内生成报价：状态标记为「已转」，但在销售订单表（uni_order.offer_id）中找不到对应关联订单。b 开头的历史导入报价不参与本项检查。",
        "how_to_fix": "排除规则：b 开头的历史导入报价当时为保护原汇率下的 KRW 实际成交价，有意未挂报价关联号，属于正常历史口径，不列入异常。本项只剩系统 O 开头报价：误点已转的改回「未转」即可；确属漏关联订单的再补关联（注意别触发 KRW 汇率重算）。",
        "action_label": "去报价管理",
        "action_url": "/offer",
        "builder": _build_c2_transferred_no_order,
    },
    {
        "key": "order_missing_purchase",
        "index": 8,
        "group": "order_buy",
        "short_name": "订单缺采购单",
        "item": "未完结订单缺采购单核查",
        "category": "data",
        "rule_desc": "客户订单未完成（is_finished=0），且采购表（uni_buy）中没有绑定该 order_id 的采购单。",
        "how_to_fix": "外购订单漏转采购会导致供应商漏下单！请去订单页补「转采购」。例外情况：如果这批货是用公司自有库存/现货直接发给客户的（不需要向供应商采购），属于正常业务，可以忽略。",
        "action_label": "去订单管理",
        "action_url": "/order",
        "builder": _build_c3_order_no_buy,
    },
    {
        "key": "buy_no_vendor",
        "index": 9,
        "group": "order_buy",
        "short_name": "采购未填供应商",
        "item": "采购单供应商缺失核查",
        "category": "data",
        "rule_desc": "采购表 uni_buy 中 vendor_id 为空，或填写的 vendor_id 在供应商表 uni_vendor 中不存在。",
        "how_to_fix": "采购行没挂供应商就没法按供应商统计欠款与采购来源。去采购管理按单号找到该采购单，编辑选择真实供应商保存；历史线下已结清单不补也可知情忽略。",
        "action_label": "去采购管理",
        "action_url": "/buy",
        "builder": _build_buy_no_vendor,
    },
    {
        "key": "order_loss",
        "index": 10,
        "group": "order_buy",
        "short_name": "亏本订单预警",
        "item": "亏本订单核查（成本价 > 销售价）",
        "category": "warn",
        "rule_desc": "销售订单售价 price_rmb > 0 但成本价 cost_price_rmb > price_rmb 的订单（按单件价比较，列出单件亏损与毛利率）。",
        "how_to_fix": "逐条核对是成本录错、售价录错还是含税/运费口径差异，只修正录错的那个字段，避免触发 KRW 按新汇率重算；确属特批亏本清库单的备注原因后知情保留。",
        "action_label": "去订单管理",
        "action_url": "/order",
        "builder": _build_order_loss,
    },
    {
        "key": "income_unmatched",
        "index": 11,
        "group": "finance",
        "short_name": "收入流水未匹配",
        "item": "收入银行流水未完全匹配核查",
        "category": "data",
        "rule_desc": "银行流水中 transaction_type='收入'，且流水金额减去台账已分摊金额之和 > 0.01。",
        "how_to_fix": "客户打款到账了但还没挂到具体订单上，财务算不清哪单已回款。去「银行流水」按付款方或金额找到对应流水，在「匹配/分摊」里关联到该客户的订单管理器（PI/合同）并填分摊金额保存。",
        "action_label": "去银行流水",
        "action_url": "/bank",
        "builder": _build_c4_income_unmatched,
    },
    {
        "key": "income_over_allocated",
        "index": 12,
        "group": "finance",
        "short_name": "流水超额分摊",
        "item": "银行流水超额分摊防线核查",
        "category": "data",
        "rule_desc": "收入银行流水在台账 uni_bank_ledger 的分摊金额之和减去流水到账金额 > 0.01（即同一笔钱被重复分配）。",
        "how_to_fix": "去银行流水页找到该笔流水的分摊明细，删除重复分摊记录或调小分摊金额，使「已分摊合计 ≤ 流水金额」，并复核相关订单的回款状态。",
        "action_label": "去银行流水",
        "action_url": "/bank",
        "builder": _build_income_over_allocated,
    },
    {
        "key": "exchange_rate_stale",
        "index": 13,
        "group": "finance",
        "short_name": "汇率超期未更新",
        "item": "基准汇率（uni_daily）更新及时性核查",
        "category": "warn",
        "rule_desc": "检查 uni_daily 汇率表中 USD(1)、KRW(2)、JPY(3)、EUR(4) 四种币种最新记录日期 record_date 距今是否超过 3 天或无记录。",
        "how_to_fix": "去汇率管理（/daily）点击「刷新最新汇率」或手工补录最新汇率。只影响后续新报价换算，不会改动已保存的历史报价，放心更新。",
        "action_label": "去汇率管理",
        "action_url": "/daily",
        "builder": _build_exchange_rate_stale,
    },
    {
        "key": "buy_unshipped",
        "index": 14,
        "group": "delivery",
        "short_name": "采购未发货",
        "item": "采购管理尚未发货核查",
        "category": "followup",
        "rule_desc": "采购表（uni_buy）中 is_shipped=0 的所有采购单，并细分卡在 4 个节点中的哪一步。",
        "how_to_fix": "看每条记录的「当前卡点」：卡在货源未确认/已订购未入库的，联系供应商推进货期；实物已发货只是漏点按钮的，去采购管理把对应节点（已订购→已入库→已发货）补齐勾选。",
        "action_label": "去采购管理",
        "action_url": "/buy?is_shipped=0",
        "builder": _build_c5_buy_unshipped,
    },
    {
        "key": "shipment_due_close",
        "index": 15,
        "group": "delivery",
        "short_name": "到期未结案",
        "item": "发货后观察期满未结案核查（下月底到期）",
        "category": "followup",
        "rule_desc": "跟单 Case 的约定观察截止日（auto_close_after）已到但未归档；或订单关联采购全部已发货且最近采购日期推算的次月底已过，订单仍未完结。",
        "how_to_fix": "按业务规则「货物发给客户后跟踪至下个月底使用情况」执行：先确认客户使用无投诉；没问题的去订单页标记「已完成」、去跟单中心完成三门禁验收并归档；有质量问题的转 RMA 售后。",
        "action_label": "去跟单中心",
        "action_url": "/case-center",
        "builder": _build_c7_shipment_due_close,
    },
    {
        "key": "rma_pending",
        "index": 16,
        "group": "delivery",
        "short_name": "退货 RMA 售后",
        "item": "退货退款 / RMA 售后闭环核查",
        "category": "followup",
        "rule_desc": "订单退货状态（return_status）非正常（排除「正常/无/已完结」等），或跟单中心存在未关闭的 RMA 售后 Case。",
        "how_to_fix": "RMA 必须走完「客户退回→我方收货→供应商换货或退款→财务退款流水核销」四步。确认钱货两清后，在订单编辑中把退货状态改回「正常」，并在跟单中心关闭对应 RMA Case。",
        "action_label": "去跟单中心",
        "action_url": "/case-center",
        "builder": _build_c8_rma_pending,
    },
]

_EXTRA_CHECK_DEFS: list[dict[str, Any]] = [
    {
        "key": "offer_loss",
        "group": "quote",
        "short_name": "亏本报价",
        "item": "亏本报价核查（成本价 > 报价价，范围可调）",
        "category": "warn",
        "rule_desc": "统计报价价 offer_price_rmb > 0 且成本价 cost_price_rmb > 报价价的记录（默认近 90 天，可在顶部调整报价统计范围）。",
        "how_to_fix": "报价阶段亏本要提前拦截。优先点开看是否成本价填错或报价漏改单价；确属引流特批单在备注写明原因后忽略。",
        "action_label": "去报价管理",
        "action_url": "/offer",
        "builder": _build_offer_loss,
    },
    {
        "key": "offer_low_margin",
        "group": "quote",
        "short_name": "低毛利报价",
        "item": "低毛利报价核查（阈值可调，不含亏本单）",
        "category": "warn",
        "rule_desc": "报价毛利率大于等于 0 但低于设定阈值（默认 5%）的报价，统计范围与顶部「报价范围」联动（默认近 90 天）。",
        "how_to_fix": "仅作薄利提醒，与「亏本报价」互不重叠。有议价空间的去调价或换更优货源；属于行业常规薄利单的可调整顶部阈值后重跑。",
        "action_label": "去报价管理",
        "action_url": "/offer",
        "builder": _build_offer_low_margin,
    },
    {
        "key": "cli_dup_contact",
        "group": "quote",
        "short_name": "客户邮箱/域名重复",
        "item": "客户邮箱或域名重复档案核查",
        "category": "data",
        "rule_desc": "uni_cli 客户表中同一个非空邮箱（忽略大小写）对应多条客户档案，或同一个非空域名对应多条客户档案。",
        "how_to_fix": "点「去客户表核对」会按该邮箱/域名筛出重复的几条客户：重复建档的归并清理，共用公共邮箱属实的写备注说明后忽略即可。",
        "action_label": "去客户表",
        "action_url": "/cli",
        "builder": _build_cli_dup_contact,
    },
    {
        "key": "order_low_margin",
        "group": "order_buy",
        "short_name": "低毛利未完结订单",
        "item": "低毛利未完结订单核查（阈值可调）",
        "category": "warn",
        "rule_desc": "未完结客户订单（is_finished=0）中，毛利率大于等于 0 但低于设定阈值（默认 5%，与顶部输入框联动）的订单。",
        "how_to_fix": "薄利在途单注意控制物流、杂费与结汇损耗；核对成本与售价是否含税口径一致。不含已完结历史单与亏本单。",
        "action_label": "去订单管理",
        "action_url": "/order",
        "builder": _build_order_low_margin,
    },
    {
        "key": "dup_order_offer",
        "group": "order_buy",
        "short_name": "报价重复转订单",
        "item": "同一报价重复生成多张订单防线核查",
        "category": "data",
        "rule_desc": "同一个非空 offer_id 在 uni_order 中出现次数大于 1（一对一转单流程出现了一对多重复单）。",
        "how_to_fix": "按详情列出的全部订单ID逐一核对，保留真实有采购/回款的那张订单，删除重复转单产生的多余订单（先确认无采购引用）。",
        "action_label": "去订单管理",
        "action_url": "/order",
        "builder": _build_dup_order_offer,
    },
    {
        "key": "order_bad_offer_ref",
        "group": "order_buy",
        "short_name": "订单失效报价引用",
        "item": "订单引用不存在的报价编号核查（防线）",
        "category": "data",
        "rule_desc": "uni_order.offer_id 非空，但 uni_offer 中已不存在该报价编号的订单记录。",
        "how_to_fix": "编辑该订单把关联报价(offer_id)改为有效报价编号，或清空不需要的关联，消除指向已删除报价的失效引用。",
        "action_label": "去订单管理",
        "action_url": "/order",
        "builder": _build_order_bad_offer_ref,
    },
    {
        "key": "order_bad_cli_ref",
        "group": "order_buy",
        "short_name": "订单客户失效",
        "item": "订单客户为空或客户编号不存在核查（防线）",
        "category": "data",
        "rule_desc": "uni_order 中 cli_id 为空，或填写的 cli_id 在 uni_cli 客户表中已不存在。",
        "how_to_fix": "编辑订单选择有效客户；若客户档案被误删，先在客户表恢复档案再关联。",
        "action_label": "去订单管理",
        "action_url": "/order",
        "builder": _build_order_bad_cli_ref,
    },
    {
        "key": "buy_bad_order_ref",
        "group": "order_buy",
        "short_name": "采购孤儿单",
        "item": "采购未关联有效订单核查（防线）",
        "category": "data",
        "rule_desc": "uni_buy 中 order_id 为空，或填写的 order_id 在 uni_order 中已不存在。",
        "how_to_fix": "编辑采购单选择正确的销售订单号关联，避免采购支出成为无主成本。",
        "action_label": "去采购管理",
        "action_url": "/buy",
        "builder": _build_buy_bad_order_ref,
    },
    {
        "key": "order_finished_no_buy",
        "group": "order_buy",
        "short_name": "已完结无采购",
        "item": "已完结订单无采购记录核查",
        "category": "followup",
        "rule_desc": "客户订单已标记完结（is_finished=1），但 uni_buy 中没有任何 order_id 指向它的采购单。",
        "how_to_fix": "现货/自有库存直发不需要采购属正常情况，忽略即可；若实际有外购只是漏登记，去采购管理补录对应采购单。",
        "action_label": "去订单管理",
        "action_url": "/order",
        "builder": _build_order_finished_no_buy,
    },
    {
        "key": "manager_ledger_gap",
        "group": "finance",
        "short_name": "管理器台账差额",
        "item": "客户订单管理器与银行台账分摊差额核查",
        "category": "warn",
        "rule_desc": "uni_order_manager 汇总金额(total_price_rmb) 大于该管理器在银行台账 uni_bank_ledger 已分摊金额之和（差额 > 0.01）。",
        "how_to_fix": "去客户订单管理器和银行流水双向核对：看是否有回款漏分摊、分笔尾款未到、还是历史管理器汇总口径偏差；先核实再调整分摊，不要盲目改数字。",
        "action_label": "去客户订单管理器",
        "action_url": "/order_manager",
        "builder": _build_manager_ledger_gap,
    },
    {
        "key": "case_closed_gate_audit",
        "group": "delivery",
        "short_name": "强归三门禁审计",
        "item": "已关闭 Case 三门禁完整性知情审计",
        "category": "audit",
        "rule_desc": "status='closed' 的 Case 中，tracker_confirmed 或 finance_confirmed 未同时达成的记录（均来自管理员「一键归档（填原因）」强归）。",
        "how_to_fix": "这是知情审计项（蓝标），展示强制归档记录及其填写的归档原因，不算程序错误，一般无需处理；供你复查哪些单子是线下人工结清而非流程闭环的。",
        "action_label": "去跟单中心",
        "action_url": "/case-center",
        "builder": _build_case_closed_gate_audit,
    },
]

_CHECK_ORDER_BY_GROUP = {
    "quote": [
        "inquiry_backlog", "offer_price_zero", "offer_cost_zero", "offer_no_customer",
        "offer_krw_zero", "offer_loss", "offer_low_margin", "cli_missing_fields", "cli_dup_contact",
    ],
    "order_buy": [
        "transferred_missing_order", "order_missing_purchase", "buy_no_vendor", "dup_order_offer",
        "order_bad_offer_ref", "order_bad_cli_ref", "buy_bad_order_ref", "order_finished_no_buy",
        "order_loss", "order_low_margin",
    ],
    "finance": [
        "income_unmatched", "income_over_allocated", "manager_ledger_gap", "exchange_rate_stale",
    ],
    "delivery": [
        "buy_unshipped", "shipment_due_close", "rma_pending", "case_closed_gate_audit",
    ],
}

_ALL_DEF_MAP = {d["key"]: d for d in (CHECK_DEFS + _EXTRA_CHECK_DEFS)}
CHECK_DEFS = []
for _g, _keys in _CHECK_ORDER_BY_GROUP.items():
    for _k in _keys:
        _d = dict(_ALL_DEF_MAP[_k])
        _d["group"] = _g
        _d["index"] = len(CHECK_DEFS) + 1
        CHECK_DEFS.append(_d)

CHECK_MAP = {d["key"]: d for d in CHECK_DEFS}
GROUP_LABEL_MAP = {g["key"]: g["label"] for g in CHECK_GROUPS}


class _CurAdapter:
    """让构建函数内的 cur.execute(sql_with_?, params) 统一走 conn.execute（自动适配 PG/SQLite 占位符）。"""

    def __init__(self, conn):
        self._conn = conn
        self._last_cur = None

    def execute(self, sql: str, params: tuple = ()):
        self._last_cur = self._conn.execute(sql, tuple(params or ()))
        return self._last_cur

    def fetchall(self):
        return self._last_cur.fetchall() if self._last_cur else []

    def fetchone(self):
        return self._last_cur.fetchone() if self._last_cur else None


def normalize_health_cfg(cfg: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    cfg = cfg or {}
    try:
        pct = float(cfg.get("low_margin_pct", 5.0))
    except (TypeError, ValueError):
        pct = 5.0
    if pct <= 0 or pct > 100:
        pct = 5.0
    try:
        days = int(cfg.get("quote_days", 90))
    except (TypeError, ValueError):
        days = 90
    if days < 0:
        days = 0
    return {"low_margin_pct": round(pct, 2), "quote_days": days}


def _dynamic_rule_desc(d: dict[str, Any], norm_cfg: dict[str, Any]) -> str:
    k = d["key"]
    days = norm_cfg["quote_days"]
    scope = f"近 {days} 天" if days > 0 else "全部历史"
    pct = norm_cfg["low_margin_pct"]
    if k == "offer_loss":
        return f"统计范围「{scope}」内报价价 offer_price_rmb > 0 且成本价 cost_price_rmb > 报价价的记录。"
    if k == "offer_low_margin":
        return f"统计范围「{scope}」内毛利率 >= 0 且低于设定阈值 {pct:g}% 的报价（不含亏本单，亏本单单独列一项）。"
    if k == "order_low_margin":
        return f"未完结客户订单（is_finished=0）中毛利率 >= 0 且低于设定阈值 {pct:g}% 的订单（不含亏本单与已完结历史单）。"
    return d["rule_desc"]


def run_global_health_check(force_refresh: bool = True, cfg: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """执行全部已注册体检项并生成内存快照（供后续详情分页/筛选/导出使用）。"""
    t0 = time.time()
    norm_cfg = normalize_health_cfg(cfg)
    today = date.today()
    checked_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    run_id = uuid.uuid4().hex[:12]
    checks_out: list[dict[str, Any]] = []
    records_map: dict[str, list[dict[str, Any]]] = {}

    with get_db_connection() as conn:
        for d in CHECK_DEFS:
            builder: Callable = d["builder"]
            rule_desc = _dynamic_rule_desc(d, norm_cfg)
            try:
                records = builder(_CurAdapter(conn), today, norm_cfg)
            except Exception as e:
                conn.rollback()
                records = []
                summary_err = f"体检查询执行异常：{e}"
                checks_out.append({
                    "key": d["key"],
                    "index": d["index"],
                    "group": d["group"],
                    "group_label": GROUP_LABEL_MAP.get(d["group"], d["group"]),
                    "short_name": d["short_name"],
                    "item": d["item"],
                    "category": d["category"],
                    "passed": False,
                    "error": True,
                    "count": 0,
                    "total_fetched": 0,
                    "truncated": False,
                    "detail": summary_err,
                    "rule_desc": rule_desc,
                    "how_to_fix": "本项 SQL 执行报错，未得出真实计数，请查看详情中的报错信息或联系技术人员排查后再重跑。",
                    "action_label": d["action_label"],
                    "action_url": d["action_url"],
                })
                records_map[d["key"]] = []
                continue

            count = len(records)
            truncated = count >= MAX_RECORDS_PER_CHECK
            passed = count == 0
            if passed:
                detail = "未发现问题记录，本项通过 ✓"
            elif d["category"] == "audit":
                detail = f"共 {count} 条知情审计记录（非程序故障），点击查看明细"
            else:
                detail = f"发现 {count} 条需核对记录，点击本卡片查看具体是哪些、怎么改"
            checks_out.append({
                "key": d["key"],
                "index": d["index"],
                "group": d["group"],
                "group_label": GROUP_LABEL_MAP.get(d["group"], d["group"]),
                "short_name": d["short_name"],
                "item": d["item"],
                "category": d["category"],
                "passed": passed,
                "error": False,
                "count": count,
                "total_fetched": count,
                "truncated": truncated,
                "detail": detail,
                "rule_desc": rule_desc,
                "how_to_fix": d["how_to_fix"],
                "action_label": d["action_label"],
                "action_url": d["action_url"],
            })
            records_map[d["key"]] = records

    elapsed_ms = int((time.time() - t0) * 1000)
    failed = [c for c in checks_out if not c["passed"]]
    data_issue_items = sum(1 for c in failed if c["category"] == "data")
    warn_items = sum(1 for c in failed if c["category"] == "warn")
    followup_items = sum(1 for c in failed if c["category"] == "followup")
    audit_items = sum(1 for c in checks_out if c["category"] == "audit" and not c["passed"])
    groups_out = []
    for g in CHECK_GROUPS:
        g_checks = checks_out if g["key"] == "all" else [c for c in checks_out if c["group"] == g["key"]]
        groups_out.append({
            "key": g["key"],
            "label": g["label"],
            "total": len(g_checks),
            "passed": sum(1 for c in g_checks if c["passed"]),
            "failed": sum(1 for c in g_checks if not c["passed"]),
        })
    report = {
        "success": True,
        "run_id": run_id,
        "checked_at": checked_at,
        "elapsed_ms": elapsed_ms,
        "cfg": norm_cfg,
        "total_checks": len(checks_out),
        "passed_count": sum(1 for c in checks_out if c["passed"]),
        "failed_count": len(failed),
        "data_issue_items": data_issue_items,
        "warn_items": warn_items,
        "followup_items": followup_items,
        "audit_items": audit_items,
        "total_issue_records": sum(int(c["count"]) for c in failed if c["category"] != "audit"),
        "all_passed": len(failed) == 0,
        "groups": groups_out,
        "checks": checks_out,
    }

    _SNAPSHOT_CACHE[run_id] = {"created_at": time.time(), "report": report, "records_map": records_map}
    while len(_SNAPSHOT_CACHE) > _CACHE_MAX_SNAPSHOTS:
        _SNAPSHOT_CACHE.popitem(last=False)
    return report


def _get_snapshot_records(run_id: str, item_key: str) -> tuple[list[dict[str, Any]], str, Optional[dict[str, Any]]]:
    if item_key not in CHECK_MAP:
        raise KeyError(f"未知的体检项: {item_key}")
    snap = _SNAPSHOT_CACHE.get(run_id) if run_id else None
    if not snap:
        report = run_global_health_check(force_refresh=True)
        run_id = report["run_id"]
        snap = _SNAPSHOT_CACHE[run_id]
    return snap["records_map"].get(item_key, []), run_id, snap


def get_check_detail(
    item_key: str,
    run_id: str = "",
    page: int = 1,
    page_size: int = 50,
    q: str = "",
) -> dict[str, Any]:
    """返回单个检查项的分页问题记录详情（支持按编号/型号/客户关键词过滤）。"""
    all_records, effective_run_id, snap = _get_snapshot_records(run_id, item_key)
    kw = (q or "").strip().lower()
    filtered = [r for r in all_records if kw in r["search_text"]] if kw else all_records

    page_size = min(max(1, int(page_size or 50)), 200)
    total = len(filtered)
    pages = max(1, (total + page_size - 1) // page_size)
    page = min(max(1, int(page or 1)), pages)
    start = (page - 1) * page_size
    page_records = filtered[start:start + page_size]

    meta = CHECK_MAP[item_key]
    if snap:
        snap_meta = next((x for x in snap["report"]["checks"] if x["key"] == item_key), None)
        if snap_meta:
            meta = {**meta, **snap_meta}
    return {
        "success": True,
        "run_id": effective_run_id,
        "key": item_key,
        "item": meta["item"],
        "group": meta.get("group", "all"),
        "category": meta.get("category", "data"),
        "rule_desc": meta["rule_desc"],
        "how_to_fix": meta["how_to_fix"],
        "action_label": meta["action_label"],
        "action_url": meta["action_url"],
        "total": total,
        "unfiltered_total": len(all_records),
        "page": page,
        "page_size": page_size,
        "pages": pages,
        "records": page_records,
    }


CSV_HEADERS = ["序号", "记录编号", "标题", "关键字段详情", "问题原因", "具体修改方法"]


def export_check_csv(item_key: str, run_id: str = "", q: str = "") -> tuple[str, str]:
    """导出某检查项筛选后的全部问题记录为 CSV（带 BOM，Excel 直接打开中文不乱码），返回 (csv_text, 文件名)。"""
    detail_all = get_check_detail(item_key, run_id=run_id, page=1, page_size=200, q=q)
    all_records, _, _ = _get_snapshot_records(detail_all["run_id"], item_key)
    kw = (q or "").strip().lower()
    records = [r for r in all_records if kw in r["search_text"]] if kw else all_records

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([f"{CHECK_MAP[item_key]['item']}", f"导出时间 {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}", f"共 {len(records)} 条"])
    writer.writerow(CSV_HEADERS)
    for idx, r in enumerate(records, 1):
        fields_txt = "；".join(f"{f['label']}: {f['value'] or '(空)'}" for f in r["fields"])
        writer.writerow([idx, r["record_id"], r["title"], fields_txt, r["reason"], r["fix"]])
    filename = f"health_check_{item_key}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
    return buf.getvalue(), filename


def to_mcp_global_summary() -> dict[str, Any]:
    """供 MCP case_tracker_audit 全局分支调用，保持原有返回字段兼容。"""
    report = run_global_health_check(force_refresh=True)
    return {
        "checked_at": report["checked_at"],
        "scope": "global",
        "checks": [
            {
                "item": c["item"],
                "passed": c["passed"],
                "count": c["count"],
                "detail": f"{c['detail']}（点击查看规则与修改建议）" if not c["passed"] else c["detail"],
                "category": c["category"],
                "rule_desc": c["rule_desc"],
                "how_to_fix": c["how_to_fix"],
            }
            for c in report["checks"]
        ],
        "all_passed": report["all_passed"],
    }
