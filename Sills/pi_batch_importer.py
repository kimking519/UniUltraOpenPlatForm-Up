"""
批量上传 PI Excel 自动转客户订单模块
- parse_pi_excel_bytes(): 解析单个 PI Excel（支持韩元/美元/日元/人民币模板及通用表头）
- commit_pi_batch_orders(): 批量创建客户订单、写入关联报价/销售订单明细、自动挂载原 PI 附件并重算汇总
"""
import io
import os
import re
import shutil
import uuid
from datetime import datetime
from typing import Any

import openpyxl

from Sills.base import get_db_connection, get_exchange_rates
from Sills.db_bank_ledger import convert_currency_to_rmb
from Sills.db_offer import add_offer
from Sills.db_order_manager import (
    add_attachment,
    add_manager,
    batch_convert_offers_to_manager,
    generate_customer_order_no,
    recalculate_manager_totals,
    resolve_order_currency,
)

_PI_TMP_DIR = os.path.join("uploads", "pi_batch_tmp")
_PI_ATT_DIR = os.path.join("uploads", "order_attachments")


def _safe_filename(name: str) -> str:
    base = os.path.basename(str(name or "pi.xlsx")).strip()
    return re.sub(r'[\\/:*?"<>|]+', "_", base) or "pi.xlsx"


def _clean_cell_str(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, datetime):
        return v.strftime("%Y-%m-%d")
    return str(v).strip()


def _parse_float(v: Any) -> float:
    if v is None:
        return 0.0
    if isinstance(v, (int, float)):
        return float(v)
    s = re.sub(r"[^\d.\-]", "", str(v))
    try:
        return float(s) if s else 0.0
    except Exception:
        return 0.0


def _parse_int(v: Any) -> int:
    return int(round(_parse_float(v)))


def _detect_currency_from_text(text: str) -> str:
    u = str(text or "").upper()
    if "KRW" in u or "KWR" in u or "₩" in u or "韩元" in u or "원" in u:
        return "KRW"
    if "USD" in u or "US$" in u or "美元" in u:
        return "USD"
    if "JPY" in u or "日元" in u or "円" in u:
        return "JPY"
    if "RMB" in u or "CNY" in u or "人民币" in u:
        return "RMB"
    return ""


def _normalize_date(raw: Any) -> str:
    if isinstance(raw, datetime):
        return raw.strftime("%Y-%m-%d")
    s = _clean_cell_str(raw)
    if not s:
        return ""
    m = re.search(r"(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})", s)
    if m:
        return f"{int(m.group(1)):04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
    m2 = re.search(r"(\d{4})(\d{2})(\d{2})", s)
    if m2:
        return f"{m2.group(1)}-{m2.group(2)}-{m2.group(3)}"
    return ""


def _match_customer(company: str, email: str, filename: str, cli_list: list[dict]) -> dict:
    """按 邮箱精确 > 公司全称/简称精确 > 文件名客户名 > 包含模糊 顺序匹配 uni_cli"""
    em_low = (email or "").strip().lower()
    comp_low = (company or "").strip().lower()
    fn_low = (filename or "").strip().lower()

    # 从文件名提取可能客户名（如 Proforma Invoice_태주솔루션_UNI2026...xlsx）
    fn_cli_hint = ""
    parts = re.split(r"[_\-\s]+", os.path.splitext(os.path.basename(filename or ""))[0])
    for p in parts:
        pl = p.strip().lower()
        if not pl or pl in ("proforma", "invoice", "pi", "ci", "commercial", "k", "u", "jp", "kr", "us"):
            continue
        if re.match(r"^uni", pl) or re.match(r"^\d{6,}$", pl) or re.match(r"^c\d{2,}$", pl):
            continue
        fn_cli_hint = pl
        break

    # 1. 邮箱精确匹配
    if em_low:
        for c in cli_list:
            c_em = str(c.get("email") or "").strip().lower()
            if c_em and c_em == em_low:
                return {"cli_id": c["cli_id"], "cli_name": c["cli_name"], "match_by": "邮箱匹配"}

    # 2. 公司名/全称精确匹配
    if comp_low:
        for c in cli_list:
            cn = str(c.get("cli_name") or "").strip().lower()
            cf = str(c.get("cli_full_name") or "").strip().lower()
            if comp_low == cn or (cf and comp_low == cf):
                return {"cli_id": c["cli_id"], "cli_name": c["cli_name"], "match_by": "名称精确匹配"}

    # 3. 文件名/公司名包含模糊匹配
    for hint, tag in ((comp_low, "公司名模糊匹配"), (fn_cli_hint, "文件名客户匹配"), (fn_low, "文件名模糊匹配")):
        if not hint or len(hint) < 2:
            continue
        best = None
        best_len = 0
        for c in cli_list:
            cn = str(c.get("cli_name") or "").strip().lower()
            cf = str(c.get("cli_full_name") or "").strip().lower()
            for cand in (cn, cf):
                if cand and len(cand) >= 2 and (cand in hint or hint in cand):
                    if len(cand) > best_len:
                        best = c
                        best_len = len(cand)
        if best:
            return {"cli_id": best["cli_id"], "cli_name": best["cli_name"], "match_by": tag}

    return {"cli_id": "", "cli_name": "", "match_by": ""}


def parse_pi_excel_bytes(raw_bytes: bytes, filename: str, cli_list: list[dict]) -> dict[str, Any]:
    """解析单个 PI Excel 并暂存原文件供确认后自动挂附件"""
    safe_name = _safe_filename(filename)
    try:
        wb = openpyxl.load_workbook(io.BytesIO(raw_bytes), data_only=True)
        ws = wb.active
    except Exception as e:
        return {"success": False, "filename": safe_name, "error": f"Excel 读取失败（仅支持 .xlsx）：{e}"}

    invoice_no = ""
    order_date = ""
    company = ""
    email = ""
    contact = ""
    currency = ""
    header_row = 0
    col_map: dict[str, int] = {}

    max_r = min(ws.max_row or 0, 200)
    max_c = min(ws.max_column or 0, 16)

    # 1. 扫描头部元数据与明细表头行
    for r in range(1, max_r + 1):
        row_vals = [_clean_cell_str(ws.cell(r, c).value) for c in range(1, max_c + 1)]
        row_join = " ".join(v for v in row_vals if v)
        if not row_join:
            continue

        # 识别表头行（同时包含 Part No / 型号 与 Qty / 数量）
        if not header_row:
            low_vals = [v.lower() for v in row_vals]
            mpn_col = next((i + 1 for i, v in enumerate(low_vals) if any(k in v for k in ("part no", "part number", "mpn", "model", "型号", "품명"))), 0)
            qty_col = next((i + 1 for i, v in enumerate(low_vals) if any(k in v for k in ("qty", "quantity", "数量", "수량"))), 0)
            if mpn_col and qty_col:
                header_row = r
                col_map["mpn"] = mpn_col
                col_map["qty"] = qty_col
                col_map["brand"] = next((i + 1 for i, v in enumerate(low_vals) if any(k in v for k in ("manufacturer", "brand", "mfg", "品牌", "제조사"))), 0)
                col_map["dc"] = next((i + 1 for i, v in enumerate(low_vals) if any(k in v for k in ("d/c", "date code", "批号", "dc"))), 0)
                col_map["lt"] = next((i + 1 for i, v in enumerate(low_vals) if any(k in v for k in ("l/t", "lead", "交期", "납기"))), 0)
                col_map["unit_price"] = next((i + 1 for i, v in enumerate(low_vals) if any(k in v for k in ("unit price", "u/p", "单价", "단가"))), 0)
                col_map["total"] = next((i + 1 for i, v in enumerate(low_vals) if any(k in v for k in ("total", "amount", "总价", "金额", "금액"))), 0)
                # 从单价/总价表头识别币种
                for kcol in ("unit_price", "total"):
                    ci = col_map.get(kcol) or 0
                    if ci:
                        c_det = _detect_currency_from_text(row_vals[ci - 1])
                        if c_det:
                            currency = c_det
                            break
                continue

        # 元数据行扫描
        for i, v in enumerate(row_vals):
            vl = v.lower().rstrip(":： ")
            next_val = next((x for x in row_vals[i + 1:] if x), "")
            if not invoice_no and vl in ("invoice no.", "invoice no", "pi no.", "pi no", "order no.", "order no", "发票号", "订单号"):
                invoice_no = next_val
            elif not order_date and vl in ("date", "invoice date", "order date", "日期"):
                order_date = _normalize_date(ws.cell(r, i + 2).value if i + 2 <= max_c else next_val) or _normalize_date(next_val)
            elif not company and vl in ("company", "buyer", "customer", "客户", "公司"):
                company = next_val
            elif not email and vl in ("email", "e-mail", "邮箱"):
                email = next_val
            elif not contact and vl in ("contact", "attn", "联系人"):
                contact = next_val
            elif not currency and ("currency" in vl or "币种" in vl):
                currency = _detect_currency_from_text(v + " " + next_val)

    # 2. 提取明细行
    items: list[dict[str, Any]] = []
    if header_row and col_map.get("mpn"):
        for r in range(header_row + 1, max_r + 1):
            mpn = _clean_cell_str(ws.cell(r, col_map["mpn"]).value)
            first_cell = _clean_cell_str(ws.cell(r, 1).value).lower()
            if any(k in first_cell for k in ("total", "terms", "payment", "bank", "thank you", "subtotal", "合计", "总计")):
                break
            if not mpn:
                # 遇到连续空行或底部说明行即停
                if any(k in _clean_cell_str(ws.cell(r, col_map.get("total") or 1).value).lower() for k in ("total", "合计")):
                    break
                continue
            qty = _parse_int(ws.cell(r, col_map["qty"]).value) if col_map.get("qty") else 0
            unit_p = _parse_float(ws.cell(r, col_map["unit_price"]).value) if col_map.get("unit_price") else 0.0
            tot_p = _parse_float(ws.cell(r, col_map["total"]).value) if col_map.get("total") else 0.0
            if qty <= 0 and unit_p <= 0 and tot_p <= 0:
                continue
            if qty <= 0:
                qty = 1
            if unit_p <= 0 and tot_p > 0 and qty > 0:
                unit_p = round(tot_p / qty, 4)
            if tot_p <= 0 and unit_p > 0:
                tot_p = round(unit_p * qty, 2)
            items.append({
                "mpn": mpn,
                "brand": _clean_cell_str(ws.cell(r, col_map["brand"]).value) if col_map.get("brand") else "",
                "dc": _clean_cell_str(ws.cell(r, col_map["dc"]).value) if col_map.get("dc") else "",
                "lead_time": _clean_cell_str(ws.cell(r, col_map["lt"]).value) if col_map.get("lt") else "",
                "qty": qty,
                "unit_price": unit_p,
                "total_amount": round(tot_p, 2),
            })

    # 3. 兜底推导币种、日期、单号
    if not currency:
        fn_u = safe_name.upper()
        if "_U." in fn_u or "_US" in fn_u or "USD" in fn_u:
            currency = "USD"
        elif "_JP" in fn_u or "JPY" in fn_u:
            currency = "JPY"
        elif "RMB" in fn_u or "CNY" in fn_u:
            currency = "RMB"
        else:
            currency = "KRW"
    currency = resolve_order_currency(currency)

    if not order_date:
        order_date = _normalize_date(invoice_no) or _normalize_date(safe_name) or datetime.now().strftime("%Y-%m-%d")

    cli_match = _match_customer(company, email, safe_name, cli_list)

    if not invoice_no:
        m_no = re.search(r"(UNI[-A-Z0-9]*\d{8,})", safe_name, flags=re.I)
        if m_no:
            invoice_no = m_no.group(1).upper()

    # 检查单号是否已存在
    is_duplicate = False
    if invoice_no:
        with get_db_connection() as conn:
            dup = conn.execute(
                "SELECT manager_id FROM uni_order_manager WHERE customer_order_no = ?",
                (invoice_no,),
            ).fetchone()
            is_duplicate = bool(dup)

    # 暂存原 PI 文件，确认创建时挂为订单附件
    os.makedirs(_PI_TMP_DIR, exist_ok=True)
    staged_token = f"{uuid.uuid4().hex[:12]}_{safe_name}"
    staged_path = os.path.join(_PI_TMP_DIR, staged_token)
    with open(staged_path, "wb") as f:
        f.write(raw_bytes)

    total_amount = round(sum(float(it.get("total_amount") or 0) for it in items), 2)
    return {
        "success": True,
        "filename": safe_name,
        "staged_token": staged_token,
        "invoice_no": invoice_no,
        "order_date": order_date,
        "company": company,
        "email": email,
        "contact": contact,
        "cli_id": cli_match["cli_id"],
        "cli_name": cli_match["cli_name"],
        "cli_match_by": cli_match["match_by"],
        "currency": currency,
        "items": items,
        "item_count": len(items),
        "total_amount": total_amount,
        "is_duplicate": is_duplicate,
        "error": "" if items else "未识别到型号明细行，请检查 PI 表头格式",
    }


def _extract_items_and_meta_from_rows(rows: list[list[str]], raw_text: str, filename: str, cli_list: list[dict], raw_bytes: bytes) -> dict[str, Any]:
    """通用二维行表 + 文本元数据解析（供 PDF / XLS 复用）"""
    safe_name = _safe_filename(filename)
    invoice_no = ""
    order_date = ""
    company = ""
    email = ""
    contact = ""
    currency = ""
    items: list[dict[str, Any]] = []

    # 1. 从全文文本提取常见元数据
    for line in (raw_text or "").splitlines():
        s = line.strip()
        if not s:
            continue
        if not invoice_no:
            m = re.search(r"(?:Invoice\s*No\.?|PI\s*No\.?|Order\s*No\.?|发票号|订单号)\s*[:：]?\s*([A-Z0-9][A-Z0-9\-_]{5,})", s, flags=re.I)
            if m:
                invoice_no = m.group(1).strip()
        if not order_date:
            m = re.search(r"(?:Date|Invoice\s*Date|Order\s*Date|日期)\s*[:：]?\s*([\d]{4}[-/.年]\d{1,2}[-/.月]\d{1,2})", s, flags=re.I)
            if m:
                order_date = _normalize_date(m.group(1))
        if not company:
            m = re.search(r"(?:Company|Buyer|Customer|客户|公司)\s*[:：]\s*(.+)$", s, flags=re.I)
            if m:
                company = m.group(1).strip()
        if not email:
            m = re.search(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}", s)
            if m and "unicornsemi" not in m.group(0).lower():
                email = m.group(0).strip()
        if not contact:
            m = re.search(r"(?:Contact|Attn|联系人)\s*[:：]\s*([^|]+)", s, flags=re.I)
            if m and "joy" not in m.group(1).lower():
                contact = m.group(1).strip()
        if not currency and ("currency" in s.lower() or "币种" in s):
            currency = _detect_currency_from_text(s)

    # 2. 扫描表格行提取明细
    header_idx = -1
    col_map: dict[str, int] = {}
    for idx, row in enumerate(rows):
        clean_row = [_clean_cell_str(c).replace("\n", " ") for c in (row or [])]
        if header_idx < 0:
            low_vals = [v.lower() for v in clean_row]
            mpn_col = next((i for i, v in enumerate(low_vals) if any(k in v for k in ("part no", "part number", "mpn", "model", "型号", "품명"))), -1)
            qty_col = next((i for i, v in enumerate(low_vals) if any(k in v for k in ("qty", "quantity", "数量", "수량"))), -1)
            if mpn_col >= 0 and qty_col >= 0:
                header_idx = idx
                col_map["mpn"] = mpn_col
                col_map["qty"] = qty_col
                col_map["brand"] = next((i for i, v in enumerate(low_vals) if any(k in v for k in ("manufacturer", "brand", "mfg", "品牌", "제조사"))), -1)
                col_map["dc"] = next((i for i, v in enumerate(low_vals) if any(k in v for k in ("d/c", "date code", "批号", "dc"))), -1)
                col_map["lt"] = next((i for i, v in enumerate(low_vals) if any(k in v for k in ("l/t", "lead", "交期", "납기"))), -1)
                col_map["unit_price"] = next((i for i, v in enumerate(low_vals) if any(k in v for k in ("unit price", "u/p", "单价", "단가"))), -1)
                col_map["total"] = next((i for i, v in enumerate(low_vals) if any(k in v for k in ("total", "amount", "总价", "金额", "금액"))), -1)
                for kcol in ("unit_price", "total"):
                    ci = col_map.get(kcol, -1)
                    if ci >= 0 and ci < len(clean_row):
                        c_det = _detect_currency_from_text(clean_row[ci])
                        if c_det:
                            currency = c_det
                            break
                continue
        else:
            joined_low = " ".join(clean_row).lower()
            if any(k in (clean_row[0].lower() if clean_row else "") for k in ("total", "terms", "payment", "bank", "thank you", "subtotal", "合计", "总计")):
                break
            mpn = clean_row[col_map["mpn"]] if col_map["mpn"] < len(clean_row) else ""
            if not mpn or mpn.lower() in ("part no.", "part no", "mpn", "model"):
                if "total amount" in joined_low:
                    break
                continue
            qty = _parse_int(clean_row[col_map["qty"]]) if col_map["qty"] < len(clean_row) else 0
            unit_p = _parse_float(clean_row[col_map["unit_price"]]) if (col_map.get("unit_price", -1) >= 0 and col_map["unit_price"] < len(clean_row)) else 0.0
            tot_p = _parse_float(clean_row[col_map["total"]]) if (col_map.get("total", -1) >= 0 and col_map["total"] < len(clean_row)) else 0.0
            if qty <= 0 and unit_p <= 0 and tot_p <= 0:
                continue
            if qty <= 0:
                qty = 1
            if unit_p <= 0 and tot_p > 0:
                unit_p = round(tot_p / qty, 4)
            if tot_p <= 0 and unit_p > 0:
                tot_p = round(unit_p * qty, 2)
            items.append({
                "mpn": mpn,
                "brand": clean_row[col_map["brand"]] if (col_map.get("brand", -1) >= 0 and col_map["brand"] < len(clean_row)) else "",
                "dc": clean_row[col_map["dc"]] if (col_map.get("dc", -1) >= 0 and col_map["dc"] < len(clean_row)) else "",
                "lead_time": clean_row[col_map["lt"]] if (col_map.get("lt", -1) >= 0 and col_map["lt"] < len(clean_row)) else "",
                "qty": qty,
                "unit_price": unit_p,
                "total_amount": round(tot_p, 2),
            })

    if not currency:
        currency = _detect_currency_from_text(raw_text) or _detect_currency_from_text(safe_name) or "KRW"
    currency = resolve_order_currency(currency)

    if not invoice_no:
        m_no = re.search(r"(UNI[-A-Z0-9]*\d{8,})", (raw_text or "") + " " + safe_name, flags=re.I)
        if m_no:
            invoice_no = m_no.group(1).upper()

    if not order_date:
        order_date = _normalize_date(invoice_no) or _normalize_date(safe_name) or datetime.now().strftime("%Y-%m-%d")

    cli_match = _match_customer(company, email, safe_name, cli_list)
    is_duplicate = check_order_no_exists(invoice_no)

    os.makedirs(_PI_TMP_DIR, exist_ok=True)
    staged_token = f"{uuid.uuid4().hex[:12]}_{safe_name}"
    with open(os.path.join(_PI_TMP_DIR, staged_token), "wb") as f:
        f.write(raw_bytes)

    total_amount = round(sum(float(it.get("total_amount") or 0) for it in items), 2)
    return {
        "success": True,
        "filename": safe_name,
        "staged_token": staged_token,
        "invoice_no": invoice_no,
        "order_date": order_date,
        "company": company,
        "email": email,
        "contact": contact,
        "cli_id": cli_match["cli_id"],
        "cli_name": cli_match["cli_name"],
        "cli_match_by": cli_match["match_by"],
        "currency": currency,
        "items": items,
        "item_count": len(items),
        "total_amount": total_amount,
        "is_duplicate": is_duplicate,
        "error": "" if items else "未识别到 PDF/表格中的型号明细行，请检查 PI 格式",
    }


def parse_pi_pdf_bytes(raw_bytes: bytes, filename: str, cli_list: list[dict]) -> dict[str, Any]:
    """使用 pdfplumber 解析 PDF 格式 PI（支持多页表格与文本元数据提取）"""
    safe_name = _safe_filename(filename)
    try:
        import pdfplumber
        all_rows: list[list[str]] = []
        text_parts: list[str] = []
        with pdfplumber.open(io.BytesIO(raw_bytes)) as pdf:
            for page in pdf.pages[:10]:
                t = page.extract_text() or ""
                if t:
                    text_parts.append(t)
                for tbl in (page.extract_tables() or []):
                    for row in (tbl or []):
                        if row and any(c not in (None, "") for c in row):
                            all_rows.append([_clean_cell_str(c) for c in row])
        return _extract_items_and_meta_from_rows(all_rows, "\n".join(text_parts), safe_name, cli_list, raw_bytes)
    except Exception as e:
        return {"success": False, "filename": safe_name, "error": f"PDF 读取失败：{e}"}


def parse_pi_file_bytes(raw_bytes: bytes, filename: str, cli_list: list[dict]) -> dict[str, Any]:
    """统一入口：自动识别 .xlsx / .xls / .pdf 格式 PI"""
    safe_name = _safe_filename(filename)
    ext = os.path.splitext(safe_name)[1].lower()
    if ext == ".pdf":
        return parse_pi_pdf_bytes(raw_bytes, safe_name, cli_list)
    if ext in (".xlsx", ".xlsm"):
        return parse_pi_excel_bytes(raw_bytes, safe_name, cli_list)
    if ext == ".xls":
        try:
            import pandas as pd
            df = pd.read_excel(io.BytesIO(raw_bytes), header=None)
            rows = [[_clean_cell_str(v) for v in r] for r in df.fillna("").values.tolist()]
            raw_text = "\n".join(" ".join(v for v in r if v) for r in rows)
            return _extract_items_and_meta_from_rows(rows, raw_text, safe_name, cli_list, raw_bytes)
        except Exception as e:
            return {"success": False, "filename": safe_name, "error": f"旧版 .xls 解析失败（建议另存为 .xlsx 或 .pdf）：{e}"}
    return {"success": False, "filename": safe_name, "error": f"不支持的文件格式 {ext}，请上传 .xlsx / .xls / .pdf"}


def check_order_no_exists(order_no: str) -> bool:
    """检查客户订单号是否已存在于 uni_order_manager"""
    clean = str(order_no or "").strip()
    if not clean:
        return False
    try:
        with get_db_connection() as conn:
            row = conn.execute(
                "SELECT 1 FROM uni_order_manager WHERE customer_order_no = ? LIMIT 1",
                (clean,),
            ).fetchone()
            return bool(row)
    except Exception:
        return False


def commit_pi_batch_orders(entries: list[dict], emp_id: str = "000") -> dict[str, Any]:
    """根据用户核对后的 PI 列表批量创建客户订单、关联报价明细并挂载原 PI 附件"""
    created = []
    failed = []
    krw_val, usd_val, jpy_val = get_exchange_rates()

    for idx, entry in enumerate(entries or [], 1):
        fname = str(entry.get("filename") or f"PI#{idx}")
        cli_id = str(entry.get("cli_id") or "").strip()
        if not cli_id:
            failed.append({"filename": fname, "error": "未选择客户"})
            continue

        order_date = str(entry.get("order_date") or "").strip() or datetime.now().strftime("%Y-%m-%d")
        currency = resolve_order_currency(entry.get("currency") or "KRW")
        raw_order_no = str(entry.get("invoice_no") or "").strip()
        items = entry.get("items") or []
        if not items:
            failed.append({"filename": fname, "error": "没有可导入的型号明细"})
            continue

        # 若单号留空或与已有单号冲突，自动按客户编码生成唯一单号
        order_no = raw_order_no
        if order_no:
            with get_db_connection() as conn:
                dup = conn.execute(
                    "SELECT manager_id FROM uni_order_manager WHERE customer_order_no = ?",
                    (order_no,),
                ).fetchone()
                if dup:
                    order_no = generate_customer_order_no(order_date=order_date, conn=conn, cli_id=cli_id)

        ok_m, res_m = add_manager({
            "customer_order_no": order_no,
            "cli_id": cli_id,
            "order_date": order_date,
            "currency": currency,
            "remark": f"PI批量导入: {fname}",
        })
        if not ok_m or not isinstance(res_m, dict):
            failed.append({"filename": fname, "error": f"创建客户订单失败: {res_m}"})
            continue

        manager_id = res_m["manager_id"]
        final_order_no = res_m["customer_order_no"]
        offer_ids = []

        for it in items:
            mpn = str(it.get("mpn") or "").strip()
            if not mpn:
                continue
            qty = max(1, _parse_int(it.get("qty")))
            unit_price = _parse_float(it.get("unit_price"))
            rmb_price = round(convert_currency_to_rmb(unit_price, currency, krw_val, usd_val, jpy_val), 4)
            offer_payload: dict[str, Any] = {
                "cli_id": cli_id,
                "offer_date": order_date,
                "inquiry_mpn": mpn,
                "quoted_mpn": mpn,
                "inquiry_brand": str(it.get("brand") or "").strip(),
                "quoted_brand": str(it.get("brand") or "").strip(),
                "inquiry_qty": qty,
                "actual_qty": qty,
                "quoted_qty": qty,
                "offer_price_rmb": rmb_price,
                "date_code": str(it.get("dc") or "").strip(),
                "delivery_date": str(it.get("lead_time") or "").strip(),
                "remark": f"PI导入({final_order_no})",
                "status": "已转订单",
            }
            if currency == "KRW":
                offer_payload["price_kwr"] = unit_price
            elif currency == "USD":
                offer_payload["price_usd"] = unit_price
            elif currency == "JPY":
                offer_payload["price_jpy"] = unit_price

            ok_o, msg_o = add_offer(offer_payload, emp_id=emp_id or "000")
            if ok_o:
                m_oid = re.search(r"b\d{5,}", str(msg_o))
                if m_oid:
                    offer_ids.append(m_oid.group(0))

        if offer_ids:
            batch_convert_offers_to_manager(offer_ids, manager_id)

        # 挂载原 PI 附件
        staged_token = os.path.basename(str(entry.get("staged_token") or ""))
        if staged_token:
            src_path = os.path.join(_PI_TMP_DIR, staged_token)
            if os.path.isfile(src_path):
                os.makedirs(_PI_ATT_DIR, exist_ok=True)
                dst_name = f"{manager_id}_{_safe_filename(fname)}"
                dst_path = os.path.join(_PI_ATT_DIR, dst_name)
                try:
                    shutil.move(src_path, dst_path)
                    add_attachment(manager_id, dst_path, "PI", fname)
                except Exception:
                    pass

        try:
            recalculate_manager_totals(manager_id)
        except Exception:
            pass

        created.append({
            "filename": fname,
            "manager_id": manager_id,
            "customer_order_no": final_order_no,
            "item_count": len(offer_ids),
            "currency": currency,
        })

    return {
        "success": len(created) > 0,
        "created_count": len(created),
        "failed_count": len(failed),
        "created": created,
        "failed": failed,
        "message": f"成功导入 {len(created)} 个客户订单" + (f"，失败 {len(failed)} 个" if failed else ""),
    }
