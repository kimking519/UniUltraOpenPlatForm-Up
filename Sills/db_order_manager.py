"""
客户订单管理数据库操作模块
uni_order_manager - 客户订单主表
uni_order_manager_rel - 客户订单与销售订单关联表
uni_order_attachment - 客户订单附件表
"""

import uuid
from datetime import datetime
from Sills.base import get_db_connection, get_exchange_rates


def generate_customer_order_no(order_date=None, conn=None, cli_id=None):
    """生成客户订单号 (格式: UNI-{客户编码}-YYYYMMDD + 2位递增序号，如 UNI-C001-2026122901)"""
    date_str = ""
    if order_date:
        digits = "".join(ch for ch in str(order_date).strip() if ch.isdigit())
        if len(digits) >= 8:
            date_str = digits[:8]
    if not date_str:
        date_str = datetime.now().strftime("%Y%m%d")

    clean_cli = "".join(ch for ch in str(cli_id or "").strip().upper() if ch.isalnum())
    prefix = f"UNI-{clean_cli}-{date_str}" if clean_cli else f"UNI{date_str}"

    def _next_no(c):
        rows = c.execute(
            "SELECT customer_order_no FROM uni_order_manager WHERE customer_order_no LIKE ?",
            (f"{prefix}%",)
        ).fetchall()
        existing_set = set()
        max_seq = 0
        for r in rows:
            no = str(r['customer_order_no'] or '')
            existing_set.add(no)
            suffix = no[len(prefix):]
            if suffix.isdigit():
                seq_val = int(suffix)
                if seq_val > max_seq:
                    max_seq = seq_val
        seq = max_seq + 1
        candidate = f"{prefix}{seq:02d}"
        while candidate in existing_set:
            seq += 1
            candidate = f"{prefix}{seq:02d}"
        return candidate

    if conn is not None:
        return _next_no(conn)
    with get_db_connection() as own_conn:
        return _next_no(own_conn)


def get_manager_list(page=1, page_size=10, search_kw="", cli_id="", start_date="", end_date="", is_paid="", is_finished="", has_ledger="", ledger_gap_ids=None):
    """分页查询客户订单列表；ledger_gap_ids 不为 None 时仅保留这些 manager_id（空列表返回 0 条）"""
    if ledger_gap_ids is not None and not ledger_gap_ids:
        return [], 0
    offset = (page - 1) * page_size
    query = """
    FROM uni_order_manager m
    JOIN uni_cli c ON m.cli_id = c.cli_id
    LEFT JOIN uni_bank_transaction t ON (
        m.transaction_code = t.transaction_no
        OR (m.transaction_code IS NOT NULL AND m.transaction_code != '' AND LTRIM(m.transaction_code, '0') = LTRIM(t.transaction_no, '0'))
    )
    WHERE 1=1
    """
    search_kw = (search_kw or "").strip()
    params = []
    if search_kw:
        kw_like = f"%{search_kw.lower()}%"
        query += """
        AND (LOWER(COALESCE(m.customer_order_no, '')) LIKE ? OR LOWER(COALESCE(c.cli_name, '')) LIKE ?
            OR EXISTS (
                SELECT 1 FROM uni_order_manager_rel r2
                JOIN uni_order uo ON uo.order_id = r2.order_id
                JOIN uni_offer o ON o.offer_id = uo.offer_id
                WHERE r2.manager_id = m.manager_id
                  AND (LOWER(COALESCE(o.inquiry_mpn, '')) LIKE ? OR LOWER(COALESCE(o.quoted_mpn, '')) LIKE ? OR LOWER(COALESCE(uo.inquiry_mpn, '')) LIKE ?)
            )
            OR EXISTS (
                SELECT 1 FROM uni_order_manager_rel r3
                JOIN uni_order uo3 ON uo3.order_id = r3.order_id
                JOIN uni_buy bu ON bu.order_id = uo3.order_id
                WHERE r3.manager_id = m.manager_id AND LOWER(COALESCE(bu.buy_mpn, '')) LIKE ?
            )
        )
        """
        params.extend([kw_like] * 6)

    if cli_id:
        query += " AND m.cli_id = ?"
        params.append(cli_id)
    if start_date:
        query += " AND m.order_date >= ?"
        params.append(start_date)
    if end_date:
        query += " AND m.order_date <= ?"
        params.append(end_date)
    if is_paid in ('0', '1'):
        query += " AND m.is_paid = ?"
        params.append(int(is_paid))
    if is_finished in ('0', '1'):
        query += " AND m.is_finished = ?"
        params.append(int(is_finished))
    if has_ledger == '0':
        query += " AND NOT EXISTS (SELECT 1 FROM uni_bank_ledger l WHERE l.manager_id = m.manager_id)"
    elif has_ledger == '1':
        query += " AND EXISTS (SELECT 1 FROM uni_bank_ledger l WHERE l.manager_id = m.manager_id)"
    if ledger_gap_ids is not None:
        ph_g = ",".join(["?"] * len(ledger_gap_ids))
        query += f" AND m.manager_id IN ({ph_g})"
        params.extend(list(ledger_gap_ids))

    count_sql = "SELECT COUNT(*) " + query
    data_sql = """SELECT m.*, c.cli_name,
                   COALESCE(NULLIF(m.currency, ''), t.currency, (
                       SELECT bt.currency FROM uni_bank_ledger l
                       JOIN uni_bank_transaction bt ON l.transaction_id = bt.transaction_id
                       WHERE l.manager_id = m.manager_id
                       ORDER BY l.is_primary DESC, l.created_at ASC
                       LIMIT 1
                   ), 'KRW') as transaction_currency,
                   (SELECT COUNT(*) FROM uni_order_manager_rel WHERE manager_id = m.manager_id) as rel_count,
                   (SELECT COUNT(DISTINCT r.order_id)
                    FROM uni_order_manager_rel r
                    WHERE r.manager_id = m.manager_id
                      AND EXISTS (SELECT 1 FROM uni_buy bu WHERE bu.order_id = r.order_id)
                      AND NOT EXISTS (
                          SELECT 1 FROM uni_buy bu2
                          WHERE bu2.order_id = r.order_id
                            AND (COALESCE(bu2.is_source_confirmed, 0) <> 1
                                 OR COALESCE(bu2.is_ordered, 0) <> 1
                                 OR COALESCE(bu2.is_instock, 0) <> 1
                                 OR COALESCE(bu2.is_shipped, 0) <> 1)
                      )) as purchased_count,
                   (SELECT COUNT(*) FROM uni_bank_ledger WHERE manager_id = m.manager_id) as ledger_count
            """ + query + " ORDER BY m.order_date DESC, m.created_at DESC LIMIT ? OFFSET ?"
    params_with_limit = params + [page_size, offset]

    with get_db_connection() as conn:
        total = conn.execute(count_sql, params).fetchone()[0]
        rows = conn.execute(data_sql, params_with_limit).fetchall()

        results = []
        for r in rows:
            item = dict(r)
            # 计算采购进度：关联采购单的货源、下单、入库、发货 4 项全部勾选才算完成
            rel_count = int(item.get('rel_count') or 0)
            purchased_count = int(item.get('purchased_count') or 0)
            item['purchase_progress'] = f"{purchased_count}/{rel_count}" if rel_count > 0 else "0/0"
            item['purchase_complete'] = (rel_count > 0 and purchased_count >= rel_count)
            results.append(item)

        _apply_live_totals_to_items(conn, results)
    return results, total


def compute_quote_ledger_gaps(manager_ids: list = None, min_order_date: str = "2026-01-01") -> dict:
    """总报价与外贸收款（货款台账分摊）差额核对，口径与全局体检 manager_ledger_gap 完全一致。
    返回 {manager_id: {is_gap, mode, ccy, exp_val, paid_val, gap_val, tol_val, orig_txt, total_rmb, paid_rmb}}"""
    from Sills.db_bank_ledger import convert_currency, convert_currency_to_rmb, resolve_cur_key
    from Sills.base import get_exchange_rates
    kv, uv, jv = get_exchange_rates()
    def _f(v):
        try: return float(v or 0)
        except Exception: return 0.0

    sql = """
        SELECT m.manager_id, m.customer_order_no, m.order_date, m.total_price_rmb,
               m.total_price_kwr, m.total_price_usd, m.total_price_jpy
        FROM uni_order_manager m
        WHERE COALESCE(m.total_price_rmb, 0) > 0
    """
    params = []
    if min_order_date:
        sql += " AND m.order_date >= ?"
        params.append(min_order_date)
    if manager_ids is not None:
        mids = [str(x) for x in manager_ids if x]
        if not mids:
            return {}
        sql += " AND m.manager_id IN (" + ",".join(["?"] * len(mids)) + ")"
        params.extend(mids)

    lsql = """
        SELECT l.manager_id, l.allocation_amount, bt.currency
        FROM uni_bank_ledger l
        JOIN uni_bank_transaction bt ON l.transaction_id = bt.transaction_id
        WHERE COALESCE(l.biz_type, 'payment') = 'payment'
    """
    lparams = []
    if manager_ids is not None:
        lsql += " AND l.manager_id IN (" + ",".join(["?"] * len(mids)) + ")"
        lparams.extend(mids)

    paid_rmb_map, orig_by_cur = {}, {}
    with get_db_connection() as conn:
        mrows = [dict(r) for r in conn.execute(sql, params).fetchall()]
        lrows = [dict(r) for r in conn.execute(lsql, lparams).fetchall()]

    for d in lrows:
        mid = str(d.get("manager_id") or "")
        ccy_raw = str(d.get("currency") or "CNY").strip().upper() or "CNY"
        amt = _f(d.get("allocation_amount"))
        paid_rmb_map[mid] = paid_rmb_map.get(mid, 0.0) + convert_currency_to_rmb(amt, ccy_raw, kv, uv, jv)
        nc = resolve_cur_key(ccy_raw)
        orig_by_cur.setdefault(mid, {})
        orig_by_cur[mid][nc] = orig_by_cur[mid].get(nc, 0.0) + amt

    native_field_map = {"RMB": "total_price_rmb", "KRW": "total_price_kwr", "USD": "total_price_usd", "JPY": "total_price_jpy"}
    out = {}
    for d in mrows:
        mid = str(d.get("manager_id") or "")
        total = _f(d.get("total_price_rmb"))
        paid_rmb = round(paid_rmb_map.get(mid, 0.0), 2)
        cur_map = orig_by_cur.get(mid, {})
        orig_txt = " / ".join(f"{c} {a:,.2f}" for c, a in sorted(cur_map.items())) if cur_map else "无货款分摊"
        info = {'is_gap': False, 'mode': 'rmb', 'ccy': 'RMB', 'exp_val': round(total, 2), 'paid_val': paid_rmb,
                'gap_val': round(total - paid_rmb, 2), 'tol_val': max(10.0, round(total * 0.005, 2)),
                'orig_txt': orig_txt, 'total_rmb': total, 'paid_rmb': paid_rmb}

        if len(cur_map) == 1:
            ccy = next(iter(cur_map))
            paid_orig = round(cur_map[ccy], 2)
            exp_orig = round(_f(d.get(native_field_map.get(ccy, 'total_price_rmb'))), 2)
            if exp_orig > 0:
                gap_orig = round(exp_orig - paid_orig, 2)
                tol_orig = round(max(_f(convert_currency(10.0, "RMB", ccy, kv, uv, jv)), round(exp_orig * 0.005, 2)), 2)
                info.update({'mode': 'native', 'ccy': ccy, 'exp_val': exp_orig, 'paid_val': paid_orig,
                             'gap_val': gap_orig, 'tol_val': tol_orig, 'is_gap': gap_orig > tol_orig})
                out[mid] = info
                continue

        gap_rmb = round(total - paid_rmb, 2)
        info.update({'gap_val': gap_rmb, 'tol_val': max(10.0, round(total * 0.005, 2)), 'is_gap': gap_rmb > info['tol_val']})
        out[mid] = info
    return out


def build_ledger_gap_tooltip(info: dict) -> str:
    if not info:
        return ''
    u = info.get('ccy') or 'RMB'
    return (
        f"报价流水差额异常（口径同全局体检「管理器台账差额」）：\n"
        f"总报价（{u}）：{info.get('exp_val', 0):,.2f}\n"
        f"外贸收款/货款台账已分摊（{u}）：{info.get('paid_val', 0):,.2f}\n"
        f"未对账差额（{u}）：{info.get('gap_val', 0):,.2f}（允许容差 {info.get('tol_val', 0):,.2f}）\n"
        f"原币分摊明细：{info.get('orig_txt') or '-'}\n"
        f"说明：单一币种货款直接按原币比对不经汇率折算；多币种/缺原币总价退回 RMB 折算比对（总价RMB {info.get('total_rmb', 0):,.2f} vs 收款折RMB {info.get('paid_rmb', 0):,.2f}）；已排除退款/退货邮费流水。双击总报价可修改。"
    )


def get_manager_by_id(manager_id):
    """根据ID获取客户订单详情"""
    with get_db_connection() as conn:
        row = conn.execute("""
            SELECT m.*, c.cli_name, c.cli_full_name,
                   COALESCE(
                       NULLIF(m.currency, ''),
                       (SELECT bt.currency FROM uni_bank_transaction bt WHERE m.transaction_code IS NOT NULL AND m.transaction_code <> '' AND (bt.transaction_no = m.transaction_code OR LTRIM(bt.transaction_no, '0') = LTRIM(m.transaction_code, '0')) LIMIT 1),
                       (SELECT bt2.currency FROM uni_bank_ledger l JOIN uni_bank_transaction bt2 ON l.transaction_id = bt2.transaction_id WHERE l.manager_id = m.manager_id ORDER BY l.is_primary DESC, l.created_at ASC LIMIT 1),
                       'KRW'
                   ) as transaction_currency,
                   (SELECT COUNT(*) FROM uni_order_manager_rel WHERE manager_id = m.manager_id) as rel_count,
                   (SELECT COUNT(DISTINCT r.order_id)
                    FROM uni_order_manager_rel r
                    WHERE r.manager_id = m.manager_id
                      AND EXISTS (SELECT 1 FROM uni_buy bu WHERE bu.order_id = r.order_id)
                      AND NOT EXISTS (
                          SELECT 1 FROM uni_buy bu2
                          WHERE bu2.order_id = r.order_id
                            AND (COALESCE(bu2.is_source_confirmed, 0) <> 1
                                 OR COALESCE(bu2.is_ordered, 0) <> 1
                                 OR COALESCE(bu2.is_instock, 0) <> 1
                                 OR COALESCE(bu2.is_shipped, 0) <> 1)
                      )) as purchased_count
            FROM uni_order_manager m
            JOIN uni_cli c ON m.cli_id = c.cli_id
            WHERE m.manager_id = ?
        """, (manager_id,)).fetchone()
        if row:
            result = dict(row)
            # 计算采购进度：关联采购单的货源、下单、入库、发货 4 项全部勾选才算完成
            rel_count = int(result.get('rel_count') or 0)
            purchased_count = int(result.get('purchased_count') or 0)
            result['purchase_progress'] = f"{purchased_count}/{rel_count}" if rel_count > 0 else "0/0"
            result['purchase_complete'] = (rel_count > 0 and purchased_count >= rel_count)
            _apply_live_totals_to_items(conn, [result])
            return result
        return None


def resolve_order_currency(raw_cur) -> str:
    """将银行/交易币种归一化为 KRW / USD / RMB / JPY（CNY 视为 RMB，空值默认 KRW）。"""
    c = str(raw_cur or "").strip().upper()
    if not c:
        return "KRW"
    if c in ("CNY", "RMB", "人民币"):
        return "RMB"
    if c in ("KRW", "USD", "JPY"):
        return c
    return "KRW"


def resolve_doc_currency(manager: dict) -> str:
    """按订单交易币种决定 PI/CI 模板币种（KRW / USD / JPY，与列表「币种」列一致；无模板币种兜底 KRW）。"""
    oc = resolve_order_currency((manager or {}).get("transaction_currency"))
    return oc if oc in ("KRW", "USD", "JPY") else "KRW"


def currency_price_field(currency: str) -> str:
    return {"USD": "price_usd", "KRW": "price_kwr", "JPY": "price_jpy"}.get(resolve_order_currency(currency), "offer_price_rmb")


def compute_order_native_total(offers: list, currency: str) -> float:
    pf = currency_price_field(currency)
    return round(sum(round(float(o.get(pf) or 0) * int(o.get("quoted_qty") or 1), 2) for o in (offers or [])), 2)


def update_order_native_total(manager_id: str, new_total: float, currency: str = "") -> tuple[bool, str]:
    """按新总报价按比例调整关联报价单在指定币种的单价（尾差修正到数量最大行），触发 RMB 与汇总自动重算。"""
    try:
        new_t = float(new_total)
    except Exception:
        return False, "总报价必须是有效数字"
    if new_t <= 0:
        return False, "总报价必须大于 0"
    mgr = get_manager_by_id(manager_id)
    if not mgr:
        return False, "客户订单不存在"
    cur = resolve_order_currency(currency or mgr.get("transaction_currency"))
    pf = currency_price_field(cur)
    offers = get_manager_offers(manager_id)
    if not offers:
        return False, "该客户订单暂无关联报价明细，无法分摊总报价"

    # 若当前为外币订单且录入了外币邮费，总报价 = 明细合计 + 外币邮费，分摊到明细行时先扣除邮费
    cust_ship = round(float(mgr.get("customer_shipping_fee") or 0), 2) if cur in ("KRW", "USD", "JPY") else 0.0
    items_target = round(new_t - cust_ship, 2)
    if items_target <= 0:
        return False, f"新总报价（{new_t}）必须大于外币邮费（{cust_ship}）"

    items = []
    for o in offers:
        q = int(o.get("quoted_qty") or 1)
        if q <= 0:
            q = 1
        u = float(o.get(pf) or 0)
        items.append({"offer_id": o.get("offer_id"), "qty": q, "u": u})
    old_sum = sum(it["u"] * it["qty"] for it in items)

    from Sills.db_offer import update_offer
    if old_sum > 0:
        factor = items_target / old_sum
        for it in items:
            it["nu"] = round(it["u"] * factor, 4)
    else:
        tot_q = sum(it["qty"] for it in items)
        for it in items:
            it["nu"] = round(items_target / tot_q, 4)

    # 尾差修正：把因四舍五入造成的微小尾差放到数量最大的一行，尽量让总价精确等于目标值
    cur_sum = sum(round(it["nu"] * it["qty"], 4) for it in items)
    diff = items_target - cur_sum
    if abs(diff) > 1e-6:
        big = max(items, key=lambda x: x["qty"])
        adj_u = round(big["nu"] + diff / big["qty"], 4)
        if adj_u > 0:
            big["nu"] = adj_u

    for it in items:
        ok, msg = update_offer(str(it["offer_id"]), {pf: it["nu"]}, manual=True)
        if not ok:
            return False, f"更新报价 {it['offer_id']} 单价失败：{msg}"
    try:
        recalculate_manager_totals(manager_id)
    except Exception:
        pass
    return True, f"总报价已更新（{cur}），已按比例分摊到 {len(items)} 行单价"


def update_single_offer_native_total(offer_id: str, new_row_total: float, currency: str = "") -> tuple[bool, str]:
    """修改单条报价明细在指定币种的总报价：反算单价写回对应币种报价字段。"""
    try:
        rt = float(new_row_total)
    except Exception:
        return False, "金额必须是有效数字"
    if rt < 0:
        return False, "总报价不能为负数"
    cur = resolve_order_currency(currency)
    pf = currency_price_field(cur)
    with get_db_connection() as conn:
        row = conn.execute("SELECT offer_id, quoted_qty, inquiry_qty FROM uni_offer WHERE offer_id = ?", (offer_id,)).fetchone()
    if not row:
        return False, f"未找到报价 {offer_id}"
    d = dict(row)
    qty = int(d.get("quoted_qty") or d.get("inquiry_qty") or 1)
    if qty <= 0:
        qty = 1
    unit_price = round(rt / qty, 4)
    from Sills.db_offer import update_offer
    ok, msg = update_offer(offer_id, {pf: unit_price}, manual=True)
    if not ok:
        return False, msg
    # 同时重算所有关联该报价的客户订单汇总（update_offer 已处理，这里确保无遗漏）
    try:
        recalculate_managers_for_offer(offer_id)
    except Exception:
        pass
    return True, f"该行总报价已更新（{cur}），单价为 {unit_price}"


def get_manager_by_order_no(customer_order_no):
    """根据客户订单号获取详情"""
    with get_db_connection() as conn:
        row = conn.execute("""
            SELECT m.*, c.cli_name
            FROM uni_order_manager m
            JOIN uni_cli c ON m.cli_id = c.cli_id
            WHERE m.customer_order_no = ?
        """, (customer_order_no,)).fetchone()
        if row:
            return dict(row)
        return None


def add_manager(data):
    """创建客户订单"""
    try:
        with get_db_connection() as conn:
            manager_id = f"OM{datetime.now().strftime('%Y%m%d%H%M%S')}{uuid.uuid4().hex[:4].upper()}"
            order_date = data.get('order_date') or datetime.now().strftime("%Y-%m-%d")
            cli_id = (data.get('cli_id') or '').strip()
            if not cli_id:
                return False, "缺少客户编号"

            cli = conn.execute("SELECT cli_id FROM uni_cli WHERE cli_id = ?", (cli_id,)).fetchone()
            if not cli:
                return False, f"客户编号 {cli_id} 不存在"

            raw_order_no = (data.get('customer_order_no') or "").strip()
            customer_order_no = raw_order_no or generate_customer_order_no(order_date=order_date, conn=conn, cli_id=cli_id)

            # 检查客户订单号是否重复
            existing = conn.execute("SELECT manager_id FROM uni_order_manager WHERE customer_order_no = ?", (customer_order_no,)).fetchone()
            if existing:
                return False, f"客户订单号 {customer_order_no} 已存在"

            order_currency = resolve_order_currency(data.get('currency') or 'KRW')
            conn.execute("""
                INSERT INTO uni_order_manager (
                    manager_id, customer_order_no, order_date, cli_id, currency,
                    shipping_fee, tracking_no, query_link, mail_id, mail_notes, remark
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                manager_id, customer_order_no, order_date, cli_id, order_currency,
                float(data.get('shipping_fee') or 0),
                data.get('tracking_no', ''),
                data.get('query_link', ''),
                data.get('mail_id', ''),
                data.get('mail_notes', ''),
                data.get('remark', '')
            ))
            conn.commit()
            return True, {"manager_id": manager_id, "customer_order_no": customer_order_no}
    except Exception as e:
        return False, f"数据库错误：{str(e)}"


def sync_manager_return_amounts(manager_id: str) -> dict[str, float]:
    """根据关联退款/退邮流水自动同步订单退货字段。

    - 退款金额 refund_amount：按订单币种原币口径汇总（与订单货币单位一致；若某笔流水币种不同则折算为订单币种后求和）；
    - 退货邮费 return_shipping_fee：人民币口径；
    - 无该类关联流水时保留手工登记值。
    """
    from Sills.db_bank_ledger import convert_currency_to_rmb, convert_currency
    from Sills.base import get_exchange_rates
    krw_val, usd_val, jpy_val = get_exchange_rates()

    with get_db_connection() as conn:
        rows = conn.execute(
            """
            SELECT COALESCE(l.biz_type, 'payment') AS biz_type, l.allocation_amount, bt.currency
            FROM uni_bank_ledger l
            JOIN uni_bank_transaction bt ON l.transaction_id = bt.transaction_id
            WHERE l.manager_id = ?
            """,
            (manager_id,),
        ).fetchall()
        mrow = conn.execute(
            """
            SELECT refund_amount, return_shipping_fee,
                   COALESCE(
                       NULLIF(uni_order_manager.currency, ''),
                       (SELECT bt.currency FROM uni_bank_transaction bt WHERE uni_order_manager.transaction_code IS NOT NULL AND uni_order_manager.transaction_code <> '' AND (bt.transaction_no = uni_order_manager.transaction_code OR LTRIM(bt.transaction_no, '0') = LTRIM(uni_order_manager.transaction_code, '0')) LIMIT 1),
                       (SELECT bt2.currency FROM uni_bank_ledger l JOIN uni_bank_transaction bt2 ON l.transaction_id = bt2.transaction_id WHERE l.manager_id = uni_order_manager.manager_id AND COALESCE(l.biz_type, 'payment') = 'payment' ORDER BY l.is_primary DESC, l.created_at ASC LIMIT 1),
                       'KRW'
                   ) AS transaction_currency
            FROM uni_order_manager WHERE manager_id = ?
            """,
            (manager_id,),
        ).fetchone()
        mcur = dict(mrow) if mrow else {}
        order_cur = resolve_order_currency(mcur.get("transaction_currency"))

        refund_sum_cur = 0.0
        rship_auto_rmb = 0.0
        refund_cnt = 0
        rship_cnt = 0
        for r in rows:
            rd = dict(r)
            bt = str(rd.get("biz_type") or "payment")
            if bt == "refund":
                refund_sum_cur += convert_currency(rd.get("allocation_amount"), rd.get("currency"), order_cur, krw_val, usd_val, jpy_val)
                refund_cnt += 1
            elif bt == "return_ship":
                rship_auto_rmb += convert_currency_to_rmb(rd.get("allocation_amount"), rd.get("currency"), krw_val, usd_val, jpy_val)
                rship_cnt += 1

        final_refund = round(refund_sum_cur, 2) if refund_cnt > 0 else round(float(mcur.get("refund_amount") or 0), 2)
        final_rship = round(rship_auto_rmb, 2) if rship_cnt > 0 else round(float(mcur.get("return_shipping_fee") or 0), 2)

        conn.execute(
            "UPDATE uni_order_manager SET refund_amount = ?, return_shipping_fee = ? WHERE manager_id = ?",
            (final_refund, final_rship, manager_id),
        )
        conn.commit()

    recalculate_manager_totals(manager_id)
    return {
        "refund_amount": final_refund,
        "refund_currency": order_cur,
        "return_shipping_fee": final_rship,
        "refund_count": refund_cnt,
        "return_ship_count": rship_cnt,
    }


def update_manager(manager_id, data):
    """更新客户订单基本信息"""
    try:
        allowed_fields = ['customer_order_no', 'order_date', 'cli_id', 'currency', 'shipping_fee',
                         'customer_shipping_fee', 'return_shipping_fee', 'refund_amount',
                         'tracking_no', 'query_link', 'mail_id', 'mail_notes', 'remark',
                         'is_paid', 'is_finished', 'paid_amount']

        set_cols = []
        params = []
        for k, v in data.items():
            if k in allowed_fields:
                if k in ['is_paid', 'is_finished']:
                    set_cols.append(f"{k} = ?")
                    params.append(int(v))
                elif k in ['shipping_fee', 'customer_shipping_fee', 'paid_amount', 'return_shipping_fee', 'refund_amount']:
                    set_cols.append(f"{k} = ?")
                    params.append(float(v))
                elif k == 'currency':
                    set_cols.append("currency = ?")
                    params.append(resolve_order_currency(v))
                else:
                    set_cols.append(f"{k} = ?")
                    params.append(v)

        if not set_cols:
            return True, "无更新内容"

        sql = f"UPDATE uni_order_manager SET {', '.join(set_cols)} WHERE manager_id = ?"
        params.append(manager_id)

        with get_db_connection() as conn:
            conn.execute(sql, params)
            conn.commit()
            if any(k in data for k in ('currency', 'shipping_fee', 'customer_shipping_fee', 'return_shipping_fee', 'refund_amount')):
                try:
                    recalculate_manager_totals(manager_id)
                except Exception:
                    pass
            return True, "更新成功"
    except Exception as e:
        return False, f"数据库错误：{str(e)}"


def delete_manager(manager_id, cascade=False):
    """删除客户订单
    cascade=False: 检查引用，有则拒绝删除
    cascade=True: 级联删除关联的销售订单、报价、采购记录
    """
    try:
        with get_db_connection() as conn:
            # 获取关联的销售订单ID列表（通过 order_id）
            order_rows = conn.execute("SELECT order_id FROM uni_order_manager_rel WHERE manager_id = ?", (manager_id,)).fetchall()
            order_ids = [row[0] for row in order_rows]

            if order_ids:
                order_placeholders = ','.join(['?'] * len(order_ids))

                # 通过销售订单获取报价ID列表
                offer_rows = conn.execute(f"SELECT DISTINCT offer_id FROM uni_order WHERE order_id IN ({order_placeholders})", order_ids).fetchall()
                offer_ids = [row[0] for row in offer_rows]

                # 检查销售订单是否被采购引用
                buy_refs = conn.execute(f"SELECT buy_id FROM uni_buy WHERE order_id IN ({order_placeholders})", order_ids).fetchall()
                buy_ids = [row[0] for row in buy_refs]

                if buy_ids and not cascade:
                    return False, f"无法删除：关联的销售订单被 {len(buy_ids)} 条采购记录引用，请勾选【级联删除】选项"

                if cascade:
                    # 级联删除：先删除采购记录 -> 销售订单 -> 报价
                    if buy_ids:
                        buy_placeholders = ','.join(['?'] * len(buy_ids))
                        conn.execute(f"DELETE FROM uni_buy WHERE buy_id IN ({buy_placeholders})", buy_ids)

                    conn.execute(f"DELETE FROM uni_order WHERE order_id IN ({order_placeholders})", order_ids)

                    if offer_ids:
                        offer_placeholders = ','.join(['?'] * len(offer_ids))
                        conn.execute(f"DELETE FROM uni_offer WHERE offer_id IN ({offer_placeholders})", offer_ids)
                else:
                    # 不级联删除：只删除未被引用的销售订单
                    unreferenced_orders = [oid for oid in order_ids if not conn.execute("SELECT 1 FROM uni_buy WHERE order_id = ?", (oid,)).fetchone()]
                    if unreferenced_orders:
                        unreferenced_placeholders = ','.join(['?'] * len(unreferenced_orders))
                        conn.execute(f"DELETE FROM uni_order WHERE order_id IN ({unreferenced_placeholders})", unreferenced_orders)
                        # 获取这些销售订单关联的报价ID，如果报价不再被任何销售订单引用，也删除
                        unreferenced_offer_rows = conn.execute(f"SELECT DISTINCT offer_id FROM uni_order WHERE order_id IN ({unreferenced_placeholders})", unreferenced_orders).fetchall()
                        for offer_row in unreferenced_offer_rows:
                            offer_id = offer_row[0]
                            if not conn.execute("SELECT 1 FROM uni_order WHERE offer_id = ? AND order_id NOT IN ({})".format(unreferenced_placeholders), [offer_id] + unreferenced_orders).fetchone():
                                conn.execute("DELETE FROM uni_offer WHERE offer_id = ?", (offer_id,))

            # 删除关联记录
            conn.execute("DELETE FROM uni_order_manager_rel WHERE manager_id = ?", (manager_id,))

            # 删除附件记录
            conn.execute("DELETE FROM uni_order_attachment WHERE manager_id = ?", (manager_id,))

            # 删除客户订单
            conn.execute("DELETE FROM uni_order_manager WHERE manager_id = ?", (manager_id,))
            conn.commit()

        deleted_count = len(order_ids) if cascade else len([oid for oid in order_ids if not conn.execute("SELECT 1 FROM uni_buy WHERE order_id = ?", (oid,)).fetchone()])
        return True, f"删除成功（同时删除了 {deleted_count} 条关联销售订单）"
    except Exception as e:
        return False, f"数据库错误：{str(e)}"


def add_offer_to_manager(manager_id, offer_id):
    """添加询价记录到客户订单（自动创建销售订单）"""
    try:
        with get_db_connection() as conn:
            # 检查客户订单是否存在
            manager = conn.execute("SELECT manager_id FROM uni_order_manager WHERE manager_id = ?", (manager_id,)).fetchone()
            if not manager:
                return False, "客户订单不存在"

            # 检查询价记录是否存在
            offer = conn.execute("SELECT offer_id FROM uni_offer WHERE offer_id = ?", (offer_id,)).fetchone()
            if not offer:
                return False, "询价记录不存在"

            # 检查报价是否已关联到此客户订单（通过销售订单）
            existing_rel = conn.execute("""
                SELECT r.id FROM uni_order_manager_rel r
                JOIN uni_order o ON r.order_id = o.order_id
                WHERE r.manager_id = ? AND o.offer_id = ?
            """, (manager_id, offer_id)).fetchone()
            if existing_rel:
                return False, "该询价记录已关联到此客户订单"

            # 检查是否已有销售订单
            existing_order = conn.execute("SELECT order_id FROM uni_order WHERE offer_id = ?", (offer_id,)).fetchone()

            if existing_order:
                # 已有销售订单，直接关联
                order_id = existing_order['order_id']
            else:
                # 创建销售订单
                order_date = datetime.now().strftime("%Y-%m-%d")
                last_order = conn.execute("SELECT order_id FROM uni_order WHERE order_id LIKE 'd%' ORDER BY order_id DESC LIMIT 1").fetchone()
                if last_order:
                    try:
                        last_num = int(last_order['order_id'][1:])
                        new_num = last_num + 1
                    except:
                        new_num = 1
                else:
                    new_num = 1
                order_id = f"d{new_num:05d}"

                # 获取报价信息
                offer_data = conn.execute("SELECT * FROM uni_offer WHERE offer_id = ?", (offer_id,)).fetchone()
                offer_dict = dict(offer_data)

                conn.execute("""
                    INSERT INTO uni_order (
                        order_id, order_no, order_date, cli_id, offer_id,
                        inquiry_mpn, inquiry_brand, price_rmb, price_kwr, price_usd,
                        cost_price_rmb, is_finished, is_paid, paid_amount, return_status,
                        remark, is_transferred
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    order_id, order_id, order_date, manager['cli_id'] if 'cli_id' in manager else None, offer_id,
                    offer_dict.get('quoted_mpn') or offer_dict.get('inquiry_mpn'),
                    offer_dict.get('quoted_brand') or offer_dict.get('inquiry_brand'),
                    offer_dict.get('offer_price_rmb'), offer_dict.get('price_kwr'), offer_dict.get('price_usd'),
                    offer_dict.get('cost_price_rmb'), 0, 0, 0.0, '正常',
                    '', '未转'
                ))

            # 添加关联（通过 order_id）
            conn.execute("INSERT INTO uni_order_manager_rel (manager_id, order_id) VALUES (?, ?)", (manager_id, order_id))
            conn.commit()

            # 重新计算汇总
            recalculate_manager_totals(manager_id)

        return True, "关联成功"
    except Exception as e:
        return False, f"数据库错误：{str(e)}"


def remove_offer_from_manager(manager_id, offer_id):
    """从客户订单移除询价记录（通过销售订单）"""
    try:
        with get_db_connection() as conn:
            # 找到关联的销售订单
            result = conn.execute("""
                SELECT r.id, r.order_id FROM uni_order_manager_rel r
                JOIN uni_order o ON r.order_id = o.order_id
                WHERE r.manager_id = ? AND o.offer_id = ?
            """, (manager_id, offer_id)).fetchone()
            if not result:
                return False, "关联记录不存在"

            rel_id = result['id']
            order_id = result['order_id']

            # 删除关联记录
            conn.execute("DELETE FROM uni_order_manager_rel WHERE id = ?", (rel_id,))
            conn.commit()

            # 重新计算汇总
            recalculate_manager_totals(manager_id)

        return True, "移除成功"
    except Exception as e:
        return False, f"数据库错误：{str(e)}"


def _compute_totals_from_rows(
    rows: list,
    shipping_fee: float = 0.0,
    refund_amount: float = 0.0,
    return_shipping_fee: float = 0.0,
    refund_currency: str = 'RMB',
    fx_rates: tuple = None,
    customer_shipping_fee: float = 0.0,
) -> dict[str, float]:
    """按明细行金额汇总：
    - 人民币邮费 shipping_fee 仅计入总成本与利润；
    - 客户外币邮费 customer_shipping_fee 仅计入对应外币总报价（KRW/USD/JPY），不计入总价(RMB)与利润(RMB)。
    """
    tp = sum(round(float(dict(r).get("price_rmb") or 0) * int(dict(r).get("qty") or 1), 2) for r in rows)
    tc = sum(round(float(dict(r).get("cost_price_rmb") or 0) * int(dict(r).get("qty") or 1), 2) for r in rows) + round(float(shipping_fee or 0), 2) + round(float(return_shipping_fee or 0), 2)
    tk = sum(round(float(dict(r).get("price_kwr") or 0) * int(dict(r).get("qty") or 1), 2) for r in rows)
    tu = sum(round(float(dict(r).get("price_usd") or 0) * int(dict(r).get("qty") or 1), 2) for r in rows)
    tj = sum(round(float(dict(r).get("price_jpy") or 0) * int(dict(r).get("qty") or 1), 2) for r in rows)
    cust_ship = round(float(customer_shipping_fee or 0), 2)
    oc = resolve_order_currency(refund_currency)
    if cust_ship > 0:
        if oc == "KRW":
            tk += cust_ship
        elif oc == "USD":
            tu += cust_ship
        elif oc == "JPY":
            tj += cust_ship
    tq = sum(int(dict(r).get("qty") or 1) for r in rows)
    from Sills.db_bank_ledger import convert_currency_to_rmb
    _fx = fx_rates if fx_rates else (None, None, None)
    refund_rmb = round(convert_currency_to_rmb(refund_amount, refund_currency, *_fx), 2)
    tp, tc = round(tp, 2), round(tc, 2)
    return {
        "total_price_rmb": tp,
        "total_cost_rmb": tc,
        "total_price_kwr": round(tk, 2),
        "total_price_usd": round(tu, 2),
        "total_price_jpy": round(tj, 2),
        "net_price_rmb": round(tp - refund_rmb, 2),
        "profit_rmb": round((tp - refund_rmb) - tc, 2),
        "total_qty": tq,
        "model_count": len(rows),
    }


def _fetch_live_totals_map(conn, manager_ids: list) -> dict:
    """批量查询若干客户订单当前明细行合计（与 get_manager_offers / recalculate 同一 JOIN 链）。"""
    ids = [str(m) for m in (manager_ids or []) if m]
    if not ids:
        return {}
    ph = ",".join(["?"] * len(ids))
    rows = conn.execute(
        f"""
        SELECT r.manager_id, o.offer_price_rmb AS price_rmb, o.price_kwr, o.price_usd, o.price_jpy, o.cost_price_rmb,
               COALESCE(o.quoted_qty, 1) AS qty
        FROM uni_order_manager_rel r
        JOIN uni_order ord ON r.order_id = ord.order_id
        JOIN uni_offer o ON ord.offer_id = o.offer_id
        WHERE r.manager_id IN ({ph})
        """,
        tuple(ids),
    ).fetchall()
    grouped: dict[str, list] = {}
    for r in rows:
        d = dict(r)
        grouped.setdefault(str(d.get("manager_id")), []).append(d)
    from Sills.base import get_exchange_rates
    fx = get_exchange_rates()
    ship_rows = conn.execute(
        f"""
        SELECT manager_id, shipping_fee, customer_shipping_fee, refund_amount, return_shipping_fee,
               COALESCE(
                   NULLIF(uni_order_manager.currency, ''),
                   (SELECT bt.currency FROM uni_bank_transaction bt WHERE uni_order_manager.transaction_code IS NOT NULL AND uni_order_manager.transaction_code <> '' AND (bt.transaction_no = uni_order_manager.transaction_code OR LTRIM(bt.transaction_no, '0') = LTRIM(uni_order_manager.transaction_code, '0')) LIMIT 1),
                   (SELECT bt2.currency FROM uni_bank_ledger l JOIN uni_bank_transaction bt2 ON l.transaction_id = bt2.transaction_id WHERE l.manager_id = uni_order_manager.manager_id AND COALESCE(l.biz_type, 'payment') = 'payment' ORDER BY l.is_primary DESC, l.created_at ASC LIMIT 1),
                   'KRW'
               ) AS transaction_currency
        FROM uni_order_manager WHERE manager_id IN ({ph})
        """,
        tuple(ids),
    ).fetchall()
    ship_map = {str(dict(sr)["manager_id"]): dict(sr) for sr in ship_rows}
    out = {}
    for mid in ids:
        sm = ship_map.get(mid) or {}
        out[mid] = _compute_totals_from_rows(
            grouped.get(mid, []),
            float(sm.get("shipping_fee") or 0),
            float(sm.get("refund_amount") or 0),
            float(sm.get("return_shipping_fee") or 0),
            resolve_order_currency(sm.get("transaction_currency")),
            fx,
            customer_shipping_fee=float(sm.get("customer_shipping_fee") or 0),
        )
    return out


def _apply_live_totals_to_items(conn, items: list) -> None:
    """用当前明细实时汇总覆盖存储字段，保证读取到的汇总永远与明细行自洽（不依赖是否及时写缓存）。"""
    if not items:
        return
    m_map = _fetch_live_totals_map(conn, [it.get("manager_id") for it in items])
    for it in items:
        mid = str(it.get("manager_id") or "")
        if mid in m_map:
            it.update(m_map[mid])


def recalculate_manager_totals(manager_id):
    """重新计算并落库客户订单的汇总字段（统一按明细行四舍五入后求和）。"""
    with get_db_connection() as conn:
        totals = _fetch_live_totals_map(conn, [manager_id]).get(manager_id) or _compute_totals_from_rows([])
        conn.execute("""
            UPDATE uni_order_manager SET
                total_price_rmb = ?, total_price_kwr = ?, total_price_usd = ?, total_price_jpy = ?,
                total_cost_rmb = ?, profit_rmb = ?, model_count = ?, total_qty = ?
            WHERE manager_id = ?
        """, (totals["total_price_rmb"], totals["total_price_kwr"], totals["total_price_usd"], totals["total_price_jpy"],
              totals["total_cost_rmb"], totals["profit_rmb"], totals["model_count"], totals["total_qty"], manager_id))
        conn.commit()


def recalculate_all_manager_totals() -> int:
    """重算全部客户订单汇总缓存字段，返回处理客户订单数。"""
    with get_db_connection() as conn:
        ids = [dict(r)["manager_id"] for r in conn.execute("SELECT manager_id FROM uni_order_manager").fetchall()]
    for mid in ids:
        recalculate_manager_totals(mid)
    return len(ids)


def recalculate_managers_for_offer(offer_id: str) -> int:
    """报价价格/数量变更后，自动重算所有通过销售订单关联到该报价的客户订单汇总金额。"""
    if not offer_id:
        return 0
    try:
        with get_db_connection() as conn:
            rows = conn.execute(
                """
                SELECT DISTINCT r.manager_id
                FROM uni_order_manager_rel r
                JOIN uni_order ord ON r.order_id = ord.order_id
                WHERE ord.offer_id = ?
                """,
                (str(offer_id),),
            ).fetchall()
        mids = [dict(r)["manager_id"] for r in rows if dict(r).get("manager_id")]
        for mid in mids:
            recalculate_manager_totals(mid)
        return len(mids)
    except Exception as e:
        print(f"[OrderManager] 联动重算客户订单汇总跳过 offer={offer_id}: {e}")
        return 0


def get_manager_offers(manager_id):
    """获取客户订单关联的所有询价记录（通过销售订单）"""
    with get_db_connection() as conn:
        rows = conn.execute("""
            SELECT o.*, c.cli_name, v.vendor_name, ord.order_id,
                   COALESCE(NULLIF(TRIM(cc.salutation_short), ''), NULLIF(TRIM(cc.contact_name), ''), NULLIF(TRIM(cc.name_en), ''), '') AS cli_contact_short,
                   COALESCE(NULLIF(TRIM(o.cli_contact_email), ''), COALESCE(cc.email, '')) AS cli_contact_email,
                   COALESCE(cc.is_key, 0) AS cli_contact_is_key
            FROM uni_order_manager_rel r
            JOIN uni_order ord ON r.order_id = ord.order_id
            JOIN uni_offer o ON ord.offer_id = o.offer_id
            LEFT JOIN uni_quote q ON o.quote_id = q.quote_id
            LEFT JOIN uni_cli c ON COALESCE(o.cli_id, q.cli_id) = c.cli_id
            LEFT JOIN uni_vendor v ON o.vendor_id = v.vendor_id
            LEFT JOIN uni_cli_contact cc ON o.cli_contact_id = cc.id
            WHERE r.manager_id = ?
            ORDER BY o.created_at DESC
        """, (manager_id,)).fetchall()

        results = [dict(r) for r in rows]

        # 计算每条记录的利润、多币种报价与组合信息
        krw_val, usd_val, jpy_val = get_exchange_rates()
        for r in results:
            price = float(r.get('offer_price_rmb') or 0)
            cost = float(r.get('cost_price_rmb') or 0)
            qty = int(r.get('quoted_qty') or 1)
            r['profit'] = round((price - cost) * qty, 2)
            r['total_price'] = round(price * qty, 2)

            if not r.get('price_kwr') or float(r.get('price_kwr') or 0) == 0:
                r['price_kwr'] = round(price * krw_val, 1) if krw_val > 10 else (round(price / krw_val, 1) if krw_val else 0.0)
            if not r.get('price_usd') or float(r.get('price_usd') or 0) == 0:
                r['price_usd'] = round(price / usd_val, 3) if usd_val else 0.0
            if not r.get('price_jpy') or float(r.get('price_jpy') or 0) == 0:
                r['price_jpy'] = round(price * jpy_val, 2) if jpy_val else 0.0

            q_mpn = r.get('quoted_mpn') or r.get('inquiry_mpn') or ''
            q_brand = r.get('quoted_brand') or r.get('inquiry_brand') or ''
            q_qty = r.get('quoted_qty') if r.get('quoted_qty') not in (None, '') else (r.get('inquiry_qty') or '')
            r['combined_info'] = f"{q_mpn} | {q_brand} | {q_qty} pcs"
            r['combined_offer_info'] = (
                f"Model: {q_mpn} | "
                f"Brand: {q_brand} | "
                f"Amount(pcs): {r.get('inquiry_qty') if r.get('inquiry_qty') is not None else ''} | "
                f"Price: {r.get('offer_price_rmb') if r.get('offer_price_rmb') is not None else ''} | "
                f"DC: {r.get('date_code') or ''} | "
                f"LeadTime: {r.get('delivery_date') or ''} | "
                f"Transferred: {r.get('is_transferred') or '未转'} | "
                f"Remark: {r.get('remark') or ''}"
            )

        return results


def get_available_offers_for_manager(cli_id=None, manager_id=None):
    """获取可添加到客户订单的询价记录（未被关联到任何客户订单的）"""
    with get_db_connection() as conn:
        query = """
            SELECT o.offer_id, o.offer_date, o.quoted_mpn, o.inquiry_mpn,
                   o.offer_price_rmb, o.quoted_qty, COALESCE(o.cli_id, q.cli_id) as cli_id, c.cli_name,
                   ord.order_id
            FROM uni_offer o
            LEFT JOIN uni_quote q ON o.quote_id = q.quote_id
            LEFT JOIN uni_cli c ON COALESCE(o.cli_id, q.cli_id) = c.cli_id
            LEFT JOIN uni_order ord ON o.offer_id = ord.offer_id
            WHERE ord.order_id NOT IN (SELECT order_id FROM uni_order_manager_rel)
        """
        params = []

        if cli_id:
            query += " AND COALESCE(o.cli_id, q.cli_id) = ?"
            params.append(cli_id)

        # 如果指定了 manager_id，可以显示该客户订单已关联的询价记录
        if manager_id:
            query = query.replace(
                "WHERE ord.order_id NOT IN (SELECT order_id FROM uni_order_manager_rel)",
                """WHERE (ord.order_id NOT IN (SELECT order_id FROM uni_order_manager_rel)
                   OR ord.order_id IN (SELECT order_id FROM uni_order_manager_rel WHERE manager_id = ?))"""
            )
            params.insert(0, manager_id)

        query += " ORDER BY o.offer_date DESC LIMIT 100"

        rows = conn.execute(query, params).fetchall()
        return [dict(r) for r in rows]


def batch_import_manager_from_rows(rows_data, cli_id=None):
    """批量导入客户订单（从已解析的行数据）

    Args:
        rows_data: 已解析的行数据列表（可以是CSV解析或Excel解析的结果）
        cli_id: 默认客户编号

    支持两种格式:
    - 新格式: 日期,客户名,订单号,备注
    - 旧格式: 订单号,客户编号,日期,备注
    """
    success_count = 0
    errors = []

    try:
        if not rows_data:
            return 0, ["无数据"]

        # 跳过标题行
        start_idx = 0
        if len(rows_data[0]) > 0 and ("订单号" in str(rows_data[0][0]) or "日期" in str(rows_data[0][0])):
            start_idx = 1

        with get_db_connection() as conn:
            # 构建客户名到客户编号的映射
            cli_name_to_id = {}
            cli_rows = conn.execute("SELECT cli_id, cli_name FROM uni_cli").fetchall()
            for cli_row in cli_rows:
                cli_name_to_id[cli_row['cli_name']] = cli_row['cli_id']

            for row in rows_data[start_idx:]:
                if not row or len(row) < 1:
                    continue
                try:
                    # 检测格式：如果第一个字段是日期格式，则是新格式（仅接受 YYYY-MM-DD）
                    import re
                    first_field = row[0] if len(row) > 0 else ""
                    is_new_format = bool(re.match(r'^\d{4}-\d{1,2}-\d{1,2}$', first_field))

                    if is_new_format:
                        # 新格式：日期,客户名,订单号,备注
                        order_date = row[0] if len(row) > 0 else datetime.now().strftime("%Y-%m-%d")
                        cli_name = row[1] if len(row) > 1 else ""
                        customer_order_no = row[2] if len(row) > 2 else ""
                        remark = row[3] if len(row) > 3 else ""

                        if not customer_order_no:
                            continue

                        # 通过客户名查找客户编号
                        row_cli_id = cli_name_to_id.get(cli_name)
                        if not row_cli_id:
                            errors.append(f"{customer_order_no}: 客户名 '{cli_name}' 不存在")
                            continue
                    else:
                        # 旧格式：订单号,客户编号,日期,备注
                        customer_order_no = row[0] if len(row) > 0 else ""
                        if not customer_order_no:
                            continue

                        row_cli_id = row[1] if len(row) > 1 and row[1] else cli_id
                        if not row_cli_id:
                            errors.append(f"{customer_order_no}: 缺少客户编号")
                            continue

                        cli = conn.execute("SELECT cli_id FROM uni_cli WHERE cli_id = ?", (row_cli_id,)).fetchone()
                        if not cli:
                            errors.append(f"{customer_order_no}: 客户不存在")
                            continue

                        order_date = row[2] if len(row) > 2 else datetime.now().strftime("%Y-%m-%d")
                        remark = row[3] if len(row) > 3 else ""

                    # 检查是否已存在
                    existing = conn.execute("SELECT manager_id FROM uni_order_manager WHERE customer_order_no = ?", (customer_order_no,)).fetchone()
                    if existing:
                        errors.append(f"{customer_order_no}: 已存在")
                        continue

                    manager_id = f"OM{datetime.now().strftime('%Y%m%d%H%M%S')}{uuid.uuid4().hex[:4].upper()}"

                    conn.execute("""
                        INSERT INTO uni_order_manager (manager_id, customer_order_no, order_date, cli_id, remark)
                        VALUES (?, ?, ?, ?, ?)
                    """, (manager_id, customer_order_no, order_date, row_cli_id, remark))
                    success_count += 1

                except Exception as e:
                    errors.append(f"行处理失败：{str(e)}")

            if success_count > 0:
                conn.commit()

    except Exception as e:
        errors.append(f"导入失败：{str(e)}")

    return success_count, errors


def batch_import_manager(text, cli_id=None):
    """批量导入客户订单（从文本/CSV格式）

    支持两种格式:
    - 新格式: 日期,客户名,订单号,备注
    - 旧格式: 订单号,客户编号,日期,备注
    """
    import io, csv
    f = io.StringIO(text.strip())
    reader = csv.reader(f)
    rows_data = list(reader)
    return batch_import_manager_from_rows(rows_data, cli_id)


def batch_delete_managers(manager_ids, cascade=False):
    """批量删除客户订单
    cascade=False: 检查引用，有则拒绝删除
    cascade=True: 级联删除关联的销售订单、报价、采购记录
    """
    if not manager_ids:
        return True, "无选中记录"
    try:
        with get_db_connection() as conn:
            placeholders = ','.join(['?'] * len(manager_ids))

            # 获取关联的销售订单ID列表（通过 order_id）
            order_rows = conn.execute(f"SELECT order_id FROM uni_order_manager_rel WHERE manager_id IN ({placeholders})", manager_ids).fetchall()
            order_ids = [row[0] for row in order_rows]

            if order_ids:
                order_placeholders = ','.join(['?'] * len(order_ids))

                # 通过销售订单获取报价ID列表
                offer_rows = conn.execute(f"SELECT DISTINCT offer_id FROM uni_order WHERE order_id IN ({order_placeholders})", order_ids).fetchall()
                offer_ids = [row[0] for row in offer_rows]

                # 检查销售订单是否被采购引用
                buy_refs = conn.execute(f"SELECT buy_id FROM uni_buy WHERE order_id IN ({order_placeholders})", order_ids).fetchall()
                buy_ids = [row[0] for row in buy_refs]

                if buy_ids and not cascade:
                    return False, f"无法删除：关联的销售订单被 {len(buy_ids)} 条采购记录引用，请勾选【级联删除】选项"

                if cascade:
                    # 级联删除：先删除采购记录 -> 销售订单 -> 报价
                    if buy_ids:
                        buy_placeholders = ','.join(['?'] * len(buy_ids))
                        conn.execute(f"DELETE FROM uni_buy WHERE buy_id IN ({buy_placeholders})", buy_ids)

                    conn.execute(f"DELETE FROM uni_order WHERE order_id IN ({order_placeholders})", order_ids)

                    if offer_ids:
                        offer_placeholders = ','.join(['?'] * len(offer_ids))
                        conn.execute(f"DELETE FROM uni_offer WHERE offer_id IN ({offer_placeholders})", offer_ids)
                else:
                    # 不级联删除：只删除未被引用的销售订单
                    unreferenced_orders = []
                    for oid in order_ids:
                        if not conn.execute("SELECT 1 FROM uni_buy WHERE order_id = ?", (oid,)).fetchone():
                            unreferenced_orders.append(oid)
                    if unreferenced_orders:
                        unreferenced_placeholders = ','.join(['?'] * len(unreferenced_orders))
                        conn.execute(f"DELETE FROM uni_order WHERE order_id IN ({unreferenced_placeholders})", unreferenced_orders)

            # 删除关联记录
            conn.execute(f"DELETE FROM uni_order_manager_rel WHERE manager_id IN ({placeholders})", manager_ids)

            # 删除附件
            conn.execute(f"DELETE FROM uni_order_attachment WHERE manager_id IN ({placeholders})", manager_ids)

            # 删除客户订单
            conn.execute(f"DELETE FROM uni_order_manager WHERE manager_id IN ({placeholders})", manager_ids)
            conn.commit()
        return True, f"成功删除 {len(manager_ids)} 条客户订单"
    except Exception as e:
        return False, str(e)


# ============ 附件管理 ============

def add_attachment(manager_id, file_path, file_type, file_name):
    """添加附件记录"""
    try:
        with get_db_connection() as conn:
            conn.execute("""
                INSERT INTO uni_order_attachment (manager_id, file_path, file_type, file_name)
                VALUES (?, ?, ?, ?)
            """, (manager_id, file_path, file_type, file_name))
            conn.commit()
        return True, "附件添加成功"
    except Exception as e:
        return False, f"数据库错误：{str(e)}"


def get_attachments(manager_id):
    """获取客户订单的所有附件"""
    with get_db_connection() as conn:
        rows = conn.execute("""
            SELECT * FROM uni_order_attachment
            WHERE manager_id = ?
            ORDER BY created_at DESC
        """, (manager_id,)).fetchall()
        return [dict(r) for r in rows]


def delete_attachment(attachment_id):
    """删除附件记录"""
    try:
        with get_db_connection() as conn:
            # 获取文件路径
            row = conn.execute("SELECT file_path FROM uni_order_attachment WHERE id = ?", (attachment_id,)).fetchone()
            if not row:
                return False, "附件不存在"

            file_path = row['file_path']

            # 删除数据库记录
            conn.execute("DELETE FROM uni_order_attachment WHERE id = ?", (attachment_id,))
            conn.commit()

            # 删除文件
            import os
            if os.path.exists(file_path):
                os.remove(file_path)

        return True, "附件删除成功"
    except Exception as e:
        return False, f"删除失败：{str(e)}"


# ============ 报价转客户订单 ============

def get_manager_list_by_cli(cli_id):
    """获取指定客户的客户订单列表（用于报价转订单时选择）"""
    with get_db_connection() as conn:
        rows = conn.execute("""
            SELECT manager_id, customer_order_no, order_date, model_count, total_qty
            FROM uni_order_manager
            WHERE cli_id = ?
            ORDER BY order_date DESC, created_at DESC
            LIMIT 50
        """, (cli_id,)).fetchall()
        return [dict(r) for r in rows]


def batch_convert_offers_to_manager(offer_ids, manager_id):
    """
    批量将报价转入客户订单

    流程：
    1. 验证客户一致性
    2. 创建销售订单(uni_order)
    3. 建立客户订单与销售订单的关联(uni_order_manager_rel)
    4. 更新报价状态

    Args:
        offer_ids: 报价ID列表
        manager_id: 目标客户订单ID

    Returns:
        (success, message)
    """
    if not offer_ids:
        return False, "未选中报价记录"

    try:
        with get_db_connection() as conn:
            # 检查客户订单是否存在
            manager = conn.execute("""
                SELECT m.manager_id, m.cli_id, c.cli_name
                FROM uni_order_manager m
                JOIN uni_cli c ON m.cli_id = c.cli_id
                WHERE m.manager_id = ?
            """, (manager_id,)).fetchone()
            if not manager:
                return False, "客户订单不存在"

            manager_cli_id = manager['cli_id']
            manager_cli_name = manager['cli_name']

            # 获取报价信息并验证客户一致性
            placeholders = ','.join(['?'] * len(offer_ids))
            offers = conn.execute(f"""
                SELECT o.offer_id, o.quote_id, o.inquiry_mpn, o.quoted_mpn,
                       o.inquiry_brand, o.quoted_brand,
                       o.offer_price_rmb, o.price_kwr, o.price_usd, o.cost_price_rmb,
                       o.quoted_qty, o.is_transferred, o.manager_id,
                       q.cli_id, c.cli_name as offer_cli_name
                FROM uni_offer o
                LEFT JOIN uni_quote q ON o.quote_id = q.quote_id
                LEFT JOIN uni_cli c ON q.cli_id = c.cli_id
                WHERE o.offer_id IN ({placeholders})
            """, offer_ids).fetchall()

            success_count = 0
            errors = []
            order_date = datetime.now().strftime("%Y-%m-%d")

            for offer in offers:
                offer_data = dict(offer)

                # 检查是否已转入其他客户订单
                if offer_data.get('manager_id') and offer_data['manager_id'] != manager_id:
                    errors.append(f"{offer_data['offer_id']}: 已转入其他客户订单")
                    continue

                # 检查是否已存在销售订单
                existing_order = conn.execute(
                    "SELECT order_id FROM uni_order WHERE offer_id = ?",
                    (offer_data['offer_id'],)
                ).fetchone()
                if existing_order:
                    # 检查是否已关联到此客户订单
                    existing_rel = conn.execute(
                        "SELECT id FROM uni_order_manager_rel WHERE manager_id = ? AND order_id = ?",
                        (manager_id, existing_order['order_id'])
                    ).fetchone()
                    if existing_rel:
                        errors.append(f"{offer_data['offer_id']}: 已存在关联的销售订单")
                        continue
                    # 已有销售订单但未关联，建立关联
                    conn.execute("""
                        INSERT INTO uni_order_manager_rel (manager_id, order_id)
                        VALUES (?, ?)
                    """, (manager_id, existing_order['order_id']))
                    conn.execute("UPDATE uni_offer SET manager_id = ?, is_transferred = '已转' WHERE offer_id = ?",
                                (manager_id, offer_data['offer_id']))
                    success_count += 1
                    continue

                # 验证客户一致性
                offer_cli_id = offer_data.get('cli_id')
                if offer_cli_id and offer_cli_id != manager_cli_id:
                    errors.append(f"{offer_data['offer_id']}: 客户不匹配（报价客户: {offer_data.get('offer_cli_name', '未知')}，目标客户: {manager_cli_name}）")
                    continue

                # 生成递增的5位数销售订单编号
                last_order = conn.execute("SELECT order_id FROM uni_order WHERE order_id LIKE 'd%' ORDER BY order_id DESC LIMIT 1").fetchone()
                if last_order:
                    try:
                        last_num = int(last_order['order_id'][1:])
                        new_num = last_num + 1
                    except:
                        new_num = 1
                else:
                    new_num = 1
                order_id = f"d{new_num:05d}"

                # 创建销售订单
                conn.execute("""
                    INSERT INTO uni_order (
                        order_id, order_no, order_date, cli_id, offer_id,
                        inquiry_mpn, inquiry_brand, price_rmb, price_kwr, price_usd,
                        cost_price_rmb, is_finished, is_paid, paid_amount, return_status,
                        remark, is_transferred
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    order_id, order_id, order_date, manager_cli_id, offer_data['offer_id'],
                    offer_data['quoted_mpn'] or offer_data['inquiry_mpn'],
                    offer_data['quoted_brand'] or offer_data['inquiry_brand'],
                    offer_data['offer_price_rmb'], offer_data['price_kwr'], offer_data['price_usd'],
                    offer_data['cost_price_rmb'], 0, 0, 0.0, '正常',
                    '', '未转'
                ))

                # 建立客户订单与销售订单的关联
                conn.execute("""
                    INSERT INTO uni_order_manager_rel (manager_id, order_id)
                    VALUES (?, ?)
                """, (manager_id, order_id))

                # 更新报价状态
                conn.execute("""
                    UPDATE uni_offer SET manager_id = ?, is_transferred = '已转'
                    WHERE offer_id = ?
                """, (manager_id, offer_data['offer_id']))

                success_count += 1

            if success_count > 0:
                conn.commit()

            if success_count == 0 and errors:
                return False, errors[0]

            return True, f"成功转入 {success_count} 条报价" + (f" (失败 {len(errors)} 条)" if errors else "")

    except Exception as e:
        return False, f"数据库错误：{str(e)}"


def get_manager_orders_for_purchase(manager_id):
    """获取客户订单中可用于转采购的销售订单（排除已转采购的）"""
    with get_db_connection() as conn:
        rows = conn.execute("""
            SELECT o.offer_id, o.inquiry_mpn as inquiry_mpn, o.quoted_mpn as quoted_mpn, COALESCE(NULLIF(o.quoted_brand, ''), o.inquiry_brand) as buy_brand, o.offer_price_rmb as price_rmb, o.price_usd,
                   o.cost_price_rmb, q.cli_id, c.cli_name, ord.order_id,
                   o.quoted_qty, o.date_code, o.delivery_date,
                   v.vendor_id, v.vendor_name, m.customer_order_no,
                   CASE WHEN bu.buy_id IS NOT NULL THEN 1 ELSE 0 END as is_purchased
            FROM uni_order_manager_rel r
            JOIN uni_order ord ON r.order_id = ord.order_id
            JOIN uni_offer o ON ord.offer_id = o.offer_id
            JOIN uni_order_manager m ON r.manager_id = m.manager_id
            LEFT JOIN uni_quote q ON o.quote_id = q.quote_id
            LEFT JOIN uni_cli c ON q.cli_id = c.cli_id
            LEFT JOIN uni_vendor v ON o.vendor_id = v.vendor_id
            LEFT JOIN uni_buy bu ON bu.order_id = ord.order_id
            WHERE r.manager_id = ?
            ORDER BY o.created_at DESC
        """, (manager_id,)).fetchall()
        return [dict(r) for r in rows]


def get_all_manager_orders_for_purchase(manager_ids):
    """批量获取多个客户订单的销售订单用于转采购（排除已转采购的）"""
    if not manager_ids:
        return []

    with get_db_connection() as conn:
        placeholders = ','.join(['?'] * len(manager_ids))
        rows = conn.execute(f"""
            SELECT o.offer_id, o.inquiry_mpn as inquiry_mpn, o.quoted_mpn as quoted_mpn, COALESCE(NULLIF(o.quoted_brand, ''), o.inquiry_brand) as buy_brand, o.offer_price_rmb as price_rmb, o.price_usd,
                   o.cost_price_rmb, COALESCE(o.cli_id, q.cli_id) as cli_id, c.cli_name, ord.order_id,
                   o.quoted_qty, o.date_code, o.delivery_date,
                   v.vendor_id, v.vendor_name, r.manager_id, m.customer_order_no,
                   CASE WHEN bu.buy_id IS NOT NULL THEN 1 ELSE 0 END as is_purchased
            FROM uni_order_manager_rel r
            JOIN uni_order ord ON r.order_id = ord.order_id
            JOIN uni_offer o ON ord.offer_id = o.offer_id
            JOIN uni_order_manager m ON r.manager_id = m.manager_id
            LEFT JOIN uni_quote q ON o.quote_id = q.quote_id
            LEFT JOIN uni_cli c ON COALESCE(o.cli_id, q.cli_id) = c.cli_id
            LEFT JOIN uni_vendor v ON o.vendor_id = v.vendor_id
            LEFT JOIN uni_buy bu ON bu.order_id = ord.order_id
            WHERE r.manager_id IN ({placeholders})
            ORDER BY o.created_at DESC
        """, manager_ids).fetchall()
        # 只返回未转采购的
        return [dict(r) for r in rows if not r.get('is_purchased')]


def batch_link_transactions(manager_ids, emp_id=None):
    """
    批量补关联银行流水（支持共享流水按比例分配）

    根据订单的 transaction_code 字段查找对应的银行流水并建立关联
    同一 transaction_code 关联多个订单时，按各订单金额比例分配

    Args:
        manager_ids: 客户订单ID列表
        emp_id: 操作员工ID

    Returns:
        {
            'linked_count': 已关联数量,
            'skipped_count': 无交易编码或已关联数量,
            'failed_count': 失败数量,
            'details': [
                {'manager_id': xxx, 'order_no': xxx, 'status': 'linked/skipped/failed', 'message': xxx}
            ]
        }
    """
    result = {
        'linked_count': 0,
        'skipped_count': 0,
        'failed_count': 0,
        'details': []
    }

    if not manager_ids:
        return result

    from Sills.db_bank_ledger import create_ledger

    with get_db_connection() as conn:
        # 先收集所有订单信息，按 transaction_code 分组
        orders_by_tx = {}  # {transaction_code: [{'manager_id', 'order_no', 'amount'}, ...]}
        order_info = {}  # {manager_id: {'transaction_code', 'order_no', ...}}

        for manager_id in manager_ids:
            manager = conn.execute("""
                SELECT m.manager_id, m.customer_order_no, m.transaction_code,
                       m.total_price_rmb, m.total_price_kwr, m.total_price_jpy, m.total_price_usd
                FROM uni_order_manager m
                WHERE m.manager_id = ?
            """, (manager_id,)).fetchone()

            if not manager:
                result['failed_count'] += 1
                result['details'].append({
                    'manager_id': manager_id,
                    'order_no': '-',
                    'status': 'failed',
                    'message': '订单不存在'
                })
                continue

            transaction_code = manager['transaction_code']
            order_no = manager['customer_order_no']

            # 检查是否有交易编码
            if not transaction_code:
                result['skipped_count'] += 1
                result['details'].append({
                    'manager_id': manager_id,
                    'order_no': order_no,
                    'status': 'skipped',
                    'message': '无交易编码'
                })
                continue

            # 检查是否已关联流水
            existing_ledger = conn.execute("""
                SELECT ledger_id FROM uni_bank_ledger WHERE manager_id = ?
            """, (manager_id,)).fetchone()

            if existing_ledger:
                result['skipped_count'] += 1
                result['details'].append({
                    'manager_id': manager_id,
                    'order_no': order_no,
                    'status': 'skipped',
                    'message': '已存在流水关联'
                })
                continue

            # 订单金额统一用 RMB 总价作为权重基准，后面按比例换算到流水币种再分配
            order_amount = float(manager['total_price_rmb'] or 0)

            # 收集订单信息
            order_info[manager_id] = {
                'transaction_code': transaction_code,
                'order_no': order_no,
                'amount': order_amount
            }

            norm_tx_code = str(transaction_code).strip().lstrip('0') or str(transaction_code).strip()
            if norm_tx_code not in orders_by_tx:
                orders_by_tx[norm_tx_code] = []
            orders_by_tx[norm_tx_code].append({
                'manager_id': manager_id,
                'order_no': order_no,
                'amount': order_amount
            })

        # 按归一化后的 transaction_code 分组处理银行流水关联
        for transaction_code, orders in orders_by_tx.items():
            # 查找银行流水（兼容前导 0 差异）
            tx = conn.execute("""
                SELECT transaction_id, transaction_amount, currency
                FROM uni_bank_transaction
                WHERE transaction_no = ? OR ledger_no = ?
                   OR LTRIM(transaction_no, '0') = ? OR LTRIM(ledger_no, '0') = ?
                LIMIT 1
            """, (transaction_code, transaction_code, transaction_code, transaction_code)).fetchone()

            if not tx:
                for o in orders:
                    result['failed_count'] += 1
                    result['details'].append({
                        'manager_id': o['manager_id'],
                        'order_no': o['order_no'],
                        'status': 'failed',
                        'message': f'未找到交易编码 {transaction_code} 对应的银行流水'
                    })
                continue

            transaction_id = tx['transaction_id']
            tx_currency = str(tx['currency'] or 'CNY').strip().upper()
            tx_amount = float(tx['transaction_amount'] or 0)

            # 计算订单总金额
            total_order_amount = sum(o['amount'] for o in orders)

            # 检查已有分配（其他订单可能已分配）
            existing_allocations = conn.execute("""
                SELECT manager_id, allocation_amount
                FROM uni_bank_ledger
                WHERE transaction_id = ?
            """, (transaction_id,)).fetchall()

            allocated_amount = sum(float(a['allocation_amount'] or 0) for a in existing_allocations)
            remaining_amount = tx_amount - allocated_amount

            # 过滤掉已分配的订单
            unassigned_orders = [o for o in orders if not any(a['manager_id'] == o['manager_id'] for a in existing_allocations)]

            if not unassigned_orders:
                # 所有订单都已分配
                continue

            if remaining_amount <= 0.01:
                # 流水已全额分配
                for o in unassigned_orders:
                    result['failed_count'] += 1
                    result['details'].append({
                        'manager_id': o['manager_id'],
                        'order_no': o['order_no'],
                        'status': 'failed',
                        'message': f'关联失败: 分配金额超出剩余可分配金额（剩余：{remaining_amount:.2f}）'
                    })
                continue

            # 按比例计算分配金额
            unassigned_total = sum(o['amount'] for o in unassigned_orders)

            from Sills.db_bank_ledger import convert_currency
            # 先将各未分配订单的 RMB 金额折算到流水原币币种，保证分摊与 min() 在同一种货币下计算
            amounts_in_tx_cur = [convert_currency(o['amount'], 'RMB', tx_currency) for o in unassigned_orders]
            unassigned_tx_sum = sum(amounts_in_tx_cur)

            for o, o_amt_tx in zip(unassigned_orders, amounts_in_tx_cur):
                if unassigned_tx_sum > 0 and o_amt_tx > 0:
                    allocation_amount = round(remaining_amount * (o_amt_tx / unassigned_tx_sum), 2)
                elif o_amt_tx > 0:
                    allocation_amount = min(round(o_amt_tx, 2), round(remaining_amount, 2))
                else:
                    allocation_amount = round(remaining_amount / len(unassigned_orders), 2)

                # 创建关联
                success, ledger_result = create_ledger(
                    transaction_id=transaction_id,
                    manager_id=o['manager_id'],
                    allocation_amount=allocation_amount,
                    is_primary=1 if len(unassigned_orders) == 1 else 0,  # 多订单时都为次要
                    match_type='manual',
                    created_by=emp_id,
                    remark=f'批量补关联，交易编码: {transaction_code}'
                )

                if success:
                    result['linked_count'] += 1
                    result['details'].append({
                        'manager_id': o['manager_id'],
                        'order_no': o['order_no'],
                        'status': 'linked',
                        'message': f'成功关联流水 {transaction_code}, 金额 {allocation_amount:.2f}'
                    })
                else:
                    result['failed_count'] += 1
                    result['details'].append({
                        'manager_id': o['manager_id'],
                        'order_no': o['order_no'],
                        'status': 'failed',
                        'message': f'关联失败: {ledger_result}'
                    })

    return result


def get_all_managers_for_export():
    """全量导出客户订单明细（与历史订单导入模板20列完全一致；无关联明细的订单也保留一行）"""
    query = """
    SELECT
        m.order_date,
        COALESCE(
            NULLIF(m.transaction_code, ''),
            (
                SELECT COALESCE(NULLIF(bt.transaction_no, ''), bt.ledger_no)
                FROM uni_bank_ledger l
                JOIN uni_bank_transaction bt ON l.transaction_id = bt.transaction_id
                WHERE l.manager_id = m.manager_id
                ORDER BY l.is_primary DESC, l.created_at ASC
                LIMIT 1
            ),
            ''
        ) AS transaction_code,
        COALESCE(o.offer_id, ord.offer_id, '') AS offer_id,
        m.customer_order_no,
        COALESCE(c.cli_name, '') AS cli_name,
        COALESCE(o.inquiry_mpn, ord.inquiry_mpn, '') AS inquiry_mpn,
        COALESCE(o.quoted_mpn, ord.inquiry_mpn, '') AS quoted_mpn,
        COALESCE(o.inquiry_brand, ord.inquiry_brand, '') AS inquiry_brand,
        COALESCE(o.quoted_brand, ord.inquiry_brand, '') AS quoted_brand,
        o.inquiry_qty,
        o.quoted_qty,
        o.target_price_rmb,
        COALESCE(o.cost_price_rmb, ord.cost_price_rmb) AS cost_price_rmb,
        COALESCE(o.offer_price_rmb, ord.price_rmb) AS offer_price_rmb,
        COALESCE(o.price_kwr, ord.price_kwr) AS price_kwr,
        COALESCE(o.price_usd, ord.price_usd) AS price_usd,
        o.price_jpy,
        COALESCE(o.date_code, '') AS date_code,
        COALESCE(o.delivery_date, '') AS delivery_date,
        COALESCE(NULLIF(o.remark, ''), NULLIF(ord.remark, ''), m.remark, '') AS remark
    FROM uni_order_manager m
    LEFT JOIN uni_cli c ON m.cli_id = c.cli_id
    LEFT JOIN uni_order_manager_rel r ON m.manager_id = r.manager_id
    LEFT JOIN uni_order ord ON r.order_id = ord.order_id
    LEFT JOIN uni_offer o ON ord.offer_id = o.offer_id
    ORDER BY m.order_date DESC, m.created_at DESC, m.customer_order_no DESC, r.id ASC
    """
    with get_db_connection() as conn:
        rows = conn.execute(query).fetchall()
        return [dict(row) for row in rows]
