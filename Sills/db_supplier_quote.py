"""
供应商报价记录数据库操作模块（uni_supplier_quote）
与 uni_offer (offer_id) 建立 1 对 N 候选记录、1 对 1 最终选定回填关系。
兼容 PostgreSQL 与 SQLite，全部数据库操作封装在本模块中。
"""
import os
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from Sills.base import gen_unique_id, get_db_connection
from Sills.db_offer import update_offer
from Sills.db_vendor import save_vendor_full

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SHOTS_DIR = PROJECT_ROOT / "static" / "uploads" / "supplier_quote_shots"
SHOT_RETENTION_SECONDS = 3 * 24 * 3600  # 截图仅保留 3 天（72 小时）
_last_purge_ts = 0.0

# uni_supplier_quote 专属报价字段（老供应商/新供应商均可编辑）
QUOTE_OWN_FIELDS = {
    "mpn",
    "brand",
    "cost_price_rmb",
    "currency",
    "orig_price",
    "tax_type",
    "quoted_qty",
    "moq",
    "date_code",
    "delivery_date",
    "packaging",
    "source",
    "raw_chat_snippet",
    "remark",
    "screenshot_path",
}

# 供应商基础信息字段（仅「新供应商」可编辑；关联老供应商后锁定不可改）
VENDOR_LOCKED_FIELDS = {
    "vendor_name",
    "contact_name",
    "qq_no",
    "qq_nickname",
    "phone",
    "address",
    "qq_signature",
}


def _now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _clean_str(val: Any, max_len: int = 0) -> str:
    if val is None:
        return ""
    s = str(val).strip()
    if max_len > 0:
        return s[:max_len]
    return s


def _to_float_or_none(val: Any):
    if val in (None, "", "null"):
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _to_int_or_none(val: Any):
    if val in (None, "", "null"):
        return None
    try:
        return int(float(val))
    except (TypeError, ValueError):
        return None


def purge_expired_screenshots(force: bool = False) -> int:
    """自动清理超过 3 天（72 小时）的报价截图文件。"""
    global _last_purge_ts
    now = time.time()
    if not force and (now - _last_purge_ts) < 300:
        return 0
    _last_purge_ts = now
    if not SHOTS_DIR.exists():
        return 0
    removed = 0
    cutoff = now - SHOT_RETENTION_SECONDS
    try:
        for fp in SHOTS_DIR.iterdir():
            if not fp.is_file():
                continue
            try:
                if fp.stat().st_mtime < cutoff:
                    fp.unlink(missing_ok=True)
                    removed += 1
            except Exception:
                pass
    except Exception:
        pass
    return removed


def save_quote_screenshot(raw_bytes: bytes, ext: str = "jpg") -> str:
    """保存上传的报价截图到 3 天临时目录并返回安全文件名。"""
    purge_expired_screenshots(force=False)
    SHOTS_DIR.mkdir(parents=True, exist_ok=True)
    safe_ext = re.sub(r"[^a-zA-Z0-9]", "", (ext or "jpg").lower()) or "jpg"
    if safe_ext == "jpeg":
        safe_ext = "jpg"
    if safe_ext not in ("jpg", "png", "webp", "gif"):
        safe_ext = "jpg"
    fname = f"{gen_unique_id('SQIMG')}.{safe_ext}"
    (SHOTS_DIR / fname).write_bytes(raw_bytes)
    return fname


def get_screenshot_file_path(filename: str) -> Path | None:
    """按安全文件名解析仍在 3 天有效期内的截图文件路径，过期则自动删除并返回 None。"""
    clean = os.path.basename(_clean_str(filename))
    if not clean or clean != _clean_str(filename) or not re.match(r"^[A-Za-z0-9_.-]+$", clean):
        return None
    fp = SHOTS_DIR / clean
    if not fp.is_file():
        return None
    try:
        if (time.time() - fp.stat().st_mtime) > SHOT_RETENTION_SECONDS:
            fp.unlink(missing_ok=True)
            return None
    except Exception:
        return None
    return fp


def screenshot_exists(filename: str) -> bool:
    return get_screenshot_file_path(filename) is not None


def init_supplier_quote_table():
    """初始化 uni_supplier_quote 表及索引（幂等操作，兼容 PostgreSQL 与 SQLite）"""
    with get_db_connection() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS uni_supplier_quote (
                sq_id            VARCHAR(40) PRIMARY KEY,
                offer_id         VARCHAR(40) NOT NULL,
                mpn              TEXT DEFAULT '',
                brand            TEXT DEFAULT '',
                cost_price_rmb   REAL,
                currency         TEXT DEFAULT 'RMB',
                orig_price       REAL,
                tax_type         TEXT DEFAULT '未税',
                quoted_qty       INTEGER,
                moq              TEXT DEFAULT '',
                date_code        TEXT DEFAULT '',
                delivery_date    TEXT DEFAULT '',
                packaging        TEXT DEFAULT '',
                vendor_id        TEXT DEFAULT '',
                vendor_name      TEXT DEFAULT '',
                contact_name     TEXT DEFAULT '',
                qq_no            TEXT DEFAULT '',
                qq_nickname      TEXT DEFAULT '',
                phone            TEXT DEFAULT '',
                address          TEXT DEFAULT '',
                qq_signature     TEXT DEFAULT '',
                source           TEXT DEFAULT '手动录入',
                is_selected      INTEGER DEFAULT 0,
                selected_at      TEXT DEFAULT '',
                raw_chat_snippet TEXT DEFAULT '',
                remark           TEXT DEFAULT '',
                screenshot_path  TEXT DEFAULT '',
                created_by       TEXT DEFAULT '',
                created_at       TEXT DEFAULT '',
                updated_at       TEXT DEFAULT ''
            )
            """
        )
        # 幂等补列：为已建表补充 screenshot_path
        try:
            conn.execute("ALTER TABLE uni_supplier_quote ADD COLUMN screenshot_path TEXT DEFAULT ''")
            conn.commit()
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
        for idx_sql in (
            "CREATE INDEX IF NOT EXISTS idx_sq_offer_id ON uni_supplier_quote(offer_id)",
            "CREATE INDEX IF NOT EXISTS idx_sq_mpn ON uni_supplier_quote(mpn)",
            "CREATE INDEX IF NOT EXISTS idx_sq_qq_no ON uni_supplier_quote(qq_no)",
            "CREATE INDEX IF NOT EXISTS idx_sq_vendor_id ON uni_supplier_quote(vendor_id)",
            "CREATE INDEX IF NOT EXISTS idx_sq_selected ON uni_supplier_quote(offer_id, is_selected)",
            "CREATE INDEX IF NOT EXISTS idx_sq_created_at ON uni_supplier_quote(created_at DESC)",
        ):
            try:
                conn.execute(idx_sql)
            except Exception:
                pass
    purge_expired_screenshots(force=True)


def _auto_match_vendor(conn, vendor_id: str = "", qq_no: str = "", phone: str = "", vendor_name: str = "") -> dict | None:
    """按 vendor_id -> QQ号 -> 电话 -> 供应商名称/简称 精准匹配已有老供应商。"""
    vid = _clean_str(vendor_id)
    if vid:
        row = conn.execute(
            "SELECT vendor_id, vendor_name, short_name, contact_name, qq, phone, address, vendor_level, blacklist_flag FROM uni_vendor WHERE vendor_id = ?",
            (vid,),
        ).fetchone()
        if row:
            return dict(row)

    qq_digits = re.sub(r"\D", "", _clean_str(qq_no))
    phone_digits = re.sub(r"\D", "", _clean_str(phone))
    vname_low = _clean_str(vendor_name).lower()
    if not qq_digits and len(phone_digits) < 7 and not vname_low:
        return None

    rows = conn.execute(
        "SELECT vendor_id, vendor_name, short_name, contact_name, qq, phone, address, vendor_level, blacklist_flag FROM uni_vendor"
    ).fetchall()
    best = None
    best_score = 0
    for r in rows:
        d = dict(r)
        r_qq = re.sub(r"\D", "", _clean_str(d.get("qq")))
        r_phone = re.sub(r"\D", "", _clean_str(d.get("phone")))
        r_name = _clean_str(d.get("vendor_name")).lower()
        r_short = _clean_str(d.get("short_name")).lower()
        score = 0
        if qq_digits and r_qq and qq_digits == r_qq:
            score = max(score, 200)
        if len(phone_digits) >= 7 and r_phone and (phone_digits in r_phone or r_phone in phone_digits):
            score = max(score, 160)
        if vname_low and (vname_low == r_name or (r_short and vname_low == r_short)):
            score = max(score, 120)
        if score > best_score:
            best_score = score
            best = d
    return best


def _serialize_quote_row(row: dict, lowest_map: dict[str, float] | None = None) -> dict:
    """统一序列化单条报价记录，并区分新/老供应商。"""
    d = {k: ("" if v is None else v) for k, v in dict(row).items()}
    vid = _clean_str(d.get("vendor_id"))
    is_old = bool(vid and _clean_str(d.get("v_vendor_name")))
    d["is_old_vendor"] = 1 if is_old else 0
    d["vendor_badge"] = "老供应商" if is_old else "新供应商"

    # 若已关联老供应商，展示以 uni_vendor 主数据为准（兜底取报价记录字段）
    if is_old:
        d["display_vendor_name"] = _clean_str(d.get("v_vendor_name")) or _clean_str(d.get("vendor_name"))
        d["display_short_name"] = _clean_str(d.get("v_short_name"))
        d["display_contact_name"] = _clean_str(d.get("v_contact_name")) or _clean_str(d.get("contact_name"))
        d["display_qq_no"] = _clean_str(d.get("v_qq")) or _clean_str(d.get("qq_no"))
        d["display_phone"] = _clean_str(d.get("v_phone")) or _clean_str(d.get("phone"))
        d["display_address"] = _clean_str(d.get("v_address")) or _clean_str(d.get("address"))
        d["vendor_level"] = _clean_str(d.get("v_vendor_level"))
        d["vendor_blacklist"] = _clean_str(d.get("v_blacklist_flag"))
    else:
        d["display_vendor_name"] = _clean_str(d.get("vendor_name"))
        d["display_short_name"] = ""
        d["display_contact_name"] = _clean_str(d.get("contact_name"))
        d["display_qq_no"] = _clean_str(d.get("qq_no"))
        d["display_phone"] = _clean_str(d.get("phone"))
        d["display_address"] = _clean_str(d.get("address"))
        d["vendor_level"] = ""
        d["vendor_blacklist"] = ""

    d["is_selected"] = int(d.get("is_selected") or 0)
    cost_num = _to_float_or_none(d.get("cost_price_rmb"))
    d["cost_price_rmb"] = round(cost_num, 4) if cost_num is not None else ""
    orig_num = _to_float_or_none(d.get("orig_price"))
    d["orig_price"] = round(orig_num, 4) if orig_num is not None else ""
    qty_num = _to_int_or_none(d.get("quoted_qty"))
    d["quoted_qty"] = qty_num if qty_num is not None else ""

    oid = _clean_str(d.get("offer_id"))
    is_lowest = 0
    if lowest_map and oid in lowest_map and cost_num is not None and cost_num > 0:
        if abs(cost_num - lowest_map[oid]) <= 1e-6:
            is_lowest = 1
    d["is_lowest_price"] = is_lowest
    sp = _clean_str(d.get("screenshot_path"))
    d["has_screenshot"] = 1 if (sp and screenshot_exists(sp)) else 0
    return d


def list_supplier_quotes(
    page: int = 1,
    page_size: int = 20,
    search_kw: str = "",
    offer_id: str = "",
    source: str = "",
    is_selected: str = "",
    vendor_kind: str = "",
    start_date: str = "",
    end_date: str = "",
) -> tuple[list[dict], int]:
    """分页查询报价记录列表（联查 uni_offer 与 uni_vendor，并计算同 offer_id 最低价标识）。"""
    page = max(1, int(page or 1))
    page_size = max(1, min(200, int(page_size or 20)))
    offset = (page - 1) * page_size

    where = ["1=1"]
    params: list[Any] = []

    kw = _clean_str(search_kw)
    if kw:
        like = f"%{kw}%"
        where.append(
            "("
            "sq.sq_id LIKE ? OR sq.offer_id LIKE ? OR sq.mpn LIKE ? OR sq.brand LIKE ? "
            "OR sq.vendor_name LIKE ? OR sq.contact_name LIKE ? OR sq.qq_no LIKE ? OR sq.phone LIKE ? "
            "OR COALESCE(v.vendor_name, '') LIKE ? OR COALESCE(v.short_name, '') LIKE ? "
            "OR COALESCE(v.qq, '') LIKE ? OR COALESCE(c.cli_name, '') LIKE ?"
            ")"
        )
        params.extend([like] * 12)

    oid = _clean_str(offer_id)
    if oid:
        where.append("sq.offer_id = ?")
        params.append(oid)

    src = _clean_str(source)
    if src:
        where.append("sq.source = ?")
        params.append(src)

    sel = _clean_str(is_selected)
    if sel in ("0", "1"):
        where.append("COALESCE(sq.is_selected, 0) = ?")
        params.append(int(sel))

    vk = _clean_str(vendor_kind)
    if vk == "old":
        where.append("COALESCE(NULLIF(TRIM(sq.vendor_id), ''), '') <> '' AND v.vendor_id IS NOT NULL")
    elif vk == "new":
        where.append("(COALESCE(NULLIF(TRIM(sq.vendor_id), ''), '') = '' OR v.vendor_id IS NULL)")

    sd = _clean_str(start_date)
    if sd:
        where.append("SUBSTR(sq.created_at, 1, 10) >= ?")
        params.append(sd)

    ed = _clean_str(end_date)
    if ed:
        where.append("SUBSTR(sq.created_at, 1, 10) <= ?")
        params.append(ed)

    base_sql = f"""
    FROM uni_supplier_quote sq
    LEFT JOIN uni_offer o ON sq.offer_id = o.offer_id
    LEFT JOIN uni_quote q ON o.quote_id = q.quote_id
    LEFT JOIN uni_cli c ON COALESCE(NULLIF(TRIM(o.cli_id), ''), NULLIF(TRIM(q.cli_id), '')) = c.cli_id
    LEFT JOIN uni_cli_contact cc ON o.cli_contact_id = cc.id
    LEFT JOIN uni_vendor v ON sq.vendor_id = v.vendor_id
    WHERE {' AND '.join(where)}
    """

    select_sql = f"""
    SELECT sq.*,
           o.offer_date,
           o.inquiry_mpn AS offer_inquiry_mpn,
           o.quoted_mpn AS offer_quoted_mpn,
           o.inquiry_qty AS offer_inquiry_qty,
           o.target_price_rmb AS offer_target_price_rmb,
           o.cost_price_rmb AS offer_cost_price_rmb,
           c.cli_name AS offer_cli_name,
           COALESCE(c.region, '') AS offer_cli_region,
           COALESCE(c.credit_level, '') AS offer_cli_credit,
           COALESCE(NULLIF(TRIM(cc.salutation_short), ''), NULLIF(TRIM(cc.contact_name), ''), NULLIF(TRIM(cc.name_en), ''), '') AS offer_cli_contact,
           COALESCE(NULLIF(TRIM(o.cli_contact_email), ''), COALESCE(cc.email, '')) AS offer_cli_email,
           v.vendor_name AS v_vendor_name,
           v.short_name AS v_short_name,
           v.contact_name AS v_contact_name,
           v.qq AS v_qq,
           v.phone AS v_phone,
           v.address AS v_address,
           v.vendor_level AS v_vendor_level,
           v.blacklist_flag AS v_blacklist_flag
    {base_sql}
    ORDER BY sq.is_selected DESC, sq.created_at DESC, sq.sq_id DESC
    LIMIT ? OFFSET ?
    """
    purge_expired_screenshots(force=False)

    with get_db_connection() as conn:
        total = int(conn.execute(f"SELECT COUNT(*) {base_sql}", params).fetchone()[0] or 0)
        rows = conn.execute(select_sql, params + [page_size, offset]).fetchall()
        raw_list = [dict(r) for r in rows]

        # 计算当前页涉及到的 offer_id 在全表中的最低有效成本价
        oids = sorted({_clean_str(r.get("offer_id")) for r in raw_list if _clean_str(r.get("offer_id"))})
        lowest_map: dict[str, float] = {}
        if oids:
            ph = ",".join("?" * len(oids))
            low_rows = conn.execute(
                f"""
                SELECT offer_id, MIN(cost_price_rmb) AS min_price
                FROM uni_supplier_quote
                WHERE offer_id IN ({ph}) AND cost_price_rmb IS NOT NULL AND cost_price_rmb > 0
                GROUP BY offer_id
                """,
                oids,
            ).fetchall()
            for lr in low_rows:
                if lr["min_price"] is not None:
                    lowest_map[_clean_str(lr["offer_id"])] = float(lr["min_price"])

        items = [_serialize_quote_row(r, lowest_map) for r in raw_list]
        return items, total


def get_supplier_quote_by_id(sq_id: str) -> dict | None:
    sid = _clean_str(sq_id)
    if not sid:
        return None
    with get_db_connection() as conn:
        row = conn.execute(
            """
            SELECT sq.*,
                   o.offer_date,
                   o.inquiry_mpn AS offer_inquiry_mpn,
                   o.quoted_mpn AS offer_quoted_mpn,
                   o.inquiry_qty AS offer_inquiry_qty,
                   c.cli_name AS offer_cli_name,
                   COALESCE(c.region, '') AS offer_cli_region,
                   COALESCE(c.credit_level, '') AS offer_cli_credit,
                   COALESCE(NULLIF(TRIM(cc.salutation_short), ''), NULLIF(TRIM(cc.contact_name), ''), NULLIF(TRIM(cc.name_en), ''), '') AS offer_cli_contact,
                   COALESCE(NULLIF(TRIM(o.cli_contact_email), ''), COALESCE(cc.email, '')) AS offer_cli_email,
                   v.vendor_name AS v_vendor_name,
                   v.short_name AS v_short_name,
                   v.contact_name AS v_contact_name,
                   v.qq AS v_qq,
                   v.phone AS v_phone,
                   v.address AS v_address,
                   v.vendor_level AS v_vendor_level,
                   v.blacklist_flag AS v_blacklist_flag
            FROM uni_supplier_quote sq
            LEFT JOIN uni_offer o ON sq.offer_id = o.offer_id
            LEFT JOIN uni_quote q ON o.quote_id = q.quote_id
            LEFT JOIN uni_cli c ON COALESCE(NULLIF(TRIM(o.cli_id), ''), NULLIF(TRIM(q.cli_id), '')) = c.cli_id
            LEFT JOIN uni_cli_contact cc ON o.cli_contact_id = cc.id
            LEFT JOIN uni_vendor v ON sq.vendor_id = v.vendor_id
            WHERE sq.sq_id = ?
            """,
            (sid,),
        ).fetchone()
        return _serialize_quote_row(dict(row)) if row else None


def add_supplier_quote(data: dict[str, Any], created_by: str = "") -> tuple[bool, str, str]:
    """新增一条供应商报价记录（必须绑定已存在的 offer_id）。"""
    offer_id = _clean_str(data.get("offer_id"))
    if not offer_id:
        return False, "请先选择关联的报价编号（offer_id）", ""

    with get_db_connection() as conn:
        offer_row = conn.execute(
            "SELECT offer_id, inquiry_mpn, quoted_mpn, inquiry_brand, quoted_brand FROM uni_offer WHERE offer_id = ?",
            (offer_id,),
        ).fetchone()
        if not offer_row:
            return False, f"未找到报价编号：{offer_id}", ""

        # 自动匹配已有老供应商（若显式传了 vendor_id，或按 QQ/电话/名称命中）
        matched_vendor = _auto_match_vendor(
            conn,
            vendor_id=_clean_str(data.get("vendor_id")),
            qq_no=_clean_str(data.get("qq_no")),
            phone=_clean_str(data.get("phone")),
            vendor_name=_clean_str(data.get("vendor_name")),
        )

        vid = ""
        vendor_name = _clean_str(data.get("vendor_name"), 120)
        contact_name = _clean_str(data.get("contact_name"), 60)
        qq_no = _clean_str(data.get("qq_no"), 40)
        phone = _clean_str(data.get("phone"), 60)
        address = _clean_str(data.get("address"), 240)
        if matched_vendor:
            vid = _clean_str(matched_vendor.get("vendor_id"))
            # 关联老供应商时，冗余快照直接取主表权威字段
            vendor_name = _clean_str(matched_vendor.get("vendor_name")) or vendor_name
            contact_name = _clean_str(matched_vendor.get("contact_name")) or contact_name
            qq_no = _clean_str(matched_vendor.get("qq")) or qq_no
            phone = _clean_str(matched_vendor.get("phone")) or phone
            address = _clean_str(matched_vendor.get("address")) or address

        mpn = _clean_str(data.get("mpn"), 120) or _clean_str(offer_row["quoted_mpn"]) or _clean_str(offer_row["inquiry_mpn"])
        brand = _clean_str(data.get("brand"), 80) or _clean_str(offer_row["quoted_brand"]) or _clean_str(offer_row["inquiry_brand"])

        cost_price = _to_float_or_none(data.get("cost_price_rmb"))
        orig_price = _to_float_or_none(data.get("orig_price"))
        quoted_qty = _to_int_or_none(data.get("quoted_qty"))
        currency = (_clean_str(data.get("currency"), 16) or "RMB").upper()
        tax_type = _clean_str(data.get("tax_type"), 32) or "未税"
        source = _clean_str(data.get("source"), 32) or "手动录入"
        now = _now_str()
        sq_id = gen_unique_id("SQ")

        conn.execute(
            """
            INSERT INTO uni_supplier_quote (
                sq_id, offer_id, mpn, brand, cost_price_rmb, currency, orig_price,
                tax_type, quoted_qty, moq, date_code, delivery_date, packaging,
                vendor_id, vendor_name, contact_name, qq_no, qq_nickname, phone, address, qq_signature,
                source, is_selected, selected_at, raw_chat_snippet, remark, screenshot_path,
                created_by, created_at, updated_at
            ) VALUES (
                ?, ?, ?, ?, ?, ?, ?,
                ?, ?, ?, ?, ?, ?,
                ?, ?, ?, ?, ?, ?, ?, ?,
                ?, 0, '', ?, ?, ?,
                ?, ?, ?
            )
            """,
            (
                sq_id,
                offer_id,
                mpn,
                brand,
                cost_price,
                currency,
                orig_price,
                tax_type,
                quoted_qty,
                _clean_str(data.get("moq"), 40),
                _clean_str(data.get("date_code"), 60),
                _clean_str(data.get("delivery_date"), 60),
                _clean_str(data.get("packaging"), 60),
                vid,
                vendor_name,
                contact_name,
                qq_no,
                _clean_str(data.get("qq_nickname"), 120),
                phone,
                address,
                _clean_str(data.get("qq_signature"), 300),
                source,
                _clean_str(data.get("raw_chat_snippet"), 2000),
                _clean_str(data.get("remark"), 500),
                os.path.basename(_clean_str(data.get("screenshot_path"), 120)),
                _clean_str(created_by, 60),
                now,
                now,
            ),
        )
        conn.commit()
    tag = "老供应商" if vid else "新供应商"
    return True, f"已新增报价记录 {sq_id}（{tag}）", sq_id


def update_supplier_quote(sq_id: str, data: dict[str, Any]) -> tuple[bool, str]:
    """修改报价记录。
    业务约束：
    - 若该记录已关联老供应商（vendor_id 非空），锁定所有供应商基础字段（VENDOR_LOCKED_FIELDS）不可修改，
      仅允许修改 uni_supplier_quote 自身的报价字段（QUOTE_OWN_FIELDS）。
    - 若为新供应商（vendor_id 为空），允许修改报价字段与供应商/QQ 字段，也允许绑定已有 vendor_id（绑定后锁定）。
    """
    sid = _clean_str(sq_id)
    if not sid:
        return False, "缺少报价记录编号"

    with get_db_connection() as conn:
        existing = conn.execute(
            "SELECT * FROM uni_supplier_quote WHERE sq_id = ?",
            (sid,),
        ).fetchone()
        if not existing:
            return False, f"未找到报价记录：{sid}"
        ex = dict(existing)
        ex_vid = _clean_str(ex.get("vendor_id"))

        # 验证老供应商是否真的存在于 uni_vendor
        is_old_vendor = False
        if ex_vid:
            vrow = conn.execute("SELECT vendor_id FROM uni_vendor WHERE vendor_id = ?", (ex_vid,)).fetchone()
            is_old_vendor = bool(vrow)

        updates: dict[str, Any] = {}

        # 1. 允许修改的所有报价专属字段
        for field in QUOTE_OWN_FIELDS:
            if field not in data:
                continue
            val = data.get(field)
            if field in ("cost_price_rmb", "orig_price"):
                updates[field] = _to_float_or_none(val)
            elif field == "quoted_qty":
                updates[field] = _to_int_or_none(val)
            elif field == "currency":
                updates[field] = (_clean_str(val, 16) or "RMB").upper()
            elif field == "raw_chat_snippet":
                updates[field] = _clean_str(val, 2000)
            elif field == "remark":
                updates[field] = _clean_str(val, 500)
            else:
                updates[field] = _clean_str(val, 120)

        # 2. 若为新供应商，才允许修改供应商字段或绑定到老供应商
        if not is_old_vendor:
            new_vid = _clean_str(data.get("vendor_id")) if "vendor_id" in data else ""
            if new_vid:
                matched = _auto_match_vendor(conn, vendor_id=new_vid)
                if not matched:
                    return False, f"未找到供应商编号：{new_vid}"
                updates["vendor_id"] = _clean_str(matched["vendor_id"])
                updates["vendor_name"] = _clean_str(matched.get("vendor_name"))
                updates["contact_name"] = _clean_str(matched.get("contact_name"))
                updates["qq_no"] = _clean_str(matched.get("qq"))
                updates["phone"] = _clean_str(matched.get("phone"))
                updates["address"] = _clean_str(matched.get("address"))
            else:
                for vf in VENDOR_LOCKED_FIELDS:
                    if vf in data:
                        max_l = 300 if vf == "qq_signature" else (240 if vf == "address" else 120)
                        updates[vf] = _clean_str(data.get(vf), max_l)

        if not updates:
            return False, "没有可更新的字段"

        updates["updated_at"] = _now_str()
        set_clause = ", ".join(f"{k} = ?" for k in updates.keys())
        conn.execute(
            f"UPDATE uni_supplier_quote SET {set_clause} WHERE sq_id = ?",
            list(updates.values()) + [sid],
        )
        conn.commit()

    return True, "报价记录已更新"


def create_vendor_from_quote(sq_id: str) -> tuple[bool, str, str]:
    """将一条「新供应商」报价记录的供应商/QQ 信息入库到 uni_vendor 并绑定 vendor_id。"""
    rec = get_supplier_quote_by_id(sq_id)
    if not rec:
        return False, "未找到该报价记录", ""
    if rec.get("is_old_vendor"):
        return True, f"该记录已关联老供应商 {rec.get('vendor_id')}", str(rec.get("vendor_id") or "")

    vname = _clean_str(rec.get("vendor_name")) or _clean_str(rec.get("qq_nickname"))
    if not vname:
        return False, "供应商名称为空，无法新建供应商入库", ""

    ok, msg, new_vid = save_vendor_full(
        {
            "vendor_name": vname,
            "short_name": vname[:40],
            "contact_name": _clean_str(rec.get("contact_name")),
            "qq": _clean_str(rec.get("qq_no")),
            "phone": _clean_str(rec.get("phone")),
            "address": _clean_str(rec.get("address")),
            "source": "报价记录入库" if _clean_str(rec.get("source")) != "QQ抓取" else "QQ资料卡自动抓取",
            "remark": _clean_str(rec.get("qq_signature"), 200),
        }
    )
    if not ok or not new_vid:
        return False, msg or "新建供应商失败", ""

    with get_db_connection() as conn:
        conn.execute(
            "UPDATE uni_supplier_quote SET vendor_id = ?, updated_at = ? WHERE sq_id = ?",
            (new_vid, _now_str(), _clean_str(sq_id)),
        )
        conn.commit()
    return True, f"已新建供应商 {new_vid} · {vname} 并关联", new_vid


def select_supplier_quote(sq_id: str, auto_create_vendor: bool = False) -> dict[str, Any]:
    """最终选定一条供应商报价记录，与 offer_id 保持 1 对 1 唯一选定，并自动回填到 uni_offer。"""
    rec = get_supplier_quote_by_id(sq_id)
    if not rec:
        return {"success": False, "message": f"未找到报价记录：{sq_id}"}

    offer_id = _clean_str(rec.get("offer_id"))
    if not offer_id:
        return {"success": False, "message": "该报价记录未关联报价编号（offer_id）"}

    vid = _clean_str(rec.get("vendor_id")) if rec.get("is_old_vendor") else ""
    created_vendor_msg = ""
    if not vid and auto_create_vendor:
        v_ok, v_msg, new_vid = create_vendor_from_quote(sq_id)
        if v_ok and new_vid:
            vid = new_vid
            created_vendor_msg = f"（已自动新建供应商 {new_vid}）"

    # 1. 同一 offer_id 下原子切换唯一 is_selected=1
    now = _now_str()
    with get_db_connection() as conn:
        conn.execute(
            "UPDATE uni_supplier_quote SET is_selected = 0, updated_at = ? WHERE offer_id = ?",
            (now, offer_id),
        )
        conn.execute(
            "UPDATE uni_supplier_quote SET is_selected = 1, selected_at = ?, updated_at = ? WHERE sq_id = ?",
            (now, now, _clean_str(sq_id)),
        )
        conn.commit()

    # 2. 回填 uni_offer（复用 db_offer.update_offer 自动重算毛利与多币种报价）
    update_data: dict[str, Any] = {}
    cost_num = _to_float_or_none(rec.get("cost_price_rmb"))
    if cost_num is not None:
        update_data["cost_price_rmb"] = cost_num
    if vid:
        update_data["vendor_id"] = vid
    dc = _clean_str(rec.get("date_code"))
    if dc:
        update_data["date_code"] = dc
    lt = _clean_str(rec.get("delivery_date"))
    if lt:
        update_data["delivery_date"] = lt
    mpn = _clean_str(rec.get("mpn"))
    if mpn:
        update_data["quoted_mpn"] = mpn
    brand = _clean_str(rec.get("brand"))
    if brand:
        update_data["quoted_brand"] = brand
    remark = _clean_str(rec.get("remark"))
    if remark:
        update_data["remark"] = remark

    if not update_data:
        return {
            "success": True,
            "message": f"已选定报价记录 {sq_id}（无价格/交期字段可回填）{created_vendor_msg}",
            "sq_id": sq_id,
            "offer_id": offer_id,
            "vendor_id": vid,
        }

    ok, msg = update_offer(offer_id, update_data, manual=True)
    return {
        "success": bool(ok),
        "message": (f"已选定并回填到 {offer_id}{created_vendor_msg}") if ok else (msg or "回填失败"),
        "sq_id": sq_id,
        "offer_id": offer_id,
        "vendor_id": vid,
    }


def delete_supplier_quote(sq_id: str) -> tuple[bool, str]:
    sid = _clean_str(sq_id)
    if not sid:
        return False, "缺少报价记录编号"
    with get_db_connection() as conn:
        cur = conn.execute("DELETE FROM uni_supplier_quote WHERE sq_id = ?", (sid,))
        conn.commit()
        if cur.rowcount == 0:
            return False, "未找到该报价记录"
    return True, "删除成功"


def batch_delete_supplier_quotes(sq_ids: list[str]) -> tuple[bool, str, int]:
    clean_ids = [_clean_str(x) for x in (sq_ids or []) if _clean_str(x)]
    if not clean_ids:
        return False, "请选择要删除的记录", 0
    ph = ",".join("?" * len(clean_ids))
    with get_db_connection() as conn:
        cur = conn.execute(f"DELETE FROM uni_supplier_quote WHERE sq_id IN ({ph})", clean_ids)
        conn.commit()
        cnt = int(cur.rowcount or 0)
    return True, f"已删除 {cnt} 条报价记录", cnt


def get_quote_counts_by_offer_ids(offer_ids: list[str]) -> dict[str, dict[str, Any]]:
    """批量统计多个 offer_id 的供应商报价条数、最低价与是否已选定，供询价记录列表徽章使用。"""
    clean_ids = sorted({_clean_str(x) for x in (offer_ids or []) if _clean_str(x)})
    if not clean_ids:
        return {}
    ph = ",".join("?" * len(clean_ids))
    with get_db_connection() as conn:
        rows = conn.execute(
            f"""
            SELECT offer_id,
                   COUNT(*) AS quote_count,
                   MAX(COALESCE(is_selected, 0)) AS has_selected,
                   MIN(CASE WHEN cost_price_rmb IS NOT NULL AND cost_price_rmb > 0 THEN cost_price_rmb ELSE NULL END) AS min_cost_rmb
            FROM uni_supplier_quote
            WHERE offer_id IN ({ph})
            GROUP BY offer_id
            """,
            clean_ids,
        ).fetchall()
    out: dict[str, dict[str, Any]] = {}
    for r in rows:
        oid = _clean_str(r["offer_id"])
        out[oid] = {
            "count": int(r["quote_count"] or 0),
            "has_selected": int(r["has_selected"] or 0),
            "min_cost_rmb": round(float(r["min_cost_rmb"]), 4) if r["min_cost_rmb"] is not None else None,
        }
    return out


def search_offers_for_quote(kw: str = "", limit: int = 20) -> list[dict[str, Any]]:
    """供手动新增报价记录时搜索并选择关联的报价编号（offer_id）。"""
    limit = max(1, min(50, int(limit or 20)))
    q = _clean_str(kw)
    where = "1=1"
    params: list[Any] = []
    if q:
        like = f"%{q}%"
        where = "(o.offer_id LIKE ? OR o.inquiry_mpn LIKE ? OR o.quoted_mpn LIKE ? OR COALESCE(c.cli_name, '') LIKE ?)"
        params.extend([like] * 4)

    sql = f"""
    SELECT o.offer_id, o.offer_date, o.inquiry_mpn, o.quoted_mpn,
           o.inquiry_brand, o.quoted_brand, o.inquiry_qty, o.quoted_qty,
           o.cost_price_rmb, o.target_price_rmb,
           COALESCE(c.cli_name, '') AS cli_name,
           COALESCE(c.region, '') AS cli_region,
           COALESCE(c.credit_level, '') AS cli_credit,
           COALESCE(NULLIF(TRIM(cc.salutation_short), ''), NULLIF(TRIM(cc.contact_name), ''), NULLIF(TRIM(cc.name_en), ''), '') AS cli_contact,
           COALESCE(NULLIF(TRIM(o.cli_contact_email), ''), COALESCE(cc.email, '')) AS cli_email
    FROM uni_offer o
    LEFT JOIN uni_quote q ON o.quote_id = q.quote_id
    LEFT JOIN uni_cli c ON COALESCE(NULLIF(TRIM(o.cli_id), ''), NULLIF(TRIM(q.cli_id), '')) = c.cli_id
    LEFT JOIN uni_cli_contact cc ON o.cli_contact_id = cc.id
    WHERE {where}
    ORDER BY o.offer_date DESC, o.created_at DESC, o.offer_id DESC
    LIMIT ?
    """
    with get_db_connection() as conn:
        rows = conn.execute(sql, params + [limit]).fetchall()
        return [{k: ("" if v is None else v) for k, v in dict(r).items()} for r in rows]
