"""
Unicorn Document Studio 核心服务层：
- 从 ERP 数据库（报价 uni_offer / 客户订单 uni_order_manager / 采购 uni_buy）组装标准单据 JSON
- 支持 PI / CI / COC 及国内 3 版本采购合同（PO_STRICT / PO_STANDARD / PO_REFURB）
- 通过 Playwright Chromium 渲染像素级 A4 PDF 并自动归档到本地目录
"""

from __future__ import annotations

import base64
import json
import os
import re
import shutil
from datetime import datetime
from typing import Any, Optional

from Sills.base import get_db_connection, get_exchange_rates

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATIC_IMG_DIR = os.path.join(BASE_DIR, "static", "images", "doc_studio")
PREFS_FILE_PATH = os.path.join(BASE_DIR, "config", "doc_studio_prefs.json")
AUTO_ARCHIVE_ROOT = r"E:\1_Business\1_Auto"

DOC_MODES = ("PI", "CI", "COC", "QT", "PO_STRICT", "PO_STANDARD", "PO_REFURB")

PO_MODE_LABELS = {
    "PO_STRICT": "原装强风控版",
    "PO_STANDARD": "原装平衡版",
    "PO_REFURB": "翻新专项版",
}

PO_MODE_CODES = {
    "PO_STRICT": "S",
    "PO_STANDARD": "N",
    "PO_REFURB": "R",
}

DOC_MODE_DISPLAY = {
    "PI": "PI 形式发票",
    "CI": "CI 商业发票",
    "COC": "COC 合格证",
    "QT": "QT 报价单",
    "PO_STRICT": "采购合同(原装强风控)",
    "PO_STANDARD": "采购合同(原装平衡版)",
    "PO_REFURB": "采购合同(翻新专项版)",
}

# 简单内存缓存 4 张静态签章/Logo PNG 的 data URI，避免每次导出反复读磁盘
_ASSET_DATA_URI_CACHE: dict[str, str] = {}


def normalize_doc_mode(raw: Optional[str], default: str = "PI") -> str:
    val = str(raw or "").strip().upper().replace("-", "_")
    aliases = {
        "PI": "PI",
        "CI": "CI",
        "COC": "COC",
        "QT": "QT",
        "QUOTATION": "QT",
        "QUOTE": "QT",
        "PO": "PO_STANDARD",
        "PO_STRICT": "PO_STRICT",
        "PO_STANDARD": "PO_STANDARD",
        "PO_REFURB": "PO_REFURB",
        "STRICT": "PO_STRICT",
        "STANDARD": "PO_STANDARD",
        "REFURB": "PO_REFURB",
    }
    return aliases.get(val, default)


def sanitize_filename(name: Optional[str], default: str = "Unknown") -> str:
    s = str(name or "").strip()
    if not s:
        return default
    s = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", s)
    s = re.sub(r"\s+", " ", s).strip(" ._")
    return (s[:80] if s else default)


def get_krw_per_usd() -> float:
    """从 ERP 实时汇率表推导 1 USD = X KRW。"""
    try:
        krw_rate, usd_rate, _ = get_exchange_rates()
        krw_rate = float(krw_rate or 0)
        usd_rate = float(usd_rate or 0)
        if krw_rate > 0 and usd_rate > 0:
            if krw_rate > 10:
                return round(usd_rate * krw_rate, 2)
            return round(usd_rate / krw_rate, 2)
    except Exception:
        pass
    return 1380.0


def _to_float(val: Any, default: float = 0.0) -> float:
    if val is None or val == "":
        return default
    try:
        return float(str(val).replace(",", "").strip())
    except Exception:
        return default


def _to_int(val: Any, default: int = 0) -> int:
    return int(round(_to_float(val, float(default))))


def _rmb_to_krw_usd(rmb: float, krw_rate: float, usd_rate: float) -> tuple[float, float]:
    krw = 0.0
    usd = 0.0
    if rmb > 0:
        if krw_rate > 10:
            krw = round(rmb * krw_rate, 1)
        elif krw_rate > 0:
            krw = round(rmb / krw_rate, 1)
        if usd_rate > 0:
            usd = round(rmb / usd_rate, 4)
    return krw, usd


def _calc_offer_unit_prices(row: dict, krw_rate: float, usd_rate: float, krw_per_usd: float) -> tuple[float, float]:
    """直接读取页面报价字段 price_kwr / price_usd（不做 KRW→USD 自动汇率换算）。"""
    p_krw = _to_float(row.get("price_kwr"))
    p_usd = _to_float(row.get("price_usd"))
    return round(p_krw, 2), round(p_usd, 4)


def _fetch_client_info(conn, cli_id: Optional[str]) -> dict:
    if not cli_id:
        return {}
    row = conn.execute(
        """
        SELECT cli_id, cli_name, cli_full_name, cli_name_en, contact_name,
               address, region, email, phone, payment_terms
        FROM uni_cli
        WHERE cli_id = ?
        """,
        (cli_id,),
    ).fetchone()
    return dict(row) if row else {}


def _format_buyer_block(cli: dict) -> dict:
    company = (
        (cli.get("cli_name_en") or "").strip()
        or (cli.get("cli_full_name") or "").strip()
        or (cli.get("cli_name") or "").strip()
        or "CUSTOMER NAME"
    )
    region = (cli.get("region") or "").strip()
    country_map = {
        "韩国": "Republic of Korea",
        "日本": "Japan",
        "美国": "United States",
        "中国": "China",
        "中国香港": "Hong Kong",
        "香港": "Hong Kong",
        "台湾": "Taiwan",
        "新加坡": "Singapore",
        "德国": "Germany",
    }
    country = country_map.get(region, region or "Republic of Korea")
    cli_name_en = (cli.get("cli_name_en") or "").strip()
    contact_val = (cli.get("contact_name") or "").strip()
    email_val = (cli.get("email") or "").strip()
    phone_val = (cli.get("phone") or "").strip()
    address_val = (cli.get("address") or "").strip()

    # 若该客户在 uni_cli_contact 中已指定唯一 PI 收件人（is_pi_recipient = 1），优先自动关联其英文名、邮箱、电话
    cli_id = (cli.get("cli_id") or "").strip()
    has_pi_recipient = False
    pi_contact_id = None
    if cli_id:
        try:
            from Sills.db_cli_contact import get_pi_recipient_for_cli
            pi_rec = get_pi_recipient_for_cli(cli_id)
            if pi_rec:
                has_pi_recipient = True
                pi_contact_id = pi_rec.get("id")
                pi_name = (pi_rec.get("name_en") or pi_rec.get("contact_name") or "").strip()
                if pi_name:
                    contact_val = pi_name
                if (pi_rec.get("email") or "").strip():
                    email_val = pi_rec["email"].strip()
                if (pi_rec.get("phone") or "").strip():
                    phone_val = pi_rec["phone"].strip()
        except Exception:
            pass

    def _is_blank_info(val: str) -> bool:
        return (val or "").strip().lower() in ("", "-", "—", "n/a", "none", "null")

    missing_fields: list[str] = []
    if cli_id and not has_pi_recipient:
        missing_fields.append("未标记 PI 收件人")
    if _is_blank_info(phone_val):
        missing_fields.append("电话")
    if _is_blank_info(email_val):
        missing_fields.append("邮件")
    if _is_blank_info(address_val):
        missing_fields.append("地址")
    if _is_blank_info(cli_name_en):
        missing_fields.append("公司英文名")

    return {
        "cli_id": cli_id,
        "cli_name": (cli.get("cli_name") or "").strip() or company,
        "cli_full_name": (cli.get("cli_full_name") or "").strip(),
        "cli_name_en": cli_name_en,
        "company": company,
        "contact": contact_val,
        "email": email_val,
        "phone": phone_val,
        "address": address_val,
        "country": country,
        "payment_terms": (cli.get("payment_terms") or "").strip(),
        "has_pi_recipient": has_pi_recipient,
        "pi_contact_id": pi_contact_id,
        "missing_fields": missing_fields,
    }


def load_studio_prefs() -> dict[str, Any]:
    """读取服务端持久化的单据排版偏好（印章位置/大小、Logo大小、COC勾选项）。"""
    if not os.path.isfile(PREFS_FILE_PATH):
        return {}
    try:
        with open(PREFS_FILE_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_studio_prefs(raw: dict[str, Any]) -> dict[str, Any]:
    """校验并保存单据排版偏好到 config/doc_studio_prefs.json（不改数据库表结构）。"""
    cur = load_studio_prefs()
    if not isinstance(raw, dict):
        return cur

    if isinstance(raw.get("showChop"), bool):
        cur["showChop"] = raw["showChop"]

    if "logoWidth" in raw:
        lw = raw.get("logoWidth")
        if lw is None or lw == "":
            cur["logoWidth"] = None
        else:
            try:
                lw_int = int(round(float(lw)))
                cur["logoWidth"] = max(120, min(380, lw_int))
            except Exception:
                pass

    if isinstance(raw.get("chopStates"), dict):
        clean_chops = cur.get("chopStates") if isinstance(cur.get("chopStates"), dict) else {}
        for m in DOC_MODES:
            st = raw["chopStates"].get(m)
            if isinstance(st, dict):
                try:
                    size = max(90, min(340, int(round(float(st.get("size", 185))))))
                    x = max(-800, min(800, int(round(float(st.get("x", 0))))))
                    y = max(-800, min(800, int(round(float(st.get("y", 0))))))
                    clean_chops[m] = {"size": size, "x": x, "y": y}
                except Exception:
                    continue
        cur["chopStates"] = clean_chops

    if isinstance(raw.get("cocChecks"), list):
        cur["cocChecks"] = [bool(x) for x in raw["cocChecks"][:10]]
        cur["cocChecksVersion"] = int(raw.get("cocChecksVersion") or 2)

    cur["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    os.makedirs(os.path.dirname(PREFS_FILE_PATH), exist_ok=True)
    with open(PREFS_FILE_PATH, "w", encoding="utf-8") as f:
        json.dump(cur, f, ensure_ascii=False, indent=2)
    return cur


def _clean_cli_code(cli_id: Optional[str]) -> str:
    return "".join(ch for ch in str(cli_id or "").strip().upper() if ch.isalnum())


def _compact_date(date_str: str = "") -> str:
    digits = re.sub(r"[^0-9]", "", str(date_str or ""))[:8]
    return digits if len(digits) == 8 else datetime.now().strftime("%Y%m%d")


def _currency_code(currency: Optional[str]) -> str:
    c = str(currency or "").strip().upper()
    if c == "USD":
        return "U"
    if c == "JPY":
        return "J"
    return "K"


def _normalize_qt_lang(raw: Optional[str], region: Optional[str] = "") -> str:
    v = str(raw or "").strip().upper()
    if v in ("KR", "KO", "KOREAN", "韩", "韩语", "韩文"):
        return "KR"
    if v in ("JP", "JA", "JAPANESE", "日", "日语", "日文"):
        return "JP"
    if v in ("EN", "US", "ENGLISH", "英", "英语", "英文"):
        return "EN"
    rg = str(region or "").strip().lower()
    if any(k in rg for k in ("korea", "韩", "kr", "한국")):
        return "KR"
    if any(k in rg for k in ("japan", "日", "jp", "日本")):
        return "JP"
    return "EN"


def _default_qt_no(cli_id: Optional[str] = None, date_str: str = "", seq: int = 1) -> str:
    date_compact = _compact_date(date_str)
    clean_cli = _clean_cli_code(cli_id)
    if clean_cli:
        return f"QT-{clean_cli}-{date_compact}{seq:02d}"
    return f"QT-{date_compact}{seq:02d}"


def _next_qt_doc_no(cli_id: Optional[str], entity_name: str, date_str: str = "") -> str:
    date_compact = _compact_date(date_str)
    clean_cli = _clean_cli_code(cli_id)
    prefix = f"QT-{clean_cli}-{date_compact}" if clean_cli else f"QT-{date_compact}"
    safe_entity = sanitize_filename(entity_name, "Unknown")
    out_dir = os.path.join(AUTO_ARCHIVE_ROOT, safe_entity, date_compact)
    max_seq = _scan_dir_max_seq(out_dir, prefix)
    return _default_qt_no(cli_id, date_compact, max_seq + 1)


def _default_doc_no(
    prefix: str = "UNI",
    cli_id: Optional[str] = None,
    date_str: str = "",
    seq: int = 1,
) -> str:
    date_compact = _compact_date(date_str)
    clean_cli = _clean_cli_code(cli_id)
    pfx = str(prefix or "UNI").strip().upper()
    if pfx == "UNI" and clean_cli:
        return f"UNI-{clean_cli}-{date_compact}{seq:02d}"
    return f"{pfx}{date_compact}{seq:02d}"


def _default_coc_no(cli_id: Optional[str] = None, date_str: str = "", seq: int = 1) -> str:
    date_compact = _compact_date(date_str)
    clean_cli = _clean_cli_code(cli_id)
    if clean_cli:
        return f"UNI-COC-{clean_cli}-{date_compact}{seq:02d}"
    return f"UNI-COC-{date_compact}{seq:02d}"


def _scan_dir_max_seq(out_dir: str, prefix: str) -> int:
    """扫描归档目录下已有文件名中匹配 prefix + 2位数字 的最大序号。"""
    if not out_dir or not os.path.isdir(out_dir):
        return 0
    pat = re.compile(re.escape(prefix.upper()) + r"(\d{2,})(?:[_\-.]|$)", flags=re.IGNORECASE)
    max_seq = 0
    try:
        for fn in os.listdir(out_dir):
            if not fn.lower().endswith(".pdf"):
                continue
            m = pat.search(fn)
            if m:
                val = int(m.group(1))
                if val > max_seq:
                    max_seq = val
    except Exception:
        pass
    return max_seq


def _next_uni_doc_no(cli_id: Optional[str], entity_name: str, date_str: str = "") -> str:
    """生成大写 PI/CI 编号：有客户码 UNI-{CLI}-{YYYYMMDD}{2位}，无客户码兜底 UNI{YYYYMMDD}{2位}。
    同时结合数据库客户订单表和当日归档目录递增，避免新建报价单号冲突。
    """
    date_compact = _compact_date(date_str)
    clean_cli = _clean_cli_code(cli_id)
    prefix = f"UNI-{clean_cli}-{date_compact}" if clean_cli else f"UNI{date_compact}"

    max_seq = 0
    try:
        with get_db_connection() as conn:
            rows = conn.execute(
                "SELECT customer_order_no FROM uni_order_manager WHERE UPPER(customer_order_no) LIKE ?",
                (f"{prefix}%",),
            ).fetchall()
        for r in rows:
            no = str(r["customer_order_no"] or "").strip().upper()
            suf = no[len(prefix):]
            if suf.isdigit():
                max_seq = max(max_seq, int(suf))
    except Exception:
        pass

    safe_entity = sanitize_filename(entity_name, "Unknown")
    out_dir = os.path.join(AUTO_ARCHIVE_ROOT, safe_entity, date_compact)
    max_seq = max(max_seq, _scan_dir_max_seq(out_dir, prefix))
    return f"{prefix}{max_seq + 1:02d}"


def _resolve_coc_no(
    cli_id: Optional[str],
    entity_name: str,
    date_str: str = "",
    linked_doc_no: str = "",
) -> str:
    """生成大写 CERTIFICATE NO.：UNI-COC-{客户编号大写}-{YYYYMMDD}{2位序号}（无客户编号兜底 UNI-COC-{YYYYMMDD}{2位序号}）。"""
    date_compact = _compact_date(date_str)
    clean_cli = _clean_cli_code(cli_id)
    prefix = f"UNI-COC-{clean_cli}-{date_compact}" if clean_cli else f"UNI-COC-{date_compact}"

    # 若关联发票/订单号包含同一天日期+序号，默认沿用该 2 位序号以保持一一对应
    m_linked = re.search(rf"{date_compact}(\d{{2,}})$", str(linked_doc_no or "").strip().upper())
    if m_linked:
        seq_val = max(1, int(m_linked.group(1)))
        return f"{prefix}{seq_val:02d}"

    safe_entity = sanitize_filename(entity_name, "Unknown")
    out_dir = os.path.join(AUTO_ARCHIVE_ROOT, safe_entity, date_compact)
    max_seq = _scan_dir_max_seq(out_dir, prefix)
    return f"{prefix}{max_seq + 1:02d}"


def build_empty_payload(doc_type: str = "PI", currency: str = "KRW", lang: str = "") -> dict:
    mode = normalize_doc_mode(doc_type, "PI")
    curr_u = str(currency or "").strip().upper()
    qt_lang = _normalize_qt_lang(lang, "Korea" if not lang else "")
    if curr_u in ("KRW", "USD", "JPY"):
        curr = curr_u
    elif mode == "QT":
        curr = "KRW" if qt_lang == "KR" else "USD"
    else:
        curr = "KRW"
    today = datetime.now().strftime("%Y-%m-%d")
    return {
        "source": "blank",
        "mode": mode,
        "currency": curr,
        "qt_lang": qt_lang,
        "krw_per_usd": get_krw_per_usd(),
        "doc_no": _default_doc_no("UNI", None, today, 1),
        "coc_no": _default_coc_no(None, today, 1),
        "qt_no": _default_qt_no(None, today, 1),
        "date": today,
        "customer_po_no": "-",
        "shipping_fee_krw": 0,
        "shipping_fee_usd": 0,
        "entity_name": "Unicorn_Doc",
        "warnings": [],
        "manager_ids": [],
        "buyer": None,
        "vendor": None,
        "items": [],
        "po_items": [],
        "prefs": load_studio_prefs(),
    }


def build_doc_payload_from_offers(
    offer_ids: list[str],
    doc_type: str = "PI",
    currency: Optional[str] = None,
    lang: str = "",
) -> dict:
    """从勾选的一条或多条报价记录组装 PI / CI / COC / QT 汇总单据数据。"""
    clean_ids = [str(x).strip() for x in (offer_ids or []) if str(x).strip()]
    mode = normalize_doc_mode(doc_type, "PI")
    curr_u = str(currency or "").strip().upper()
    krw_rate, usd_rate, _ = get_exchange_rates()
    krw_per_usd = get_krw_per_usd()
    today = datetime.now().strftime("%Y-%m-%d")

    if not clean_ids:
        return build_empty_payload(mode, curr_u or "KRW", lang=lang)

    placeholders = ",".join(["?"] * len(clean_ids))
    with get_db_connection() as conn:
        rows = conn.execute(
            f"""
            SELECT o.*,
                   COALESCE(NULLIF(TRIM(o.cli_id), ''), NULLIF(TRIM(q.cli_id), '')) AS resolved_cli_id,
                   COALESCE(NULLIF(TRIM(cc.salutation_short), ''), '') AS offer_contact_short
            FROM uni_offer o
            LEFT JOIN uni_quote q ON o.quote_id = q.quote_id
            LEFT JOIN uni_cli_contact cc ON o.cli_contact_id = cc.id
            WHERE o.offer_id IN ({placeholders})
            """,
            clean_ids,
        ).fetchall()

        row_map = {dict(r)["offer_id"]: dict(r) for r in rows}
        ordered_rows = [row_map[oid] for oid in clean_ids if oid in row_map]

        cli_ids = []
        has_empty_cli = False
        for r in ordered_rows:
            cid = (r.get("resolved_cli_id") or "").strip()
            if not cid:
                has_empty_cli = True
            elif cid not in cli_ids:
                cli_ids.append(cid)

        if len(cli_ids) > 1 or (len(cli_ids) >= 1 and has_empty_cli):
            cli_names = []
            for cid in cli_ids:
                info = _fetch_client_info(conn, cid)
                cli_names.append((info.get("cli_name") or info.get("cli_full_name") or cid).strip())
            if has_empty_cli:
                cli_names.append("未关联客户")
            raise ValueError(
                f"不同客户的型号不能合并生成 {mode}（检测到 {len(cli_names)} 个客户：{'、'.join(cli_names)}），请只选择同一客户的报价记录。"
            )

        warnings: list[str] = []
        cli_info = _fetch_client_info(conn, cli_ids[0]) if cli_ids else {}

    buyer = _format_buyer_block(cli_info)
    qt_lang = _normalize_qt_lang(lang, cli_info.get("region") or buyer.get("country") or "")
    if curr_u in ("KRW", "USD", "JPY"):
        curr = curr_u
    elif mode == "QT":
        curr = "KRW" if qt_lang == "KR" else "USD"
    else:
        curr = "USD" if curr_u == "USD" else "KRW"
    if mode in ("PI", "CI") and buyer.get("missing_fields"):
        warnings.append(f"客户资料待完善：{'、'.join(buyer['missing_fields'])}（导出时会再次弹框确认）")
    items = []
    for r in ordered_rows:
        p_krw, p_usd = _calc_offer_unit_prices(r, float(krw_rate or 0), float(usd_rate or 0), krw_per_usd)
        p_jpy = round(_to_float(r.get("price_jpy")), 2)
        qty = _to_int(r.get("quoted_qty") or r.get("inquiry_qty") or 0)
        mpn = (r.get("quoted_mpn") or r.get("inquiry_mpn") or "").strip()
        brand = (r.get("quoted_brand") or r.get("inquiry_brand") or "").strip()
        dc = (r.get("date_code") or "").strip() or "Within 3 years"
        lt = (r.get("delivery_date") or "").strip() or "1-3 days"
        items.append(
            {
                "offer_id": r.get("offer_id") or "",
                "part_no": mpn,
                "manufacturer": brand,
                "dc": dc,
                "qty": qty,
                "lead_time": lt,
                "price_krw": p_krw,
                "price_usd": p_usd,
                "price_jpy": p_jpy,
                "remark": (r.get("remark") or "").strip(),
                "description": "Integrated Circuit (IC)",
                "hs_code": "8542399000",
                "lot_no": "-",
            }
        )

    cli_code = buyer.get("cli_id") or ""
    doc_no = _next_uni_doc_no(cli_code, buyer["cli_name"], today)
    coc_no = _resolve_coc_no(cli_code, buyer["cli_name"], today, linked_doc_no=doc_no)
    qt_no = _next_qt_doc_no(cli_code, buyer["cli_name"], today)
    qt_contact_short = next(
        (str(r.get("offer_contact_short") or "").strip() for r in ordered_rows if str(r.get("offer_contact_short") or "").strip()),
        "",
    )
    return {
        "source": "offer",
        "source_ids": clean_ids,
        "mode": mode,
        "currency": curr,
        "qt_lang": qt_lang,
        "qt_contact_short": qt_contact_short,
        "krw_per_usd": krw_per_usd,
        "doc_no": doc_no,
        "coc_no": coc_no,
        "qt_no": qt_no,
        "date": today,
        "customer_po_no": "-",
        "shipping_fee_krw": 0,
        "shipping_fee_usd": 0,
        "entity_name": buyer["cli_name"],
        "warnings": warnings,
        "manager_ids": [],
        "buyer": buyer,
        "vendor": None,
        "items": items,
        "po_items": [],
        "prefs": load_studio_prefs(),
    }


def build_doc_payload_from_managers(
    manager_ids: list[str],
    doc_type: str = "PI",
    currency: Optional[str] = None,
    ship_notice: str = "",
) -> dict:
    """从勾选的客户订单组装单据：
    - PI：不支持批量选择生成（仅允许选择 1 个客户订单）；
    - CI / COC：仅允许同一客户下批量选择生成，严禁跨客户；
    - 发货通知草稿模式（ship_notice 非空）：额外校验同一客户且快递号完全一致。
    """
    from Sills.db_order_manager import get_manager_by_id, get_manager_offers, resolve_doc_currency

    clean_ids = [str(x).strip() for x in (manager_ids or []) if str(x).strip()]
    mode = normalize_doc_mode(doc_type, "PI")
    krw_rate, usd_rate, _ = get_exchange_rates()
    krw_per_usd = get_krw_per_usd()
    today = datetime.now().strftime("%Y-%m-%d")

    if not clean_ids:
        return build_empty_payload(mode, currency or "KRW")

    managers = []
    all_offers = []
    for mid in clean_ids:
        mgr = get_manager_by_id(mid)
        if not mgr:
            continue
        managers.append(mgr)
        offers = get_manager_offers(mid) or []
        for off in offers:
            all_offers.append(off)

    if not managers:
        return build_empty_payload(mode, currency or "KRW")

    if mode == "PI" and len(managers) > 1:
        raise ValueError("客户订单管理中 PI 不支持批量选择生成，请只选择 1 个客户订单。")

    first_mgr = managers[0]
    warnings: list[str] = []
    distinct_clis = []
    has_empty_cli = False
    for m in managers:
        cid = str(m.get("cli_id") or "").strip()
        if not cid:
            has_empty_cli = True
        elif cid not in distinct_clis:
            distinct_clis.append(cid)
    if len(distinct_clis) > 1 or (len(distinct_clis) >= 1 and has_empty_cli):
        cli_names = []
        with get_db_connection() as conn:
            for cid in distinct_clis:
                info = _fetch_client_info(conn, cid)
                cli_names.append((info.get("cli_name") or info.get("cli_full_name") or cid).strip())
        if has_empty_cli:
            cli_names.append("未关联客户")
        mode_lbl = "合格证 (COC)" if mode == "COC" else mode
        raise ValueError(
            f"不同客户的订单不能合并生成 {mode_lbl}（检测到 {len(cli_names)} 个客户：{'、'.join(cli_names)}），请只选择同一客户的订单。"
        )
    if str(ship_notice or "").strip():
        from Sills.shipping_mail import validate_shipping_notice_managers
        ship_err = validate_shipping_notice_managers(managers)
        if ship_err:
            raise ValueError(ship_err)
    if len(managers) > 1:
        warnings.append(f"已将选中的 {len(managers)} 个客户订单共 {len(all_offers)} 条型号明细汇总为同一份单据。")

    if currency and str(currency).upper() in ("KRW", "USD"):
        curr = str(currency).upper()
    else:
        resolved = resolve_doc_currency(first_mgr)
        curr = "USD" if resolved == "USD" else "KRW"

    with get_db_connection() as conn:
        cli_info = _fetch_client_info(conn, first_mgr.get("cli_id"))

    buyer = _format_buyer_block(cli_info)
    if mode in ("PI", "CI") and buyer.get("missing_fields"):
        warnings.append(f"客户资料待完善：{'、'.join(buyer['missing_fields'])}（导出时会再次弹框确认）")

    # 汇总客户邮费（customer_shipping_fee 按当前订单币种存储，仅用于 PI/CI，不再读取人民币邮费 shipping_fee）
    ship_krw = 0.0
    ship_usd = 0.0
    for m in managers:
        c_fee = _to_float(m.get("customer_shipping_fee"))
        if c_fee <= 0:
            continue
        m_cur = resolve_doc_currency(m)
        if m_cur == "USD":
            ship_usd += c_fee
        elif m_cur == "KRW":
            ship_krw += c_fee
        else:
            if curr == "USD":
                ship_usd += c_fee
            else:
                ship_krw += c_fee

    items = []
    for r in all_offers:
        p_krw, p_usd = _calc_offer_unit_prices(r, float(krw_rate or 0), float(usd_rate or 0), krw_per_usd)
        p_jpy = round(_to_float(r.get("price_jpy")), 2)
        qty = _to_int(r.get("quoted_qty") or r.get("inquiry_qty") or 0)
        mpn = (r.get("quoted_mpn") or r.get("inquiry_mpn") or "").strip()
        brand = (r.get("quoted_brand") or r.get("inquiry_brand") or "").strip()
        dc = (r.get("date_code") or "").strip() or "Within 3 years"
        lt = (r.get("delivery_date") or "").strip() or "1-3 days"
        items.append(
            {
                "offer_id": r.get("offer_id") or "",
                "part_no": mpn,
                "manufacturer": brand,
                "dc": dc,
                "qty": qty,
                "lead_time": lt,
                "price_krw": p_krw,
                "price_usd": p_usd,
                "price_jpy": p_jpy,
                "remark": (r.get("remark") or "").strip(),
                "description": "Integrated Circuit (IC)",
                "hs_code": "8542399000",
                "lot_no": "-",
            }
        )

    cli_code = buyer.get("cli_id") or (first_mgr.get("cli_id") or "")
    doc_date = (first_mgr.get("order_date") or "").strip() or today
    order_nos = [str(m.get("customer_order_no") or "").strip().upper() for m in managers if str(m.get("customer_order_no") or "").strip()]
    primary_order_no = order_nos[0] if order_nos else _next_uni_doc_no(cli_code, buyer["cli_name"], doc_date)
    po_ref = " / ".join(dict.fromkeys(order_nos)) if order_nos else "-"
    coc_no = _resolve_coc_no(cli_code, buyer["cli_name"], doc_date, linked_doc_no=primary_order_no)
    qt_no = _next_qt_doc_no(cli_code, buyer["cli_name"], doc_date)
    qt_lang = _normalize_qt_lang("", cli_info.get("region") or buyer.get("country") or "")
    qt_contact_short = next(
        (str(r.get("cli_contact_short") or "").strip() for r in all_offers if str(r.get("cli_contact_short") or "").strip()),
        "",
    )

    return {
        "source": "order_manager",
        "source_ids": clean_ids,
        "mode": mode,
        "currency": curr,
        "qt_lang": qt_lang,
        "qt_contact_short": qt_contact_short,
        "krw_per_usd": krw_per_usd,
        "doc_no": primary_order_no,
        "coc_no": coc_no,
        "qt_no": qt_no,
        "date": doc_date,
        "customer_po_no": po_ref,
        "shipping_fee_krw": round(ship_krw, 0),
        "shipping_fee_usd": round(ship_usd, 2),
        "entity_name": buyer["cli_name"],
        "warnings": warnings,
        "manager_ids": clean_ids,
        "buyer": buyer,
        "vendor": None,
        "items": items,
        "po_items": [],
        "prefs": load_studio_prefs(),
    }


def build_po_payload_from_buys(buy_ids: list[str], po_variant: str = "PO_STANDARD") -> dict:
    """从勾选的一条或多条采购记录汇总型号，组装国内 3 版本采购合同数据。"""
    clean_ids = [str(x).strip() for x in (buy_ids or []) if str(x).strip()]
    mode = normalize_doc_mode(po_variant, "PO_STANDARD")
    if not mode.startswith("PO_"):
        mode = "PO_STANDARD"
    today = datetime.now().strftime("%Y-%m-%d")

    if not clean_ids:
        return build_empty_payload(mode, "KRW")

    placeholders = ",".join(["?"] * len(clean_ids))
    with get_db_connection() as conn:
        rows = conn.execute(
            f"""
            SELECT b.*,
                   v.vendor_name, v.short_name, v.credit_code, v.contact_name AS v_contact,
                   v.phone AS v_phone, v.address AS v_address, v.qq AS v_qq, v.wechat AS v_wechat,
                   v.email AS v_email, v.payment_terms AS v_payment_terms,
                   v.tax_rate AS v_tax_rate, v.invoice_type AS v_invoice_type,
                   off.quoted_brand AS off_brand, off.date_code AS off_dc, off.delivery_date AS off_lt
            FROM uni_buy b
            LEFT JOIN uni_vendor v ON b.vendor_id = v.vendor_id
            LEFT JOIN uni_order ord ON b.order_id = ord.order_id
            LEFT JOIN uni_offer off ON ord.offer_id = off.offer_id
            WHERE b.buy_id IN ({placeholders})
            """,
            clean_ids,
        ).fetchall()

    row_map = {dict(r)["buy_id"]: dict(r) for r in rows}
    ordered_rows = [row_map[bid] for bid in clean_ids if bid in row_map]

    if not ordered_rows:
        return build_empty_payload(mode, "KRW")

    vendor_ids = []
    vendor_names = []
    has_empty_vendor = False
    for r in ordered_rows:
        vid = str(r.get("vendor_id") or "").strip()
        if not vid:
            has_empty_vendor = True
        elif vid not in vendor_ids:
            vendor_ids.append(vid)
            vname = (r.get("short_name") or r.get("vendor_name") or vid).strip()
            vendor_names.append(vname)
    if len(vendor_ids) > 1 or (len(vendor_ids) >= 1 and has_empty_vendor):
        if has_empty_vendor:
            vendor_names.append("未选择供应商")
        raise ValueError(
            f"不同供应商的采购记录不能合并生成国内采购合同（检测到 {len(vendor_names)} 家供应商：{'、'.join(vendor_names)}），请只选择同一供应商的采购记录。"
        )
    warnings: list[str] = []
    if len(ordered_rows) > 1:
        warnings.append(f"已将选中的 {len(ordered_rows)} 条采购型号合并至同一份国内采购合同。")

    first = ordered_rows[0]
    v_phone = (first.get("v_phone") or "").strip()
    v_wechat = (first.get("v_wechat") or "").strip()
    phone_wechat = " / ".join(x for x in (v_phone, v_wechat) if x)
    v_qq = (first.get("v_qq") or "").strip()
    contact_summary = " | ".join(
        x for x in [
            f"QQ：{v_qq}" if v_qq else "",
            f"手机/微信：{phone_wechat}" if phone_wechat else "",
        ] if x
    ) or "业务QQ / 微信（详见下方签章栏）"

    vendor = {
        "vendor_id": (first.get("vendor_id") or "").strip(),
        "vendor_name": (first.get("vendor_name") or "").strip() or "（请填写供应商全称）",
        "short_name": (first.get("short_name") or "").strip(),
        "credit_code": (first.get("credit_code") or "").strip() or "（请填写统一社会信用代码）",
        "address": (first.get("v_address") or "").strip(),
        "qq": v_qq,
        "phone_wechat": phone_wechat,
        "contact_name": (first.get("v_contact") or "").strip(),
        "contact_summary": contact_summary,
    }

    po_items = []
    for r in ordered_rows:
        po_items.append(
            {
                "buy_id": r.get("buy_id") or "",
                "part_no": (r.get("buy_mpn") or "").strip(),
                "brand": (r.get("buy_brand") or r.get("off_brand") or "").strip(),
                "dc": (r.get("off_dc") or "").strip() or "25+",
                "qty": _to_int(r.get("buy_qty") or 0),
                "lead_time": (r.get("off_lt") or "").strip() or "1-3 工作日",
                "unit_price": round(_to_float(r.get("buy_price_rmb")), 4),
                "remark": (r.get("remark") or "").strip(),
            }
        )

    entity_name = vendor["short_name"] or vendor["vendor_name"]
    contract_no = _next_po_contract_no(mode, entity_name, clean_ids[0], today)

    return {
        "source": "buy",
        "source_ids": clean_ids,
        "mode": mode,
        "currency": "KRW",
        "krw_per_usd": get_krw_per_usd(),
        "doc_no": contract_no,
        "coc_no": f"#COC-{contract_no}",
        "date": today,
        "customer_po_no": "-",
        "shipping_fee_krw": 0,
        "shipping_fee_usd": 0,
        "entity_name": entity_name,
        "warnings": warnings,
        "manager_ids": [],
        "buyer": None,
        "vendor": vendor,
        "items": [],
        "po_items": po_items,
        "prefs": load_studio_prefs(),
    }


def _get_asset_data_uri(filename: str) -> Optional[str]:
    if filename in _ASSET_DATA_URI_CACHE:
        return _ASSET_DATA_URI_CACHE[filename]
    safe = os.path.basename(filename)
    full = os.path.join(STATIC_IMG_DIR, safe)
    if not os.path.isfile(full):
        return None
    ext = os.path.splitext(safe)[1].lower().lstrip(".")
    mime = "image/png" if ext == "png" else f"image/{ext or 'png'}"
    with open(full, "rb") as f:
        b64 = base64.b64encode(f.read()).decode("ascii")
    uri = f"data:{mime};base64,{b64}"
    _ASSET_DATA_URI_CACHE[filename] = uri
    return uri


def _inline_studio_assets(html_content: str, inline_js: bool = False) -> str:
    """将 HTML 中的 /static/css/doc_studio.css、可选 JS 及 /static/images/doc_studio/*.png 内联，确保无头浏览器零网络请求秒出 PDF。"""
    css_path = os.path.join(BASE_DIR, "static", "css", "doc_studio.css")
    if os.path.isfile(css_path):
        with open(css_path, "r", encoding="utf-8") as f:
            css_text = f.read()
        html_content = re.sub(
            r"""<link\b[^>]*href\s*=\s*["'](?:https?://[^"']+)?/static/css/doc_studio\.css(?:\?[^"']*)?["'][^>]*>""",
            lambda _: f"<style>\n{css_text}\n</style>",
            html_content,
            flags=re.IGNORECASE,
        )

    if inline_js:
        js_path = os.path.join(BASE_DIR, "static", "js", "doc_studio.js")
        if os.path.isfile(js_path):
            with open(js_path, "r", encoding="utf-8") as f:
                js_text = f.read()
            html_content = re.sub(
                r"""<script\b[^>]*src\s*=\s*["'](?:https?://[^"']+)?/static/js/doc_studio\.js(?:\?[^"']*)?["'][^>]*>\s*</script>""",
                lambda _: f"<script>\n{js_text}\n</script>",
                html_content,
                flags=re.IGNORECASE,
            )

    def _repl(match: re.Match) -> str:
        prefix, fname = match.group(1), match.group(2)
        uri = _get_asset_data_uri(fname)
        return f"{prefix}{uri}" if uri else match.group(0)

    return re.sub(
        r"""(src\s*=\s*["'])(?:https?://[^"']+)?/static/images/doc_studio/([^"'?]+)(?:\?[^"']*)?""",
        _repl,
        html_content,
    )


def _next_po_contract_no(mode: str, entity_name: str, buy_id: str, date_str: str = "") -> str:
    """生成带版本编码与防重递增序号的国内采购合同号：PO-{S|N|R}-{YYYYMMDD}{NN}-{buy_id}。"""
    norm_mode = normalize_doc_mode(mode, "PO_STANDARD")
    code = PO_MODE_CODES.get(norm_mode, "N")
    date_compact = re.sub(r"[^0-9]", "", str(date_str or ""))[:8]
    if len(date_compact) != 8:
        date_compact = datetime.now().strftime("%Y%m%d")
    safe_entity = sanitize_filename(entity_name, "Unknown")
    safe_buy = sanitize_filename(buy_id, "00001")
    out_dir = os.path.join(AUTO_ARCHIVE_ROOT, "采购合同", safe_entity, date_compact)

    for seq in range(1, 1000):
        candidate = f"PO-{code}-{date_compact}{seq:02d}-{safe_buy}"
        if not os.path.exists(os.path.join(out_dir, f"{candidate}.pdf")):
            return candidate
    return f"PO-{code}-{date_compact}{datetime.now().strftime('%H%M%S')}-{safe_buy}"


def _ensure_unique_po_doc_no(out_dir: str, mode: str, doc_no: str, date_compact: str) -> str:
    """确保国内采购合同号符合 PO-{S|N|R}-{YYYYMMDD}{NN}[-{tail}]，且同文件夹已存在时自动递增序号。"""
    code = PO_MODE_CODES.get(mode, "N")
    safe_no = sanitize_filename(doc_no, "")

    # 1) PO-S-2026123001-c00003（带尾缀）
    m_full = re.match(r"^PO-([SNR])-(\d{8})(\d{2,})-(.+)$", safe_no, flags=re.IGNORECASE)
    if m_full:
        dt = m_full.group(2)
        width = max(2, len(m_full.group(3)))
        start_seq = max(1, int(m_full.group(3)))
        tail = m_full.group(4)
        for seq in range(start_seq, 1000):
            cand = f"PO-{code}-{dt}{seq:0{width}d}-{tail}"
            if not os.path.exists(os.path.join(out_dir, f"{cand}.pdf")):
                return cand
        return f"PO-{code}-{dt}{datetime.now().strftime('%H%M%S')}-{tail}"

    # 2) PO-S-2026123001（无尾缀，如空白工作台直接切 PO）
    m_short = re.match(r"^PO-([SNR])-(\d{8})(\d{2,})$", safe_no, flags=re.IGNORECASE)
    if m_short:
        dt = m_short.group(2)
        width = max(2, len(m_short.group(3)))
        start_seq = max(1, int(m_short.group(3)))
        for seq in range(start_seq, 1000):
            cand = f"PO-{code}-{dt}{seq:0{width}d}"
            if not os.path.exists(os.path.join(out_dir, f"{cand}.pdf")):
                return cand
        return f"PO-{code}-{dt}{datetime.now().strftime('%H%M%S')}"

    # 3) PO-20261230-c00003（旧格式自动补齐 S/N/R 与序号）
    m_legacy = re.match(r"^PO-(\d{8})(\d{2,})?-(.+)$", safe_no, flags=re.IGNORECASE)
    if m_legacy:
        dt = m_legacy.group(1)
        start_seq = max(1, int(m_legacy.group(2))) if m_legacy.group(2) else 1
        tail = m_legacy.group(3)
        for seq in range(start_seq, 1000):
            cand = f"PO-{code}-{dt}{seq:02d}-{tail}"
            if not os.path.exists(os.path.join(out_dir, f"{cand}.pdf")):
                return cand
        return f"PO-{code}-{dt}{datetime.now().strftime('%H%M%S')}-{tail}"

    # 4) 其他自定义合同号（如 MY-PO 或 MY-PO-02 -> MY-PO-03，避免重复拼接 -02-02）
    base_no = safe_no or f"PO-{code}-{date_compact}01"
    if not os.path.exists(os.path.join(out_dir, f"{base_no}.pdf")):
        return base_no
    m_tail_seq = re.match(r"^(.+?)[-_](\d{2,})$", base_no)
    if m_tail_seq:
        stem, seq_str = m_tail_seq.group(1), m_tail_seq.group(2)
        width = max(2, len(seq_str))
        for seq in range(int(seq_str) + 1, 1000):
            cand = f"{stem}-{seq:0{width}d}"
            if not os.path.exists(os.path.join(out_dir, f"{cand}.pdf")):
                return cand
    for seq in range(2, 1000):
        cand = f"{base_no}-{seq:02d}"
        if not os.path.exists(os.path.join(out_dir, f"{cand}.pdf")):
            return cand
    return f"{base_no}-{datetime.now().strftime('%H%M%S')}"


def _ensure_unique_std_doc_filename(
    out_dir: str,
    mode: str,
    safe_no: str,
    currency: str = "KRW",
    qt_lang: str = "KR",
) -> tuple[str, str]:
    """统一全大写命名 + 3位导出递增序号（001/002...），不篡改文档内原单据编号：
    - PI : PROFORMA INVOICE_{PI编号}_{001}_{K|U}.pdf
    - CI : COMMERCIAL INVOICE_{CI编号}_{001}_{K|U}.pdf
    - QT : QUOTATION_{QT编号}_{001}_{KR|JP|EN}_{K|U|J}.pdf
    - COC: {CERTIFICATE NO.}_{001}.pdf（文件名去除前导 #，全大写）
    返回 (file_name, clean_upper_no)。
    """
    clean_no = sanitize_filename(str(safe_no or "").lstrip("#").strip().upper(), _default_doc_no("UNI"))
    curr_code = _currency_code(currency)
    lang_code = _normalize_qt_lang(qt_lang, "Korea")

    def _build_name(seq_str: str) -> str:
        if mode == "PI":
            return f"PROFORMA INVOICE_{clean_no}_{seq_str}_{curr_code}.pdf"
        if mode == "CI":
            return f"COMMERCIAL INVOICE_{clean_no}_{seq_str}_{curr_code}.pdf"
        if mode == "QT":
            return f"QUOTATION_{clean_no}_{seq_str}_{lang_code}_{curr_code}.pdf"
        return f"{clean_no}_{seq_str}.pdf"

    for seq in range(1, 1000):
        cand_name = _build_name(f"{seq:03d}")
        if not os.path.exists(os.path.join(out_dir, cand_name)):
            return cand_name, clean_no

    fallback_seq = datetime.now().strftime("%H%M%S")
    return _build_name(fallback_seq), clean_no


def resolve_archive_path_with_no(
    doc_mode: str,
    entity_name: str,
    doc_no: str,
    date_str: str = "",
    currency: str = "KRW",
    qt_lang: str = "KR",
) -> tuple[str, str, str]:
    """统一返回 (目标目录, 唯一文件名, 规范化后的最终单据编号)。
    - PI / CI / COC / QT：全大写文件名，末尾 3 位导出序号（001/002...）防重递增；
    - PO_*：保持 PO-{S|N|R}-{YYYYMMDD}{2位序号}-{采购ID}.pdf 防重递增。
    """
    mode = normalize_doc_mode(doc_mode, "PI")
    safe_entity = sanitize_filename(entity_name, "Unknown")
    date_compact = _compact_date(date_str)

    if mode.startswith("PO_"):
        safe_no = sanitize_filename(doc_no, _default_doc_no("UNI"))
        out_dir = os.path.join(AUTO_ARCHIVE_ROOT, "采购合同", safe_entity, date_compact)
        unique_no = _ensure_unique_po_doc_no(out_dir, mode, safe_no, date_compact)
        return out_dir, f"{unique_no}.pdf", unique_no

    if mode == "COC":
        default_no = _default_coc_no(None, date_compact, 1)
    elif mode == "QT":
        default_no = _default_qt_no(None, date_compact, 1)
    else:
        default_no = _default_doc_no("UNI", None, date_compact, 1)
    raw_no = str(doc_no or "").lstrip("#").strip().upper()
    safe_no = sanitize_filename(raw_no, default_no)
    out_dir = os.path.join(AUTO_ARCHIVE_ROOT, safe_entity, date_compact)
    file_name, final_no = _ensure_unique_std_doc_filename(out_dir, mode, safe_no, currency=currency, qt_lang=qt_lang)
    return out_dir, file_name, final_no


def resolve_archive_path(
    doc_mode: str,
    entity_name: str,
    doc_no: str,
    date_str: str = "",
    currency: str = "KRW",
) -> tuple[str, str]:
    """返回 (目标目录, 唯一文件名)——PI / CI / COC / PO 全部同目录防重递增。"""
    out_dir, file_name, _ = resolve_archive_path_with_no(
        doc_mode, entity_name, doc_no, date_str, currency=currency
    )
    return out_dir, file_name


def _launch_headless_browser(playwright):
    """优先使用本机已安装的 Edge/Chrome 或 Playwright Chromium，免去额外下载 headless-shell。"""
    launch_args = ["--disable-gpu", "--no-sandbox", "--disable-dev-shm-usage"]
    candidates = [
        {"channel": "msedge"},
        {"channel": "chrome"},
    ]
    for exe in (
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ):
        if os.path.isfile(exe):
            candidates.append({"executable_path": exe})
    candidates.append({})

    last_err = None
    for opts in candidates:
        try:
            return playwright.chromium.launch(headless=True, args=launch_args, **opts)
        except Exception as e:
            last_err = e
            continue
    raise RuntimeError(f"无法启动无头浏览器渲染 PDF: {last_err}")


def render_html_to_pdf_bytes(html_content: str, wait_ready_flag: bool = False) -> bytes:
    """使用 Playwright Chromium/Edge 无头渲染严格 A4 矢量/高清 PDF，渲染完立刻关闭浏览器不留内存占用。"""
    from playwright.sync_api import sync_playwright

    prepared_html = _inline_studio_assets(html_content, inline_js=wait_ready_flag)

    with sync_playwright() as p:
        browser = _launch_headless_browser(p)
        try:
            context = browser.new_context(viewport={"width": 1240, "height": 1754})
            page = context.new_page()
            # 拦截外网字体/汇率请求，确保本地离线秒出 PDF
            page.route(
                "http*://**",
                lambda route: route.abort() if not route.request.url.startswith(("http://127.0.0.1", "http://localhost")) else route.continue_(),
            )
            page.set_content(prepared_html, wait_until="load")
            if wait_ready_flag:
                try:
                    page.wait_for_function("window.__STUDIO_READY__ === true", timeout=5000)
                except Exception:
                    pass
            page.emulate_media(media="print")
            pdf_bytes = page.pdf(
                format="A4",
                print_background=True,
                prefer_css_page_size=True,
                margin={"top": "0mm", "right": "0mm", "bottom": "0mm", "left": "0mm"},
            )
            return pdf_bytes
        finally:
            browser.close()


def _save_pdf_safely(out_dir: str, file_name: str, pdf_bytes: bytes) -> tuple[str, str]:
    os.makedirs(out_dir, exist_ok=True)
    target = os.path.join(out_dir, file_name)
    try:
        with open(target, "wb") as f:
            f.write(pdf_bytes)
        return target, file_name
    except PermissionError:
        stem, ext = os.path.splitext(file_name)
        alt_name = f"{stem}_{datetime.now().strftime('%H%M%S')}{ext}"
        alt_path = os.path.join(out_dir, alt_name)
        with open(alt_path, "wb") as f:
            f.write(pdf_bytes)
        return alt_path, alt_name


def _sync_doc_no_in_html(html_content: str, mode: str, final_doc_no: str) -> str:
    """当因同目录已存在而自动递增单号时，同步更新待渲染 PDF HTML 中的单据编号，确保内外一致。"""
    if not final_doc_no:
        return html_content

    def _replace_span(src: str, elem_id: str, new_val: str) -> str:
        return re.sub(
            rf'(<span[^>]*\bid=["\']{re.escape(elem_id)}["\'][^>]*>).*?(</span>)',
            lambda m: f"{m.group(1)}{new_val}{m.group(2)}",
            src,
            count=1,
            flags=re.IGNORECASE | re.DOTALL,
        )

    if mode.startswith("PO_"):
        return _replace_span(html_content, "po-no", final_doc_no)
    if mode == "COC":
        return _replace_span(html_content, "coc-no", final_doc_no)
    if mode == "CI":
        return _replace_span(html_content, "ci-no", final_doc_no)
    if mode == "QT":
        return _replace_span(html_content, "qt-no", final_doc_no)
    return _replace_span(html_content, "pi-no", final_doc_no)


def export_studio_html_to_pdf(
    html_content: str,
    doc_mode: str,
    entity_name: str,
    doc_no: str,
    date_str: str = "",
    attach_manager_ids: Optional[list[str]] = None,
    currency: str = "KRW",
    qt_lang: str = "KR",
) -> dict[str, Any]:
    """将工作台最终编辑后的 HTML 渲染为 A4 PDF 并自动归档，可选同时挂载为客户订单附件。"""
    mode = normalize_doc_mode(doc_mode, "PI")
    out_dir, file_name, final_doc_no = resolve_archive_path_with_no(
        mode, entity_name, doc_no, date_str, currency=currency, qt_lang=qt_lang
    )

    # 若编号因规范化（如转大写、PO 递增）发生变化，同步更新 PDF 正文中的单据编号保持内外一致
    render_html = html_content
    if final_doc_no and final_doc_no != str(doc_no or "").strip():
        render_html = _sync_doc_no_in_html(render_html, mode, final_doc_no)

    pdf_bytes = render_html_to_pdf_bytes(render_html, wait_ready_flag=False)
    saved_path, final_name = _save_pdf_safely(out_dir, file_name, pdf_bytes)

    attached_count = 0
    if attach_manager_ids:
        from Sills.db_order_manager import add_attachment

        upload_root = os.path.join(BASE_DIR, "uploads", "order_attachments")
        os.makedirs(upload_root, exist_ok=True)
        att_type = mode if mode in ("PI", "CI", "COC") else "采购合同"
        for mid in attach_manager_ids:
            mid_str = str(mid).strip()
            if not mid_str:
                continue
            dst_dir = os.path.join(upload_root, mid_str)
            os.makedirs(dst_dir, exist_ok=True)
            dst_name = f"{datetime.now().strftime('%Y%m%d%H%M%S')}_{final_name}"
            dst_path = os.path.join(dst_dir, dst_name)
            shutil.copy2(saved_path, dst_path)
            rel_path = f"uploads/order_attachments/{mid_str}/{dst_name}"
            ok, _ = add_attachment(mid_str, rel_path, att_type, final_name)
            if ok:
                attached_count += 1

    return {
        "success": True,
        "doc_mode": mode,
        "doc_no": final_doc_no,
        "pdf_path": saved_path,
        "output_dir": out_dir,
        "file_name": final_name,
        "size_bytes": len(pdf_bytes),
        "attached_count": attached_count,
        "pdf_bytes": pdf_bytes,
    }


def generate_studio_pdf_headless(
    source: str,
    ids: list[str],
    doc_mode: str = "PI",
    currency: Optional[str] = None,
    attach_to_order: bool = False,
) -> dict[str, Any]:
    """无头直接生成尊享版 PDF（供 MCP / AI CEO 自动化调用），复用同一套 templates/doc_studio.html 渲染逻辑。"""
    mode = normalize_doc_mode(doc_mode, "PI")
    if source == "order_manager":
        payload = build_doc_payload_from_managers(ids, doc_type=mode, currency=currency)
    elif source == "buy":
        payload = build_po_payload_from_buys(ids, po_variant=mode)
    else:
        payload = build_doc_payload_from_offers(ids, doc_type=mode, currency=currency)

    target_no = (payload.get("coc_no") or _default_coc_no(None, payload.get("date") or "", 1)) if mode == "COC" else (payload.get("doc_no") or _default_doc_no("UNI"))
    out_dir, file_name, final_doc_no = resolve_archive_path_with_no(
        mode,
        payload.get("entity_name") or "Unknown",
        target_no,
        payload.get("date") or "",
        currency=payload.get("currency") or "KRW",
    )
    if mode == "COC":
        payload["coc_no"] = final_doc_no
    else:
        payload["doc_no"] = final_doc_no

    tpl_path = os.path.join(BASE_DIR, "templates", "doc_studio.html")
    with open(tpl_path, "r", encoding="utf-8") as f:
        tpl_html = f.read()

    payload_json = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    rendered = tpl_html.replace("{{ initial_payload_json | safe }}", payload_json)
    rendered = rendered.replace("{{ page_title }}", f"Unicorn Document Studio — {DOC_MODE_DISPLAY.get(mode, mode)}")

    pdf_bytes = render_html_to_pdf_bytes(rendered, wait_ready_flag=True)
    saved_path, final_name = _save_pdf_safely(out_dir, file_name, pdf_bytes)

    attached_count = 0
    if attach_to_order and payload.get("manager_ids"):
        from Sills.db_order_manager import add_attachment

        upload_root = os.path.join(BASE_DIR, "uploads", "order_attachments")
        att_type = mode if mode in ("PI", "CI", "COC") else "采购合同"
        for mid in payload["manager_ids"]:
            dst_dir = os.path.join(upload_root, str(mid))
            os.makedirs(dst_dir, exist_ok=True)
            dst_name = f"{datetime.now().strftime('%Y%m%d%H%M%S')}_{final_name}"
            dst_path = os.path.join(dst_dir, dst_name)
            shutil.copy2(saved_path, dst_path)
            rel_path = f"uploads/order_attachments/{mid}/{dst_name}"
            ok, _ = add_attachment(str(mid), rel_path, att_type, final_name)
            if ok:
                attached_count += 1

    return {
        "success": True,
        "doc_mode": mode,
        "currency": payload.get("currency"),
        "entity_name": payload.get("entity_name"),
        "doc_no": payload.get("doc_no"),
        "item_count": len(payload.get("po_items") if mode.startswith("PO_") else payload.get("items")),
        "pdf_path": saved_path,
        "output_dir": out_dir,
        "file_name": final_name,
        "size_bytes": len(pdf_bytes),
        "attached_count": attached_count,
    }
