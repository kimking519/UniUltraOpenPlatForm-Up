"""客户本地 Markdown 档案文档管理与 AI 建档/增量维护服务（支持本地报价资料目录自动融合与批量生成）。

特点：
1. 档案统一存放在项目内部 `data/customer_profiles/{cli_id}_{安全客户名}.md`；
2. 幂等为 `uni_cli` 表新增 `profile_doc_path` 字段，保存文档绝对路径；
3. 四维信息融合：ERP 基础字段/联系人/报价/订单 + 近期往来邮件 + 本地资料目录（默认 `E:\\1_Business\\1_unicorn\\1_报价`）文件清单与样本内容 + 用户补充资料；
4. 支持后台批量异步生成（API 模型 3 并发提速 / CLI 模型串行，支持断点续跑与随时停止）；
5. 同步供 Web 客户表 (`/cli`) 与 MCP 工具 (`customer_profile_read` / `customer_profile_update`) 调用。
"""

from __future__ import annotations

import os
import re
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from Sills.ai_agent_config import call_active_ai_agent, list_ai_agents
from Sills.base import get_db_connection
from Sills.customer_web_research import (
    build_web_enrichment_prompts,
    research_customer_online,
    splice_web_sections_into_profile,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
PROFILES_DIR = PROJECT_ROOT / "data" / "customer_profiles"
DEFAULT_QUOTE_ARCHIVE_DIR = r"E:\1_Business\1_unicorn\1_报价"

_FREE_EMAIL_DOMAINS = {
    "gmail.com", "qq.com", "163.com", "126.com", "hotmail.com", "outlook.com",
    "yahoo.com", "naver.com", "daum.net", "hanmail.net", "icloud.com", "foxmail.com",
    "nate.com", "korea.com", "dreamwiz.com", "empas.com", "hanafos.com",
}
_GENERIC_COMPANY_TOKENS = {
    "co", "ltd", "inc", "corp", "company", "group", "electronics", "electronic",
    "technology", "tech", "solutions", "solution", "solusion", "global", "korea",
    "japan", "china", "trading", "semiconductor", "system", "systems", "components",
    "componets", "com", "net", "kr", "jp",
}
_REGION_DIR_RE = re.compile(r"^\d+[_ -]*(?:한국|日本|中国|德国|韩国|미국|美国|europe|other)", re.IGNORECASE)
_DATE_TOKEN_RE = re.compile(r"(202[0-9]{3,4})")
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_KEY_DOC_KW_RE = re.compile(
    r"(사업자|등록증|营业执照|통장|银行|nda|fedex|联邦|invoice|\bpi\b|\bci\b|proforma|계약|合同|견적완료|見積)",
    re.IGNORECASE,
)

# 批量任务内存状态（线程安全）
_BATCH_LOCK = threading.Lock()
_BATCH_STOP_EVENT = threading.Event()
_BATCH_STATE: Dict[str, Any] = {
    "running": False,
    "status": "idle",
    "source_dir": DEFAULT_QUOTE_ARCHIVE_DIR,
    "total": 0,
    "done": 0,
    "success_count": 0,
    "skipped_count": 0,
    "failed_count": 0,
    "matched_folder_count": 0,
    "web_researched_count": 0,
    "current_cli": "",
    "started_at": "",
    "finished_at": "",
    "message": "",
    "logs": [],
}


def ensure_cli_profile_column() -> None:
    """幂等确保 uni_cli 表存在 profile_doc_path 字段。"""
    try:
        with get_db_connection() as conn:
            conn.execute("ALTER TABLE uni_cli ADD COLUMN IF NOT EXISTS profile_doc_path TEXT DEFAULT ''")
            conn.commit()
    except Exception:
        try:
            with get_db_connection() as conn:
                conn.execute("ALTER TABLE uni_cli ADD COLUMN IF NOT EXISTS profile_doc_path TEXT DEFAULT ''")
                conn.commit()
        except Exception:
            try:
                with get_db_connection() as conn:
                    conn.execute("ALTER TABLE uni_cli ADD COLUMN profile_doc_path TEXT DEFAULT ''")
                    conn.commit()
            except Exception:
                pass


def _safe_filename(text: str) -> str:
    s = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", str(text or "").strip())
    s = re.sub(r"_+", "_", s).strip("._ ")
    return (s or "customer")[:40]


def _default_profile_path(cli_id: str, cli_name: str) -> Path:
    PROFILES_DIR.mkdir(parents=True, exist_ok=True)
    fname = f"{_safe_filename(cli_id)}_{_safe_filename(cli_name)}.md"
    return (PROFILES_DIR / fname).resolve()


def _strip_corp_markers(text: str) -> str:
    s = str(text or "").replace("\t", " ").strip()
    # 去掉目录开头的数字前缀如 1_ / 12_
    s = re.sub(r"^\d+\s*[_\-]+\s*", "", s)
    # 去掉常见公司法人标识
    s = re.sub(r"\(\s*주\s*\)|㈜|주식회사|株式会社|有限公司|Co\.?\s*,?\s*Ltd\.?|Inc\.?|Corp\.?", " ", s, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", s).strip()


def _compact_norm(text: str) -> str:
    s = _strip_corp_markers(text).lower()
    return re.sub(r"[^a-z0-9\u4e00-\u9fff\uac00-\ud7af\u3040-\u30ff]+", "", s)


def _extract_tokens(text: str) -> List[str]:
    s = _strip_corp_markers(text).lower()
    raw = re.split(r"[^a-z0-9\u4e00-\u9fff\uac00-\ud7af\u3040-\u30ff]+", s)
    tokens: List[str] = []
    for tok in raw:
        t = tok.strip()
        if not t or len(t) < 2:
            continue
        if t in _GENERIC_COMPANY_TOKENS:
            continue
        tokens.append(t)
    return tokens


def _extract_domain_prefix(cli: Dict[str, Any]) -> str:
    for field in ("domain", "email", "send_mail", "website"):
        val = str(cli.get(field) or "").strip().lower()
        if not val:
            continue
        if "@" in val:
            m = re.search(r"@([a-z0-9.-]+\.[a-z]{2,})", val)
            if m:
                dom = m.group(1)
                if dom not in _FREE_EMAIL_DOMAINS:
                    return dom.split(".")[0]
        elif field in ("domain", "website"):
            val = re.sub(r"^https?://", "", val).split("/")[0]
            val = re.sub(r"^www\.", "", val)
            if val and val not in _FREE_EMAIL_DOMAINS and "." in val:
                return val.split(".")[0]
    return ""


def _list_candidate_customer_folders(source_dir: str) -> List[Path]:
    base = Path(str(source_dir or DEFAULT_QUOTE_ARCHIVE_DIR).strip())
    if not base.exists() or not base.is_dir():
        return []
    candidates: List[Path] = []
    try:
        for entry in sorted(base.iterdir(), key=lambda x: x.name.lower()):
            if not entry.is_dir() or entry.name.startswith("_"):
                continue
            if _REGION_DIR_RE.match(entry.name):
                for sub in sorted(entry.iterdir(), key=lambda x: x.name.lower()):
                    if sub.is_dir() and not sub.name.startswith("_"):
                        candidates.append(sub)
            else:
                candidates.append(entry)
    except Exception:
        pass
    return candidates


def _score_folder_match(cli: Dict[str, Any], folder_name: str) -> int:
    f_raw_clean = _strip_corp_markers(folder_name).lower()
    f_compact = _compact_norm(folder_name)
    f_tokens = set(_extract_tokens(folder_name))
    # 也把英文和韩/日/中文拆分开形成边界词集合，方便 "daeyangcom 대양정보통신" 等混合目录名匹配
    if not f_compact:
        return 0

    best = 0
    cand_strings = [
        str(cli.get("cli_name") or "").strip(),
        str(cli.get("cli_full_name") or "").strip(),
        str(cli.get("cli_name_en") or "").strip(),
        _extract_domain_prefix(cli),
    ]
    for idx, cs in enumerate(cand_strings):
        if not cs:
            continue
        c_clean = _strip_corp_markers(cs).lower()
        c_compact = _compact_norm(cs)
        if not c_compact:
            continue
        # 权重：cli_name/cli_full_name/cli_name_en 高于域名前缀
        bonus = 10 if idx < 3 else 0

        # 1. 完全相等
        if c_compact == f_compact:
            best = max(best, 100 + bonus)
            continue

        # 2. 词边界 token 全等匹配（对 2~3 位短缩写如 A2/SDI/SPI/STC/SIT 必须走边界匹配，防误配）
        c_tokens = _extract_tokens(cs)
        if c_tokens:
            # 完整客户 token 出现在目录 token 集合里
            if c_compact in f_tokens:
                best = max(best, 90 + bonus)
                continue
            for tok in c_tokens:
                if tok in f_tokens:
                    # 英文 4+ 字符或韩/日/中 2+ 字符命中得分高
                    if len(tok) >= 4 or any(ord(ch) > 127 for ch in tok):
                        best = max(best, 84 + bonus)
                    elif len(tok) >= 2:
                        # 仅当短缩写是目录开头独立单词时才认（如 "SDI 에스디이노텍", "SIT Technology"）
                        first_tok = re.split(r"[^a-z0-9\u4e00-\u9fff\uac00-\ud7af\u3040-\u30ff]+", f_raw_clean)[0]
                        if tok == first_tok:
                            best = max(best, 80 + bonus)
                        else:
                            best = max(best, 55 + bonus)
                # 韩/日/中长词子串包含匹配（如 "미래테크" in "미래테크산업"）
                if len(tok) >= 4 and any(ord(ch) > 127 for ch in tok):
                    for ft in f_tokens:
                        if len(ft) >= 4 and (ft in tok or tok in ft):
                            best = max(best, 78 + bonus)
                            break

        # 3. 长度 >= 4 的紧凑子串包含匹配（兼容 "Taeju" <-> "taejusolusion"；域名前缀 idx==3 仅允许前缀匹配防词中误配）
        if len(c_compact) >= 4:
            if c_compact not in _GENERIC_COMPANY_TOKENS and f_compact not in _GENERIC_COMPANY_TOKENS:
                if idx < 3:
                    if c_compact in f_compact or (len(f_compact) >= 4 and f_compact in c_compact):
                        best = max(best, 72 + bonus)
                else:
                    if f_compact.startswith(c_compact):
                        best = max(best, 72 + bonus)
        elif len(c_compact) == 3 and c_compact.isascii() and f_compact.startswith(c_compact) and c_compact not in ("tec", "com", "new"):
            # 例如 "epl" 匹配 "eplelec"
            best = max(best, 70 + bonus)

        # 4. 针对 "fusion" vs "fusiontech", "samwoo" vs "samwoo..." 去除 tech 后再比
        c_core = re.sub(r"(?:tech|technology|electronics|electronic|elec|solution|solusion|corp|ltd|inc)$", "", c_compact)
        f_core = re.sub(r"(?:tech|technology|electronics|electronic|elec|solution|solusion|corp|ltd|inc)$", "", f_compact)
        if len(c_core) >= 4 and len(f_core) >= 4 and c_core == f_core:
            best = max(best, 86 + bonus)

    return best


def find_customer_local_folder(
    cli: Dict[str, Any],
    source_dir: str = DEFAULT_QUOTE_ARCHIVE_DIR,
    cached_folders: Optional[List[Path]] = None,
) -> Optional[Path]:
    """智能匹配客户在本地报价资料根目录下的专属文件夹。"""
    folders = cached_folders if cached_folders is not None else _list_candidate_customer_folders(source_dir)
    if not folders:
        return None
    best_score = 0
    best_folder: Optional[Path] = None
    for fp in folders:
        sc = _score_folder_match(cli, fp.name)
        if sc > best_score:
            best_score = sc
            best_folder = fp
    return best_folder if best_score >= 70 else None


def _read_txt_snippet(fp: Path, max_chars: int = 800) -> str:
    for enc in ("utf-8", "cp949", "euc-kr", "gbk", "latin-1"):
        try:
            txt = fp.read_text(encoding=enc).strip()
            if txt:
                return txt[:max_chars]
        except Exception:
            continue
    return ""


def _read_xlsx_snippet(fp: Path, max_rows: int = 20, max_cols: int = 8, max_chars: int = 700) -> str:
    try:
        import openpyxl
        wb = openpyxl.load_workbook(str(fp), read_only=True, data_only=True)
        ws = wb.active
        lines: List[str] = []
        used = 0
        for r_idx, row in enumerate(ws.iter_rows(max_row=max_rows, max_col=max_cols, values_only=True)):
            vals = [str(v).replace("\n", " ").strip()[:60] for v in row if v is not None and str(v).strip() != ""]
            if not vals:
                continue
            ln = " | ".join(vals)
            lines.append(ln)
            used += len(ln) + 1
            if used >= max_chars:
                break
        wb.close()
        return "\n".join(lines)[:max_chars]
    except Exception:
        return ""


def _read_docx_snippet(fp: Path, max_chars: int = 900) -> str:
    try:
        import docx  # type: ignore
        d = docx.Document(str(fp))
        parts = [p.text.strip() for p in d.paragraphs if p.text and p.text.strip()]
        return "\n".join(parts)[:max_chars]
    except Exception:
        return ""


def extract_local_folder_summary(folder: Path) -> str:
    """轻量扫描客户本地资料文件夹，提炼文件统计、关键资质/单据列表与最新报价样本内容。"""
    if not folder or not folder.exists():
        return ""
    all_files: List[Path] = []
    ext_counts: Dict[str, int] = {}
    date_tokens: List[str] = []
    shipping_files = 0
    key_docs: List[str] = []

    try:
        for p in folder.rglob("*"):
            if not p.is_file():
                continue
            all_files.append(p)
            ext = p.suffix.lower() or "(无后缀)"
            ext_counts[ext] = ext_counts.get(ext, 0) + 1
            rel = str(p.relative_to(folder))
            if "发货" in rel or "shipping" in rel.lower():
                shipping_files += 1
            for m in _DATE_TOKEN_RE.findall(rel):
                if "202001" <= m[:6] <= "202912":
                    date_tokens.append(m[:6])
            if _KEY_DOC_KW_RE.search(p.name) and len(key_docs) < 12:
                key_docs.append(rel)
    except Exception:
        pass

    if not all_files:
        return f"本地资料目录：{folder}（目录为空）"

    all_files.sort(key=lambda x: x.stat().st_mtime if x.exists() else 0, reverse=True)
    ext_str = "、".join(f"{k}:{v}" for k, v in sorted(ext_counts.items(), key=lambda kv: -kv[1])[:8])
    date_span = f"{min(date_tokens)} ~ {max(date_tokens)}" if date_tokens else "未识别"

    lines = [
        f"【本地客户资料目录】{folder}",
        f"- 总文件数：{len(all_files)}（{ext_str}）｜ 资料活跃月份：{date_span} ｜ 发货目录文件数：{shipping_files}",
    ]
    if key_docs:
        lines.append("- 关键资质/单据/合同文件：" + "；".join(key_docs[:12]))
    recent_names = [str(f.relative_to(folder)) for f in all_files[:10]]
    lines.append("- 最近修改的文件（Top 10）：" + "；".join(recent_names))

    # 抽取最新文本 / Excel / Docx 样本（严格控制总字符数，兼顾速度与信息密度）
    sample_blocks: List[str] = []
    txt_files = [f for f in all_files if f.suffix.lower() == ".txt"][:2]
    for tf in txt_files:
        sn = _read_txt_snippet(tf, max_chars=500)
        if sn:
            sample_blocks.append(f"[TXT 样本: {tf.name}]\n{sn}")

    xlsx_files = [f for f in all_files if f.suffix.lower() == ".xlsx" and not f.name.startswith("~$")][:2]
    for xf in xlsx_files:
        sn = _read_xlsx_snippet(xf, max_rows=20, max_cols=8, max_chars=650)
        if sn:
            sample_blocks.append(f"[Excel 样本: {xf.name}]\n{sn}")

    docx_files = [f for f in all_files if f.suffix.lower() == ".docx" and not f.name.startswith("~$")][:1]
    for df in docx_files:
        sn = _read_docx_snippet(df, max_chars=700)
        if sn:
            sample_blocks.append(f"[DOCX 样本: {df.name}]\n{sn}")

    if sample_blocks:
        joined = "\n\n".join(sample_blocks)[:2200]
        lines.append("\n【本地文档内容抽样】\n" + joined)

    return "\n".join(lines)


def _fetch_cli_context(cli_id: str) -> Optional[dict[str, Any]]:
    ensure_cli_profile_column()
    with get_db_connection() as conn:
        row = conn.execute("SELECT * FROM uni_cli WHERE cli_id = ?", (cli_id,)).fetchone()
        if not row:
            return None
        cli = dict(row)

        # 联系人
        contacts = []
        try:
            c_rows = conn.execute(
                "SELECT contact_name, position, email, phone, remark FROM uni_contact WHERE cli_id = ? LIMIT 15",
                (cli_id,),
            ).fetchall()
            contacts = [dict(r) for r in c_rows]
        except Exception:
            pass

        # 近期报价/询价（Top 15）
        offers = []
        try:
            o_rows = conn.execute(
                """
                SELECT offer_id, offer_date, quoted_mpn, quoted_brand, quoted_qty,
                       offer_price_rmb, price_kwr, status, remark
                FROM uni_offer
                WHERE cli_id = ?
                ORDER BY created_at DESC
                LIMIT 15
                """,
                (cli_id,),
            ).fetchall()
            offers = [dict(r) for r in o_rows]
        except Exception:
            pass

        # 近期订单（Top 10）
        orders = []
        try:
            ord_rows = conn.execute(
                """
                SELECT order_no, order_date, total_amount, paid_amount, status, remark
                FROM uni_order
                WHERE cli_id = ?
                ORDER BY created_at DESC
                LIMIT 10
                """,
                (cli_id,),
            ).fetchall()
            orders = [dict(r) for r in ord_rows]
        except Exception:
            pass

        # 近期往来邮件（Top 10，Python 截断去 HTML 标签，兼容 SQLite/PG）
        mails = []
        try:
            m_rows = conn.execute(
                """
                SELECT id, subject, from_addr, to_addr, is_sent,
                       COALESCE(received_at, sent_at, created_at) AS dt, content
                FROM uni_mail
                WHERE cli_id = ? AND is_deleted = 0
                ORDER BY id DESC
                LIMIT 10
                """,
                (cli_id,),
            ).fetchall()
            for mr in m_rows:
                d = dict(mr)
                raw_c = _HTML_TAG_RE.sub(" ", str(d.pop("content", "") or ""))
                d["snippet"] = re.sub(r"\s+", " ", raw_c).strip()[:180]
                mails.append(d)
        except Exception:
            pass

    return {
        "cli": cli,
        "contacts": contacts,
        "offers": offers,
        "orders": orders,
        "mails": mails,
    }


def get_customer_profile(cli_id: str) -> dict[str, Any]:
    """读取指定客户的本地 Markdown 档案信息与全文内容。"""
    ensure_cli_profile_column()
    ctx = _fetch_cli_context(cli_id)
    if not ctx:
        return {"success": False, "message": f"未找到客户 {cli_id}"}
    cli = ctx["cli"]
    doc_path_str = str(cli.get("profile_doc_path") or "").strip()
    doc_path = Path(doc_path_str) if doc_path_str else _default_profile_path(cli_id, cli.get("cli_name") or cli_id)
    exists = bool(doc_path_str and doc_path.exists() and doc_path.is_file())
    content = ""
    updated_at = ""
    if exists:
        try:
            content = doc_path.read_text(encoding="utf-8", errors="replace")
            updated_at = datetime.fromtimestamp(doc_path.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S")
        except Exception:
            pass
    matched = find_customer_local_folder(cli, DEFAULT_QUOTE_ARCHIVE_DIR)
    return {
        "success": True,
        "cli_id": cli_id,
        "cli_name": cli.get("cli_name") or "",
        "profile_doc_path": str(doc_path) if exists else doc_path_str,
        "suggested_path": str(_default_profile_path(cli_id, cli.get("cli_name") or cli_id)),
        "matched_folder": str(matched) if matched else "",
        "exists": exists,
        "content": content,
        "updated_at": updated_at,
    }


def _format_erp_snapshot(ctx: dict[str, Any]) -> str:
    cli = ctx["cli"]
    region_clean = str(cli.get("region") or "").replace("\t", "").strip()
    lines = [
        "【ERP 客户基础字段】",
        f"- 客户编号：{cli.get('cli_id')}",
        f"- 客户简称：{cli.get('cli_name') or ''}",
        f"- 公司全名：{cli.get('cli_full_name') or ''}",
        f"- 英文名：{cli.get('cli_name_en') or ''}",
        f"- 所属区域：{region_clean}",
        f"- 信用等级：{cli.get('credit_level') or ''} ｜ 默认利润率：{cli.get('margin_rate')}%",
        f"- 默认联系人：{cli.get('contact_name') or ''} ｜ 电话：{cli.get('phone') or ''}",
        f"- 邮箱：{cli.get('email') or ''} ｜ 发送邮箱：{cli.get('send_mail') or ''}",
        f"- 网站：{cli.get('website') or ''} ｜ 地址：{cli.get('address') or ''}",
        f"- 账期/付款条件：{cli.get('payment_terms') or ''}",
        f"- 备注：{cli.get('remark') or ''}",
    ]
    if ctx["contacts"]:
        lines.append("\n【库内联系人列表】")
        for c in ctx["contacts"]:
            lines.append(
                f"- {c.get('contact_name') or '-'} ({c.get('position') or '职位未知'}) | {c.get('email') or ''} | {c.get('phone') or ''} | {c.get('remark') or ''}"
            )
    if ctx["offers"]:
        lines.append(f"\n【近期询价/报价记录（最近 {len(ctx['offers'])} 条）】")
        for o in ctx["offers"]:
            lines.append(
                f"- {o.get('offer_date') or ''} | {o.get('quoted_mpn') or ''} | {o.get('quoted_brand') or ''} | 数量:{o.get('quoted_qty') or ''} | 状态:{o.get('status') or ''} | 备注:{o.get('remark') or ''}"
            )
    if ctx["orders"]:
        lines.append(f"\n【近期成交订单（最近 {len(ctx['orders'])} 条）】")
        for od in ctx["orders"]:
            lines.append(
                f"- {od.get('order_no') or ''} | {od.get('order_date') or ''} | 金额:{od.get('total_amount') or ''} | 已付:{od.get('paid_amount') or ''} | 状态:{od.get('status') or ''}"
            )
    if ctx.get("mails"):
        lines.append(f"\n【近期往来邮件摘要（最近 {len(ctx['mails'])} 封）】")
        for ml in ctx["mails"]:
            direction = "已发" if ml.get("is_sent") else "收件"
            lines.append(
                f"- [{direction}] {str(ml.get('dt') or '')[:16]} | 主题:{ml.get('subject') or '(无主题)'} | {ml.get('from_addr') or ''} -> {ml.get('to_addr') or ''} | 摘要:{ml.get('snippet') or ''}"
            )
    return "\n".join(lines)


def _is_base_profile_complete(md: str) -> bool:
    s = (md or "").strip()
    return bool(len(s) >= 500 and "## 一、" in s and "## 三、" in s and ("## 五、" in s or "## 七、" in s))


def _format_erp_brief(ctx: dict[str, Any]) -> str:
    cli = ctx["cli"]
    region_clean = str(cli.get("region") or "").replace("\t", "").strip()
    lines = [
        "【ERP 客户简况】",
        f"- 编号：{cli.get('cli_id')} ｜ 简称：{cli.get('cli_name') or ''} ｜ 全名：{cli.get('cli_full_name') or ''} ｜ 英文名：{cli.get('cli_name_en') or ''}",
        f"- 区域：{region_clean} ｜ 网站：{cli.get('website') or ''} ｜ 邮箱：{cli.get('email') or ''} ｜ 地址：{cli.get('address') or ''}",
        f"- 默认联系人：{cli.get('contact_name') or ''} ｜ 信用：{cli.get('credit_level') or ''}",
    ]
    offers = (ctx.get("offers") or [])[:8]
    if offers:
        items = [f"{o.get('quoted_brand') or ''}/{o.get('quoted_mpn') or ''}".strip("/") for o in offers if (o.get("quoted_brand") or o.get("quoted_mpn"))]
        if items:
            lines.append("- 历史常询品牌/型号：" + "；".join(items[:8]))
    mails = (ctx.get("mails") or [])[:3]
    if mails:
        subjs = [str(m.get("subject") or "").strip()[:50] for m in mails if m.get("subject")]
        if subjs:
            lines.append("- 近期邮件主题：" + "；".join(subjs))
    return "\n".join(lines)[:1200]


def build_or_update_customer_profile(
    cli_id: str,
    user_materials: str = "",
    account_id: Optional[str] = None,
    source_dir: str = DEFAULT_QUOTE_ARCHIVE_DIR,
    cached_folders: Optional[List[Path]] = None,
    enable_web_research: bool = False,
) -> dict[str, Any]:
    """两段式创建或增量维护客户本地 Markdown 档案（Stage A 基础 5 章 + Stage B 聚焦联网背调无损拼接）。"""
    ensure_cli_profile_column()
    ctx = _fetch_cli_context(cli_id)
    if not ctx:
        return {"success": False, "message": f"未找到客户 {cli_id}"}

    cli = ctx["cli"]
    cli_name = str(cli.get("cli_name") or cli_id).strip()
    existing_path_str = str(cli.get("profile_doc_path") or "").strip()
    target_path = Path(existing_path_str) if existing_path_str else _default_profile_path(cli_id, cli_name)
    target_path.parent.mkdir(parents=True, exist_ok=True)

    existing_md = ""
    if target_path.exists() and target_path.is_file():
        try:
            existing_md = target_path.read_text(encoding="utf-8", errors="replace").strip()
        except Exception:
            existing_md = ""

    matched_folder = find_customer_local_folder(cli, source_dir=source_dir, cached_folders=cached_folders)
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    materials_clean = (user_materials or "").strip()
    last_model = ""
    current_md = existing_md

    # Stage A: 仅在基础档案缺失/不完整、用户提交新补充资料、或未开启联网背调时生成/刷新 5 章基础档案
    need_stage_a = (not _is_base_profile_complete(existing_md)) or bool(materials_clean) or (not enable_web_research)
    if need_stage_a:
        folder_summary = extract_local_folder_summary(matched_folder) if matched_folder else ""
        erp_snapshot = _format_erp_snapshot(ctx)
        base_sys = (
            "你是电子元器件贸易公司 UniUltra 的资深客户档案维护专家。\n"
            "任务：基于 ERP 客户数据、近期往来邮件、本地报价资料目录（如有）、已有历史档案（如有）和用户补充资料，"
            "输出结构清晰、真实准确的中文 Markdown 客户基础档案。\n"
            "严格规则：\n"
            "1. 严禁编造未出现的金额、联系人、邮箱、账期或历史承诺；缺失项写「待补充」。\n"
            "2. 如匹配到本地资料目录路径，在第一章标注该路径，并在第四章列出发现的关键资质/单据文件。\n"
            "3. 篇幅控制：**全文严格控制在 1500~2600 字以内**，表格每项不超过 30 字，避免冗长重复，确保完整输出一至五章。\n"
            "4. 直接输出纯 Markdown（不要用 ```markdown 包裹），必须包含以下 5 个章节：\n"
            "   - `# 客户档案：{客户简称}（{客户编号}）`\n"
            "   - `## 一、基础档案与联系方式`\n"
            "   - `## 二、核心联系人与沟通偏好`\n"
            "   - `## 三、业务画像与常采品牌/型号特征`\n"
            "   - `## 四、商务条款、关键资质单据与风控注意点`\n"
            "   - `## 五、最新动态与维护日志`（按时间倒序）\n"
        )
        base_usr = (
            f"当前时间：{now_str}\n\n"
            f"{erp_snapshot}\n\n"
            + (f"{folder_summary}\n\n" if folder_summary else "【本地客户资料目录】未匹配到同名文件夹\n\n")
            + (f"【现有历史档案（请保留有效信息与旧日志）】\n{existing_md[:5000]}\n\n" if (existing_md and _is_base_profile_complete(existing_md)) else "【当前状态】请完整重建/创建五章基础档案。\n\n")
            + (f"【本次用户新补充资料】\n{materials_clean[:4000]}\n" if materials_clean else "【本次用户新补充资料】无额外补充。\n")
        )
        ok_a, ai_a, meta_a = call_active_ai_agent(
            system_prompt=base_sys,
            user_prompt=base_usr,
            max_tokens=8192,
            timeout=120,
            account_id=account_id,
        )
        if not ok_a or not (ai_a or "").strip():
            return {
                "success": False,
                "cli_id": cli_id,
                "cli_name": cli_name,
                "matched_folder": str(matched_folder) if matched_folder else "",
                "web_researched": False,
                "web_sources_count": 0,
                "message": f"AI 生成基础档案失败：{ai_a or '返回为空'}",
            }
        md_a = ai_a.strip()
        if md_a.startswith("```"):
            md_a = re.sub(r"^```[a-zA-Z0-9_-]*\n?", "", md_a)
            md_a = re.sub(r"\n?```$", "", md_a).strip()
        missing_a = [h for h in ("## 一、", "## 三、", "## 五、") if h not in md_a]
        if missing_a or len(md_a) < 400:
            return {
                "success": False,
                "cli_id": cli_id,
                "cli_name": cli_name,
                "matched_folder": str(matched_folder) if matched_folder else "",
                "web_researched": False,
                "web_sources_count": 0,
                "message": f"基础档案输出不完整（长度 {len(md_a)}，缺少 {','.join(missing_a) or '正文过短'}），已保留原档案",
            }
        current_md = md_a
        last_model = (meta_a or {}).get("model") or ""
        target_path.write_text(current_md + "\n", encoding="utf-8")
        abs_path = str(target_path.resolve())
        with get_db_connection() as conn:
            conn.execute("UPDATE uni_cli SET profile_doc_path = ? WHERE cli_id = ?", (abs_path, cli_id))
            conn.commit()

    # Stage B: 聚焦联网背调 + 个性化邮件切入建议（仅生成 2 个精简章节，无损幂等拼接）
    web_res: Optional[Dict[str, Any]] = None
    if enable_web_research:
        try:
            web_res = research_customer_online(cli)
        except Exception as exc:
            web_res = {
                "has_data": False,
                "sources": [],
                "summary_text": f"【网络公开背调资料】本次联网检索异常：{exc}",
            }
        sys_b, usr_b = build_web_enrichment_prompts(cli, _format_erp_brief(ctx), web_res, now_str)
        ok_b, ai_b, meta_b = call_active_ai_agent(
            system_prompt=sys_b,
            user_prompt=usr_b,
            max_tokens=4096,
            timeout=90,
            account_id=account_id,
        )
        if not ok_b or not (ai_b or "").strip():
            return {
                "success": False,
                "cli_id": cli_id,
                "cli_name": cli_name,
                "matched_folder": str(matched_folder) if matched_folder else "",
                "web_researched": bool(web_res.get("has_data")),
                "web_sources_count": len(web_res.get("sources") or []),
                "message": f"AI 生成联网背调章节失败：{ai_b or '返回为空'}",
            }
        if "## 企业公开背调" not in ai_b or "## 个性化邮件切入建议" not in ai_b:
            return {
                "success": False,
                "cli_id": cli_id,
                "cli_name": cli_name,
                "matched_folder": str(matched_folder) if matched_folder else "",
                "web_researched": bool(web_res.get("has_data")),
                "web_sources_count": len(web_res.get("sources") or []),
                "message": f"AI 背调章节格式不完整（长度 {len(ai_b)}），已保留原档案",
            }
        current_md = splice_web_sections_into_profile(
            existing_md=current_md,
            web_sections_md=ai_b,
            now_str=now_str,
            web_ok=bool(web_res.get("has_data")),
            sources_count=len(web_res.get("sources") or []),
        )
        last_model = (meta_b or {}).get("model") or last_model
        target_path.write_text(current_md + "\n", encoding="utf-8")

    abs_path = str(target_path.resolve())
    with get_db_connection() as conn:
        conn.execute("UPDATE uni_cli SET profile_doc_path = ? WHERE cli_id = ?", (abs_path, cli_id))
        conn.commit()

    return {
        "success": True,
        "cli_id": cli_id,
        "cli_name": cli_name,
        "profile_doc_path": abs_path,
        "matched_folder": str(matched_folder) if matched_folder else "",
        "web_researched": bool(web_res and web_res.get("has_data")),
        "web_sources_count": len((web_res or {}).get("sources") or []),
        "content": current_md,
        "updated_at": now_str,
        "model": last_model,
        "message": f"客户 {cli_name}（{cli_id}）档案已{'更新' if existing_md else '创建'}",
    }


def _append_batch_log(line: str) -> None:
    ts = datetime.now().strftime("%H:%M:%S")
    with _BATCH_LOCK:
        logs = _BATCH_STATE.setdefault("logs", [])
        logs.append(f"[{ts}] {line}")
        if len(logs) > 120:
            _BATCH_STATE["logs"] = logs[-120:]


def get_batch_profile_status() -> Dict[str, Any]:
    with _BATCH_LOCK:
        return {**dict(_BATCH_STATE), "logs": list(_BATCH_STATE.get("logs") or [])}


def stop_batch_customer_profiles() -> Dict[str, Any]:
    _BATCH_STOP_EVENT.set()
    with _BATCH_LOCK:
        if _BATCH_STATE.get("running"):
            _BATCH_STATE["message"] = "正在停止（等待当前正在执行的客户完成）..."
        return {**dict(_BATCH_STATE), "logs": list(_BATCH_STATE.get("logs") or [])}


def _resolve_provider_for_account(account_id: Optional[str]) -> str:
    try:
        info = list_ai_agents() or {}
        accounts = info.get("accounts") or []
        target_id = account_id or info.get("default_id")
        for acc in accounts:
            if acc.get("id") == target_id:
                return str(acc.get("provider") or "").lower()
    except Exception:
        pass
    return ""


def start_batch_customer_profiles(
    source_dir: str = DEFAULT_QUOTE_ARCHIVE_DIR,
    cli_ids: Optional[List[str]] = None,
    skip_existing: bool = True,
    account_id: Optional[str] = None,
    enable_web_research: bool = False,
    blocking: bool = False,
) -> Dict[str, Any]:
    """启动批量 AI 自动生成客户档案任务（可选联网背调；支持断点续跑与随时停止）。"""
    ensure_cli_profile_column()
    src = str(source_dir or DEFAULT_QUOTE_ARCHIVE_DIR).strip() or DEFAULT_QUOTE_ARCHIVE_DIR

    with _BATCH_LOCK:
        if _BATCH_STATE.get("running"):
            return {"success": False, "message": "已有批量建档任务正在运行，请稍候", "state": dict(_BATCH_STATE)}
        _BATCH_STOP_EVENT.clear()
        _BATCH_STATE.update({
            "running": True,
            "status": "running",
            "source_dir": src,
            "total": 0,
            "done": 0,
            "success_count": 0,
            "skipped_count": 0,
            "failed_count": 0,
            "matched_folder_count": 0,
            "web_researched_count": 0,
            "current_cli": "",
            "started_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "finished_at": "",
            "message": "正在扫描客户列表与本地资料目录...",
            "logs": [],
        })

    def _run():
        try:
            with get_db_connection() as conn:
                rows = conn.execute(
                    "SELECT cli_id, cli_name, profile_doc_path FROM uni_cli ORDER BY cli_id"
                ).fetchall()
            all_clis = [dict(r) for r in rows]

            if cli_ids:
                want = {str(x).strip() for x in cli_ids if str(x).strip()}
                targets = [c for c in all_clis if c.get("cli_id") in want]
            else:
                targets = all_clis

            todo_list: List[Dict[str, Any]] = []
            skipped_init = 0
            for c in targets:
                p_str = str(c.get("profile_doc_path") or "").strip()
                if skip_existing and p_str and Path(p_str).exists():
                    skipped_init += 1
                    continue
                todo_list.append(c)

            cached_folders = _list_candidate_customer_folders(src)
            provider = _resolve_provider_for_account(account_id)
            max_workers = 1 if provider in ("agy", "kimi_code", "gemini_cli") else (2 if enable_web_research else 3)

            with _BATCH_LOCK:
                _BATCH_STATE["total"] = len(todo_list)
                _BATCH_STATE["skipped_count"] = skipped_init
                _BATCH_STATE["message"] = (
                    f"共 {len(targets)} 个客户（跳过已建档 {skipped_init} 个），待处理 {len(todo_list)} 个，"
                    f"本地资料夹 {len(cached_folders)} 个，联网背调={'开' if enable_web_research else '关'}，并发数={max_workers}"
                )
            _append_batch_log(
                f"启动批量建档：待处理 {len(todo_list)} 个，跳过已建档 {skipped_init} 个，本地资料夹 {len(cached_folders)} 个，联网背调={'开' if enable_web_research else '关'}，并发={max_workers}"
            )

            if not todo_list:
                with _BATCH_LOCK:
                    _BATCH_STATE.update({
                        "running": False,
                        "status": "completed",
                        "finished_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                        "message": f"没有需要新建的客户档案（已跳过 {skipped_init} 个已建档客户）",
                    })
                return

            def _process_one(cli_row: Dict[str, Any]) -> Tuple[str, str, Dict[str, Any]]:
                cid = str(cli_row.get("cli_id") or "")
                cname = str(cli_row.get("cli_name") or cid)
                if _BATCH_STOP_EVENT.is_set():
                    return cid, cname, {"_stopped": True}
                with _BATCH_LOCK:
                    _BATCH_STATE["current_cli"] = f"{cid} {cname}"
                res = build_or_update_customer_profile(
                    cli_id=cid,
                    user_materials="",
                    account_id=account_id,
                    source_dir=src,
                    cached_folders=cached_folders,
                    enable_web_research=enable_web_research,
                )
                return cid, cname, res

            with ThreadPoolExecutor(max_workers=max_workers) as pool:
                futs = [pool.submit(_process_one, row) for row in todo_list]
                for fut in as_completed(futs):
                    try:
                        cid, cname, res = fut.result()
                    except Exception as exc:
                        with _BATCH_LOCK:
                            _BATCH_STATE["done"] += 1
                            _BATCH_STATE["failed_count"] += 1
                        _append_batch_log(f"失败（线程异常）：{exc}")
                        continue

                    if res.get("_stopped"):
                        continue

                    matched_dir = str(res.get("matched_folder") or "")
                    folder_tag = f" [匹配本地:{Path(matched_dir).name}]" if matched_dir else " [仅ERP/邮件]"
                    web_ok = bool(res.get("web_researched"))
                    web_tag = f" [含背调:{res.get('web_sources_count', 0)}源]" if (enable_web_research and web_ok) else (" [外网未查得]" if enable_web_research else "")
                    with _BATCH_LOCK:
                        _BATCH_STATE["done"] += 1
                        if res.get("success"):
                            _BATCH_STATE["success_count"] += 1
                            if matched_dir:
                                _BATCH_STATE["matched_folder_count"] += 1
                            if web_ok:
                                _BATCH_STATE["web_researched_count"] += 1
                        else:
                            _BATCH_STATE["failed_count"] += 1
                        done_n = _BATCH_STATE["done"]
                        tot_n = _BATCH_STATE["total"]
                        ok_n = _BATCH_STATE["success_count"]
                        fail_n = _BATCH_STATE["failed_count"]
                        _BATCH_STATE["message"] = f"进度 {done_n}/{tot_n}：成功 {ok_n} 个，失败 {fail_n} 个"

                    if res.get("success"):
                        _append_batch_log(f"✓ {cid} {cname}{folder_tag}{web_tag}")
                    else:
                        _append_batch_log(f"✗ {cid} {cname}{folder_tag}{web_tag} -> {res.get('message', '失败')}")

            stopped = _BATCH_STOP_EVENT.is_set()
            with _BATCH_LOCK:
                web_stat = f"，联网背调命中 {_BATCH_STATE['web_researched_count']} 个" if enable_web_research else ""
                final_msg = (
                    f"已停止：完成 {_BATCH_STATE['done']}/{_BATCH_STATE['total']}，成功 {_BATCH_STATE['success_count']}，失败 {_BATCH_STATE['failed_count']}，匹配本地资料夹 {_BATCH_STATE['matched_folder_count']} 个{web_stat}"
                    if stopped
                    else f"批量建档完成！成功 {_BATCH_STATE['success_count']}/{_BATCH_STATE['total']} 个（其中 {_BATCH_STATE['matched_folder_count']} 个融合了本地报价资料目录{web_stat}），跳过 {_BATCH_STATE['skipped_count']} 个，失败 {_BATCH_STATE['failed_count']} 个"
                )
                _BATCH_STATE.update({
                    "running": False,
                    "status": "stopped" if stopped else "completed",
                    "current_cli": "",
                    "finished_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "message": final_msg,
                })
            _append_batch_log(final_msg)
        except Exception as e:
            err_msg = f"批量任务异常：{e}"
            with _BATCH_LOCK:
                _BATCH_STATE.update({
                    "running": False,
                    "status": "error",
                    "current_cli": "",
                    "finished_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "message": f"批量建档异常：{e}",
                })
            _append_batch_log(err_msg)

    if blocking:
        _run()
        return {"success": True, "state": get_batch_profile_status()}

    threading.Thread(target=_run, daemon=True, name="batch_customer_profiles").start()
    return {"success": True, "message": "已启动批量 AI 自动生成客户档案任务", "state": get_batch_profile_status()}
