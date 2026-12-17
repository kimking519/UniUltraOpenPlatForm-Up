"""
历史客户订单Excel导入模块
用于将历史订单数据从Excel批量导入到系统
支持字段：日期, 交易编码, 报价编号, 客户订单号, 客户名称, 询价型号, 报价型号, 询价品牌, 报价品牌,
          询价数量, 报价数量, 目标价(RMB), 成本价(RMB), 报价(RMB), 报价(KRW), 报价(USD), 报价(JPY), 批号, 交期, 备注
"""

import pandas as pd
import os
import tempfile
from datetime import datetime
from Sills.base import get_db_connection
from Sills.db_cli import get_next_cli_id


def parse_excel(file_path):
    """
    解析Excel文件，返回DataFrame
    新字段列表：日期, 交易编码, 报价编号, 客户订单号, 客户名称, 询价型号, 报价型号, 询价品牌, 报价品牌,
              询价数量, 报价数量, 目标价(RMB), 成本价(RMB), 报价(RMB), 报价(KRW), 报价(USD), 报价(JPY), 批号, 交期, 备注
    """
    try:
        # 文本编号列强制按字符串读取，防止长交易编码/批号变成科学计数法或丢前导零
        str_cols = {
            '交易编码': str, '报价编号': str, '客户订单号': str, '客户名称': str,
            '询价型号': str, '报价型号': str, '询价品牌': str, '报价品牌': str,
            '批号': str, '交期': str, '备注': str
        }
        df = pd.read_excel(file_path, dtype=str_cols)
        # 清理列名，去除空格
        df.columns = [str(col).strip() for col in df.columns]
        return df
    except Exception as e:
        raise Exception(f"Excel解析失败: {str(e)}")


def find_or_create_customer(cli_name, conn):
    """
    按名称查找客户，不存在则创建
    返回 cli_id
    """
    if not cli_name or str(cli_name).strip() == "":
        return None, "客户名称为空"

    cli_name = str(cli_name).strip()

    # 查找现有客户（忽略大小写和空格）
    existing = conn.execute("""
        SELECT cli_id FROM uni_cli
        WHERE REPLACE(LOWER(cli_name), ' ', '') = REPLACE(LOWER(?), ' ', '')
    """, (cli_name,)).fetchone()

    if existing:
        return existing['cli_id'], None

    # 创建新客户
    cli_id = get_next_cli_id()
    conn.execute("""
        INSERT INTO uni_cli (cli_id, cli_name, cli_full_name)
        VALUES (?, ?, ?)
    """, (cli_id, cli_name, cli_name))

    return cli_id, None


def check_duplicate(manager_id, mpn, conn):
    """
    检查是否重复（同一订单+型号）
    """
    if not manager_id or not mpn:
        return False

    existing = conn.execute("""
        SELECT r.id FROM uni_order_manager_rel r
        JOIN uni_order ord ON r.order_id = ord.order_id
        JOIN uni_offer o ON ord.offer_id = o.offer_id
        WHERE r.manager_id = ? AND (o.inquiry_mpn = ? OR o.quoted_mpn = ?)
    """, (manager_id, mpn, mpn)).fetchone()

    return existing is not None


def find_bank_transaction_by_code(transaction_code, conn):
    """
    根据交易编码查找银行流水（兼容前导 0 差异）
    返回 transaction_id 或 None
    """
    if not transaction_code or str(transaction_code).strip() == "":
        return None

    transaction_code = str(transaction_code).strip()
    stripped_code = transaction_code.lstrip('0') or transaction_code

    # 通过 transaction_no 或 ledger_no 查找，兼容前导 0 差异
    row = conn.execute("""
        SELECT transaction_id FROM uni_bank_transaction
        WHERE transaction_no = ? OR ledger_no = ?
           OR LTRIM(transaction_no, '0') = ? OR LTRIM(ledger_no, '0') = ?
        LIMIT 1
    """, (transaction_code, transaction_code, stripped_code, stripped_code)).fetchone()

    if row:
        return row['transaction_id']
    return None


def import_history_orders(file_path, emp_id):
    """
    主导入函数
    返回: (success_count, skip_count, fail_count, errors[])
    支持银行流水按比例分配：同一transaction_code关联多个订单时，按各订单金额比例分配
    """
    print(f"[导入] 开始导入: {file_path}")
    success_count = 0
    skip_count = 0
    fail_count = 0
    errors = []
    linked_transactions = []  # 记录已关联的交易

    # 记录订单信息用于后续银行流水按比例分配
    # 格式: {transaction_code: [{'manager_id': ..., 'order_no': ..., 'amount': ...}, ...]}
    orders_by_transaction = {}

    try:
        # 解析Excel
        print("[导入] 解析Excel...")
        df = parse_excel(file_path)
        print(f"[导入] 解析完成，行数: {len(df)}, 列名: {list(df.columns)}")

        if df.empty:
            return 0, 0, 0, ["Excel文件为空"]

        # 检查必要列
        required = ['客户订单号', '客户名称', '询价型号', '报价数量']

        if not all(col in df.columns for col in required):
            missing = [col for col in required if col not in df.columns]
            return 0, 0, 0, [f"模板格式不匹配，缺少字段: {', '.join(missing)}"]

        # 分组字段和客户名字段
        group_col = '客户订单号'
        cli_name_col = '客户名称'

        # 按分组字段分组
        grouped = df.groupby(group_col)

        with get_db_connection() as conn:
            for order_no, group in grouped:
                try:
                    cli_id = None
                    transaction_code = None  # 交易编码（用于关联银行流水）

                    # 安全字符串提取（防止 pandas NaN 变成 'nan'）
                    def clean_str(val):
                        if val is None or (isinstance(val, float) and pd.isna(val)):
                            return ''
                        s = str(val).strip()
                        return '' if s.lower() in ('nan', 'none', 'nat') else s

                    # 获取第一条记录的客户信息和交易编码
                    first_row = group.iloc[0]
                    cli_name = clean_str(first_row.get(cli_name_col, ''))
                    transaction_code = clean_str(first_row.get('交易编码', ''))

                    # 解析订单日期
                    order_date_raw = first_row.get('日期', '') if '日期' in df.columns else ''
                    if pd.notna(order_date_raw) and str(order_date_raw).strip():
                        try:
                            if isinstance(order_date_raw, str):
                                order_date = datetime.strptime(order_date_raw.strip(), '%Y-%m-%d').strftime('%Y-%m-%d')
                            else:
                                order_date = pd.to_datetime(order_date_raw).strftime('%Y-%m-%d')
                        except:
                            order_date = datetime.now().strftime('%Y-%m-%d')
                    else:
                        order_date = datetime.now().strftime('%Y-%m-%d')

                    # 查找或创建客户
                    cli_id, err = find_or_create_customer(cli_name, conn)
                    if err:
                        errors.append(f"订单 {order_no}: {err}")
                        fail_count += len(group)
                        continue

                    # 检查订单是否已存在
                    existing_order = conn.execute(
                        "SELECT manager_id FROM uni_order_manager WHERE customer_order_no = ?",
                        (str(order_no),)
                    ).fetchone()

                    if existing_order:
                        manager_id = existing_order['manager_id']
                        # 历史订单默认已付款、已完结；如原订单无交易编码则补充
                        conn.execute(
                            "UPDATE uni_order_manager SET is_paid = 1, is_finished = 1 WHERE manager_id = ?",
                            (manager_id,)
                        )
                        if transaction_code:
                            conn.execute(
                                "UPDATE uni_order_manager SET transaction_code = ? WHERE manager_id = ? AND transaction_code IS NULL",
                                (transaction_code, manager_id)
                            )
                    else:
                        # 创建客户订单（历史订单默认已付款、已完结，保存交易编码）
                        manager_id = f"OM{datetime.now().strftime('%Y%m%d%H%M%S')}{os.urandom(2).hex().upper()}"
                        conn.execute("""
                            INSERT INTO uni_order_manager (manager_id, customer_order_no, order_date, cli_id, transaction_code, is_paid, is_finished)
                            VALUES (?, ?, ?, ?, ?, 1, 1)
                        """, (manager_id, str(order_no), order_date, cli_id, transaction_code if transaction_code else None))

                    # 遍历每行报价数据
                    for idx, row in group.iterrows():
                        try:
                            # 询价型号为空则跳过
                            inquiry_mpn = clean_str(row.get('询价型号', ''))
                            if not inquiry_mpn:
                                errors.append(f"订单 {order_no} 第{idx+1}行: 询价型号为空")
                                skip_count += 1
                                continue

                            # 报价型号默认使用询价型号
                            quoted_mpn = clean_str(row.get('报价型号', '')) or inquiry_mpn

                            # 准备报价数据
                            inquiry_brand = clean_str(row.get('询价品牌', ''))
                            quoted_brand = clean_str(row.get('报价品牌', '')) or inquiry_brand

                            # 安全数值转换
                            def safe_int(val, default=0):
                                try:
                                    v = row.get(val)
                                    if v is None or (isinstance(v, float) and pd.isna(v)):
                                        return default
                                    s = str(v).strip()
                                    if not s or s.lower() == 'nan':
                                        return default
                                    return int(float(s))
                                except:
                                    return default

                            def safe_float(val, default=0.0):
                                try:
                                    v = row.get(val)
                                    if v is None or (isinstance(v, float) and pd.isna(v)):
                                        return default
                                    s = str(v).strip()
                                    if not s or s.lower() == 'nan':
                                        return default
                                    return float(s)
                                except:
                                    return default

                            inquiry_qty = safe_int('询价数量', 0)
                            quoted_qty = safe_int('报价数量', 1)

                            target_price = safe_float('目标价(RMB)', 0.0)
                            cost_price = safe_float('成本价(RMB)', 0.0)
                            offer_price = safe_float('报价(RMB)', 0.0)
                            offer_price_krw = safe_float('报价(KRW)', 0.0)
                            offer_price_usd = safe_float('报价(USD)', 0.0)
                            offer_price_jpy = safe_float('报价(JPY)', 0.0)

                            date_code = clean_str(row.get('批号', ''))
                            delivery_date = clean_str(row.get('交期', ''))
                            remark = clean_str(row.get('备注', ''))

                            # 处理「报价编号」：有值则关联已有报价或用指定编号新建；为空则忽略不强行关联已有报价，按规则生成新编号
                            input_offer_id = clean_str(row.get('报价编号', '')) if '报价编号' in df.columns else ''
                            if input_offer_id:
                                existing_offer = conn.execute(
                                    "SELECT offer_id FROM uni_offer WHERE offer_id = ?",
                                    (input_offer_id,)
                                ).fetchone()
                                if existing_offer:
                                    offer_id = input_offer_id
                                    # 若已有报价关联的客户与导入不一致，优先更新为导入的客户(cli_id)
                                    conn.execute(
                                        "UPDATE uni_offer SET is_transferred = '已转', cli_id = ? WHERE offer_id = ?",
                                        (cli_id, offer_id)
                                    )
                                else:
                                    offer_id = input_offer_id
                                    conn.execute("""
                                        INSERT INTO uni_offer (
                                            offer_id, offer_date, quote_id, cli_id, inquiry_mpn, quoted_mpn,
                                            inquiry_brand, quoted_brand, inquiry_qty, quoted_qty,
                                            target_price_rmb, cost_price_rmb, offer_price_rmb, price_kwr, price_usd, price_jpy,
                                            date_code, delivery_date, emp_id, remark, status, is_transferred
                                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                                    """, (
                                        offer_id, order_date, None, cli_id,
                                        inquiry_mpn, quoted_mpn, inquiry_brand, quoted_brand,
                                        inquiry_qty, quoted_qty,
                                        target_price, cost_price, offer_price, offer_price_krw, offer_price_usd, offer_price_jpy,
                                        date_code, delivery_date, emp_id, remark, '已报价', '已转'
                                    ))
                            else:
                                # 生成新报价ID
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
                                offer_id = f"b{new_num:05d}"

                                conn.execute("""
                                    INSERT INTO uni_offer (
                                        offer_id, offer_date, quote_id, cli_id, inquiry_mpn, quoted_mpn,
                                        inquiry_brand, quoted_brand, inquiry_qty, quoted_qty,
                                        target_price_rmb, cost_price_rmb, offer_price_rmb, price_kwr, price_usd, price_jpy,
                                        date_code, delivery_date, emp_id, remark, status, is_transferred
                                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                                """, (
                                    offer_id, order_date, None, cli_id,
                                    inquiry_mpn, quoted_mpn, inquiry_brand, quoted_brand,
                                    inquiry_qty, quoted_qty,
                                    target_price, cost_price, offer_price, offer_price_krw, offer_price_usd, offer_price_jpy,
                                    date_code, delivery_date, emp_id, remark, '已报价', '已转'
                                ))

                            # 通过标准路径 uni_order -> uni_order_manager_rel 建立关联
                            existing_sales_order = conn.execute(
                                "SELECT order_id FROM uni_order WHERE offer_id = ?",
                                (offer_id,)
                            ).fetchone()
                            if existing_sales_order:
                                sales_order_id = existing_sales_order['order_id']
                                conn.execute(
                                    "UPDATE uni_order SET cli_id = ? WHERE order_id = ?",
                                    (cli_id, sales_order_id)
                                )
                            else:
                                last_ord = conn.execute(
                                    "SELECT order_id FROM uni_order WHERE order_id LIKE 'd%' ORDER BY order_id DESC LIMIT 1"
                                ).fetchone()
                                if last_ord:
                                    try:
                                        ord_num = int(last_ord['order_id'][1:]) + 1
                                    except:
                                        ord_num = 1
                                else:
                                    ord_num = 1
                                sales_order_id = f"d{ord_num:05d}"

                                conn.execute("""
                                    INSERT INTO uni_order (
                                        order_id, order_no, order_date, cli_id, offer_id,
                                        inquiry_mpn, inquiry_brand, price_rmb, price_kwr, price_usd,
                                        cost_price_rmb, is_finished, is_paid, paid_amount, return_status,
                                        remark, is_transferred
                                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                                """, (
                                    sales_order_id, sales_order_id, order_date, cli_id, offer_id,
                                    quoted_mpn, quoted_brand, offer_price, offer_price_krw, offer_price_usd,
                                    cost_price, 1, 1, 0.0, '正常', remark, '未转'
                                ))

                            existing_rel = conn.execute(
                                "SELECT id FROM uni_order_manager_rel WHERE manager_id = ? AND order_id = ?",
                                (manager_id, sales_order_id)
                            ).fetchone()
                            if existing_rel:
                                skip_count += 1
                                continue

                            conn.execute(
                                "INSERT INTO uni_order_manager_rel (manager_id, order_id) VALUES (?, ?)",
                                (manager_id, sales_order_id)
                            )

                            success_count += 1

                        except Exception as e:
                            errors.append(f"订单 {order_no} 型号 {quoted_mpn}: {str(e)}")
                            fail_count += 1

                    # 提交当前订单的事务
                    conn.commit()

                    # 更新订单汇总
                    from Sills.db_order_manager import recalculate_manager_totals
                    recalculate_manager_totals(manager_id)

                    # 记录订单信息用于后续银行流水按比例分配（按去前导 0 归一化分组）
                    if transaction_code:
                        norm_tx_code = transaction_code.lstrip('0') or transaction_code
                        # 获取订单总金额（使用任意币种，优先RMB）
                        manager = conn.execute(
                            "SELECT total_price_rmb, total_price_kwr, total_price_usd, total_price_jpy FROM uni_order_manager WHERE manager_id = ?",
                            (manager_id,)
                        ).fetchone()
                        if manager:
                            # 使用第一个有值的币种金额
                            order_amount = float(manager['total_price_rmb'] or manager['total_price_jpy'] or manager['total_price_kwr'] or manager['total_price_usd'] or 0)
                            if order_amount > 0:
                                if norm_tx_code not in orders_by_transaction:
                                    orders_by_transaction[norm_tx_code] = []
                                orders_by_transaction[norm_tx_code].append({
                                    'manager_id': manager_id,
                                    'order_no': order_no,
                                    'amount': order_amount
                                })

                except Exception as e:
                    errors.append(f"订单 {order_no}: {str(e)}")
                    fail_count += len(group)
                    conn.rollback()

        # 所有订单导入完成后，按比例分配银行流水（打开独立连接避免已关闭连接报错）
        print("[导入] 开始银行流水按比例分配...")
        with get_db_connection() as tx_conn:
            for transaction_code, orders in orders_by_transaction.items():
                try:
                    transaction_id = find_bank_transaction_by_code(transaction_code, tx_conn)
                    if not transaction_id:
                        errors.append(f"交易编码 {transaction_code}: 未找到对应银行流水")
                        continue

                    # 获取银行流水金额（字段名为 transaction_amount）
                    transaction = tx_conn.execute(
                        "SELECT transaction_amount FROM uni_bank_transaction WHERE transaction_id = ?",
                        (transaction_id,)
                    ).fetchone()
                    if not transaction:
                        errors.append(f"交易编码 {transaction_code}: 银行流水不存在")
                        continue

                    bank_amount = float(transaction['transaction_amount'] or 0)
                    if bank_amount <= 0:
                        errors.append(f"交易编码 {transaction_code}: 银行流水金额为0")
                        continue

                    # 检查是否已存在关联（已分配的金额）
                    existing_allocations = tx_conn.execute(
                        "SELECT manager_id, allocation_amount FROM uni_bank_ledger WHERE transaction_id = ?",
                        (transaction_id,)
                    ).fetchall()

                    # 如果已有分配，检查是否已全部分配
                    allocated_amount = sum(float(a['allocation_amount'] or 0) for a in existing_allocations)
                    remaining_amount = bank_amount - allocated_amount

                    if remaining_amount <= 0:
                        for o in orders:
                            if not any(a['manager_id'] == o['manager_id'] for a in existing_allocations):
                                errors.append(f"订单 {o['order_no']}: 银行流水已全额分配给其他订单")
                        continue

                    # 只处理未分配的订单
                    unassigned_orders = [o for o in orders if not any(a['manager_id'] == o['manager_id'] for a in existing_allocations)]
                    if not unassigned_orders:
                        continue

                    unassigned_total = sum(o['amount'] for o in unassigned_orders)

                    for order_info in unassigned_orders:
                        if unassigned_total > 0:
                            allocation_amount = remaining_amount * (order_info['amount'] / unassigned_total)
                        else:
                            allocation_amount = remaining_amount / len(unassigned_orders)

                        allocation_amount = round(allocation_amount, 2)

                        from Sills.db_bank_ledger import create_ledger
                        success, result = create_ledger(
                            transaction_id=transaction_id,
                            manager_id=order_info['manager_id'],
                            allocation_amount=allocation_amount,
                            is_primary=1 if len(orders) == 1 else 0,
                            match_type='manual',
                            created_by=emp_id,
                            remark=f'历史订单导入按比例分配，交易编码: {transaction_code}, 分配比例: {order_info["amount"]}/{unassigned_total}'
                        )
                        if success:
                            linked_transactions.append({
                                'order_no': order_info['order_no'],
                                'transaction_code': transaction_code,
                                'allocation_amount': allocation_amount
                            })
                        else:
                            errors.append(f"订单 {order_info['order_no']} 关联流水失败: {result}")

                except Exception as e:
                    errors.append(f"交易编码 {transaction_code} 分配流水时出错: {str(e)}")

        # 返回结果
        result_msg = f"成功导入 {success_count} 条报价"
        if linked_transactions:
            result_msg += f"，银行流水按比例分配 {len(linked_transactions)} 条订单"
            # 输出详细分配信息
            for lt in linked_transactions:
                print(f"[导入] 订单 {lt['order_no']}: 分配金额 {lt.get('allocation_amount', 'N/A')}")

        return success_count, skip_count, fail_count, errors

    except Exception as e:
        return 0, 0, 0, [f"导入过程出错: {str(e)}"]