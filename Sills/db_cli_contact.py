"""
客户联系人 / 客户邮箱库数据操作模块（uni_cli_contact）
- 独立于冷开发线索池 uni_contact，专注沉淀正式客户（uni_cli）的真实对接人
- 数据库层 + 业务层双重保证：每家客户公司（cli_id）只能有唯一一个 PI 收件人（is_pi_recipient = 1）
- 支持一键从 uni_mail（收件箱/已发送的 from/to/cc）智能扫描提取客户邮箱并按企业域名/同线程归属
- 支持多变量模板动态替换（{公司名}/{公司全称}/{姓名}/{英文名}/{称呼}/{职位}/{部门}/{邮箱}）及空值兜底
"""

from __future__ import annotations

import email.utils
import os
import re
from datetime import datetime
from typing import Any, Optional

from Sills.base import get_db_connection

# 常见公共邮箱域名：不用于“按域名强归属客户公司”，避免把不同公司的 gmail/naver 混到一起
PUBLIC_EMAIL_DOMAINS = {
    "gmail.com", "googlemail.com", "naver.com", "daum.net", "hanmail.net", "nate.com",
    "kakao.com", "yahoo.com", "yahoo.co.kr", "yahoo.co.jp", "hotmail.com", "outlook.com",
    "live.com", "msn.com", "icloud.com", "me.com", "qq.com", "163.com", "126.com",
    "sina.com", "sohu.com", "foxmail.com", "aliyun.com", "yeah.net", "139.com",
    "189.cn", "empas.com", "korea.com", "dreamwiz.com", "paran.com", "chol.com",
    "protonmail.com", "proton.me", "aol.com", "zoho.com",
}

# 系统退信/自动通知前缀过滤
NO_REPLY_LOCAL_PARTS = {
    "noreply", "no-reply", "no_reply", "donotreply", "do-not-reply", "mailer-daemon",
    "postmaster", "bounce", "bounces", "daemon", "root", "auto-reply", "autoreply",
    "notifications", "notification", "system", "webmaster",
}

_EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}")
_TABLE_INITIALIZED = False


def ensure_cli_contact_table() -> None:
    """幂等确保 uni_cli_contact 表及唯一 PI 收件人部分索引已创建。"""
    global _TABLE_INITIALIZED
    if _TABLE_INITIALIZED:
        return
    with get_db_connection() as conn:
        is_pg = hasattr(conn, "_pool") or "psycopg" in type(conn).__module__ or getattr(conn, "is_postgres", False)
        # 兼容项目 PgConnectionWrapper（使用 PostgreSQL 或 SQLite）
        try:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS uni_cli_contact (
                    id SERIAL PRIMARY KEY,
                    cli_id TEXT NOT NULL REFERENCES uni_cli(cli_id) ON DELETE CASCADE,
                    email TEXT NOT NULL UNIQUE,
                    contact_name TEXT DEFAULT '',
                    name_en TEXT DEFAULT '',
                    salutation TEXT DEFAULT '',
                    salutation_short TEXT DEFAULT '',
                    position TEXT DEFAULT '',
                    department TEXT DEFAULT '',
                    phone TEXT DEFAULT '',
                    role_tag TEXT DEFAULT '',
                    lang TEXT DEFAULT 'KR',
                    is_key INTEGER DEFAULT 0 CHECK (is_key IN (0, 1)),
                    is_primary INTEGER DEFAULT 0 CHECK (is_primary IN (0, 1)),
                    is_pi_recipient INTEGER DEFAULT 0 CHECK (is_pi_recipient IN (0, 1)),
                    mail_opt_in INTEGER DEFAULT 1 CHECK (mail_opt_in IN (0, 1)),
                    status TEXT DEFAULT 'active' CHECK (status IN ('active', 'inactive', 'bounced')),
                    source TEXT DEFAULT 'manual',
                    seen_in_roles TEXT DEFAULT '',
                    mail_count INTEGER DEFAULT 0,
                    last_mail_at TIMESTAMP,
                    last_sent_at TIMESTAMP,
                    send_count INTEGER DEFAULT 0,
                    remark TEXT DEFAULT '',
                    created_at TIMESTAMP DEFAULT NOW(),
                    updated_at TIMESTAMP DEFAULT NOW()
                )
                """
            )
            conn.execute("ALTER TABLE uni_cli_contact ADD COLUMN IF NOT EXISTS salutation_short TEXT DEFAULT ''")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_cli_contact_cli_id ON uni_cli_contact(cli_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_cli_contact_filter ON uni_cli_contact(is_key, mail_opt_in, status, lang)")
            conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_cli_contact_unique_pi ON uni_cli_contact(cli_id) WHERE is_pi_recipient = 1")
            conn.commit()
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
            # SQLite 兜底 DDL（当以本地 SQLite 模式运行时）
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS uni_cli_contact (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    cli_id TEXT NOT NULL,
                    email TEXT NOT NULL UNIQUE,
                    contact_name TEXT DEFAULT '',
                    name_en TEXT DEFAULT '',
                    salutation TEXT DEFAULT '',
                    salutation_short TEXT DEFAULT '',
                    position TEXT DEFAULT '',
                    department TEXT DEFAULT '',
                    phone TEXT DEFAULT '',
                    role_tag TEXT DEFAULT '',
                    lang TEXT DEFAULT 'KR',
                    is_key INTEGER DEFAULT 0 CHECK (is_key IN (0, 1)),
                    is_primary INTEGER DEFAULT 0 CHECK (is_primary IN (0, 1)),
                    is_pi_recipient INTEGER DEFAULT 0 CHECK (is_pi_recipient IN (0, 1)),
                    mail_opt_in INTEGER DEFAULT 1 CHECK (mail_opt_in IN (0, 1)),
                    status TEXT DEFAULT 'active' CHECK (status IN ('active', 'inactive', 'bounced')),
                    source TEXT DEFAULT 'manual',
                    seen_in_roles TEXT DEFAULT '',
                    mail_count INTEGER DEFAULT 0,
                    last_mail_at DATETIME,
                    last_sent_at DATETIME,
                    send_count INTEGER DEFAULT 0,
                    remark TEXT DEFAULT '',
                    created_at DATETIME DEFAULT (datetime('now', 'localtime')),
                    updated_at DATETIME DEFAULT (datetime('now', 'localtime')),
                    FOREIGN KEY (cli_id) REFERENCES uni_cli(cli_id) ON DELETE CASCADE
                )
                """
            )
            try:
                cols = {r[1] for r in conn.execute("PRAGMA table_info(uni_cli_contact)").fetchall()}
                if "salutation_short" not in cols:
                    conn.execute("ALTER TABLE uni_cli_contact ADD COLUMN salutation_short TEXT DEFAULT ''")
            except Exception:
                pass
            conn.execute("CREATE INDEX IF NOT EXISTS idx_cli_contact_cli_id ON uni_cli_contact(cli_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_cli_contact_filter ON uni_cli_contact(is_key, mail_opt_in, status, lang)")
            conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_cli_contact_unique_pi ON uni_cli_contact(cli_id) WHERE is_pi_recipient = 1")
            conn.commit()
    _TABLE_INITIALIZED = True


def normalize_email(raw: Any) -> str:
    s = str(raw or "").strip().lower()
    if not s:
        return ""
    m = _EMAIL_RE.search(s)
    return m.group(0).lower() if m else ""


def extract_email_domain(email_addr: str) -> str:
    addr = normalize_email(email_addr)
    if "@" not in addr:
        return ""
    return addr.split("@", 1)[1].strip().lower()


def infer_lang_from_region(region: Optional[str]) -> str:
    r = str(region or "").strip().lower()
    if not r or "韩" in r or "korea" in r or r == "kr":
        return "KR"
    if any(k in r for k in ("中", "china", "香港", "hong kong", "台湾", "taiwan", "新加坡", "cn", "hk", "tw")):
        return "ZH"
    if "日" in r or "japan" in r or r == "jp":
        return "JP"
    return "EN"


def _parse_addr_pairs(raw: Optional[str]) -> list[tuple[str, str]]:
    """解析邮件头地址列表，返回 [(display_name, email_lower), ...]。"""
    text = str(raw or "").strip()
    if not text:
        return []
    pairs: list[tuple[str, str]] = []
    seen = set()
    # 先用标准库 getaddresses 解析 "Name <a@b.com>, c@d.com"
    try:
        for disp, addr in email.utils.getaddresses([text]):
            norm = normalize_email(addr)
            if not norm or norm in seen:
                continue
            seen.add(norm)
            clean_name = re.sub(r'["\'\r\n<>]+', "", str(disp or "")).strip()
            if clean_name.lower() == norm:
                clean_name = ""
            pairs.append((clean_name, norm))
    except Exception:
        pass
    # 兜底正则补漏（分号/中文逗号分隔场景）
    for m in _EMAIL_RE.findall(text):
        norm = m.lower()
        if norm not in seen:
            seen.add(norm)
            pairs.append(("", norm))
    return pairs


def _split_display_name(disp: str) -> tuple[str, str]:
    """将邮件显示名粗分为 (contact_name, name_en)。"""
    s = str(disp or "").strip()
    if not s:
        return "", ""
    # 纯 ASCII 拉丁字母（常见英文名）同时填 name_en 与 contact_name
    if re.fullmatch(r"[A-Za-z0-9 .,'_\-]+", s):
        return s, s
    return s, ""


def _serialize_row(r: Any) -> dict[str, Any]:
    d = dict(r)
    for k in ("last_mail_at", "last_sent_at", "created_at", "updated_at"):
        v = d.get(k)
        if v is not None and not isinstance(v, str):
            d[k] = v.strftime("%Y-%m-%d %H:%M:%S")
    return d


def resolve_default_salutation(country_or_region: Any = "", lang: Any = "") -> str:
    """按国家/区域返回默认专属称呼/简称：中国 -> 负责人，日本 -> 担当者様，韩国 -> 담당자님，其余 -> Project Manager。"""
    raw = str(country_or_region or "").strip().lower()
    if raw:
        if any(k in raw for k in ("中", "china", "香港", "hong kong", "hongkong", "台湾", "taiwan", "澳門", "澳门", "macau")) or raw in ("cn", "hk", "tw", "mo", "prc"):
            return "负责人"
        if any(k in raw for k in ("韩", "korea", "한국")) or raw in ("kr", "ko", "rok"):
            return "담당자님"
        if any(k in raw for k in ("日", "japan", "일본")) or raw in ("jp", "ja", "jpn"):
            return "担当者様"
        return "Project Manager"
    lg = str(lang or "").strip().upper()
    if lg in ("ZH", "CN"):
        return "负责人"
    if lg in ("KR", "KO"):
        return "담당자님"
    if lg in ("JP", "JA"):
        return "担当者様"
    return "Project Manager"


def render_contact_template(text: str, contact: dict[str, Any], cli_info: Optional[dict[str, Any]] = None) -> str:
    """多变量模板动态替换，带空值智能兜底（绝不残留裸占位符或尴尬空称呼）。
    支持占位符：
      {公司名} / @#、{公司全称}、{姓名}、{英文名}、{称呼} / %#、{职位}、{部门}、{邮箱}
    """
    src = str(text or "")
    if not src:
        return ""
    cli = cli_info or {}
    cli_name = str(contact.get("cli_name") or cli.get("cli_name") or "").strip()
    cli_full = str(contact.get("cli_full_name") or cli.get("cli_full_name") or cli_name).strip()
    contact_name = str(contact.get("contact_name") or "").strip()
    name_en = str(contact.get("name_en") or "").strip()
    salutation = str(contact.get("salutation") or "").strip()
    salutation_short = str(contact.get("salutation_short") or "").strip()
    position = str(contact.get("position") or "").strip()
    department = str(contact.get("department") or "").strip()
    email_addr = str(contact.get("email") or "").strip()
    region_val = str(contact.get("region") or contact.get("country") or cli.get("region") or "").strip()
    lang = str(contact.get("lang") or "").strip().upper()

    if not salutation:
        salutation = resolve_default_salutation(region_val, lang)
    if not salutation_short:
        salutation_short = salutation

    display_name = contact_name or name_en or (cli_name or "")
    display_en = name_en or contact_name or (cli_full or cli_name or "")

    replacements = {
        "{公司名}": cli_name or cli_full,
        "@#": cli_name or cli_full,
        "{公司全称}": cli_full or cli_name,
        "{姓名}": display_name,
        "{英文名}": display_en,
        "{称呼}": salutation,
        "{简称}": salutation_short,
        "%#": salutation_short,
        "{职位}": position,
        "{部门}": department,
        "{邮箱}": email_addr,
    }
    out = src
    for k, v in replacements.items():
        if k in out:
            out = out.replace(k, v)
    return out


def get_pi_recipient_for_cli(cli_id: Optional[str]) -> Optional[dict[str, Any]]:
    """获取某家客户公司唯一的 PI 收件人（仅返回有效且 is_pi_recipient = 1 的记录）。"""
    cid = str(cli_id or "").strip()
    if not cid:
        return None
    ensure_cli_contact_table()
    with get_db_connection() as conn:
        row = conn.execute(
            """
            SELECT cc.*, c.cli_name, c.cli_full_name, c.cli_name_en, c.region, c.credit_level
            FROM uni_cli_contact cc
            JOIN uni_cli c ON cc.cli_id = c.cli_id
            WHERE cc.cli_id = ? AND cc.is_pi_recipient = 1 AND cc.status = 'active'
            LIMIT 1
            """,
            (cid,),
        ).fetchone()
    return _serialize_row(row) if row else None


def get_cli_contacts_for_offer_dropdown(cli_id: Optional[str]) -> list[dict[str, Any]]:
    """询价记录按所属客户筛选可用联系人，重要联系人优先（重点 -> PI收件人 -> 往来邮件数 -> ID）。"""
    cid = str(cli_id or "").strip()
    if not cid:
        return []
    ensure_cli_contact_table()
    with get_db_connection() as conn:
        rows = conn.execute(
            """
            SELECT id, cli_id, email,
                   COALESCE(contact_name, '') AS contact_name,
                   COALESCE(name_en, '') AS name_en,
                   COALESCE(salutation_short, '') AS salutation_short,
                   COALESCE(position, '') AS position,
                   COALESCE(is_key, 0) AS is_key,
                   COALESCE(is_pi_recipient, 0) AS is_pi_recipient,
                   COALESCE(mail_count, 0) AS mail_count
            FROM uni_cli_contact
            WHERE cli_id = ? AND COALESCE(status, 'active') = 'active'
            ORDER BY COALESCE(is_key, 0) DESC,
                     COALESCE(is_pi_recipient, 0) DESC,
                     COALESCE(mail_count, 0) DESC,
                     id ASC
            """,
            (cid,),
        ).fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        d = _serialize_row(r)
        d["display_name"] = (
            (d.get("salutation_short") or "").strip()
            or (d.get("contact_name") or "").strip()
            or (d.get("name_en") or "").strip()
            or ""
        )
        out.append(d)
    return out


def get_cli_contact_summary_map() -> dict[str, dict[str, Any]]:
    """汇总每家客户公司的联系人数量、重点人数及唯一 PI 收件人，供客户表 /cli 展示快捷徽标。"""
    ensure_cli_contact_table()
    summary: dict[str, dict[str, Any]] = {}
    with get_db_connection() as conn:
        rows = conn.execute(
            """
            SELECT cli_id,
                   COUNT(*) AS total_count,
                   SUM(CASE WHEN is_key = 1 AND status = 'active' THEN 1 ELSE 0 END) AS key_count
            FROM uni_cli_contact
            GROUP BY cli_id
            """
        ).fetchall()
        for r in rows:
            cid = str(r["cli_id"] or "")
            summary[cid] = {
                "total": int(r["total_count"] or 0),
                "key_count": int(r["key_count"] or 0),
                "pi_name": "",
                "pi_email": "",
            }
        pi_rows = conn.execute(
            """
            SELECT cli_id, contact_name, name_en, email
            FROM uni_cli_contact
            WHERE is_pi_recipient = 1
            """
        ).fetchall()
        for r in pi_rows:
            cid = str(r["cli_id"] or "")
            entry = summary.setdefault(cid, {"total": 0, "key_count": 0, "pi_name": "", "pi_email": ""})
            entry["pi_name"] = (r["name_en"] or r["contact_name"] or "").strip()
            entry["pi_email"] = (r["email"] or "").strip()
    return summary


def list_cli_contacts(
    cli_id: str = "",
    region: str = "",
    credit_level: str = "",
    search_kw: str = "",
    is_key: str = "",
    is_pi: str = "",
    lang: str = "",
    role_tag: str = "",
    mail_opt_in: str = "",
    status: str = "",
    page: int = 1,
    page_size: int = 50,
) -> tuple[list[dict[str, Any]], int, dict[str, int]]:
    ensure_cli_contact_table()
    where = ["1=1"]
    params: list[Any] = []

    if cli_id:
        where.append("cc.cli_id = ?")
        params.append(cli_id.strip())
    if region and region.strip():
        where.append("LOWER(TRIM(REPLACE(COALESCE(c.region, ''), ?, ''))) = ?")
        params.extend(["\t", region.strip().lower()])
    if credit_level and credit_level.strip():
        where.append("UPPER(TRIM(REPLACE(COALESCE(c.credit_level, ''), ?, ''))) = ?")
        params.extend(["\t", credit_level.strip().upper()])
    if search_kw:
        kw = f"%{search_kw.strip().lower()}%"
        where.append(
            """(
                CAST(cc.id AS TEXT) LIKE ?
                OR LOWER(COALESCE(cc.email, '')) LIKE ?
                OR LOWER(COALESCE(cc.contact_name, '')) LIKE ?
                OR LOWER(COALESCE(cc.name_en, '')) LIKE ?
                OR LOWER(COALESCE(cc.salutation, '')) LIKE ?
                OR LOWER(COALESCE(cc.salutation_short, '')) LIKE ?
                OR LOWER(COALESCE(cc.position, '')) LIKE ?
                OR LOWER(COALESCE(cc.department, '')) LIKE ?
                OR LOWER(COALESCE(cc.role_tag, '')) LIKE ?
                OR LOWER(COALESCE(c.cli_name, '')) LIKE ?
                OR LOWER(COALESCE(c.cli_full_name, '')) LIKE ?
                OR LOWER(COALESCE(c.cli_name_en, '')) LIKE ?
                OR LOWER(COALESCE(c.region, '')) LIKE ?
            )"""
        )
        params.extend([kw] * 13)
    if str(is_key) in ("0", "1"):
        where.append("cc.is_key = ?")
        params.append(int(is_key))
    if str(is_pi) in ("0", "1"):
        where.append("cc.is_pi_recipient = ?")
        params.append(int(is_pi))
    if lang:
        where.append("UPPER(COALESCE(cc.lang, '')) = ?")
        params.append(lang.strip().upper())
    if role_tag:
        where.append("LOWER(COALESCE(cc.role_tag, '')) LIKE ?")
        params.append(f"%{role_tag.strip().lower()}%")
    if str(mail_opt_in) in ("0", "1"):
        where.append("cc.mail_opt_in = ?")
        params.append(int(mail_opt_in))
    if status:
        where.append("cc.status = ?")
        params.append(status.strip())

    where_sql = " AND ".join(where)
    offset = max(0, (max(1, int(page)) - 1) * max(1, int(page_size)))

    with get_db_connection() as conn:
        total = int(
            conn.execute(
                f"SELECT COUNT(*) AS cnt FROM uni_cli_contact cc JOIN uni_cli c ON cc.cli_id = c.cli_id WHERE {where_sql}",
                params,
            ).fetchone()["cnt"]
            or 0
        )
        rows = conn.execute(
            f"""
            SELECT cc.*, c.cli_name, c.cli_full_name, c.cli_name_en, c.region, c.credit_level
            FROM uni_cli_contact cc
            JOIN uni_cli c ON cc.cli_id = c.cli_id
            WHERE {where_sql}
            ORDER BY cc.is_pi_recipient DESC, cc.is_key DESC, cc.mail_count DESC, cc.updated_at DESC, cc.id DESC
            LIMIT ? OFFSET ?
            """,
            params + [int(page_size), offset],
        ).fetchall()

        stat_row = conn.execute(
            """
            SELECT COUNT(*) AS total_all,
                   SUM(CASE WHEN is_key = 1 AND status = 'active' THEN 1 ELSE 0 END) AS key_all,
                   SUM(CASE WHEN is_pi_recipient = 1 THEN 1 ELSE 0 END) AS pi_all,
                   SUM(CASE WHEN mail_opt_in = 1 AND status = 'active' THEN 1 ELSE 0 END) AS sendable_all
            FROM uni_cli_contact
            """
        ).fetchone()

    stats = {
        "total_all": int(stat_row["total_all"] or 0),
        "key_all": int(stat_row["key_all"] or 0),
        "pi_all": int(stat_row["pi_all"] or 0),
        "sendable_all": int(stat_row["sendable_all"] or 0),
    }
    return [_serialize_row(r) for r in rows], total, stats


def get_cli_contact_by_id(contact_id: int) -> Optional[dict[str, Any]]:
    ensure_cli_contact_table()
    with get_db_connection() as conn:
        row = conn.execute(
            """
            SELECT cc.*, c.cli_name, c.cli_full_name, c.cli_name_en, c.region, c.credit_level
            FROM uni_cli_contact cc
            JOIN uni_cli c ON cc.cli_id = c.cli_id
            WHERE cc.id = ?
            """,
            (int(contact_id),),
        ).fetchone()
    return _serialize_row(row) if row else None


def get_cli_contacts_by_ids(contact_ids: list[int]) -> list[dict[str, Any]]:
    ensure_cli_contact_table()
    clean_ids = [int(x) for x in (contact_ids or []) if str(x).strip().isdigit()]
    if not clean_ids:
        return []
    placeholders = ",".join(["?"] * len(clean_ids))
    with get_db_connection() as conn:
        rows = conn.execute(
            f"""
            SELECT cc.*, c.cli_name, c.cli_full_name, c.cli_name_en, c.region, c.credit_level
            FROM uni_cli_contact cc
            JOIN uni_cli c ON cc.cli_id = c.cli_id
            WHERE cc.id IN ({placeholders})
            """,
            clean_ids,
        ).fetchall()
    row_map = {int(r["id"]): _serialize_row(r) for r in rows}
    return [row_map[i] for i in clean_ids if i in row_map]


def _find_existing_pi_recipient(conn, cli_id: str, exclude_id: Optional[int] = None) -> Optional[dict[str, Any]]:
    if exclude_id is not None:
        row = conn.execute(
            "SELECT id, contact_name, name_en, email FROM uni_cli_contact WHERE cli_id = ? AND is_pi_recipient = 1 AND id != ?",
            (cli_id, int(exclude_id)),
        ).fetchone()
    else:
        row = conn.execute(
            "SELECT id, contact_name, name_en, email FROM uni_cli_contact WHERE cli_id = ? AND is_pi_recipient = 1",
            (cli_id,),
        ).fetchone()
    return dict(row) if row else None


def add_cli_contact(data: dict[str, Any], replace_pi: bool = False) -> tuple[bool, Any]:
    ensure_cli_contact_table()
    cli_id = str(data.get("cli_id") or "").strip()
    email_addr = normalize_email(data.get("email"))
    if not cli_id:
        return False, "请选择所属客户公司"
    if not email_addr:
        return False, "请输入有效的邮箱地址"

    is_pi = 1 if int(data.get("is_pi_recipient") or 0) == 1 else 0
    is_key = 1 if int(data.get("is_key") or 0) == 1 else 0
    is_primary = 1 if int(data.get("is_primary") or 0) == 1 else 0
    mail_opt_in = 0 if str(data.get("mail_opt_in", "1")) in ("0", "false", "False") else 1
    status = str(data.get("status") or "active").strip()
    if status not in ("active", "inactive", "bounced"):
        status = "active"

    with get_db_connection() as conn:
        cli_row = conn.execute("SELECT cli_id, region FROM uni_cli WHERE cli_id = ?", (cli_id,)).fetchone()
        if not cli_row:
            return False, f"客户编号 {cli_id} 不存在"

        dup = conn.execute("SELECT id, cli_id FROM uni_cli_contact WHERE LOWER(email) = ?", (email_addr,)).fetchone()
        if dup:
            return False, f"邮箱 {email_addr} 已存在（归属客户 {dup['cli_id']}），请直接编辑该记录"

        if is_pi == 1:
            existing_pi = _find_existing_pi_recipient(conn, cli_id)
            if existing_pi:
                if not replace_pi:
                    label = existing_pi.get("name_en") or existing_pi.get("contact_name") or existing_pi.get("email")
                    return False, {
                        "code": "PI_EXISTS",
                        "existing": existing_pi,
                        "message": f"该客户公司已有唯一 PI 收件人「{label} ({existing_pi.get('email')})」，每家公司只能有 1 位 PI 收件人。是否替换为当前联系人？",
                    }
                conn.execute(
                    "UPDATE uni_cli_contact SET is_pi_recipient = 0, updated_at = CURRENT_TIMESTAMP WHERE cli_id = ? AND is_pi_recipient = 1",
                    (cli_id,),
                )

        lang = str(data.get("lang") or "").strip().upper() or infer_lang_from_region(cli_row["region"])
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        conn.execute(
            """
            INSERT INTO uni_cli_contact (
                cli_id, email, contact_name, name_en, salutation, salutation_short, position, department, phone,
                role_tag, lang, is_key, is_primary, is_pi_recipient, mail_opt_in, status,
                source, seen_in_roles, mail_count, last_mail_at, remark, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                cli_id,
                email_addr,
                str(data.get("contact_name") or "").strip(),
                str(data.get("name_en") or "").strip(),
                str(data.get("salutation") or "").strip(),
                str(data.get("salutation_short") or "").strip(),
                str(data.get("position") or "").strip(),
                str(data.get("department") or "").strip(),
                str(data.get("phone") or "").strip(),
                str(data.get("role_tag") or "").strip(),
                lang,
                is_key,
                is_primary,
                is_pi,
                mail_opt_in,
                status,
                str(data.get("source") or "manual").strip(),
                str(data.get("seen_in_roles") or "").strip(),
                int(data.get("mail_count") or 0),
                data.get("last_mail_at") or None,
                str(data.get("remark") or "").strip(),
                now_str,
                now_str,
            ),
        )
        conn.commit()
        new_row = conn.execute("SELECT id FROM uni_cli_contact WHERE LOWER(email) = ?", (email_addr,)).fetchone()
    try:
        refresh_cli_contact_mail_stats([email_addr])
    except Exception:
        pass
    return True, {"id": int(new_row["id"]) if new_row else 0, "email": email_addr}


def update_cli_contact(contact_id: int, data: dict[str, Any], replace_pi: bool = False) -> tuple[bool, Any]:
    ensure_cli_contact_table()
    with get_db_connection() as conn:
        cur = conn.execute("SELECT * FROM uni_cli_contact WHERE id = ?", (int(contact_id),)).fetchone()
        if not cur:
            return False, "联系人记录不存在"
        cur_d = dict(cur)

        new_cli_id = str(data.get("cli_id") or cur_d["cli_id"]).strip()
        new_email = normalize_email(data.get("email") if "email" in data else cur_d["email"])
        if not new_email:
            return False, "请输入有效的邮箱地址"

        dup = conn.execute(
            "SELECT id, cli_id FROM uni_cli_contact WHERE LOWER(email) = ? AND id != ?",
            (new_email, int(contact_id)),
        ).fetchone()
        if dup:
            return False, f"邮箱 {new_email} 已被其他联系人使用（归属客户 {dup['cli_id']}）"

        new_is_pi = cur_d["is_pi_recipient"]
        if "is_pi_recipient" in data:
            new_is_pi = 1 if int(data.get("is_pi_recipient") or 0) == 1 else 0

        if new_is_pi == 1:
            existing_pi = _find_existing_pi_recipient(conn, new_cli_id, exclude_id=int(contact_id))
            if existing_pi:
                if not replace_pi:
                    label = existing_pi.get("name_en") or existing_pi.get("contact_name") or existing_pi.get("email")
                    return False, {
                        "code": "PI_EXISTS",
                        "existing": existing_pi,
                        "message": f"该客户公司已有唯一 PI 收件人「{label} ({existing_pi.get('email')})」，每家公司只能有 1 位 PI 收件人。是否替换为当前联系人？",
                    }
                conn.execute(
                    "UPDATE uni_cli_contact SET is_pi_recipient = 0, updated_at = CURRENT_TIMESTAMP WHERE cli_id = ? AND is_pi_recipient = 1 AND id != ?",
                    (new_cli_id, int(contact_id)),
                )

        allowed_text = ("contact_name", "name_en", "salutation", "salutation_short", "position", "department", "phone", "role_tag", "lang", "remark", "status")
        fields: dict[str, Any] = {
            "cli_id": new_cli_id,
            "email": new_email,
            "is_pi_recipient": new_is_pi,
            "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
        for k in allowed_text:
            if k in data:
                val = str(data.get(k) or "").strip()
                if k == "lang":
                    val = val.upper() or "KR"
                if k == "status" and val not in ("active", "inactive", "bounced"):
                    val = "active"
                fields[k] = val
        for k in ("is_key", "is_primary", "mail_opt_in"):
            if k in data:
                fields[k] = 1 if int(data.get(k) or 0) == 1 else 0

        set_clause = ", ".join(f"{k} = ?" for k in fields.keys())
        conn.execute(
            f"UPDATE uni_cli_contact SET {set_clause} WHERE id = ?",
            list(fields.values()) + [int(contact_id)],
        )
        conn.commit()
    return True, "更新成功"


def set_cli_pi_recipient(contact_id: int, enabled: bool = True, replace_pi: bool = False) -> tuple[bool, Any]:
    return update_cli_contact(contact_id, {"is_pi_recipient": 1 if enabled else 0}, replace_pi=replace_pi)


def delete_cli_contact(contact_id: int) -> tuple[bool, str]:
    ensure_cli_contact_table()
    with get_db_connection() as conn:
        conn.execute("DELETE FROM uni_cli_contact WHERE id = ?", (int(contact_id),))
        conn.commit()
    return True, "已删除"


def batch_update_cli_contacts(contact_ids: list[int], action: str) -> tuple[bool, str]:
    ensure_cli_contact_table()
    clean_ids = [int(x) for x in (contact_ids or []) if str(x).strip().isdigit()]
    if not clean_ids:
        return False, "请先勾选联系人"
    placeholders = ",".join(["?"] * len(clean_ids))
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with get_db_connection() as conn:
        if action == "mark_key":
            conn.execute(f"UPDATE uni_cli_contact SET is_key = 1, updated_at = ? WHERE id IN ({placeholders})", [now_str] + clean_ids)
        elif action == "unmark_key":
            conn.execute(f"UPDATE uni_cli_contact SET is_key = 0, updated_at = ? WHERE id IN ({placeholders})", [now_str] + clean_ids)
        elif action == "opt_in":
            conn.execute(f"UPDATE uni_cli_contact SET mail_opt_in = 1, updated_at = ? WHERE id IN ({placeholders})", [now_str] + clean_ids)
        elif action == "opt_out":
            conn.execute(f"UPDATE uni_cli_contact SET mail_opt_in = 0, updated_at = ? WHERE id IN ({placeholders})", [now_str] + clean_ids)
        elif action == "delete":
            conn.execute(f"DELETE FROM uni_cli_contact WHERE id IN ({placeholders})", clean_ids)
        else:
            return False, "不支持的批量操作"
        conn.commit()
    return True, f"已批量处理 {len(clean_ids)} 条联系人"


def mark_cli_contacts_sent(emails: list[str]) -> None:
    """记录重点发信后的最近发送时间与累计发送次数。"""
    clean = [normalize_email(e) for e in (emails or []) if normalize_email(e)]
    if not clean:
        return
    ensure_cli_contact_table()
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    placeholders = ",".join(["?"] * len(clean))
    with get_db_connection() as conn:
        conn.execute(
            f"UPDATE uni_cli_contact SET send_count = COALESCE(send_count, 0) + 1, last_sent_at = ?, updated_at = ? WHERE LOWER(email) IN ({placeholders})",
            [now_str, now_str] + clean,
        )
        conn.commit()


def sync_from_uni_cli() -> dict[str, int]:
    """将客户表 uni_cli 中现有的 email 与 send_mail 一键同步至 uni_cli_contact（幂等不覆盖已有数据）。"""
    ensure_cli_contact_table()
    added = 0
    skipped = 0
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    with get_db_connection() as conn:
        clients = conn.execute("SELECT cli_id, cli_name, contact_name, phone, region, email, send_mail FROM uni_cli").fetchall()
        existing_emails = {
            str(r["email"] or "").strip().lower()
            for r in conn.execute("SELECT email FROM uni_cli_contact").fetchall()
        }
        clis_with_pi = {
            str(r["cli_id"] or "")
            for r in conn.execute("SELECT cli_id FROM uni_cli_contact WHERE is_pi_recipient = 1").fetchall()
        }

        for c in clients:
            cid = str(c["cli_id"] or "").strip()
            if not cid:
                continue
            lang = infer_lang_from_region(c["region"])
            c_name, c_name_en = _split_display_name(c["contact_name"] or "")
            phone = str(c["phone"] or "").strip()

            primary_pairs = _parse_addr_pairs(c["email"])
            cc_pairs = _parse_addr_pairs(c["send_mail"])

            for idx, (disp, addr) in enumerate(primary_pairs):
                if addr in existing_emails:
                    skipped += 1
                    continue
                is_first = idx == 0
                should_pi = 1 if (is_first and cid not in clis_with_pi) else 0
                dn, dn_en = _split_display_name(disp) if disp else (c_name, c_name_en)
                conn.execute(
                    """
                    INSERT INTO uni_cli_contact (
                        cli_id, email, contact_name, name_en, phone, lang,
                        is_key, is_primary, is_pi_recipient, mail_opt_in, status, source, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 'active', 'cli_sync', ?, ?)
                    """,
                    (cid, addr, dn, dn_en, phone if is_first else "", lang, 1 if is_first else 0, 1 if is_first else 0, should_pi, now_str, now_str),
                )
                existing_emails.add(addr)
                if should_pi:
                    clis_with_pi.add(cid)
                added += 1

            for disp, addr in cc_pairs:
                if addr in existing_emails:
                    skipped += 1
                    continue
                dn, dn_en = _split_display_name(disp)
                conn.execute(
                    """
                    INSERT INTO uni_cli_contact (
                        cli_id, email, contact_name, name_en, lang,
                        is_key, is_primary, is_pi_recipient, mail_opt_in, status, source, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, 0, 0, 0, 1, 'active', 'cli_sync', ?, ?)
                    """,
                    (cid, addr, dn, dn_en, lang, now_str, now_str),
                )
                existing_emails.add(addr)
                added += 1

        conn.commit()
    try:
        refresh_cli_contact_mail_stats()
    except Exception:
        pass
    return {"added": added, "skipped": skipped}


def refresh_cli_contact_mail_stats(target_emails: Optional[list[str]] = None) -> int:
    """精确统计 uni_mail（按邮件去重，同一封邮件同时出现在 TO/CC 只计 1 封）并回填至 uni_cli_contact。"""
    ensure_cli_contact_table()
    target_set = {normalize_email(e) for e in (target_emails or []) if normalize_email(e)} if target_emails else None

    with get_db_connection() as conn:
        if target_set is not None:
            if not target_set:
                return 0
            ph = ",".join(["?"] * len(target_set))
            contacts = conn.execute(
                f"SELECT id, email, contact_name, name_en FROM uni_cli_contact WHERE LOWER(email) IN ({ph})",
                list(target_set),
            ).fetchall()
        else:
            contacts = conn.execute("SELECT id, email, contact_name, name_en FROM uni_cli_contact").fetchall()

        if not contacts:
            return 0

        contact_map = {normalize_email(r["email"]): dict(r) for r in contacts if normalize_email(r["email"])}
        stats: dict[str, dict[str, Any]] = {
            em: {"count": 0, "roles": set(), "last_at": None, "disp": ""}
            for em in contact_map.keys()
        }

        mails = conn.execute(
            """
            SELECT from_addr, from_name, to_addr, cc_addr,
                   COALESCE(received_at, sent_at, created_at) AS mail_time
            FROM uni_mail
            WHERE COALESCE(is_deleted, 0) = 0
              AND COALESCE(is_draft, 0) = 0
              AND COALESCE(is_blacklisted, 0) = 0
            """
        ).fetchall()

        for m in mails:
            md = dict(m)
            mt = md.get("mail_time")
            mt_str = mt.strftime("%Y-%m-%d %H:%M:%S") if (mt is not None and not isinstance(mt, str)) else str(mt or "")
            from_pairs = _parse_addr_pairs(md.get("from_addr"))
            if from_pairs and md.get("from_name") and not from_pairs[0][0]:
                from_pairs[0] = (str(md["from_name"]).strip(), from_pairs[0][1])
            all_in_mail = (
                [("FROM", dn, em) for dn, em in from_pairs]
                + [("TO", dn, em) for dn, em in _parse_addr_pairs(md.get("to_addr"))]
                + [("CC", dn, em) for dn, em in _parse_addr_pairs(md.get("cc_addr"))]
            )
            counted_in_mail: set[str] = set()
            for role, dn, em in all_in_mail:
                st = stats.get(em)
                if st is None:
                    continue
                st["roles"].add(role)
                if dn and not st["disp"]:
                    st["disp"] = dn
                if em not in counted_in_mail:
                    counted_in_mail.add(em)
                    st["count"] += 1
                    if mt_str and (not st["last_at"] or mt_str > st["last_at"]):
                        st["last_at"] = mt_str

        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        updated = 0
        for em, c_row in contact_map.items():
            st = stats[em]
            roles_str = ",".join(r for r in ("FROM", "TO", "CC") if r in st["roles"])
            cn_cur = (c_row.get("contact_name") or "").strip()
            en_cur = (c_row.get("name_en") or "").strip()
            if st["disp"] and (not cn_cur or not en_cur):
                dn, dn_en = _split_display_name(st["disp"])
                if not cn_cur:
                    cn_cur = dn
                if not en_cur and dn_en:
                    en_cur = dn_en
            conn.execute(
                """
                UPDATE uni_cli_contact
                SET contact_name = ?, name_en = ?, seen_in_roles = ?, mail_count = ?, last_mail_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (cn_cur, en_cur, roles_str, st["count"], st["last_at"], now_str, int(c_row["id"])),
            )
            updated += 1
        conn.commit()
    return updated


def scan_inbox_for_cli_contacts(cli_id: str = "", include_sent: bool = True) -> dict[str, Any]:
    """扫描 uni_mail 中的收件人(to_addr)、发件人(from_addr)和抄送(cc_addr)，筛选出属于客户公司的邮箱线索。
    - 强匹配（domain_match）：邮箱企业域名命中某客户的邮箱域名（自动排除公共邮箱域名）
    - 线程关联（thread_match）：公共邮箱或新域名邮箱，出现在包含某客户已知邮箱的同一封邮件的收件人/CC中
    """
    ensure_cli_contact_table()
    target_cli = str(cli_id or "").strip()

    with get_db_connection() as conn:
        # 1) 收集排除列表：自己的邮箱账号 + 系统固定抄送邮箱 + 黑名单
        own_emails: set[str] = {"jinzheng519@163.com"}
        try:
            from Sills.email_sender import FIXED_CC_EMAIL
            em_cc = normalize_email(FIXED_CC_EMAIL)
            if em_cc:
                own_emails.add(em_cc)
        except Exception:
            pass
        for sql in ("SELECT username FROM mail_config", "SELECT email FROM uni_email_account"):
            try:
                for r in conn.execute(sql).fetchall():
                    for v in dict(r).values():
                        em = normalize_email(v)
                        if em:
                            own_emails.add(em)
            except Exception:
                try:
                    conn.rollback()
                except Exception:
                    pass
        own_domains = {extract_email_domain(e) for e in own_emails if extract_email_domain(e) not in PUBLIC_EMAIL_DOMAINS}

        blacklisted: set[str] = set()
        try:
            for r in conn.execute("SELECT email FROM mail_blacklist").fetchall():
                em = normalize_email(r["email"])
                if em:
                    blacklisted.add(em)
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass

        # 2) 构建客户公司 -> 已知邮箱 & 企业域名映射
        clients = conn.execute(
            "SELECT cli_id, cli_name, cli_full_name, region, email, send_mail, website FROM uni_cli"
        ).fetchall()
        cli_map: dict[str, dict[str, Any]] = {}
        known_email_to_cli: dict[str, str] = {}
        domain_to_clis: dict[str, list[str]] = {}

        for c in clients:
            cd = dict(c)
            cid = str(cd["cli_id"] or "").strip()
            cli_map[cid] = cd
            all_addrs = [a for _, a in _parse_addr_pairs(cd.get("email"))] + [a for _, a in _parse_addr_pairs(cd.get("send_mail"))]
            for a in all_addrs:
                known_email_to_cli[a] = cid
                dom = extract_email_domain(a)
                if dom and dom not in PUBLIC_EMAIL_DOMAINS and dom not in own_domains:
                    domain_to_clis.setdefault(dom, [])
                    if cid not in domain_to_clis[dom]:
                        domain_to_clis[dom].append(cid)
            # 也尝试从客户官网提取域名
            web = str(cd.get("website") or "").strip().lower()
            if web:
                m_web = re.search(r"(?:https?://)?(?:www\.)?([a-z0-9.\-]+\.[a-z]{2,})", web)
                if m_web:
                    wdom = m_web.group(1).lower()
                    if wdom not in PUBLIC_EMAIL_DOMAINS and wdom not in own_domains:
                        domain_to_clis.setdefault(wdom, [])
                        if cid not in domain_to_clis[wdom]:
                            domain_to_clis[wdom].append(cid)

        # 已有客户联系人映射
        existing_contacts: dict[str, dict[str, Any]] = {}
        for r in conn.execute("SELECT id, cli_id, email, contact_name, name_en, is_pi_recipient FROM uni_cli_contact").fetchall():
            rd = dict(r)
            em = normalize_email(rd["email"])
            if em:
                existing_contacts[em] = rd
                known_email_to_cli.setdefault(em, rd["cli_id"])
                dom = extract_email_domain(em)
                if dom and dom not in PUBLIC_EMAIL_DOMAINS and dom not in own_domains:
                    domain_to_clis.setdefault(dom, [])
                    if rd["cli_id"] not in domain_to_clis[dom]:
                        domain_to_clis[dom].append(rd["cli_id"])

        # 3) 扫描 uni_mail（收件箱 + 可选已发送；排除草稿、已删除、黑名单）
        sent_clause = "" if include_sent else "AND COALESCE(is_sent, 0) = 0"
        mails = conn.execute(
            f"""
            SELECT id, subject, from_addr, from_name, to_addr, cc_addr,
                   COALESCE(received_at, sent_at, created_at) AS mail_time, is_sent
            FROM uni_mail
            WHERE COALESCE(is_deleted, 0) = 0
              AND COALESCE(is_draft, 0) = 0
              AND COALESCE(is_blacklisted, 0) = 0
              {sent_clause}
            ORDER BY COALESCE(received_at, sent_at, created_at) DESC
            """
        ).fetchall()

    # 聚合候选人：email -> info
    candidates: dict[str, dict[str, Any]] = {}

    def _is_ignored(em: str) -> bool:
        if not em or em in own_emails or em in blacklisted:
            return True
        local = em.split("@", 1)[0]
        if local in NO_REPLY_LOCAL_PARTS or any(local.startswith(p) for p in ("noreply", "no-reply", "mailer-daemon")):
            return True
        dom = extract_email_domain(em)
        if dom in own_domains:
            return True
        return False

    for m in mails:
        md = dict(m)
        m_time = md.get("mail_time")
        m_time_str = m_time.strftime("%Y-%m-%d %H:%M:%S") if (m_time is not None and not isinstance(m_time, str)) else str(m_time or "")

        from_pairs = _parse_addr_pairs(md.get("from_addr"))
        if from_pairs and md.get("from_name") and not from_pairs[0][0]:
            from_pairs[0] = (str(md["from_name"]).strip(), from_pairs[0][1])
        to_pairs = _parse_addr_pairs(md.get("to_addr"))
        cc_pairs = _parse_addr_pairs(md.get("cc_addr"))

        all_in_mail = (
            [("FROM", dn, em) for dn, em in from_pairs]
            + [("TO", dn, em) for dn, em in to_pairs]
            + [("CC", dn, em) for dn, em in cc_pairs]
        )

        # 识别该封邮件命中的客户公司（通过已知邮箱或企业域名）
        mail_matched_clis: list[str] = []
        for _, _, em in all_in_mail:
            if _is_ignored(em):
                continue
            cid = known_email_to_cli.get(em)
            if not cid:
                dom = extract_email_domain(em)
                dom_clis = domain_to_clis.get(dom) or []
                if len(dom_clis) == 1:
                    cid = dom_clis[0]
            if cid and cid not in mail_matched_clis:
                mail_matched_clis.append(cid)

        if not mail_matched_clis:
            continue

        counted_in_mail: set[str] = set()
        for role, disp_name, em in all_in_mail:
            if _is_ignored(em):
                continue
            dom = extract_email_domain(em)
            direct_cid = known_email_to_cli.get(em)
            match_type = ""
            matched_cid = ""

            if direct_cid:
                matched_cid = direct_cid
                match_type = "known"
            elif dom in domain_to_clis and len(domain_to_clis[dom]) == 1:
                matched_cid = domain_to_clis[dom][0]
                match_type = "domain"
            elif len(mail_matched_clis) == 1:
                matched_cid = mail_matched_clis[0]
                match_type = "thread_cc"
            else:
                matched_cid = mail_matched_clis[0]
                match_type = "thread_multi"

            if target_cli and matched_cid != target_cli:
                continue

            entry = candidates.get(em)
            if not entry:
                cn, cn_en = _split_display_name(disp_name)
                c_obj = cli_map.get(matched_cid) or {}
                ex = existing_contacts.get(em)
                entry = {
                    "email": em,
                    "domain": dom,
                    "cli_id": matched_cid,
                    "cli_name": c_obj.get("cli_name") or matched_cid,
                    "lang": infer_lang_from_region(c_obj.get("region")),
                    "contact_name": (ex.get("contact_name") if ex else "") or cn,
                    "name_en": (ex.get("name_en") if ex else "") or cn_en,
                    "match_type": match_type,
                    "roles": set(),
                    "mail_count": 0,
                    "last_mail_at": m_time_str,
                    "sample_subject": str(md.get("subject") or "")[:80],
                    "already_saved": bool(ex),
                    "existing_id": int(ex["id"]) if ex else None,
                }
                candidates[em] = entry
            else:
                # 优先升级匹配精度（known > domain > thread_cc）
                rank = {"known": 3, "domain": 2, "thread_cc": 1, "thread_multi": 0}
                if rank.get(match_type, 0) > rank.get(entry["match_type"], 0):
                    entry["match_type"] = match_type
                    entry["cli_id"] = matched_cid
                    entry["cli_name"] = (cli_map.get(matched_cid) or {}).get("cli_name") or matched_cid
                if disp_name and not entry["contact_name"]:
                    cn, cn_en = _split_display_name(disp_name)
                    entry["contact_name"] = cn
                    if cn_en and not entry["name_en"]:
                        entry["name_en"] = cn_en
                if m_time_str and (not entry["last_mail_at"] or m_time_str > entry["last_mail_at"]):
                    entry["last_mail_at"] = m_time_str

            entry["roles"].add(role)
            if em not in counted_in_mail:
                counted_in_mail.add(em)
                entry["mail_count"] += 1

    # 整理输出（未入库的新邮箱排在最前面，再按往来次数降序）
    # 同时自动为已入库但缺失姓名或往来统计的联系人回填收件箱识别出的姓名、往来次数与出现角色（不覆盖已有姓名）
    result_list = []
    backfill_rows = []
    for entry in candidates.values():
        roles_sorted = [r for r in ("FROM", "TO", "CC") if r in entry["roles"]]
        entry["seen_in_roles"] = ",".join(roles_sorted)
        del entry["roles"]
        result_list.append(entry)
        if entry["already_saved"] and entry.get("existing_id"):
            backfill_rows.append(entry)

    if backfill_rows:
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with get_db_connection() as conn:
            for item in backfill_rows:
                ex = conn.execute(
                    "SELECT contact_name, name_en FROM uni_cli_contact WHERE id = ?",
                    (int(item["existing_id"]),),
                ).fetchone()
                if not ex:
                    continue
                cn_final = (ex["contact_name"] or "").strip() or (item.get("contact_name") or "").strip()
                en_final = (ex["name_en"] or "").strip() or (item.get("name_en") or "").strip()
                conn.execute(
                    """
                    UPDATE uni_cli_contact
                    SET contact_name = ?, name_en = ?, seen_in_roles = ?, mail_count = ?, last_mail_at = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        cn_final,
                        en_final,
                        item.get("seen_in_roles") or "",
                        int(item.get("mail_count") or 0),
                        item.get("last_mail_at") or None,
                        now_str,
                        int(item["existing_id"]),
                    ),
                )
            conn.commit()

    result_list.sort(key=lambda x: (1 if x["already_saved"] else 0, -x["mail_count"], x["cli_name"], x["email"]))
    new_count = sum(1 for x in result_list if not x["already_saved"])
    return {
        "total_scanned_mails": len(mails),
        "total_found": len(result_list),
        "new_count": new_count,
        "existing_count": len(result_list) - new_count,
        "items": result_list,
    }


def batch_import_scanned_contacts(items: list[dict[str, Any]]) -> dict[str, Any]:
    """将用户在收件箱扫描弹窗里勾选确认的客户邮箱批量入库（已存在的同步更新活跃度统计）。"""
    ensure_cli_contact_table()
    added = 0
    updated = 0
    errors: list[str] = []
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    with get_db_connection() as conn:
        for raw in (items or []):
            em = normalize_email(raw.get("email"))
            cid = str(raw.get("cli_id") or "").strip()
            if not em or not cid:
                continue
            cli_row = conn.execute("SELECT cli_id, region FROM uni_cli WHERE cli_id = ?", (cid,)).fetchone()
            if not cli_row:
                errors.append(f"{em}: 客户 {cid} 不存在")
                continue

            ex = conn.execute("SELECT id, contact_name, name_en FROM uni_cli_contact WHERE LOWER(email) = ?", (em,)).fetchone()
            roles = str(raw.get("seen_in_roles") or "").strip()
            m_cnt = int(raw.get("mail_count") or 0)
            last_m = raw.get("last_mail_at") or None
            if ex:
                # 同步刷新往来次数、角色与最近往来时间，不覆盖用户已手填的姓名/职位
                new_cn = str(raw.get("contact_name") or "").strip() if not (ex["contact_name"] or "").strip() else ex["contact_name"]
                new_en = str(raw.get("name_en") or "").strip() if not (ex["name_en"] or "").strip() else ex["name_en"]
                conn.execute(
                    """
                    UPDATE uni_cli_contact
                    SET contact_name = ?, name_en = ?, seen_in_roles = ?, mail_count = ?, last_mail_at = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (new_cn, new_en, roles, m_cnt, last_m, now_str, int(ex["id"])),
                )
                updated += 1
            else:
                src = "inbox_cc" if ("CC" in roles and "FROM" not in roles) else ("inbox_to" if ("TO" in roles and "FROM" not in roles) else "inbox_from")
                lang = str(raw.get("lang") or "").strip().upper() or infer_lang_from_region(cli_row["region"])
                is_key = 1 if int(raw.get("is_key") or 0) == 1 else 0
                conn.execute(
                    """
                    INSERT INTO uni_cli_contact (
                        cli_id, email, contact_name, name_en, salutation, position, department, role_tag,
                        lang, is_key, is_primary, is_pi_recipient, mail_opt_in, status,
                        source, seen_in_roles, mail_count, last_mail_at, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, 1, 'active', ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        cid,
                        em,
                        str(raw.get("contact_name") or "").strip(),
                        str(raw.get("name_en") or "").strip(),
                        str(raw.get("salutation") or "").strip(),
                        str(raw.get("position") or "").strip(),
                        str(raw.get("department") or "").strip(),
                        str(raw.get("role_tag") or "").strip(),
                        lang,
                        is_key,
                        src,
                        roles,
                        m_cnt,
                        last_m,
                        now_str,
                        now_str,
                    ),
                )
                added += 1
        conn.commit()
    return {"success": True, "added": added, "updated": updated, "errors": errors}


def export_all_cli_contacts_excel() -> bytes:
    """全量导出 uni_cli_contact 所有字段（含关联客户简称/全称/区域）为 Excel (.xlsx)。"""
    import io
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    ensure_cli_contact_table()
    with get_db_connection() as conn:
        rows = conn.execute(
            """
            SELECT cc.id, cc.cli_id, c.cli_name, c.cli_full_name, c.cli_name_en, c.region, c.credit_level,
                   cc.email, cc.contact_name, cc.name_en, cc.salutation, cc.salutation_short,
                   cc.position, cc.department, cc.phone, cc.role_tag, cc.lang,
                   cc.is_key, cc.is_primary, cc.is_pi_recipient, cc.mail_opt_in,
                   cc.status, cc.source, cc.seen_in_roles, cc.mail_count,
                   cc.last_mail_at, cc.last_sent_at, cc.send_count,
                   cc.remark, cc.created_at, cc.updated_at
            FROM uni_cli_contact cc
            LEFT JOIN uni_cli c ON cc.cli_id = c.cli_id
            ORDER BY cc.cli_id ASC, cc.is_pi_recipient DESC, cc.is_key DESC, cc.mail_count DESC, cc.id ASC
            """
        ).fetchall()

    columns = [
        ("id", "记录ID", 9),
        ("cli_id", "客户编号", 11),
        ("cli_name", "客户名称", 18),
        ("cli_full_name", "公司全名", 28),
        ("cli_name_en", "公司英文名", 28),
        ("region", "所属区域", 12),
        ("credit_level", "信用等级", 10),
        ("email", "邮箱地址", 30),
        ("contact_name", "姓名", 20),
        ("name_en", "英文名", 20),
        ("salutation", "专属称呼", 18),
        ("salutation_short", "专属简称", 16),
        ("position", "职位", 16),
        ("department", "部门", 16),
        ("phone", "电话", 18),
        ("role_tag", "业务角色标签", 16),
        ("lang", "邮件语种", 10),
        ("is_key", "重点联系人", 12),
        ("is_primary", "主联系人", 10),
        ("is_pi_recipient", "PI收件人(唯一)", 14),
        ("mail_opt_in", "允许发信", 10),
        ("status", "状态", 10),
        ("source", "数据来源", 13),
        ("seen_in_roles", "邮件出现角色", 15),
        ("mail_count", "往来邮件数", 12),
        ("last_mail_at", "最近邮件往来时间", 20),
        ("last_sent_at", "最近系统发送时间", 20),
        ("send_count", "系统发送次数", 13),
        ("remark", "备注", 28),
        ("created_at", "创建时间", 20),
        ("updated_at", "更新时间", 20),
    ]

    wb = Workbook()
    ws = wb.active
    ws.title = "客户联系人全量"

    header_fill = PatternFill(start_color="0F172A", end_color="0F172A", fill_type="solid")
    header_font = Font(name="Microsoft YaHei", size=10, bold=True, color="FFFFFF")
    body_font = Font(name="Microsoft YaHei", size=10)
    center_align = Alignment(horizontal="center", vertical="center")
    left_align = Alignment(horizontal="left", vertical="center")

    for col_idx, (_, title, width) in enumerate(columns, start=1):
        cell = ws.cell(row=1, column=col_idx, value=title)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = center_align
        ws.column_dimensions[cell.column_letter].width = width
    ws.row_dimensions[1].height = 24
    ws.freeze_panes = "A2"

    bool_fields = {"is_key", "is_primary", "is_pi_recipient", "mail_opt_in"}
    status_map = {"active": "有效", "inactive": "停用", "bounced": "退信"}

    for row_idx, r in enumerate(rows, start=2):
        d = _serialize_row(r)
        for col_idx, (key, _, _) in enumerate(columns, start=1):
            val = d.get(key)
            if key in bool_fields:
                val = "是" if int(val or 0) == 1 else "否"
            elif key == "status":
                val = status_map.get(str(val or ""), str(val or ""))
            elif val is None:
                val = ""
            c = ws.cell(row=row_idx, column=col_idx, value=val)
            c.font = body_font
            c.alignment = center_align if key in ("id", "cli_id", "credit_level", "lang", "mail_count", "send_count", "status") or key in bool_fields else left_align

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
