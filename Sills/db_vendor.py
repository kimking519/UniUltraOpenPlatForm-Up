import csv
import io
from datetime import datetime
from typing import Any, Optional

from Sills.base import get_db_connection

# 模板与导出严格一致的 28 列（顺序与表头固定；黑名单两列追加在末尾以兼容旧26列无表头文件）
VENDOR_EXCEL_FIELDS: list[tuple[str, str]] = [
    ("vendor_id", "供应商编号"),
    ("vendor_name", "供应商名称"),
    ("short_name", "供应商简称"),
    ("credit_code", "统一社会信用代码"),
    ("vendor_type", "供应商类型"),
    ("contact_name", "联系人"),
    ("phone", "联系电话"),
    ("address", "地址"),
    ("website", "官网网址"),
    ("qq", "QQ"),
    ("wechat", "微信"),
    ("email", "邮箱"),
    ("brand_line", "主营品牌"),
    ("main_category", "主营品类"),
    ("tax_rate", "税率(%)"),
    ("invoice_type", "发票类型"),
    ("payment_terms", "付款账期"),
    ("currency", "结算币种"),
    ("bank_account_name", "开户户名"),
    ("bank_name", "开户银行"),
    ("bank_account", "银行账号"),
    ("vendor_level", "供应商等级"),
    ("lead_time", "常规货期"),
    ("moq", "最小起订量"),
    ("source", "资料来源"),
    ("remark", "备注"),
    ("blacklist_flag", "黑名单标记"),
    ("blacklist_reason", "黑名单原因"),
]

VENDOR_WRITABLE_FIELDS: set[str] = {k for k, _ in VENDOR_EXCEL_FIELDS if k != "vendor_id"}
VENDOR_ALL_EDITABLE_KEYS: list[str] = [k for k, _ in VENDOR_EXCEL_FIELDS if k != "vendor_id"]

LABEL_TO_KEY: dict[str, str] = {label: key for key, label in VENDOR_EXCEL_FIELDS}
LABEL_TO_KEY.update({key: key for key, _ in VENDOR_EXCEL_FIELDS})
LABEL_TO_KEY.update({"是否黑名单": "blacklist_flag", "黑名单": "blacklist_flag", "拉黑原因": "blacklist_reason"})

FIELD_GUIDE: dict[str, tuple[str, str, str, str]] = {
    # key: (是否必填, 示例, 填写说明, 下拉选项)
    "vendor_id": ("选填", "V007", "留空则自动按名称/信用代码匹配或新建；填写已存在编号时直接更新该编号记录", ""),
    "vendor_name": ("必填", "深圳市恒芯电子有限公司", "供应商公司全称或常用店名", ""),
    "short_name": ("选填", "恒芯电子", "日常沟通简称，便于搜索与识别", ""),
    "credit_code": ("选填", "91440300MA5F12345X", "统一社会信用代码（18位）或纳税人识别号，文本格式保留原字符", ""),
    "vendor_type": ("选填", "贸易商", "原厂 / 代理商 / 贸易商 / 现货平台 / 其他", "原厂,代理商,贸易商,现货平台,其他"),
    "contact_name": ("选填", "张工", "主要对接人姓名", ""),
    "phone": ("选填", "13800138000", "手机号或座机号（文本格式）", ""),
    "address": ("选填", "深圳市福田区华强北路赛格科技园3栋", "公司或办公详细地址", ""),
    "website": ("选填", "https://www.example.com", "官网或店铺链接", ""),
    "qq": ("选填", "123456789", "QQ号码", ""),
    "wechat": ("选填", "hx-dz88", "微信号", ""),
    "email": ("选填", "sales@example.com", "业务联系邮箱", ""),
    "brand_line": ("选填", "ST、TI、村田", "主营或代理品牌，多个用顿号分隔", ""),
    "main_category": ("选填", "IC芯片、连接器", "主营产品品类", ""),
    "tax_rate": ("选填", "13", "填写数字即可（如 13 表示 13%，不要带%号也能自动识别）", ""),
    "invoice_type": ("选填", "增值税专票", "增值税专票 / 普通发票 / 不含税", "增值税专票,普通发票,不含税"),
    "payment_terms": ("选填", "月结30天", "如 款到发货、货到付款、月结30天", ""),
    "currency": ("选填", "RMB", "默认结算币种，留空默认 RMB", "RMB,USD,KRW,JPY,HKD"),
    "bank_account_name": ("选填", "深圳市恒芯电子有限公司", "银行开户户名，一般同公司全称", ""),
    "bank_name": ("选填", "招商银行深圳华强北支行", "开户银行及支行名称", ""),
    "bank_account": ("选填", "755901234567890", "银行账号，已设为文本格式防止前导0丢失或科学计数", ""),
    "vendor_level": ("选填", "A", "供应商评级（A核心/B优质/C备选）", "A,B,C"),
    "lead_time": ("选填", "现货 / 3-5天", "常规交货周期说明", ""),
    "moq": ("选填", "100", "最小起订量", ""),
    "source": ("选填", "截图补录", "资料来源，如 截图补录、展会、老客介绍、官网", ""),
    "remark": ("选填", "价格可议，月底对账", "其他补充备注", ""),
    "blacklist_flag": ("选填", "是", "填「是」表示列入黑名单（页面整行标红警示）；留空为正常。Excel 留空不会清除已有拉黑标记", "是"),
    "blacklist_reason": ("选填", "多次提供翻新货且拒不售后", "列入黑名单的具体原因、时间或备注说明", ""),
}

# 资料完整度考核的 8 项关键资料槽位
_COMPLETENESS_SLOTS = (
    ("credit_code",),
    ("contact_name",),
    ("phone",),
    ("address",),
    ("email", "qq", "wechat"),
    ("brand_line",),
    ("bank_name", "bank_account"),
    ("tax_rate", "invoice_type"),
)


def compute_completeness(row: dict) -> int:
    filled = 0
    for slot in _COMPLETENESS_SLOTS:
        if any(str(row.get(k) or "").strip() for k in slot):
            filled += 1
    return round(filled / len(_COMPLETENESS_SLOTS) * 100)


def _now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _clean_field(key: str, val: Any) -> str:
    if val is None:
        return ""
    s = str(val).strip()
    if key == "tax_rate" and s.endswith("%"):
        s = s[:-1].strip()
    if key == "currency" and s.upper() in ("CNY", "人民币"):
        return "RMB"
    if key == "blacklist_flag":
        if s in ("是", "黑名单", "拉黑") or s.upper() in ("1", "TRUE", "YES"):
            return "是"
        return ""
    return s


def _cell_to_str(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, float) and val.is_integer():
        return str(int(val))
    return str(val).strip()


def _build_where(search_kw: str = "", vendor_type: str = "", vendor_level: str = "", blacklist: str = "") -> tuple[str, list]:
    where = ["1=1"]
    params: list = []
    kw = (search_kw or "").strip()
    if kw:
        like = f"%{kw}%"
        cols = ["vendor_id", "vendor_name", "short_name", "credit_code", "contact_name", "phone", "brand_line", "wechat", "blacklist_reason"]
        where.append("(" + " OR ".join(f"{c} LIKE ?" for c in cols) + ")")
        params.extend([like] * len(cols))
    if vendor_type:
        where.append("vendor_type = ?")
        params.append(vendor_type.strip())
    if vendor_level:
        where.append("vendor_level = ?")
        params.append(vendor_level.strip())
    if blacklist == "1":
        where.append("blacklist_flag = '是'")
    elif blacklist == "0":
        where.append("COALESCE(blacklist_flag, '') <> '是'")
    return " AND ".join(where), params


def _attach_stats(rows: list[dict]) -> list[dict]:
    p_counts: dict[str, int] = {}
    with get_db_connection() as conn:
        try:
            for r in conn.execute("SELECT vendor_id, COUNT(*) AS c FROM uni_buy WHERE vendor_id IS NOT NULL GROUP BY vendor_id").fetchall():
                d = dict(r)
                p_counts[str(d.get("vendor_id") or "")] = int(d.get("c") or 0)
        except Exception:
            p_counts = {}
    for r in rows:
        r["purchase_count"] = p_counts.get(str(r.get("vendor_id") or ""), 0)
        r["completeness"] = compute_completeness(r)
    return rows


def get_vendor_list(page=1, page_size=20, search_kw="", vendor_type="", vendor_level="", blacklist=""):
    """分页查询供应商列表（支持名称/简称/信用代码/联系人/电话/品牌关键词及类型/等级/黑名单筛选），返回 (rows, total)"""
    page = max(1, int(page or 1))
    page_size = min(1000, max(1, int(page_size or 20)))
    offset = (page - 1) * page_size
    where_sql, params = _build_where(search_kw, vendor_type, vendor_level, blacklist)
    with get_db_connection() as conn:
        total = int(conn.execute(f"SELECT COUNT(*) FROM uni_vendor WHERE {where_sql}", params).fetchone()[0] or 0)
        rows = conn.execute(
            f"SELECT * FROM uni_vendor WHERE {where_sql} ORDER BY vendor_id ASC LIMIT ? OFFSET ?",
            params + [page_size, offset],
        ).fetchall()
        results = [dict(r) for r in rows]
    return _attach_stats(results), total


def get_all_vendors(search_kw: str = "", vendor_type: str = "", vendor_level: str = "", blacklist: str = "") -> list[dict]:
    """查询全部供应商（不分页，用于全量导出）"""
    where_sql, params = _build_where(search_kw, vendor_type, vendor_level, blacklist)
    with get_db_connection() as conn:
        rows = conn.execute(
            f"SELECT * FROM uni_vendor WHERE {where_sql} ORDER BY vendor_id ASC", params
        ).fetchall()
        return [dict(r) for r in rows]


def get_vendors_for_offer_dropdown() -> list[dict]:
    """报价订单供应商下拉排序（方案A，不改表结构）：
    非黑名单优先 -> 供应商等级(A/B/C/D) -> 历史采购频次(uni_buy) -> 历史报价频次(uni_offer) -> vendor_id。
    """
    sql = """
    SELECT v.vendor_id,
           v.vendor_name,
           COALESCE(v.vendor_level, '') AS vendor_level,
           CASE WHEN TRIM(COALESCE(v.blacklist_flag, '')) IN ('是', '1', 'true', 'yes') THEN 1 ELSE 0 END AS blacklist_flag,
           COALESCE(b.buy_cnt, 0) AS buy_cnt,
           COALESCE(o.offer_cnt, 0) AS offer_cnt
    FROM uni_vendor v
    LEFT JOIN (
        SELECT vendor_id, COUNT(*) AS buy_cnt
        FROM uni_buy
        WHERE vendor_id IS NOT NULL AND TRIM(vendor_id) <> ''
        GROUP BY vendor_id
    ) b ON b.vendor_id = v.vendor_id
    LEFT JOIN (
        SELECT vendor_id, COUNT(*) AS offer_cnt
        FROM uni_offer
        WHERE vendor_id IS NOT NULL AND TRIM(vendor_id) <> ''
        GROUP BY vendor_id
    ) o ON o.vendor_id = v.vendor_id
    ORDER BY
        CASE WHEN TRIM(COALESCE(v.blacklist_flag, '')) IN ('是', '1', 'true', 'yes') THEN 1 ELSE 0 END ASC,
        CASE UPPER(TRIM(COALESCE(v.vendor_level, '')))
            WHEN 'A' THEN 1
            WHEN 'B' THEN 2
            WHEN 'C' THEN 3
            WHEN 'D' THEN 4
            ELSE 5
        END ASC,
        COALESCE(b.buy_cnt, 0) DESC,
        COALESCE(o.offer_cnt, 0) DESC,
        v.vendor_id ASC
    """
    with get_db_connection() as conn:
        rows = conn.execute(sql).fetchall()
        return [dict(r) for r in rows]


def get_vendor_filter_options() -> dict:
    with get_db_connection() as conn:
        types = [dict(r)["vendor_type"] for r in conn.execute("SELECT DISTINCT vendor_type FROM uni_vendor WHERE vendor_type IS NOT NULL AND vendor_type <> '' ORDER BY vendor_type").fetchall()]
        levels = [dict(r)["vendor_level"] for r in conn.execute("SELECT DISTINCT vendor_level FROM uni_vendor WHERE vendor_level IS NOT NULL AND vendor_level <> '' ORDER BY vendor_level").fetchall()]
    return {"types": types, "levels": levels}


def get_vendor_by_id(vendor_id: str) -> Optional[dict]:
    with get_db_connection() as conn:
        r = conn.execute("SELECT * FROM uni_vendor WHERE vendor_id = ?", (vendor_id,)).fetchone()
        return dict(r) if r else None


def get_next_vendor_id() -> str:
    max_num = 0
    with get_db_connection() as conn:
        rows = conn.execute("SELECT vendor_id FROM uni_vendor WHERE vendor_id LIKE ?", ("V%",)).fetchall()
        for r in rows:
            s = str(dict(r).get("vendor_id") or "").strip()
            if s.startswith("V") and s[1:].isdigit():
                max_num = max(max_num, int(s[1:]))
    return f"V{max_num + 1:03d}"


def add_vendor(data):
    try:
        clean: dict[str, str] = {}
        for k in VENDOR_WRITABLE_FIELDS:
            if k in data and data[k] is not None:
                clean[k] = _clean_field(k, data[k])
        if not clean.get("vendor_name"):
            return False, "供应商名称不能为空"
        vendor_id = str(data.get("vendor_id") or "").strip()
        if vendor_id and get_vendor_by_id(vendor_id):
            return False, f"供应商编号 {vendor_id} 已存在"
        if not vendor_id:
            vendor_id = get_next_vendor_id()
            while get_vendor_by_id(vendor_id):
                vendor_id = get_next_vendor_id()
        if not clean.get("currency"):
            clean["currency"] = "RMB"
        now = _now_str()
        clean["updated_at"] = now
        clean["created_at"] = now
        clean["vendor_id"] = vendor_id
        cols = list(clean.keys())
        placeholders = ", ".join(["?"] * len(cols))
        sql = f"INSERT INTO uni_vendor ({', '.join(cols)}) VALUES ({placeholders})"
        with get_db_connection() as conn:
            conn.execute(sql, [clean[c] for c in cols])
            conn.commit()
        return True, f"供应商 {vendor_id} 添加成功"
    except Exception as e:
        return False, str(e)


def update_vendor(vendor_id, data):
    try:
        set_items = []
        params = []
        for k, v in data.items():
            if k not in VENDOR_WRITABLE_FIELDS or v is None:
                continue
            set_items.append(f"{k} = ?")
            params.append(_clean_field(k, v))
        if not set_items:
            return True, "无变更字段"
        set_items.append("updated_at = ?")
        params.append(_now_str())
        params.append(vendor_id)
        sql = f"UPDATE uni_vendor SET {', '.join(set_items)} WHERE vendor_id = ?"
        with get_db_connection() as conn:
            conn.execute(sql, params)
            conn.commit()
        return True, "更新成功"
    except Exception as e:
        return False, str(e)


def save_vendor_full(data: dict) -> tuple[bool, str, str]:
    """完整资料弹窗保存：有已存在编号则全字段更新（允许清空），否则新建。返回 (ok, msg, vendor_id)"""
    vid = str(data.get("vendor_id") or "").strip()
    if vid and get_vendor_by_id(vid):
        ok, msg = update_vendor(vid, data)
        return ok, msg, vid
    clean = {k: data.get(k, "") for k in VENDOR_WRITABLE_FIELDS}
    if vid and not get_vendor_by_id(vid):
        clean["vendor_id"] = vid
    ok, msg = add_vendor(clean)
    new_vid = vid if (vid and ok) else ""
    if ok and not new_vid:
        with get_db_connection() as conn:
            row = conn.execute("SELECT vendor_id FROM uni_vendor ORDER BY created_at DESC LIMIT 1").fetchone()
            new_vid = dict(row)["vendor_id"] if row else ""
    return ok, msg, new_vid


def delete_vendor(vendor_id):
    try:
        with get_db_connection() as conn:
            ref = conn.execute("SELECT COUNT(*) FROM uni_buy WHERE vendor_id = ?", (vendor_id,)).fetchone()[0]
            if int(ref or 0) > 0:
                return False, f"删除失败：该供应商已关联 {int(ref)} 条采购记录，请先转移采购供应商"
            conn.execute("DELETE FROM uni_vendor WHERE vendor_id = ?", (vendor_id,))
            conn.commit()
        return True, "删除成功"
    except Exception as e:
        return False, str(e)


def _find_match_vendor_id(rec: dict) -> str:
    vid = str(rec.get("vendor_id") or "").strip()
    cc = _clean_field("credit_code", rec.get("credit_code"))
    name = str(rec.get("vendor_name") or "").strip()
    with get_db_connection() as conn:
        if vid and conn.execute("SELECT 1 FROM uni_vendor WHERE vendor_id = ?", (vid,)).fetchone():
            return vid
        if cc and conn.execute("SELECT 1 FROM uni_vendor WHERE credit_code = ?", (cc,)).fetchone():
            row = conn.execute("SELECT vendor_id FROM uni_vendor WHERE credit_code = ? ORDER BY created_at ASC LIMIT 1", (cc,)).fetchone()
            if row:
                return dict(row)["vendor_id"]
        if name:
            row = conn.execute("SELECT vendor_id FROM uni_vendor WHERE vendor_name = ? ORDER BY created_at ASC LIMIT 1", (name,)).fetchone()
            if row:
                return dict(row)["vendor_id"]
    return ""


def import_vendor_records(records: list[dict]) -> dict:
    """防重复批量导入：编号/信用代码/名称依次匹配；仅写入非空字段，空白格不清空原数据。返回统计与明细错误。"""
    created = updated = skipped = 0
    errors: list[str] = []
    for idx, raw in enumerate(records, 1):
        rec = {}
        for k in VENDOR_WRITABLE_FIELDS:
            if k not in raw:
                continue
            cv = _clean_field(k, raw.get(k))
            if cv != "":
                rec[k] = cv
        name = str(raw.get("vendor_name") or "").strip()
        if not name:
            skipped += 1
            errors.append(f"第{idx}条：供应商名称为空，已跳过")
            continue
        vid = _find_match_vendor_id(raw)
        if vid:
            ok, msg = update_vendor(vid, rec)
            if ok:
                updated += 1
            else:
                skipped += 1
                errors.append(f"{name}({vid})：更新失败 {msg}")
        else:
            payload = dict(rec)
            if not payload.get("currency"):
                payload["currency"] = "RMB"
            payload["vendor_id"] = get_next_vendor_id()
            ok, msg = add_vendor(payload)
            if ok:
                created += 1
            else:
                skipped += 1
                errors.append(f"{name}：新建失败 {msg}")
    return {
        "success": True,
        "created": created,
        "updated": updated,
        "skipped": skipped,
        "total": len(records),
        "errors": errors[:100],
        "message": f"导入完成：新建 {created} 条，更新补全 {updated} 条，跳过 {skipped} 条",
    }


def _rows_from_matrix(matrix: list[list[Any]]) -> list[dict]:
    """从二维表解析供应商记录：自动识别中文表头行，否则按固定顺序（兼容前26列顺序）"""
    if not matrix:
        return []
    header_idx = -1
    col_map: dict[int, str] = {}
    for r_i in range(min(5, len(matrix))):
        row_vals = [_cell_to_str(c) for c in matrix[r_i]]
        tmp_map: dict[int, str] = {}
        for c_i, val in enumerate(row_vals):
            key = LABEL_TO_KEY.get(val)
            if key:
                tmp_map[c_i] = key
        if "vendor_name" in tmp_map.values():
            header_idx = r_i
            col_map = tmp_map
            break

    data_rows: list[list[Any]] = []
    if header_idx >= 0:
        data_rows = matrix[header_idx + 1:]
    else:
        # 兼容旧 6 列 CSV（名称,地址,QQ,微信,邮箱,备注）与新版 26 列顺序
        sample_len = max((len(r) for r in matrix if any(_cell_to_str(c) for c in r)), default=0)
        if 0 < sample_len <= 6:
            legacy_keys = ["vendor_name", "address", "qq", "wechat", "email", "remark"]
            col_map = {i: k for i, k in enumerate(legacy_keys)}
        else:
            col_map = {i: key for i, (key, _) in enumerate(VENDOR_EXCEL_FIELDS)}
        data_rows = matrix

    out: list[dict] = []
    for r in data_rows:
        if not r or not any(_cell_to_str(c) for c in r):
            continue
        rec: dict[str, str] = {}
        for c_i, key in col_map.items():
            if c_i < len(r):
                rec[key] = _cell_to_str(r[c_i])
        if any(str(v or "").strip() for v in rec.values()):
            out.append(rec)
    return out


def batch_import_vendor_text(text: str):
    """文本粘贴导入（兼容旧6列/26列顺序与新版28列，支持逗号或 Tab 分隔及中文表头），返回 (成功条数, 错误列表)"""
    raw_lines = [ln for ln in (text or "").replace("\r\n", "\n").split("\n") if ln.strip()]
    if not raw_lines:
        return 0, ["导入内容为空"]
    matrix: list[list[str]] = []
    for ln in raw_lines:
        delimiter = "\t" if "\t" in ln else ","
        matrix.append(next(csv.reader([ln], delimiter=delimiter)))
    records = _rows_from_matrix(matrix)
    if not records:
        return 0, ["未解析到有效数据行"]
    res = import_vendor_records(records)
    return res["created"] + res["updated"], res["errors"]


def import_vendor_file_bytes(file_bytes: bytes, filename: str) -> dict:
    fn = (filename or "").lower()
    if fn.endswith(".xlsx") or fn.endswith(".xlsm"):
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(file_bytes), read_only=True, data_only=True)
        ws = wb.worksheets[0]
        matrix = [list(row) for row in ws.iter_rows(values_only=True)]
        wb.close()
        records = _rows_from_matrix(matrix)
        if not records:
            return {"success": False, "message": "Excel 中未找到有效数据行（请确认已填写供应商名称）", "errors": []}
        return import_vendor_records(records)
    text = ""
    for enc in ("utf-8-sig", "gbk", "utf-8"):
        try:
            text = file_bytes.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if not text:
        text = file_bytes.decode("utf-8", errors="replace")
    matrix = list(csv.reader(io.StringIO(text)))
    records = _rows_from_matrix(matrix)
    if not records:
        return {"success": False, "message": "CSV 中未找到有效数据行", "errors": []}
    return import_vendor_records(records)


def build_vendor_template_xlsx() -> bytes:
    import openpyxl
    from openpyxl.comments import Comment
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.worksheet.datavalidation import DataValidation

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "供应商导入"
    headers = [label for _, label in VENDOR_EXCEL_FIELDS]
    ws.append(headers)

    fill = PatternFill(start_color="1E3A8A", end_color="1E3A8A", fill_type="solid")
    font = Font(color="FFFFFF", bold=True, size=11)
    for idx, (key, label) in enumerate(VENDOR_EXCEL_FIELDS, 1):
        cell = ws.cell(row=1, column=idx)
        cell.fill = fill
        cell.font = font
        cell.alignment = Alignment(horizontal="center", vertical="center")
        req, ex, desc, opts = FIELD_GUIDE[key]
        cell.comment = Comment(f"【{req}】{desc}\n示例：{ex}", "UniUltra")
        ws.column_dimensions[openpyxl.utils.get_column_letter(idx)].width = max(14, min(26, len(label) * 2 + 6))
    ws.row_dimensions[1].height = 28
    ws.freeze_panes = "A2"

    # 下拉数据验证（类型、等级、币种、发票类型）
    dv_map = {}
    for idx, (key, _) in enumerate(VENDOR_EXCEL_FIELDS, 1):
        opts = FIELD_GUIDE[key][3]
        if opts:
            letter = openpyxl.utils.get_column_letter(idx)
            if opts not in dv_map:
                dv = DataValidation(type="list", formula1=f'"{opts}"', allow_blank=True)
                ws.add_data_validation(dv)
                dv_map[opts] = dv
            dv_map[opts].add(f"{letter}2:{letter}500")
    # 文本格式保护（信用代码、银行账号、电话）
    for key in ("credit_code", "bank_account", "phone"):
        idx = [k for k, _ in VENDOR_EXCEL_FIELDS].index(key) + 1
        letter = openpyxl.utils.get_column_letter(idx)
        for r in range(2, 201):
            ws[f"{letter}{r}"].number_format = "@"

    ws2 = wb.create_sheet("填写说明")
    ws2.append(["列名", "对应字段", "是否必填", "示例", "填写说明"])
    for c in range(1, 6):
        ws2.cell(row=1, column=c).font = Font(bold=True)
    for key, label in VENDOR_EXCEL_FIELDS:
        req, ex, desc, _ = FIELD_GUIDE[key]
        ws2.append([label, key, req, ex, desc])
    ws2.append([])
    ws2.append(["导入规则", "", "", "", "1. 供应商编号已存在则更新该编号；未填编号时依次按统一社会信用代码、供应商名称匹配已有记录，匹配不到自动新建编号。"])
    ws2.append(["", "", "", "", "2. 只写入非空单元格，Excel 中留空的格子不会清空系统里已有的资料，方便「导出→补资料→再导入」。"])
    ws2.append(["", "", "", "", "3. Sheet1 的表头请勿改名或调列序；示例请查看本 Sheet，Sheet1 无需删除示例行（本身无示例行）。"])
    for col, w in (("A", 22), ("B", 20), ("C", 10), ("D", 28), ("E", 70)):
        ws2.column_dimensions[col].width = w

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def export_vendors_xlsx() -> bytes:
    """导出全量供应商为 xlsx，列名与列顺序与导入模板完全一致"""
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill

    rows = get_all_vendors()
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "供应商列表"
    headers = [label for _, label in VENDOR_EXCEL_FIELDS]
    ws.append(headers)
    fill = PatternFill(start_color="1E3A8A", end_color="1E3A8A", fill_type="solid")
    font = Font(color="FFFFFF", bold=True, size=11)
    for idx in range(1, len(headers) + 1):
        c = ws.cell(row=1, column=idx)
        c.fill = fill
        c.font = font
        c.alignment = Alignment(horizontal="center", vertical="center")
        ws.column_dimensions[openpyxl.utils.get_column_letter(idx)].width = max(14, min(26, len(headers[idx - 1]) * 2 + 6))
    ws.row_dimensions[1].height = 28
    ws.freeze_panes = "A2"

    keys = [k for k, _ in VENDOR_EXCEL_FIELDS]
    for r in rows:
        vals = []
        for k in keys:
            v = r.get(k)
            vals.append("" if v is None else str(v).replace("\x00", ""))
        ws.append(vals)
        r_idx = ws.max_row
        for text_key in ("vendor_id", "credit_code", "bank_account", "phone"):
            c_idx = keys.index(text_key) + 1
            ws.cell(row=r_idx, column=c_idx).number_format = "@"

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def apply_ocr_supplier_and_buys(
    supplier_data: dict,
    target_vendor_id: str = "",
    overwrite: bool = False,
    buy_ids: Optional[list[str]] = None,
) -> dict:
    """截图确认后落库：创建或补全供应商资料，并将勾选的采购记录关联到该供应商（单事务）。"""
    buy_ids = [str(b).strip() for b in (buy_ids or []) if str(b or "").strip()]
    fields = {k: _clean_field(k, supplier_data.get(k)) for k in VENDOR_WRITABLE_FIELDS if k in supplier_data}
    name = fields.get("vendor_name", "")
    if not name and not target_vendor_id:
        return {"success": False, "message": "供应商名称不能为空，无法建档"}

    now = _now_str()
    with get_db_connection() as conn:
        vid = (target_vendor_id or "").strip()
        created = False
        updated_fields = 0

        if vid:
            row = conn.execute("SELECT * FROM uni_vendor WHERE vendor_id = ?", (vid,)).fetchone()
            if not row:
                return {"success": False, "message": f"所选供应商 {vid} 不存在"}
            existing = dict(row)
        else:
            existing = None
            if name:
                if fields.get("credit_code"):
                    r = conn.execute("SELECT * FROM uni_vendor WHERE credit_code = ? LIMIT 1", (fields["credit_code"],)).fetchone()
                    existing = dict(r) if r else None
                if not existing:
                    r = conn.execute("SELECT * FROM uni_vendor WHERE vendor_name = ? LIMIT 1", (name,)).fetchone()
                    existing = dict(r) if r else None
            if existing:
                vid = existing["vendor_id"]

        if existing:
            for k, v in fields.items():
                if not v:
                    continue
                if k == "currency" and not overwrite and (existing.get("currency") or "").strip():
                    continue
                old_v = str(existing.get(k) or "").strip()
                if overwrite or not old_v:
                    if v != old_v:
                        conn.execute(f"UPDATE uni_vendor SET {k} = ? WHERE vendor_id = ?", (v, vid))
                        updated_fields += 1
            conn.execute("UPDATE uni_vendor SET updated_at = ? WHERE vendor_id = ?", (now, vid))
        else:
            vid = get_next_vendor_id()
            payload = {k: v for k, v in fields.items() if v}
            payload["currency"] = payload.get("currency") or "RMB"
            payload["source"] = payload.get("source") or "截图补录"
            payload["vendor_id"] = vid
            payload["created_at"] = now
            payload["updated_at"] = now
            cols = list(payload.keys())
            conn.execute(
                f"INSERT INTO uni_vendor ({', '.join(cols)}) VALUES ({', '.join(['?'] * len(cols))})",
                [payload[c] for c in cols],
            )
            created = True

        linked_buys = 0
        if buy_ids:
            # 仅更新存在的采购记录
            placeholders = ", ".join(["?"] * len(buy_ids))
            cur = conn.execute(
                f"UPDATE uni_buy SET vendor_id = ? WHERE buy_id IN ({placeholders})",
                [vid] + buy_ids,
            )
            linked_buys = cur.rowcount if cur.rowcount and cur.rowcount > 0 else len(buy_ids)
        conn.commit()

    return {
        "success": True,
        "vendor_id": vid,
        "created": created,
        "updated_fields": updated_fields,
        "linked_buys": linked_buys,
        "message": f"{'新建' if created else '匹配已有'}供应商 {vid}，补充/更新 {updated_fields} 个字段，关联 {linked_buys} 条采购记录",
    }
