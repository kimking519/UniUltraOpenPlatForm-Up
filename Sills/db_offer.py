import sqlite3
import uuid
import csv
import io
from datetime import datetime
from Sills.base import get_db_connection, get_exchange_rates

def get_recent_offer_clients(limit=10):
    """查询全系统最近新增报价使用过的客户，去重后按最近时间排序"""
    with get_db_connection() as conn:
        rows = conn.execute("""
            SELECT COALESCE(o.cli_id, q.cli_id) AS cli_id, c.cli_name,
                   MAX(o.created_at) AS last_used_at
            FROM uni_offer o
            LEFT JOIN uni_quote q ON o.quote_id = q.quote_id
            JOIN uni_cli c ON COALESCE(o.cli_id, q.cli_id) = c.cli_id
            WHERE o.created_at IS NOT NULL
            GROUP BY COALESCE(o.cli_id, q.cli_id), c.cli_name
            ORDER BY last_used_at DESC
            LIMIT ?
        """, (limit,)).fetchall()
        return [dict(row) for row in rows]


def get_frequent_trading_clients(limit=10):
    """查询经常交易的客户（按客户订单数降序，同次数按最近交易时间降序）"""
    with get_db_connection() as conn:
        rows = conn.execute("""
            SELECT c.cli_id, c.cli_name,
                   COUNT(*) AS order_cnt,
                   MAX(m.created_at) AS last_order_at
            FROM uni_order_manager m
            JOIN uni_cli c ON m.cli_id = c.cli_id
            GROUP BY c.cli_id, c.cli_name
            ORDER BY order_cnt DESC, last_order_at DESC
            LIMIT ?
        """, (limit,)).fetchall()
        return [dict(row) for row in rows]


def count_empty_customer_offers() -> int:
    """统计客户为空的报价条数（报价自身 cli_id 为空且关联询价 quote 也无 cli_id）。"""
    sql = """
    SELECT COUNT(*)
    FROM uni_offer o
    LEFT JOIN uni_quote q ON o.quote_id = q.quote_id
    WHERE COALESCE(NULLIF(TRIM(o.cli_id), ''), NULLIF(TRIM(q.cli_id), '')) IS NULL
    """
    with get_db_connection() as conn:
        row = conn.execute(sql).fetchone()
        return int(row[0] or 0) if row else 0


def get_offer_list(page=1, page_size=10, search_kw="", start_date="", end_date="", cli_id="", is_transferred="", status="", price_filter="", has_customer_order=""):
    offset = (page - 1) * page_size

    base_query = """
    FROM uni_offer o
    LEFT JOIN uni_vendor v ON o.vendor_id = v.vendor_id
    LEFT JOIN uni_emp e ON o.emp_id = e.emp_id
    LEFT JOIN uni_quote q ON o.quote_id = q.quote_id
    LEFT JOIN uni_cli c ON COALESCE(NULLIF(TRIM(o.cli_id), ''), NULLIF(TRIM(q.cli_id), '')) = c.cli_id
    LEFT JOIN uni_cli_contact cc ON o.cli_contact_id = cc.id
    WHERE (o.inquiry_mpn LIKE ? OR o.quoted_mpn LIKE ? OR o.offer_id LIKE ? OR o.quote_id LIKE ? OR v.vendor_name LIKE ? OR e.emp_name LIKE ? OR c.cli_name LIKE ? OR COALESCE(o.cli_contact_email, '') LIKE ? OR COALESCE(cc.salutation_short, '') LIKE ? OR COALESCE(cc.contact_name, '') LIKE ? OR COALESCE(cc.name_en, '') LIKE ?)
    """
    params = [f"%{search_kw}%"] * 11

    if start_date:
        base_query += " AND o.offer_date >= ?"
        params.append(start_date)
    if end_date:
        base_query += " AND o.offer_date <= ?"
        params.append(end_date)
    if cli_id == "__EMPTY__":
        # 空客户筛选：报价自身客户与关联询价客户均为空（NULL 或空字符串）
        base_query += " AND COALESCE(NULLIF(TRIM(o.cli_id), ''), NULLIF(TRIM(q.cli_id), '')) IS NULL"
    elif cli_id:
        # 与页面展示一致：优先报价自己的客户(o.cli_id)，空则回退到询价表的客户(q.cli_id)
        base_query += " AND COALESCE(NULLIF(TRIM(o.cli_id), ''), NULLIF(TRIM(q.cli_id), '')) = ?"
        params.append(cli_id)
    if is_transferred:
        base_query += " AND o.is_transferred = ?"
        params.append(is_transferred)
    if status:
        base_query += " AND o.status = ?"
        params.append(status)
    if price_filter == "zero":
        base_query += " AND COALESCE(o.offer_price_rmb, 0) <= 0"
    elif price_filter == "positive":
        base_query += " AND COALESCE(o.offer_price_rmb, 0) > 0"
    elif price_filter == "cost_zero":
        base_query += " AND COALESCE(o.cost_price_rmb, 0) <= 0"
    elif price_filter == "cost_gt_offer":
        base_query += " AND COALESCE(o.cost_price_rmb, 0) > COALESCE(o.offer_price_rmb, 0)"
    if has_customer_order == '1':
        base_query += " AND EXISTS (SELECT 1 FROM uni_order uo JOIN uni_order_manager_rel ur ON ur.order_id = uo.order_id WHERE uo.offer_id = o.offer_id)"
    elif has_customer_order == '0':
        base_query += " AND NOT EXISTS (SELECT 1 FROM uni_order uo JOIN uni_order_manager_rel ur ON ur.order_id = uo.order_id WHERE uo.offer_id = o.offer_id)"

    query = f"""
    SELECT o.*, v.vendor_name, e.emp_name, c.cli_name, COALESCE(NULLIF(TRIM(o.cli_id), ''), NULLIF(TRIM(q.cli_id), ''), NULLIF(TRIM(c.cli_id), '')) as cli_id, c.margin_rate,
           COALESCE(NULLIF(TRIM(cc.salutation_short), ''), NULLIF(TRIM(cc.contact_name), ''), NULLIF(TRIM(cc.name_en), ''), '') AS cli_contact_name,
           COALESCE(NULLIF(TRIM(o.cli_contact_email), ''), COALESCE(cc.email, '')) AS cli_contact_email,
           COALESCE(cc.is_key, 0) AS cli_contact_is_key,
           COALESCE(cc.is_pi_recipient, 0) AS cli_contact_is_pi,
           o.status, o.target_price_rmb,
           (COALESCE(o.quoted_mpn, '') || ' | ' || COALESCE(o.quoted_brand, '') || ' | ' || COALESCE(CAST(o.quoted_qty AS TEXT), '') || ' pcs') as combined_info,
           ('Model: ' || COALESCE(o.quoted_mpn, '') || ' | ' ||
            'Brand: ' || COALESCE(o.quoted_brand, '') || ' | ' ||
            'Amount(pcs): ' || COALESCE(CAST(o.inquiry_qty AS TEXT), '') || ' | ' ||
            'Price: ' || COALESCE(CAST(o.offer_price_rmb AS TEXT), '') || ' | ' ||
            'DC: ' || COALESCE(o.date_code, '') || ' | ' ||
            'LeadTime: ' || COALESCE(o.delivery_date, '') || ' | ' ||
            'Transferred: ' || COALESCE(o.is_transferred, '未转') || ' | ' ||
            'Remark: ' || COALESCE(o.remark, '')) as combined_offer_info,
            ROUND(CAST(o.offer_price_rmb - o.cost_price_rmb AS numeric), 3) as profit,
            CAST(ROUND(CAST((o.offer_price_rmb - o.cost_price_rmb) * o.quoted_qty AS numeric), 0) AS INTEGER) as total_profit
    {base_query}
    ORDER BY o.offer_date DESC, o.created_at DESC, o.offer_id DESC
    LIMIT ? OFFSET ?
    """

    count_query = f"SELECT COUNT(*) {base_query}"

    with get_db_connection() as conn:
        total = conn.execute(count_query, params).fetchone()[0]
        items = conn.execute(query, params + [page_size, offset]).fetchall()

        results = []
        for row in items:
            d = dict(row)
            results.append({k: ("" if v is None else v) for k, v in d.items()})

        for r in results:
            remark = r.get('remark') or ""
            r['remark'] = remark.replace(' | ', '\n').replace('|', '\n')
            try:
                r['offer_price_rmb'] = round(float(r.get('offer_price_rmb') or 0.0), 4)
            except Exception:
                r['offer_price_rmb'] = 0.0

        # 批量统计当前页型号 1 年内的历史报价提醒（单次聚合查询，不改表结构）
        _attach_mpn_year_history_hints(conn, results)

        # 批量附加每个 offer_id 对应的供应商报价记录数与选定状态
        try:
            from Sills.db_supplier_quote import get_quote_counts_by_offer_ids
            sq_map = get_quote_counts_by_offer_ids([r.get("offer_id") for r in results])
            for r in results:
                info = sq_map.get(str(r.get("offer_id") or "").strip()) or {}
                r["sq_count"] = int(info.get("count") or 0)
                r["sq_has_selected"] = int(info.get("has_selected") or 0)
                r["sq_min_cost_rmb"] = info.get("min_cost_rmb")
        except Exception:
            for r in results:
                r["sq_count"] = 0
                r["sq_has_selected"] = 0
                r["sq_min_cost_rmb"] = None

        return results, total


def _attach_mpn_year_history_hints(conn, results):
    """为报价列表的每一行附加「该条报价之前 1 年内」历史报价小字提醒（仅往前统计，不往后）"""
    if not results:
        return
    from datetime import datetime, timedelta

    def _parse_date(val):
        s = str(val or "").strip()[:10]
        if not s:
            return None
        try:
            return datetime.strptime(s, "%Y-%m-%d")
        except Exception:
            return None

    mpn_set = set()
    page_dates = []
    for r in results:
        for k in ("inquiry_mpn", "quoted_mpn"):
            val = str(r.get(k) or "").strip().upper()
            if val:
                mpn_set.add(val)
        dt = _parse_date(r.get("offer_date"))
        if dt:
            page_dates.append(dt)

    if not mpn_set:
        for r in results:
            r["mpn_history_hint"] = None
        return

    min_page_dt = min(page_dates) if page_dates else datetime.now()
    max_page_dt = max(page_dates) if page_dates else datetime.now()
    cutoff_date = (min_page_dt - timedelta(days=365)).strftime("%Y-%m-%d")
    upper_date = max_page_dt.strftime("%Y-%m-%d")

    mpn_list = list(mpn_set)
    placeholders = ",".join("?" * len(mpn_list))

    hist_rows = conn.execute(
        f"""
        SELECT o.offer_id, o.offer_date, o.created_at, o.inquiry_mpn, o.quoted_mpn,
               o.cost_price_rmb, o.offer_price_rmb, o.price_kwr, o.price_usd, o.is_transferred,
               COALESCE(NULLIF(TRIM(o.cli_id), ''), NULLIF(TRIM(q.cli_id), '')) AS resolved_cli_id,
               c.cli_name AS resolved_cli_name
        FROM uni_offer o
        LEFT JOIN uni_quote q ON o.quote_id = q.quote_id
        LEFT JOIN uni_cli c ON COALESCE(NULLIF(TRIM(o.cli_id), ''), NULLIF(TRIM(q.cli_id), '')) = c.cli_id
        WHERE o.offer_date >= ? AND o.offer_date <= ?
          AND (
              UPPER(TRIM(COALESCE(o.inquiry_mpn, ''))) IN ({placeholders})
              OR UPPER(TRIM(COALESCE(o.quoted_mpn, ''))) IN ({placeholders})
          )
        ORDER BY o.offer_date DESC, o.created_at DESC, o.offer_id DESC
        """,
        [cutoff_date, upper_date] + mpn_list + mpn_list
    ).fetchall()

    # 按归一化型号建索引
    by_mpn = {}
    for hr in hist_rows:
        hd = dict(hr)
        hd["_date_str"] = str(hd.get("offer_date") or "").strip()[:10]
        hd["_created_str"] = str(hd.get("created_at") or "").strip()
        keys = set()
        for k in ("inquiry_mpn", "quoted_mpn"):
            v = str(hd.get(k) or "").strip().upper()
            if v:
                keys.add(v)
        for mk in keys:
            by_mpn.setdefault(mk, []).append(hd)

    def _fmt_price(val, prefix="¥", decimals=4):
        try:
            num = float(val or 0)
            if num <= 0:
                return ""
            return f"{prefix}{num:.{decimals}f}".rstrip("0").rstrip(".")
        except Exception:
            return ""

    def _build_hover_tip(latest, cur_cli_name=""):
        cost_rmb = _fmt_price(latest.get("cost_price_rmb"), "¥", 4) or "-"
        offer_rmb = _fmt_price(latest.get("offer_price_rmb"), "¥", 4) or "-"
        offer_krw = _fmt_price(latest.get("price_kwr"), "₩", 1) or "-"
        offer_usd = _fmt_price(latest.get("price_usd"), "$", 3) or "-"
        oid = latest.get("offer_id") or ""
        odate = latest.get("offer_date") or ""
        company = str(latest.get("resolved_cli_name") or "").strip() or str(latest.get("resolved_cli_id") or "").strip() or "未填写客户"
        cur_company = str(cur_cli_name or "").strip()
        cur_line = f"当前行公司：{cur_company}\n" if cur_company and cur_company != company else ""
        return (
            f"历史报价单 {oid} ({odate})\n"
            f"公司：{company}\n"
            f"{cur_line}"
            f"成本RMB: {cost_rmb}\n"
            f"报价RMB: {offer_rmb}\n"
            f"报价KRW: {offer_krw}\n"
            f"报价USD: {offer_usd}\n"
            f"点击「历史报价覆盖」覆盖报价/成本/型号/品牌/批号/交期/供应商/备注（不改当前行客户）"
        )

    for r in results:
        row_id = str(r.get("offer_id") or "")
        row_cli = str(r.get("cli_id") or "").strip()
        row_dt = _parse_date(r.get("offer_date"))
        primary_mpn = str(r.get("inquiry_mpn") or r.get("quoted_mpn") or "").strip().upper()
        if not primary_mpn or primary_mpn not in by_mpn or not row_dt:
            r["mpn_history_hint"] = None
            continue

        row_date_str = row_dt.strftime("%Y-%m-%d")
        row_created_str = str(r.get("created_at") or "").strip()
        row_min_date_str = (row_dt - timedelta(days=365)).strftime("%Y-%m-%d")

        # 严格往前统计：[row_date - 365天, row_date]，且早于当前这条记录（不统计之后的报价）
        matched = []
        for h in by_mpn[primary_mpn]:
            h_id = str(h.get("offer_id") or "")
            if h_id == row_id:
                continue
            h_date = h["_date_str"]
            if not h_date or h_date < row_min_date_str or h_date > row_date_str:
                continue
            if h_date == row_date_str:
                # 同一天的报价仅统计更早创建的记录
                if (h["_created_str"], h_id) >= (row_created_str, row_id):
                    continue
            matched.append(h)

        if not matched:
            r["mpn_history_hint"] = None
            continue

        same_cli = [h for h in matched if row_cli and str(h.get("resolved_cli_id") or "").strip() == row_cli]
        if same_cli:
            latest = same_cli[0]
            price_str = _fmt_price(latest.get("offer_price_rmb"))
            has_order = any(str(h.get("is_transferred") or "") == "已转" for h in same_cli)
            parts = [f"年内{len(same_cli)}次"]
            if price_str:
                parts.append(f"{price_str} ({latest.get('offer_date') or ''})")
            elif latest.get("offer_date"):
                parts.append(f"{latest.get('offer_date')}")
            if has_order:
                parts.append("曾成单")
            r["mpn_history_hint"] = {
                "type": "same_cli",
                "count": len(same_cli),
                "source_offer_id": latest.get("offer_id") or "",
                "latest_price": price_str,
                "latest_date": latest.get("offer_date") or "",
                "latest_company": str(latest.get("resolved_cli_name") or "").strip(),
                "hover_tip": _build_hover_tip(latest, r.get("cli_name")),
                "text": "，".join(parts),
            }
        else:
            latest = matched[0]
            price_str = _fmt_price(latest.get("offer_price_rmb"))
            has_order = any(str(h.get("is_transferred") or "") == "已转" for h in matched)
            parts = [f"年内{len(matched)}次"]
            if price_str:
                parts.append(f"{price_str} ({latest.get('offer_date') or ''})")
            elif latest.get("offer_date"):
                parts.append(f"{latest.get('offer_date')}")
            if has_order:
                parts.append("曾成单")
            r["mpn_history_hint"] = {
                "type": "other_cli",
                "count": len(matched),
                "source_offer_id": latest.get("offer_id") or "",
                "latest_price": price_str,
                "latest_date": latest.get("offer_date") or "",
                "latest_company": str(latest.get("resolved_cli_name") or "").strip(),
                "hover_tip": _build_hover_tip(latest, r.get("cli_name")),
                "text": "，".join(parts),
            }


def copy_offer_from_history(target_offer_id: str, source_offer_id: str):
    """将历史报价的字段值原样拷贝到当前报价行（不按当前汇率重算，保持价格字段一模一样）"""
    src = get_offer_by_id(source_offer_id)
    if not src:
        return False, f"未找到历史报价单 {source_offer_id}"

    payload = {}
    for field in ("quoted_mpn", "quoted_brand", "date_code", "delivery_date", "vendor_id", "remark"):
        val = src.get(field)
        if val is not None and str(val).strip() != "":
            payload[field] = val

    for num_field in ("cost_price_rmb", "offer_price_rmb", "price_kwr", "price_usd", "price_jpy"):
        val = src.get(num_field)
        if val is not None and str(val).strip() != "":
            try:
                payload[num_field] = float(val)
            except Exception:
                pass

    if payload.get("offer_price_rmb", 0) > 0:
        payload["status"] = "已报价"
    elif src.get("status"):
        payload["status"] = src.get("status")

    if not payload:
        return False, "历史报价单无可用报价数据"

    set_clauses = [f"{k} = ?" for k in payload.keys()]
    values = list(payload.values()) + [target_offer_id]
    try:
        with get_db_connection() as conn:
            res = conn.execute(
                f"UPDATE uni_offer SET {', '.join(set_clauses)} WHERE offer_id = ?",
                values
            )
            conn.commit()
            if res.rowcount <= 0:
                return False, f"未找到目标报价单 {target_offer_id}"
        try:
            from Sills.db_order_manager import recalculate_managers_for_offer
            recalculate_managers_for_offer(target_offer_id)
        except Exception as _recalc_err:
            print(f"[Offer] 历史覆盖联动重算客户订单汇总跳过 {target_offer_id}: {_recalc_err}")
        return True, "历史报价已覆盖当前行"
    except Exception as e:
        return False, f"拷贝失败: {e}"

def get_all_offers():
    """获取全部报价记录（含关联名称、组合信息与利润计算，价格字段原样读取不按汇率补算）用于全量导出"""
    query = """
    SELECT o.*, v.vendor_name, e.emp_name, c.cli_name, COALESCE(o.cli_id, q.cli_id) AS resolved_cli_id,
           (COALESCE(o.quoted_mpn, '') || ' | ' || COALESCE(o.quoted_brand, '') || ' | ' || COALESCE(CAST(o.quoted_qty AS TEXT), '') || ' pcs') AS combined_info,
           ROUND(CAST(o.offer_price_rmb - o.cost_price_rmb AS numeric), 3) AS profit,
           CAST(ROUND(CAST((o.offer_price_rmb - o.cost_price_rmb) * o.quoted_qty AS numeric), 0) AS INTEGER) AS total_profit
    FROM uni_offer o
    LEFT JOIN uni_vendor v ON o.vendor_id = v.vendor_id
    LEFT JOIN uni_emp e ON o.emp_id = e.emp_id
    LEFT JOIN uni_quote q ON o.quote_id = q.quote_id
    LEFT JOIN uni_cli c ON COALESCE(o.cli_id, q.cli_id) = c.cli_id
    ORDER BY o.offer_date DESC, o.created_at DESC, o.offer_id DESC
    """
    with get_db_connection() as conn:
        rows = conn.execute(query).fetchall()

    results = []
    for row in rows:
        r = dict(row)
        r['cli_id'] = r.get('resolved_cli_id') or r.get('cli_id') or ''
        try:
            r['offer_price_rmb'] = round(float(r.get('offer_price_rmb') or 0.0), 4)
        except Exception:
            r['offer_price_rmb'] = 0.0
        results.append(r)
    return results


def add_offer(data, emp_id, conn=None):
    try:
        offer_date = data.get('offer_date') or datetime.now().strftime("%Y-%m-%d")

        quote_id = data.get('quote_id')
        if quote_id and str(quote_id).strip() == "":
            quote_id = None

        vendor_id = data.get('vendor_id')
        if vendor_id and str(vendor_id).strip() == "":
            vendor_id = None

        cli_id = data.get('cli_id')
        if not cli_id or str(cli_id).strip() == "":
            cli_id = None

        # Validation Logic
        must_close = False
        if conn is None:
            conn = get_db_connection()
            must_close = True

        try:
            # 生成递增的5位数报价编号
            last_offer = conn.execute("SELECT offer_id FROM uni_offer WHERE offer_id LIKE 'b%' ORDER BY offer_id DESC LIMIT 1").fetchone()
            if last_offer:
                try:
                    last_num = int(last_offer['offer_id'][1:])  # 去掉前缀b，获取数字部分
                    new_num = last_num + 1
                except:
                    new_num = 1
            else:
                new_num = 1
            offer_id = f"b{new_num:05d}"  # 格式化为5位数，例如 b00001

            # 1. Emp Check
            emp = conn.execute("SELECT emp_id FROM uni_emp WHERE emp_id = ?", (emp_id,)).fetchone()
            if not emp:
                return False, f"员工编号 {emp_id} 不存在"

            # 2. Quote Check
            if quote_id:
                q_row = conn.execute("SELECT quote_id FROM uni_quote WHERE quote_id = ?", (quote_id,)).fetchone()
                if not q_row:
                    return False, f"需求编号 {quote_id} 不存在"
                
                # Uniqueness check
                existing = conn.execute("SELECT offer_id FROM uni_offer WHERE quote_id = ?", (quote_id,)).fetchone()
                if existing:
                    return False, f"该需求 {quote_id} 已转换过报价 ({existing['offer_id']})"

            # 3. Vendor Check
            if vendor_id:
                v_row = conn.execute("SELECT vendor_id FROM uni_vendor WHERE vendor_id = ?", (vendor_id,)).fetchone()
                if not v_row:
                    return False, f"供应商编号 {vendor_id} 不存在"

            # Numerical normalization
            inquiry_qty = 0
            try: inquiry_qty = int(data.get('inquiry_qty') or 0)
            except: pass

            actual_qty = data.get('actual_qty')
            if not actual_qty or str(actual_qty).strip() == "" or str(actual_qty) == "0":
                actual_qty = inquiry_qty
            else:
                try: actual_qty = int(actual_qty)
                except: actual_qty = inquiry_qty

            # quoted_qty: 优先使用 quoted_qty，如果没有则使用 actual_qty（从需求管理转报价时）
            quoted_qty = data.get('quoted_qty')
            if not quoted_qty or str(quoted_qty).strip() == "" or str(quoted_qty) == "0":
                # 从需求管理转报价时，actual_qty 就是报价数量
                if actual_qty and str(actual_qty) != "0":
                    quoted_qty = actual_qty
                else:
                    quoted_qty = inquiry_qty
            else:
                try: quoted_qty = int(quoted_qty)
                except: quoted_qty = inquiry_qty

            cost_price = 0.0
            try: cost_price = float(data.get('cost_price_rmb') or 0.0)
            except: pass

            offer_price = 0.0
            try: offer_price = float(data.get('offer_price_rmb') or 0.0)
            except: pass

            # Handle auto-calc based on margin (只有当报价未提供时才自动计算)
            if offer_price == 0.0 and cost_price > 0:
                margin = 0.0
                if data.get('margin_rate') not in (None, ''):
                    try:
                        margin = float(data.get('margin_rate') or 0.0)
                    except Exception:
                        margin = 0.0
                elif quote_id:
                    margin_row = conn.execute("SELECT margin_rate FROM uni_cli c JOIN uni_quote q ON c.cli_id = q.cli_id WHERE q.quote_id = ?", (quote_id,)).fetchone()
                    if margin_row: margin = float(margin_row[0] or 0.0)
                elif cli_id:
                    margin_row = conn.execute("SELECT margin_rate FROM uni_cli WHERE cli_id = ?", (cli_id,)).fetchone()
                    if margin_row: margin = float(margin_row[0] or 0.0)
                offer_price = round(cost_price * (1 + margin / 100.0), 4)

            # 使用缓存的汇率（显式传入外币价时优先保留，否则按推荐汇率自动补算）
            krw_val, usd_val, jpy_val = get_exchange_rates()

            if data.get('price_kwr') not in (None, ''):
                price_kwr = round(float(data.get('price_kwr') or 0.0), 1)
            elif krw_val > 10:
                price_kwr = round(offer_price * krw_val, 1)
            else:
                price_kwr = round(offer_price / krw_val, 1) if krw_val else 0.0

            if data.get('price_usd') not in (None, ''):
                price_usd = round(float(data.get('price_usd') or 0.0), 3)
            else:
                # USD汇率表示 1 USD = X RMB，需要除法
                price_usd = round(offer_price / usd_val, 3) if usd_val else 0.0

            if data.get('price_jpy') not in (None, ''):
                price_jpy = round(float(data.get('price_jpy') or 0.0), 2)
            else:
                price_jpy = round(offer_price * jpy_val, 2) if jpy_val else 0.0

            inquiry_mpn = data.get('inquiry_mpn', '')
            quoted_mpn = data.get('quoted_mpn', '')
            if not quoted_mpn: quoted_mpn = inquiry_mpn

            inquiry_brand = data.get('inquiry_brand', '')
            quoted_brand = data.get('quoted_brand', '')
            if not quoted_brand: quoted_brand = inquiry_brand
            
            sql = """
            INSERT INTO uni_offer (
                offer_id, offer_date, quote_id, cli_id, inquiry_mpn, quoted_mpn, inquiry_brand, quoted_brand,
                inquiry_qty, actual_qty, quoted_qty, cost_price_rmb, offer_price_rmb,
                price_kwr, price_usd, price_jpy, platform,
                vendor_id, date_code, delivery_date, emp_id, offer_statement, remark, status, target_price_rmb, is_transferred
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """
            params = (
                offer_id, offer_date, quote_id, cli_id,
                inquiry_mpn, quoted_mpn,
                inquiry_brand, quoted_brand,
                inquiry_qty, actual_qty, quoted_qty,
                cost_price, offer_price,
                price_kwr, price_usd, price_jpy,
                data.get('platform', ''),
                vendor_id, data.get('date_code', ''),
                data.get('delivery_date', ''), emp_id,
                data.get('offer_statement', ''), data.get('remark', ''),
                data.get('status', '询价中'), data.get('target_price_rmb', None),
                data.get('is_transferred', '未转')
            )
            conn.execute(sql, params)
            if must_close:
                conn.commit()
            return True, f"报价单 {offer_id} 创建成功"
        finally:
            if must_close:
                conn.close()
    except Exception as e:
        return False, f"数据库错误: {str(e)}"

def get_offer_by_id(offer_id):
    """按 offer_id 查询单条报价完整快照（含多币种报价、利润与组合信息）。"""
    oid = (offer_id or "").strip()
    if not oid:
        return None
    query = """
    SELECT o.*, v.vendor_name, e.emp_name, c.cli_name, COALESCE(o.cli_id, c.cli_id) AS cli_id, c.margin_rate,
           COALESCE(NULLIF(TRIM(cc.salutation_short), ''), NULLIF(TRIM(cc.contact_name), ''), NULLIF(TRIM(cc.name_en), ''), '') AS cli_contact_name,
           COALESCE(NULLIF(TRIM(o.cli_contact_email), ''), COALESCE(cc.email, '')) AS cli_contact_email,
           COALESCE(cc.is_key, 0) AS cli_contact_is_key,
           COALESCE(cc.is_pi_recipient, 0) AS cli_contact_is_pi,
           o.status, o.target_price_rmb,
           (COALESCE(o.quoted_mpn, '') || ' | ' || COALESCE(o.quoted_brand, '') || ' | ' || COALESCE(CAST(o.quoted_qty AS TEXT), '') || ' pcs') AS combined_info,
           ('Model: ' || COALESCE(o.quoted_mpn, '') || ' | ' ||
            'Brand: ' || COALESCE(o.quoted_brand, '') || ' | ' ||
            'Amount(pcs): ' || COALESCE(CAST(o.inquiry_qty AS TEXT), '') || ' | ' ||
            'Price: ' || COALESCE(CAST(o.offer_price_rmb AS TEXT), '') || ' | ' ||
            'DC: ' || COALESCE(o.date_code, '') || ' | ' ||
            'LeadTime: ' || COALESCE(o.delivery_date, '') || ' | ' ||
            'Transferred: ' || COALESCE(o.is_transferred, '未转') || ' | ' ||
            'Remark: ' || COALESCE(o.remark, '')) AS combined_offer_info,
           ROUND(CAST(o.offer_price_rmb - o.cost_price_rmb AS numeric), 3) AS profit,
           CAST(ROUND(CAST((o.offer_price_rmb - o.cost_price_rmb) * o.quoted_qty AS numeric), 0) AS INTEGER) AS total_profit
    FROM uni_offer o
    LEFT JOIN uni_vendor v ON o.vendor_id = v.vendor_id
    LEFT JOIN uni_emp e ON o.emp_id = e.emp_id
    LEFT JOIN uni_quote q ON o.quote_id = q.quote_id
    LEFT JOIN uni_cli c ON COALESCE(o.cli_id, q.cli_id) = c.cli_id
    LEFT JOIN uni_cli_contact cc ON o.cli_contact_id = cc.id
    WHERE o.offer_id = ?
    """
    with get_db_connection() as conn:
        row = conn.execute(query, (oid,)).fetchone()
    if not row:
        return None
    r = {k: ("" if v is None else v) for k, v in dict(row).items()}
    krw_val, usd_val, jpy_val = get_exchange_rates()
    offer_price = float(r.get('offer_price_rmb') or 0.0)
    r['offer_price_rmb'] = round(offer_price, 4)
    if not r.get('price_kwr') or float(r.get('price_kwr') or 0) == 0:
        r['price_kwr'] = round(offer_price * krw_val, 1) if krw_val > 10 else (round(offer_price / krw_val, 1) if krw_val else 0.0)
    if not r.get('price_usd') or float(r.get('price_usd') or 0) == 0:
        r['price_usd'] = round(offer_price / usd_val, 3) if usd_val else 0.0
    if not r.get('price_jpy') or float(r.get('price_jpy') or 0) == 0:
        r['price_jpy'] = round(offer_price * jpy_val, 2) if jpy_val else 0.0
    return r


def is_offer_transferred(offer_id, conn=None) -> bool:
    """判定报价是否已转订单：uni_offer.is_transferred == '已转' 或 uni_order 中存在关联订单。"""
    if not offer_id:
        return False

    def _check(c) -> bool:
        row = c.execute(
            "SELECT is_transferred FROM uni_offer WHERE offer_id = ?",
            (offer_id,),
        ).fetchone()
        if row and str(row["is_transferred"] or "").strip() == "已转":
            return True
        ord_ref = c.execute(
            "SELECT order_id FROM uni_order WHERE offer_id = ? LIMIT 1",
            (offer_id,),
        ).fetchone()
        return ord_ref is not None

    if conn is not None:
        return _check(conn)
    with get_db_connection() as c:
        return _check(c)


TRANSFERRED_EDITABLE_FIELDS = {"remark", "vendor_id", "date_code", "delivery_date", "cli_contact_id", "cli_contact_email"}


def update_offer(offer_id, data, manual: bool = False, allow_transferred: bool = False):
    """更新报价记录。汇率联动默认关闭（manual=False），只有手动改价入口显式传 manual=True 才触发跨币种换算，保证系统原因写入不改其它币种价格。
    已转订单的报价默认仅允许修改备注(remark)、供应商(vendor_id)、批号(date_code)和交期(delivery_date)，禁止修改其他任何信息（除非内部系统回滚显式传入 allow_transferred=True）。"""
    try:
        data = dict(data or {})
        if 'emp_id' in data:
            del data['emp_id'] # Prevent changing owner post-creation

        if not allow_transferred and is_offer_transferred(offer_id):
            blocked = [k for k in data.keys() if k not in TRANSFERRED_EDITABLE_FIELDS]
            if blocked:
                return False, f"报价 {offer_id} 已转订单，仅允许修改备注、供应商、批号和交期，禁止修改其他信息"

        if manual:
            krw_val, usd_val, jpy_val = get_exchange_rates()
            if 'offer_price_rmb' in data:
                offer_price = float(data.get('offer_price_rmb') or 0)
                data['price_kwr'] = round(offer_price * krw_val, 1) if krw_val else 0.0
                data['price_usd'] = round(offer_price / usd_val, 3) if usd_val else 0.0
                data['price_jpy'] = round(offer_price * jpy_val, 2) if jpy_val else 0.0

            if 'price_kwr' in data and 'offer_price_rmb' not in data:
                price_kwr = float(data.get('price_kwr') or 0)
                data['price_kwr'] = price_kwr
                data['offer_price_rmb'] = round(price_kwr / krw_val, 4) if krw_val else 0.0

            if 'price_usd' in data and 'offer_price_rmb' not in data:
                price_usd = float(data.get('price_usd') or 0)
                data['price_usd'] = price_usd
                data['offer_price_rmb'] = round(price_usd * usd_val, 4) if usd_val else 0.0

            if 'price_jpy' in data and 'offer_price_rmb' not in data:
                price_jpy = float(data.get('price_jpy') or 0)
                data['price_jpy'] = price_jpy
                data['offer_price_rmb'] = round(price_jpy / jpy_val, 4) if jpy_val else 0.0

        set_cols = []
        params = []
        for k, v in data.items():
            set_cols.append(f"{k} = ?")
            params.append(v)
        if not set_cols: return True, "No changes"

        sql = f"UPDATE uni_offer SET {', '.join(set_cols)} WHERE offer_id = ?"
        params.append(offer_id)

        with get_db_connection() as conn:
            conn.execute(sql, params)
            conn.commit()
        # 报价价格/成本/数量变化会直接影响关联客户订单的汇总与利润，在数据层统一联动重算（覆盖所有调用入口）
        if any(k in data for k in ("offer_price_rmb", "cost_price_rmb", "quoted_qty", "inquiry_qty", "price_kwr", "price_usd", "price_jpy")):
            try:
                from Sills.db_order_manager import recalculate_managers_for_offer
                recalculate_managers_for_offer(offer_id)
            except Exception as _recalc_err:
                print(f"[Offer] 联动重算客户订单汇总跳过 {offer_id}: {_recalc_err}")
        return True, "更新成功"
    except Exception as e:
        return False, str(e)

def delete_offer(offer_id):
    """删除报价记录，如果已转订单或被订单引用则拒绝删除"""
    try:
        with get_db_connection() as conn:
            if is_offer_transferred(offer_id, conn=conn):
                return False, f"删除失败：报价 {offer_id} 已转订单，禁止删除。"

            conn.execute("DELETE FROM uni_offer WHERE offer_id = ?", (offer_id,))
            conn.commit()
            return True, "删除成功"
    except Exception as e:
        if "FOREIGN KEY constraint failed" in str(e):
            return False, "删除失败：报价已被后续流程引用，无法直接删除。"
        return False, str(e)

def batch_delete_offer(offer_ids):
    if not offer_ids: return True, "无选中记录"
    try:
        with get_db_connection() as conn:
            locked = [str(oid) for oid in offer_ids if is_offer_transferred(oid, conn=conn)]
            if locked:
                preview = "、".join(locked[:10]) + (" 等" if len(locked) > 10 else "")
                return False, f"删除失败：以下报价已转订单，禁止删除（{preview}）。"
            placeholders = ','.join(['?'] * len(offer_ids))
            conn.execute(f"DELETE FROM uni_offer WHERE offer_id IN ({placeholders})", offer_ids)
            conn.commit()
            return True, "批量删除成功"
    except Exception as e:
        if "FOREIGN KEY constraint failed" in str(e):
            return False, "删除失败：部分记录已被后续流程（如销售订单/采购记录）引用，无法直接删除。"
        return False, str(e)


def duplicate_offer(offer_id, emp_id):
    """复制/重插一条报价记录

    Args:
        offer_id: 原报价ID
        emp_id: 当前员工ID

    Returns:
        (success, message): 成功时返回新报价ID
    """
    try:
        with get_db_connection() as conn:
            # 获取原报价数据
            row = conn.execute("""
                SELECT offer_date, quote_id, cli_id, inquiry_mpn, quoted_mpn, inquiry_brand, quoted_brand,
                       inquiry_qty, actual_qty, quoted_qty, cost_price_rmb, offer_price_rmb,
                       price_kwr, price_usd, price_jpy, platform, vendor_id, cli_contact_id, cli_contact_email,
                       date_code, delivery_date,
                       offer_statement, remark, status, target_price_rmb, is_transferred
                FROM uni_offer WHERE offer_id = ?
            """, (offer_id,)).fetchone()

            if not row:
                return False, "报价不存在"
            if is_offer_transferred(offer_id, conn=conn):
                return False, f"报价 {offer_id} 已转订单，禁止置顶修改"

            data = dict(row)

            # 生成新的报价ID
            last_offer = conn.execute(
                "SELECT offer_id FROM uni_offer WHERE offer_id LIKE 'b%' ORDER BY offer_id DESC LIMIT 1"
            ).fetchone()
            if last_offer:
                try:
                    last_num = int(last_offer['offer_id'][1:])
                    new_num = last_num + 1
                except:
                    new_num = 1
            else:
                new_num = 1
            new_offer_id = f"b{new_num:05d}"

            # 使用今天的日期
            new_offer_date = datetime.now().strftime("%Y-%m-%d")

            # 插入新报价（状态改为询价中，已转改为未转）
            conn.execute("""
                INSERT INTO uni_offer (
                    offer_id, offer_date, quote_id, cli_id, inquiry_mpn, quoted_mpn, inquiry_brand, quoted_brand,
                    inquiry_qty, actual_qty, quoted_qty, cost_price_rmb, offer_price_rmb,
                    price_kwr, price_usd, price_jpy, platform, vendor_id, cli_contact_id, cli_contact_email,
                    date_code, delivery_date,
                    emp_id, offer_statement, remark, status, target_price_rmb, is_transferred
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                new_offer_id, new_offer_date,
                data.get('quote_id'), data.get('cli_id'),
                data.get('inquiry_mpn'), data.get('quoted_mpn'),
                data.get('inquiry_brand'), data.get('quoted_brand'),
                data.get('inquiry_qty'), data.get('actual_qty'), data.get('quoted_qty'),
                data.get('cost_price_rmb'), data.get('offer_price_rmb'),
                data.get('price_kwr'), data.get('price_usd'), data.get('price_jpy'),
                data.get('platform'), data.get('vendor_id'),
                data.get('cli_contact_id'), data.get('cli_contact_email') or '',
                data.get('date_code'), data.get('delivery_date'),
                emp_id, data.get('offer_statement'), data.get('remark'),
                '询价中',  # 状态改为询价中
                data.get('target_price_rmb'),
                '未转'    # 已转改为未转
            ))
            conn.commit()

            return True, new_offer_id
    except Exception as e:
        return False, str(e)


def batch_duplicate_offers(offer_ids, emp_id):
    """批量复制报价记录

    Args:
        offer_ids: 报价ID列表
        emp_id: 当前员工ID

    Returns:
        (success_count, failed_count, new_ids): 成功数、失败数、新报价ID列表
    """
    success_count = 0
    failed_count = 0
    new_ids = []

    for offer_id in offer_ids:
        ok, result = duplicate_offer(offer_id, emp_id)
        if ok:
            success_count += 1
            new_ids.append(result)
        else:
            failed_count += 1

    return success_count, failed_count, new_ids

def batch_import_offer_text(text, emp_id):
    import io, csv, re
    from datetime import datetime

    # 智能分隔符策略 (2026-06-19)：
    # - 行内含英文逗号 → 走 csv.reader（保留双引号字段保护、空字段位置）
    # - 行内不含英文逗号 → 走正则切分，支持中文逗号/中英文分号/Tab/竖线/≥2个空格
    # 与前端 offer.html 智能带入框（≥2空格分隔规则）保持一致体验
    SEP_RE = re.compile(r'[，;；\t|]+|\s{2,}')
    rows = []
    for raw_line in text.strip().splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if ',' in line:
            # 走 csv.reader（保留原行为）
            csv_reader = csv.reader(io.StringIO(line))
            for parsed in csv_reader:
                rows.append(parsed)
        else:
            # 走正则切分，过滤空段
            parts = [p for p in SEP_RE.split(line) if p.strip()]
            rows.append(parts)
    success_count = 0
    errors = []

    if not rows: return 0, []

    # Heuristic to skip header: if the first column of the first row contains '日期' or '型号' or 'MPN'
    start_idx = 0
    first_row = rows[0]
    if len(first_row) > 0 and ('日期' in first_row[0] or '型号' in first_row[0] or 'MPN' in first_row[0].upper()):
        start_idx = 1

    # 新模板列索引：
    # 0: 日期, 1: 询价型号, 2: 报价型号, 3: 询价品牌, 4: 报价品牌,
    # 5: 询价数量, 6: 报价数量, 7: 目标价, 8: 成本价, 9: 报价,
    # 10: 客户名称, 11: 批号, 12: 交期, 13: 备注, 14: 状态

    for i, parts in enumerate(rows[start_idx:], start=start_idx + 1):
        if not parts or len(parts) < 1: continue

        try:
            # 从日期自动生成需求编号（使用 db_quote 的生成函数）
            offer_date = parts[0] if len(parts) > 0 and parts[0].strip() else datetime.now().strftime('%Y-%m-%d')
            quote_id = None  # 报价记录不一定需要关联需求编号

            # 验证状态值
            status_val = parts[14] if len(parts) > 14 and parts[14].strip() else "询价中"
            valid_status = ['询价中', '已报价', '缺货']
            if status_val not in valid_status:
                status_val = "询价中"

            data = {
                "quote_id": quote_id,
                "offer_date": offer_date,
                "inquiry_mpn": parts[1] if len(parts) > 1 else "",
                "quoted_mpn": parts[2] if len(parts) > 2 else "",
                "inquiry_brand": parts[3] if len(parts) > 3 else "",
                "quoted_brand": parts[4] if len(parts) > 4 else "",
                "inquiry_qty": 0,
                "quoted_qty": 0,
                "target_price_rmb": 0.0,
                "cost_price_rmb": 0.0,
                "offer_price_rmb": 0.0,
                "cli_id": None,  # 通过客户名称匹配
                "date_code": parts[11] if len(parts) > 11 else "",
                "delivery_date": parts[12] if len(parts) > 12 else "",
                "remark": parts[13] if len(parts) > 13 else "",
                "status": status_val
            }

            # Numeric values logic
            try: data["inquiry_qty"] = int(parts[5]) if len(parts) > 5 and parts[5] else 0
            except: pass

            try: data["quoted_qty"] = int(parts[6]) if len(parts) > 6 and parts[6] else data["inquiry_qty"]
            except: data["quoted_qty"] = data["inquiry_qty"]

            try: data["target_price_rmb"] = float(parts[7]) if len(parts) > 7 and parts[7] else 0.0
            except: pass

            try: data["cost_price_rmb"] = float(parts[8]) if len(parts) > 8 and parts[8] else 0.0
            except: pass

            try: data["offer_price_rmb"] = float(parts[9]) if len(parts) > 9 and parts[9] else 0.0
            except: pass

            # 通过客户名称自动匹配客户编号
            cli_name = parts[10] if len(parts) > 10 and parts[10].strip() else ""
            if cli_name:
                with get_db_connection() as conn:
                    cli_row = conn.execute(
                        "SELECT cli_id FROM uni_cli WHERE cli_name = ?", (cli_name,)
                    ).fetchone()
                    if cli_row:
                        data["cli_id"] = cli_row['cli_id']
                    # 如果找不到匹配，cli_id 保持为 None，不影响导入

            if not data["inquiry_mpn"] and not data["quoted_mpn"]:
                errors.append(f"第 {i} 行: 缺少型号信息")
                continue

            ok, msg = add_offer(data, emp_id)
            if ok: success_count += 1
            else: errors.append(f"第 {i} 行 ({data.get('inquiry_mpn') or data.get('quoted_mpn')}): {msg}")
        except Exception as e:
            errors.append(f"第 {i} 行: 数据格式解析失败 ({str(e)})")

    return success_count, errors

def batch_convert_from_quote(quote_ids, emp_id):
    if not quote_ids: return False, "未选中记录"
    try:
        success_count = 0
        errors = []
        with get_db_connection() as conn:
            # Get data from uni_quote
            placeholders = ','.join(['?'] * len(quote_ids))
            rows = conn.execute(f"SELECT * FROM uni_quote WHERE quote_id IN ({placeholders})", quote_ids).fetchall()

            for row in rows:
                data = dict(row)
                # Pass connection to add_offer to stay in same transaction
                ok, msg = add_offer(data, emp_id, conn=conn)
                if ok:
                    success_count += 1
                    # Update source quote status and transferred flag
                    conn.execute("UPDATE uni_quote SET is_transferred = '已转', status = '已报价' WHERE quote_id = ?", (data['quote_id'],))
            if success_count > 0:
                conn.commit()

        if success_count == 0 and errors:
            return False, errors[0]
        return True, f"成功转换 {success_count} 条记录" + (f" (失败 {len(errors)} 条)" if errors else "")
    except Exception as e:
        return False, str(e)

def get_offer_combined_info(offer_ids):
    """获取报价记录的组合信息列表（用于复制组合功能）"""
    if not offer_ids: return []
    try:
        with get_db_connection() as conn:
            placeholders = ','.join(['?'] * len(offer_ids))
            rows = conn.execute(f"""
                SELECT offer_id, quoted_mpn, quoted_qty,
                       COALESCE(quoted_mpn, '') || ' | ' || COALESCE(quoted_brand, '') || ' | ' || COALESCE(CAST(quoted_qty AS TEXT), '') || ' pcs' as combined_info
                FROM uni_offer WHERE offer_id IN ({placeholders})
            """, offer_ids).fetchall()
            return [row['combined_info'] for row in rows]
    except Exception as e:
        return []


def _parse_update_cost_line(line):
    """解析单行更新报价文本，返回 (mpn, cost_price, date_code, delivery_date, price_kwr, fields_to_update, error)

    字段顺序：型号 成本价(RMB) 批号 交期 韩元(price_kwr)
    分隔规则与 batch_import_offer_text 一致（逗号/分号/Tab/竖线/≥2空格）
    不足5个时按顺序解析，缺的字段不更新（韩元=报价韩元 price_kwr）。
    """
    import re
    SEP_RE = re.compile(r'[，;；\t|]+|\s{2,}')

    if ',' in line:
        # 走 csv.reader 保留逗号语义
        import csv, io
        parsed = next(csv.reader(io.StringIO(line)))
        parts = [p.strip() for p in parsed]
    else:
        parts = [p.strip() for p in SEP_RE.split(line) if p.strip()]
        # 兜底：强分隔符切不出多段时，回退到任意空格切分
        # （与前端 splitOfferLine 行为一致，兼容用户单空格输入）
        if len(parts) < 2:
            parts = [p.strip() for p in line.split() if p.strip()]

    if not parts:
        return None, None, None, None, None, [], "空行"

    mpn = parts[0]
    if not mpn:
        return None, None, None, None, None, [], "缺少型号"

    cost_price = None
    date_code = None
    delivery_date = None
    price_kwr = None
    fields = []

    # 第2字段：成本价(RMB)
    if len(parts) > 1 and parts[1]:
        try:
            cost_price = float(parts[1])
            fields.append('cost_price_rmb')
        except ValueError:
            return mpn, None, None, None, None, [], f"成本价格式错误: {parts[1]}"

    # 第3字段：批号
    if len(parts) > 2 and parts[2]:
        date_code = parts[2]
        fields.append('date_code')

    # 第4字段：交期
    if len(parts) > 3 and parts[3]:
        delivery_date = parts[3]
        fields.append('delivery_date')

    # 第5字段：韩元(price_kwr)
    if len(parts) > 4 and parts[4]:
        try:
            price_kwr = float(parts[4])
            fields.append('price_kwr')
        except ValueError:
            return mpn, None, None, None, None, [], f"韩元价格式错误: {parts[4]}"

    if not fields:
        return mpn, None, None, None, None, [], "无可更新字段（仅型号）"

    return mpn, cost_price, date_code, delivery_date, price_kwr, fields, None


def preview_update_today_cost(text):
    """预览更新当天录入报价的成本价/批号/交期。

    匹配规则：当天录入(created_at 是今天) 且 inquiry_mpn 或 quoted_mpn 匹配，
    多条时只取最新一条(created_at 倒序)。历史数据不动。
    返回 (preview_list, error_lines)

    注：当天判断放在 Python 层（复用 is_today 逻辑），避免 SQLite/PostgreSQL
    日期函数差异及 SQL 翻译器(? -> %s)与 LIKE '%' 冲突。
    """
    if not text or not text.strip():
        return [], []

    today_str = datetime.now().strftime('%Y-%m-%d')
    preview_list = []
    error_lines = []

    def _is_today(created_at):
        """created_at 是否为当天（兼容字符串与 datetime）"""
        if created_at is None:
            return False
        if isinstance(created_at, datetime):
            return created_at.strftime('%Y-%m-%d') == today_str
        s = str(created_at)
        date_str = s.split(' ')[0] if ' ' in s else s.split('T')[0]
        return date_str == today_str

    with get_db_connection() as conn:
        for idx, raw_line in enumerate(text.strip().splitlines(), start=1):
            line = raw_line.strip()
            if not line:
                continue

            mpn, cost_price, date_code, delivery_date, price_kwr, fields, err = _parse_update_cost_line(line)
            if err:
                error_lines.append(f"第 {idx} 行: {err}")
                continue

            # 按型号查出候选（按 created_at 倒序），Python 层过滤当天，取最新一条
            rows = conn.execute("""
                SELECT offer_id, inquiry_mpn, quoted_mpn, cost_price_rmb, date_code, delivery_date, price_kwr, created_at
                FROM uni_offer
                WHERE LOWER(TRIM(inquiry_mpn)) = LOWER(TRIM(?))
                   OR LOWER(TRIM(quoted_mpn)) = LOWER(TRIM(?))
                ORDER BY created_at DESC
            """, (mpn, mpn)).fetchall()

            row = None
            for r in rows:
                if _is_today(r['created_at']):
                    row = r
                    break

            if not row:
                error_lines.append(f"第 {idx} 行 ({mpn}): 未匹配到当天录入记录")
                continue

            new_values = {}
            if 'cost_price_rmb' in fields:
                new_values['cost_price_rmb'] = cost_price
            if 'date_code' in fields:
                new_values['date_code'] = date_code
            if 'delivery_date' in fields:
                new_values['delivery_date'] = delivery_date
            if 'price_kwr' in fields:
                new_values['price_kwr'] = price_kwr

            preview_list.append({
                'offer_id': row['offer_id'],
                'mpn': mpn,
                'old_cost_price': row['cost_price_rmb'],
                'new_cost_price': new_values.get('cost_price_rmb'),
                'update_cost_price': 'cost_price_rmb' in fields,
                'old_date_code': row['date_code'],
                'new_date_code': new_values.get('date_code'),
                'update_date_code': 'date_code' in fields,
                'old_delivery_date': row['delivery_date'],
                'new_delivery_date': new_values.get('delivery_date'),
                'update_delivery_date': 'delivery_date' in fields,
                'old_price_kwr': row['price_kwr'],
                'new_price_kwr': new_values.get('price_kwr'),
                'update_price_kwr': 'price_kwr' in fields,
            })

    return preview_list, error_lines


def execute_update_today_cost(preview_list):
    """根据预览确认列表执行更新。返回 (success_count, errors)

    安全：不信任前端回传的 offer_id。执行前重新查询该记录 created_at 并用 Python
    判定当天录入，仅当天记录才执行 UPDATE，防止 IDOR 改历史数据。
    """
    if not preview_list:
        return 0, ["无数据"]

    today_str = datetime.now().strftime('%Y-%m-%d')

    def _is_today(created_at):
        if created_at is None:
            return False
        if isinstance(created_at, datetime):
            return created_at.strftime('%Y-%m-%d') == today_str
        s = str(created_at)
        date_str = s.split(' ')[0] if ' ' in s else s.split('T')[0]
        return date_str == today_str

    success_count = 0
    errors = []
    with get_db_connection() as conn:
        for item in preview_list:
            offer_id = item.get('offer_id')
            if not offer_id:
                errors.append(f"{item.get('mpn','?')}: 缺少 offer_id")
                continue

            # 安全校验：重新查询该记录，确认仍为当天录入（防 IDOR/篡改 offer_id）
            chk = conn.execute(
                "SELECT created_at FROM uni_offer WHERE offer_id = ?",
                (offer_id,),
            ).fetchone()
            if not chk:
                errors.append(f"{item.get('mpn','?')}: 记录不存在")
                continue
            if not _is_today(chk['created_at']):
                errors.append(f"{item.get('mpn','?')}: 非当天录入记录，已跳过（历史数据不动）")
                continue
            if is_offer_transferred(offer_id, conn=conn):
                errors.append(f"{item.get('mpn','?')} ({offer_id}): 已转订单，禁止修改")
                continue

            set_parts = []
            params = []
            if item.get('update_cost_price'):
                set_parts.append("cost_price_rmb = ?")
                params.append(item.get('new_cost_price'))
            if item.get('update_date_code'):
                set_parts.append("date_code = ?")
                params.append(item.get('new_date_code'))
            if item.get('update_delivery_date'):
                set_parts.append("delivery_date = ?")
                params.append(item.get('new_delivery_date'))
            if item.get('update_price_kwr'):
                set_parts.append("price_kwr = ?")
                params.append(item.get('new_price_kwr'))

            if not set_parts:
                errors.append(f"{item.get('mpn','?')}: 无可更新字段")
                continue

            params.append(offer_id)
            sql = f"""
                UPDATE uni_offer
                SET {', '.join(set_parts)}
                WHERE offer_id = ?
            """
            cur = conn.execute(sql, params)
            if cur.rowcount > 0:
                success_count += 1
            else:
                errors.append(f"{item.get('mpn','?')}: 更新失败（可能记录已变）")
        conn.commit()
    return success_count, errors


import json as _json
import os as _os
import threading as _threading

_PIN_BACKUP_FILE = _os.path.join(
    _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))),
    "config",
    "offer_pin_backup.json",
)
_PIN_BACKUP_LOCK = _threading.Lock()


def _format_ts_for_backup(val):
    if val is None:
        return None
    if isinstance(val, datetime):
        return val.strftime("%Y-%m-%d %H:%M:%S.%f")
    return str(val)


def _load_pin_backups() -> dict:
    if not _os.path.isfile(_PIN_BACKUP_FILE):
        return {}
    try:
        with open(_PIN_BACKUP_FILE, "r", encoding="utf-8") as f:
            data = _json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_pin_backups(data: dict) -> None:
    _os.makedirs(_os.path.dirname(_PIN_BACKUP_FILE), exist_ok=True)
    tmp_path = _PIN_BACKUP_FILE + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        _json.dump(data, f, ensure_ascii=False, indent=2)
    _os.replace(tmp_path, _PIN_BACKUP_FILE)


def pin_offer_to_top(offer_id):
    """报价一键置顶：先备份原 offer_date 与 created_at 到 config/offer_pin_backup.json，
    再将报价日期和插入时间更新为当前时间，利用列表排序（offer_date DESC, created_at DESC）排到最前。

    Args:
        offer_id: 报价ID

    Returns:
        (success, message) tuple
    """
    try:
        now = datetime.now()
        with get_db_connection() as conn:
            row = conn.execute(
                "SELECT offer_id, offer_date, created_at FROM uni_offer WHERE offer_id = ?",
                (offer_id,)
            ).fetchone()
            if not row:
                return False, "报价不存在"
            if is_offer_transferred(offer_id, conn=conn):
                return False, f"报价 {offer_id} 已转订单，禁止置顶修改"

            orig_offer_date = row["offer_date"] if isinstance(row, dict) else row[1]
            orig_created_at = row["created_at"] if isinstance(row, dict) else row[2]

            with _PIN_BACKUP_LOCK:
                backups = _load_pin_backups()
                # 仅在首次置顶时记录原始时间，多次重复置顶保留最早那次置顶前的原位置
                if str(offer_id) not in backups:
                    backups[str(offer_id)] = {
                        "offer_date": "" if orig_offer_date is None else str(orig_offer_date),
                        "created_at": _format_ts_for_backup(orig_created_at),
                        "pinned_at": now.strftime("%Y-%m-%d %H:%M:%S"),
                    }
                    _save_pin_backups(backups)

            conn.execute(
                "UPDATE uni_offer SET offer_date = ?, created_at = ? WHERE offer_id = ?",
                (now.strftime("%Y-%m-%d"), now.strftime("%Y-%m-%d %H:%M:%S.%f"), offer_id)
            )
            conn.commit()

        return True, "已置顶"
    except Exception as e:
        return False, f"数据库错误: {str(e)}"


def unpin_offer(offer_id):
    """取消置顶：从 config/offer_pin_backup.json 恢复置顶前的 offer_date 与 created_at，回到原位置。"""
    try:
        key = str(offer_id)
        with _PIN_BACKUP_LOCK:
            backups = _load_pin_backups()
            orig = backups.get(key)
        if not orig:
            return False, f"报价 {offer_id} 未找到置顶前的位置记录（仅支持取消本次改造后置顶的报价）"

        with get_db_connection() as conn:
            row = conn.execute(
                "SELECT offer_id FROM uni_offer WHERE offer_id = ?",
                (offer_id,)
            ).fetchone()
            if not row:
                return False, "报价不存在"

            orig_date = orig.get("offer_date")
            orig_created = orig.get("created_at")
            if orig_created is not None:
                conn.execute(
                    "UPDATE uni_offer SET offer_date = ?, created_at = ? WHERE offer_id = ?",
                    (orig_date, orig_created, offer_id)
                )
            else:
                conn.execute(
                    "UPDATE uni_offer SET offer_date = ? WHERE offer_id = ?",
                    (orig_date, offer_id)
                )
            conn.commit()

        with _PIN_BACKUP_LOCK:
            backups = _load_pin_backups()
            if key in backups:
                del backups[key]
                _save_pin_backups(backups)

        return True, "已取消置顶，恢复至原位置"
    except Exception as e:
        return False, f"数据库错误: {str(e)}"


# ==================== 跟单 Case 关联报价辅助（选择器/推荐/反向转入共用） ====================

_OFFER_LINK_SELECT_SQL = """
    SELECT o.offer_id, o.offer_date, o.quoted_qty, o.offer_price_rmb, o.price_kwr, o.price_usd,
           o.cost_price_rmb, o.status, o.is_transferred, o.created_at,
           COALESCE(o.cli_id, q.cli_id) AS cli_id, c.cli_name,
           COALESCE(NULLIF(o.quoted_mpn, ''), o.inquiry_mpn, '') AS mpn,
           COALESCE(NULLIF(o.quoted_brand, ''), o.inquiry_brand, '') AS brand,
           v.vendor_name
    FROM uni_offer o
    LEFT JOIN uni_quote q ON o.quote_id = q.quote_id
    LEFT JOIN uni_cli c ON COALESCE(o.cli_id, q.cli_id) = c.cli_id
    LEFT JOIN uni_vendor v ON o.vendor_id = v.vendor_id
"""


def _offer_link_dict(r):
    d = dict(r)
    created = str(d.get("created_at") or "")[:10]
    return {
        "offer_id": str(d.get("offer_id") or ""),
        "offer_date": str(d.get("offer_date") or "")[:10] or created,
        "cli_id": str(d.get("cli_id") or ""),
        "cli_name": str(d.get("cli_name") or ""),
        "mpn": str(d.get("mpn") or ""),
        "brand": str(d.get("brand") or ""),
        "quoted_qty": d.get("quoted_qty"),
        "offer_price_rmb": float(d.get("offer_price_rmb") or 0),
        "price_kwr": float(d.get("price_kwr") or 0),
        "price_usd": float(d.get("price_usd") or 0),
        "cost_price_rmb": float(d.get("cost_price_rmb") or 0),
        "status": str(d.get("status") or ""),
        "is_transferred": str(d.get("is_transferred") or "未转"),
        "vendor_name": str(d.get("vendor_name") or ""),
    }


def get_offers_by_ids(offer_ids):
    """按报价编号列表批量查询详情，按传入编号顺序去重返回存在的记录。"""
    seen = set()
    ids = []
    for x in (offer_ids or []):
        s = str(x or "").strip()
        if s and s not in seen:
            seen.add(s)
            ids.append(s)
    if not ids:
        return []
    found = {}
    with get_db_connection() as conn:
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            ph = ",".join(["?"] * len(chunk))
            rows = conn.execute(
                f"{_OFFER_LINK_SELECT_SQL} WHERE o.offer_id IN ({ph})", tuple(chunk)
            ).fetchall()
            for r in rows:
                d = _offer_link_dict(r)
                found[d["offer_id"]] = d
    return [found[x] for x in ids if x in found]


def search_offers_for_link(keyword="", cli_id="", cli_name="", models=None, days=0, limit=80):
    """按关键词/客户/型号集合/时间范围搜索报价（跟单关联选择器用），按日期最新排序。"""
    where = []
    params = []
    kw = (keyword or "").strip().lower()
    if kw:
        pat = f"%{kw}%"
        where.append(
            "(LOWER(o.inquiry_mpn) LIKE ? OR LOWER(o.quoted_mpn) LIKE ? OR LOWER(o.offer_id) LIKE ? "
            "OR LOWER(c.cli_name) LIKE ? OR LOWER(o.inquiry_brand) LIKE ? OR LOWER(o.quoted_brand) LIKE ?)"
        )
        params.extend([pat] * 6)
    if cli_id:
        where.append("COALESCE(o.cli_id, q.cli_id) = ?")
        params.append(str(cli_id).strip())
    elif cli_name and str(cli_name).strip():
        where.append("LOWER(c.cli_name) LIKE ?")
        params.append(f"%{str(cli_name).strip().lower()}%")
    clean_models = []
    for m in (models or []):
        mu = str(m or "").strip().upper()
        if mu and mu not in clean_models:
            clean_models.append(mu)
    if clean_models:
        clean_models = clean_models[:30]
        ph = ",".join(["?"] * len(clean_models))
        where.append(f"(UPPER(o.quoted_mpn) IN ({ph}) OR UPPER(o.inquiry_mpn) IN ({ph}))")
        params.extend(clean_models + clean_models)
    if days and int(days) > 0:
        from datetime import timedelta
        cutoff = (datetime.now() - timedelta(days=int(days))).strftime("%Y-%m-%d")
        where.append("COALESCE(o.offer_date, '') >= ?")
        params.append(cutoff)

    sql = _OFFER_LINK_SELECT_SQL
    if where:
        sql += " WHERE " + " AND ".join(where)
    lim = max(1, min(int(limit or 80), 500))
    sql += " ORDER BY o.offer_date DESC, o.created_at DESC LIMIT ?"
    params.append(lim)
    with get_db_connection() as conn:
        rows = conn.execute(sql, tuple(params)).fetchall()
    return [_offer_link_dict(r) for r in rows]


def extract_mpn_candidates(text, max_n=12):
    """从 Case 标题/原文文本中提取疑似元器件型号（含字母+数字或有连字符的数字编码），按可信度排序去重。"""
    import re
    raw_tokens = re.findall(r"[A-Za-z0-9][A-Za-z0-9._/-]{2,34}", text or "")
    stop_words = {
        "THE", "AND", "FOR", "WITH", "PCS", "QTY", "MODEL", "PRICE", "BRAND", "EMAIL",
        "QUOTE", "OFFER", "ORDER", "HELLO", "DEAR", "BEST", "REGARDS", "THANKS", "PLEASE",
        "HTTPS", "HTTP", "WWW", "COM", "RMB", "USD", "KRW", "CNY", "LIMITED", "LTD", "INC",
        "CORP", "SHIPMENT", "STOCK", "DATE", "CODE", "DELIVERY", "LEADTIME", "AMOUNT",
    }
    scored = {}
    order_seq = []
    for tok in raw_tokens:
        t = tok.strip("./-_")
        tu = t.upper()
        if len(tu) < 4 or len(tu) > 32 or tu in stop_words:
            continue
        if "@" in t or ".." in t:
            continue
        digits = sum(ch.isdigit() for ch in t)
        alphas = sum(ch.isalpha() for ch in t)
        if digits == 0:
            continue
        # 过滤数量单位词（如 5000pcs / 1000pc / 10kpcs）和纯日期（如 2026-02-24）
        if re.match(r"^\d+k?pcs?$", tu, re.I):
            continue
        if alphas == 0:
            if re.match(r"^20\d{2}[-/.]?\d{2}", tu):
                continue
            if digits != len(t):
                continue
            score = 1.0 if len(t) >= 6 else 0.2
        else:
            score = 2.0 if "-" in t else 1.4
        if score < 1.0:
            continue
        if tu not in scored:
            scored[tu] = (score, len(order_seq), t)
            order_seq.append(tu)
    ranked = sorted(order_seq, key=lambda u: (-scored[u][0], -len(u), scored[u][1]))
    return [scored[u][2] for u in ranked[:max_n]]
