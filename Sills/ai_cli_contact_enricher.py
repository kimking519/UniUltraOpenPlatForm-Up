"""客户联系人 AI 自动匹配提取引擎（Sills/ai_cli_contact_enricher.py）。

职责：
- 复用 Sills/ai_agent_config.py 中已启用的全部 AI 模型账号，支持按 account_id 指定任意模型；
- 从 uni_mail 中优先抓取该联系人作为发件人（FROM）的签名档，以及作为收件人/抄送（TO/CC）被称呼的开头问候；
- 严格仅按用户勾选的字段请求模型输出 JSON 与提取依据，支持「仅补空 / 允许覆盖」；
- 提供线程安全的后台并发批处理与进度查询/中止，匹配结果必须经前端预览确认后再落库（绝不触碰唯一 PI 收件人字段）。
"""

from __future__ import annotations

import html as _html
import json
import re
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from typing import Any, Optional

from Sills.ai_agent_config import call_active_ai_agent, list_enabled_ai_models
from Sills.base import get_db_connection
from Sills.db_cli_contact import (
    ensure_cli_contact_table,
    get_cli_contacts_by_ids,
    normalize_email,
    update_cli_contact,
)

# 可供用户自由勾选匹配的字段清单（绝不含 is_pi_recipient，保障唯一 PI 收件人人工掌控）
ENRICHABLE_FIELDS: list[dict[str, Any]] = [
    {"key": "contact_name", "label": "姓名", "default": True},
    {"key": "name_en", "label": "英文名", "default": True},
    {"key": "salutation", "label": "专属称呼", "default": True},
    {"key": "salutation_short", "label": "专属简称", "default": True},
    {"key": "position", "label": "职位", "default": True},
    {"key": "department", "label": "部门", "default": True},
    {"key": "phone", "label": "电话", "default": True},
    {"key": "role_tag", "label": "业务角色标签", "default": True},
    {"key": "lang", "label": "常用语种", "default": True},
    {"key": "is_key", "label": "是否重点⭐", "default": True},
    {"key": "remark", "label": "备注/关注点", "default": False},
]

ALLOWED_ENRICH_KEYS = {f["key"] for f in ENRICHABLE_FIELDS}
IDENTITY_ONLY_KEYS = ("contact_name", "name_en", "salutation_short")
_INVALID_AI_VALS = {"", "null", "none", "n/a", "na", "unknown", "未知", "无", "-", "--", "未提及", "不确定"}
_VALID_LANGS = {"KR", "EN", "ZH", "JP"}

# 后台任务状态表（内存中保留最近 20 个任务）
_JOBS_LOCK = threading.Lock()
_ENRICH_JOBS: dict[str, dict[str, Any]] = {}


def _clean_text_snippet(plain: Optional[str], html_text: Optional[str]) -> str:
    """将邮件正文清洗为高信息密度的纯文本，剥离 HTML/CSS/Base64 噪声，保留开头问候与结尾签名档。"""
    src = str(plain or "").strip()[:12000]
    if len(src) < 30 and html_text:
        raw_html = str(html_text)[:16000]
        # 先快速剔除内嵌 base64 图片长串，防止正则回溯与内存抖动
        raw_html = re.sub(r"data:image/[a-zA-Z0-9.+-]+;base64,[A-Za-z0-9+/=\s]{80,}", "", raw_html)
        cleaned = re.sub(r"(?is)<(script|style|head|title)[^>]*>.*?</\1>", " ", raw_html)
        cleaned = re.sub(r"(?i)<br\s*/?>", "\n", cleaned)
        cleaned = re.sub(r"(?i)</(p|div|tr|li|h[1-6]|td)>", "\n", cleaned)
        cleaned = re.sub(r"<[^>]{1,600}>", " ", cleaned)
        src = _html.unescape(cleaned)
    src = src.replace("\r\n", "\n").replace("\r", "\n")
    # 去掉明显历史引用割线后面的大段转发内容（保留第一段自己写的内容+签名）
    split_markers = [
        r"\n-{3,}\s*Original Message\s*-{3,}",
        r"\n-{3,}\s*原始邮件\s*-{3,}",
        r"\nFrom:\s*.+\nSent:\s*",
        r"\n发件人:\s*.+\n发送时间:\s*",
        r"\n보낸\s*사람:\s*.+\n보낸\s*날짜:\s*",
        r"\nOn\s+.+wrote:\s*\n",
    ]
    head_part = src
    for pat in split_markers:
        m = re.search(pat, head_part, flags=re.IGNORECASE)
        if m and m.start() >= 40:
            head_part = head_part[:m.start()]
            break

    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in head_part.split("\n")]
    lines = [ln for ln in lines if ln and not ln.startswith(">")]
    joined = "\n".join(lines)
    if len(joined) <= 950:
        return joined
    # 保留开头 350 字（称呼/意图）+ 结尾 580 字（签名档：姓名/英文名/职位/部门/电话）
    return joined[:350] + "\n...\n" + joined[-580:]


def _collect_contact_mail_evidence(email_addr: str, max_from: int = 4, max_other: int = 2) -> dict[str, Any]:
    """从 uni_mail 提取该联系人的历史往来邮件样本：优先该人发出的邮件（签名档信息最全），补充发给/抄送该人的邮件（称呼）。"""
    em = normalize_email(email_addr)
    if not em:
        return {"from_count": 0, "total_count": 0, "snippets": []}
    pat = f"%{em}%"

    # 仅在 SQL 层截断读取正文首尾（防止 13MB 级内嵌 Base64 HTML 拖死 GIL 与内存）
    select_cols = """
        id, subject, from_addr, from_name, to_addr, cc_addr,
        SUBSTR(COALESCE(content, ''), 1, 4000) AS content_head,
        CASE WHEN LENGTH(COALESCE(content, '')) > 4000
             THEN SUBSTR(COALESCE(content, ''), LENGTH(COALESCE(content, '')) - 1999, 2000)
             ELSE '' END AS content_tail,
        CASE WHEN LENGTH(COALESCE(content, '')) < 60
             THEN SUBSTR(COALESCE(html_content, ''), 1, 6000)
             ELSE '' END AS html_head,
        CASE WHEN LENGTH(COALESCE(content, '')) < 60 AND LENGTH(COALESCE(html_content, '')) > 6000
             THEN SUBSTR(COALESCE(html_content, ''), LENGTH(COALESCE(html_content, '')) - 5999, 6000)
             ELSE '' END AS html_tail,
        COALESCE(received_at, sent_at, created_at) AS mail_time, is_sent
    """

    with get_db_connection() as conn:
        from_rows = conn.execute(
            f"""
            SELECT {select_cols}
            FROM uni_mail
            WHERE COALESCE(is_deleted, 0) = 0
              AND COALESCE(is_draft, 0) = 0
              AND COALESCE(is_blacklisted, 0) = 0
              AND LOWER(COALESCE(from_addr, '')) LIKE ?
            ORDER BY COALESCE(received_at, sent_at, created_at) DESC
            LIMIT ?
            """,
            (pat, int(max_from)),
        ).fetchall()

        from_ids = {int(r["id"]) for r in from_rows}
        other_rows = conn.execute(
            f"""
            SELECT {select_cols}
            FROM uni_mail
            WHERE COALESCE(is_deleted, 0) = 0
              AND COALESCE(is_draft, 0) = 0
              AND COALESCE(is_blacklisted, 0) = 0
              AND (LOWER(COALESCE(to_addr, '')) LIKE ? OR LOWER(COALESCE(cc_addr, '')) LIKE ?)
            ORDER BY COALESCE(received_at, sent_at, created_at) DESC
            LIMIT ?
            """,
            (pat, pat, int(max_other) + len(from_ids)),
        ).fetchall()

        cnt_row = conn.execute(
            """
            SELECT COUNT(*) AS total_c,
                   SUM(CASE WHEN LOWER(COALESCE(from_addr, '')) LIKE ? THEN 1 ELSE 0 END) AS from_c
            FROM uni_mail
            WHERE COALESCE(is_deleted, 0) = 0
              AND COALESCE(is_draft, 0) = 0
              AND COALESCE(is_blacklisted, 0) = 0
              AND (LOWER(COALESCE(from_addr, '')) LIKE ? OR LOWER(COALESCE(to_addr, '')) LIKE ? OR LOWER(COALESCE(cc_addr, '')) LIKE ?)
            """,
            (pat, pat, pat, pat),
        ).fetchone()

    snippets = []
    used_ids: set[int] = set()

    def _push(row, role_tag: str):
        rid = int(row["id"])
        if rid in used_ids:
            return
        used_ids.add(rid)
        mt = row["mail_time"]
        mt_str = mt.strftime("%Y-%m-%d") if (mt is not None and not isinstance(mt, str)) else str(mt or "")[:10]
        plain_joined = "\n".join(x for x in (str(row["content_head"] or ""), str(row["content_tail"] or "")) if x)
        html_joined = "\n".join(x for x in (str(row["html_head"] or ""), str(row["html_tail"] or "")) if x)
        body_snip = _clean_text_snippet(plain_joined, html_joined)
        snippets.append(
            {
                "date": mt_str,
                "role": role_tag,
                "from": str(row["from_addr"] or ""),
                "from_name": str(row["from_name"] or ""),
                "to": str(row["to_addr"] or "")[:200],
                "cc": str(row["cc_addr"] or "")[:200],
                "subject": str(row["subject"] or "")[:140],
                "body": body_snip,
            }
        )

    for r in from_rows:
        _push(r, "FROM(本人发出)")
    added_other = 0
    for r in other_rows:
        if added_other >= max_other:
            break
        if int(r["id"]) in used_ids:
            continue
        is_to = em in str(r["to_addr"] or "").lower()
        _push(r, "TO(主收件人)" if is_to else "CC(抄送)")
        added_other += 1

    return {
        "from_count": int((cnt_row["from_c"] if cnt_row else 0) or 0),
        "total_count": int((cnt_row["total_c"] if cnt_row else 0) or 0),
        "snippets": snippets,
    }


def _extract_json_obj(raw_text: str) -> Optional[dict[str, Any]]:
    text = str(raw_text or "").strip()
    if not text:
        return None
    # 剥离 ```json ... ``` 代码块
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.DOTALL | re.IGNORECASE)
    if m:
        try:
            obj = json.loads(m.group(1))
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass
    # 直接定位最外层 {}
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        try:
            obj = json.loads(text[start : end + 1])
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass
    return None


def _extract_json_array(raw_text: str) -> Optional[list[dict[str, Any]]]:
    """从 AI 返回文本中提取 JSON 数组（支持 ```json [...] ``` 或 {"items": [...]} 包装）。"""
    text = str(raw_text or "").strip()
    if not text:
        return None
    m = re.search(r"```(?:json)?\s*(\[.*?\])\s*```", text, flags=re.DOTALL | re.IGNORECASE)
    if m:
        try:
            arr = json.loads(m.group(1))
            if isinstance(arr, list):
                return [x for x in arr if isinstance(x, dict)]
        except Exception:
            pass
    start = text.find("[")
    end = text.rfind("]")
    if start != -1 and end > start:
        try:
            arr = json.loads(text[start : end + 1])
            if isinstance(arr, list):
                return [x for x in arr if isinstance(x, dict)]
        except Exception:
            pass
    obj = _extract_json_obj(text)
    if isinstance(obj, dict):
        for key in ("items", "results", "data", "contacts"):
            val = obj.get(key)
            if isinstance(val, list):
                return [x for x in val if isinstance(x, dict)]
    return None


def analyze_identity_batch(
    contacts_batch: list[dict[str, Any]],
    fields: list[str],
    account_id: str = "",
    overwrite: bool = True,
) -> list[dict[str, Any]]:
    """不读取任何邮件，直接基于现有「专属称呼 / 姓名 / 英文名 / 职位 / 邮箱」批量让 AI 修复姓名、英文名与专属简称。"""
    target_fields = [f for f in fields if f in IDENTITY_ONLY_KEYS]
    if not contacts_batch or not target_fields:
        return []

    records_payload = []
    current_map: dict[int, dict[str, Any]] = {}
    for c in contacts_batch:
        cid = int(c["id"])
        cur_vals = {k: str(c.get(k) or "").strip() for k in target_fields}
        current_map[cid] = cur_vals
        records_payload.append(
            {
                "id": cid,
                "email": str(c.get("email") or "").strip(),
                "cli_name": str(c.get("cli_name") or "").strip(),
                "region": str(c.get("region") or "").strip(),
                "lang": str(c.get("lang") or "").strip(),
                "salutation": str(c.get("salutation") or "").strip(),
                "contact_name": str(c.get("contact_name") or "").strip(),
                "name_en": str(c.get("name_en") or "").strip(),
                "salutation_short": str(c.get("salutation_short") or "").strip(),
                "position": str(c.get("position") or "").strip(),
            }
        )

    field_rules = {
        "contact_name": (
            "contact_name: 联系人纯真实姓名（保留原语言，不带职级/敬称/公司名/部门名）。"
            "优先从 salutation（专属称呼）和 contact_name 中抽离，例如："
            "'김동현 과장님'→'김동현'，'박귀환 대표님'→'박귀환'，'안나영 과장님'→'안나영'，'鈴木様'→'鈴木'，'张伟经理'→'张伟'。"
            "若原 contact_name 是脏数据（如 'Sale2'、'1'、'(주)플렉스시스템 구매팀'、部门名、公司名），必须清洗掉并从 salutation 抽离真实姓名；实在无法判断人名则输出空字符串 \"\"。"
        ),
        "salutation_short": (
            "salutation_short: 商务专属简称（由 salutation / contact_name / position 提炼）。"
            "韩语规则：有职级时采用「姓+职级+님」，如 '김동현 과장님'→'김과장님'、'박귀환 대표님'→'박대표님'、'한영웅 부장님'→'한부장님'、'안승현 대리님'→'안대리님'、'김종태 부총경리님'→'김부총경리님'；"
            "注意若只有姓名没有职级（如 '김홍석님'、'Andy님'），必须保留 '김홍석님' / 'Andy님'，严禁简写成不礼貌的 '김님'！"
            "日语如 '佐藤部長様'→'佐藤様'、'小濱様'→'小濱様'；中文如 '张伟经理'→'张经理'；英语如 'Mr. Donghyun Kim'→'Mr. Kim' 或直呼名。无法判断输出 \"\"。"
        ),
        "name_en": (
            "name_en: 规范英文名/罗马音名。"
            "若原 name_en 已经是合理的真实英文名（如 'Peter Park'、'Anna'、'Donghyun Kim'、'Jason Jeon'），保留并规范大小写；"
            "若原 name_en 为空或是脏数据（如 'Sale2'、'1'、部门名），请根据已抽离的韩文/中文/日文姓名按标准罗马音/拼音推导规范英文名（如 '김동현'→'Donghyun Kim'、'박귀환'→'Gwihwan Park'、'한영웅'→'Youngwoong Han'、'张伟'→'Wei Zhang'）；"
            "无法判断真实姓名则输出 \"\"。"
        ),
    }
    rules_text = "\n".join(f"- {field_rules[k]}" for k in target_fields)

    system_prompt = (
        "你是精通韩/日/中/英商务称呼与姓名罗马音规范的 CRM 数据清洗专家。"
        "你现在进行的是【无邮件极速身份修复】，仅依据输入列表中每条记录现有的 salutation（专属称呼）、contact_name（姓名）、name_en（英文名）、position（职位）、email（邮箱前缀线索）、region/lang，"
        "批量输出清洗和推导后的结果。严禁编造不存在的人物；必须返回严格合法的 JSON 数组，数组元素数量和 id 与输入一一对应。"
    )
    user_prompt = (
        f"请对以下 {len(records_payload)} 条联系人记录逐一修复以下字段：\n"
        f"{rules_text}\n"
        f"- reason: 极简中文说明（不超过 25 字，如 '由专属称呼抽离姓名并提炼简称'）\n\n"
        f"请仅输出一个 JSON 数组（不要输出任何额外解释文字），每项格式：\n"
        f"[{{\"id\": 123, {', '.join(f'\"{k}\": \"...\"' for k in target_fields)}, \"reason\": \"...\"}}, ...]\n\n"
        f"=== 待修复联系人列表 ===\n"
        f"{json.dumps(records_payload, ensure_ascii=False)}"
    )

    ok, raw_out, meta = call_active_ai_agent(
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        max_tokens=min(3800, 260 * len(records_payload) + 300),
        temperature=0.1,
        timeout=75,
        account_id=account_id,
        allow_tools=False,
    )
    if not ok:
        return [
            {
                "id": int(c["id"]),
                "cli_id": c.get("cli_id", ""),
                "cli_name": c.get("cli_name", ""),
                "email": c.get("email", ""),
                "status": "error",
                "reason": f"AI 批量调用失败: {raw_out}",
                "current": current_map[int(c["id"])],
                "suggested": {},
                "updates": {},
                "mail_used": 0,
            }
            for c in contacts_batch
        ]

    arr = _extract_json_array(raw_out)
    if not arr:
        return [
            {
                "id": int(c["id"]),
                "cli_id": c.get("cli_id", ""),
                "cli_name": c.get("cli_name", ""),
                "email": c.get("email", ""),
                "status": "error",
                "reason": "AI 返回结果未能解析为 JSON 数组",
                "current": current_map[int(c["id"])],
                "suggested": {},
                "updates": {},
                "mail_used": 0,
            }
            for c in contacts_batch
        ]

    by_id: dict[int, dict[str, Any]] = {}
    for item in arr:
        try:
            iid = int(item.get("id"))
            by_id[iid] = item
        except Exception:
            continue

    model_used = f"{meta.get('account_name') or meta.get('provider') or ''} / {meta.get('model') or ''}".strip(" /")
    out_list: list[dict[str, Any]] = []
    for c in contacts_batch:
        cid = int(c["id"])
        cur_vals = current_map[cid]
        parsed = by_id.get(cid)
        if not parsed:
            out_list.append(
                {
                    "id": cid,
                    "cli_id": c.get("cli_id", ""),
                    "cli_name": c.get("cli_name", ""),
                    "email": c.get("email", ""),
                    "status": "unchanged",
                    "reason": "本批未返回该条变动",
                    "current": cur_vals,
                    "suggested": {},
                    "updates": {},
                    "mail_used": 0,
                    "model_used": model_used,
                }
            )
            continue

        suggested: dict[str, Any] = {}
        updates: dict[str, Any] = {}
        for k in target_fields:
            sv = _clean_ai_str(parsed.get(k))
            if not sv:
                continue
            suggested[k] = sv
            cur_v = str(cur_vals.get(k) or "").strip()
            if (overwrite or not cur_v) and sv != cur_v:
                updates[k] = sv

        reason = _clean_ai_str(parsed.get("reason")) or "基于已有称呼与姓名字段修复"
        out_list.append(
            {
                "id": cid,
                "cli_id": c.get("cli_id", ""),
                "cli_name": c.get("cli_name", ""),
                "email": c.get("email", ""),
                "status": "matched" if updates else "unchanged",
                "reason": reason,
                "current": cur_vals,
                "suggested": suggested,
                "updates": updates,
                "mail_used": 0,
                "model_used": model_used,
            }
        )
    return out_list


def pick_contacts_for_identity_repair(
    fields: list[str],
    cli_id: str = "",
    limit: int = 0,
    overwrite: bool = True,
) -> list[dict[str, Any]]:
    """无邮件模式下挑选可修复身份字段的活跃联系人（只要已有专属称呼、姓名或英文名即可）。"""
    ensure_cli_contact_table()
    target_fields = [f for f in fields if f in IDENTITY_ONLY_KEYS]
    where = [
        "cc.status = 'active'",
        "(TRIM(COALESCE(cc.salutation, '')) != '' OR TRIM(COALESCE(cc.contact_name, '')) != '' OR TRIM(COALESCE(cc.name_en, '')) != '')",
    ]
    params: list[Any] = []
    if cli_id:
        where.append("cc.cli_id = ?")
        params.append(cli_id.strip())

    if not overwrite and target_fields:
        missing_conds = [f"TRIM(COALESCE(cc.{k}, '')) = ''" for k in target_fields]
        where.append("(" + " OR ".join(missing_conds) + ")")

    raw_lim = 0 if limit is None else int(limit)
    limit_sql = ""
    query_params = list(params)
    if raw_lim > 0:
        limit_sql = "LIMIT ?"
        query_params.append(min(10000, raw_lim))

    with get_db_connection() as conn:
        rows = conn.execute(
            f"""
            SELECT cc.*, c.cli_name, c.cli_full_name, c.cli_name_en, c.region, c.credit_level
            FROM uni_cli_contact cc
            JOIN uni_cli c ON cc.cli_id = c.cli_id
            WHERE {' AND '.join(where)}
            ORDER BY (CASE WHEN TRIM(COALESCE(cc.salutation, '')) != '' THEN 0 ELSE 1 END), cc.mail_count DESC, cc.id ASC
            {limit_sql}
            """,
            query_params,
        ).fetchall()
    return [dict(r) for r in rows]


def _clean_ai_str(val: Any) -> str:
    s = str(val if val is not None else "").strip()
    if s.lower() in _INVALID_AI_VALS:
        return ""
    return s[:160]


def analyze_single_contact(
    contact: dict[str, Any],
    fields: list[str],
    account_id: str = "",
    overwrite: bool = False,
) -> dict[str, Any]:
    """调用指定 AI 模型从过往邮件中提取该联系人的指定字段。"""
    target_fields = [f for f in fields if f in ALLOWED_ENRICH_KEYS]
    if not target_fields:
        return {
            "id": contact["id"],
            "cli_id": contact.get("cli_id", ""),
            "cli_name": contact.get("cli_name", ""),
            "email": contact.get("email", ""),
            "status": "skipped",
            "reason": "未选择任何需要匹配的字段",
            "current": {},
            "suggested": {},
            "updates": {},
        }

    evidence = _collect_contact_mail_evidence(contact.get("email") or "")
    current_vals = {
        k: (int(contact.get(k) or 0) if k == "is_key" else str(contact.get(k) or "").strip())
        for k in target_fields
    }
    # 无论勾选哪几个字段，都把当前完整身份信息提供给 AI 作为抽离/推导依据
    identity_ref = {
        "contact_name": str(contact.get("contact_name") or "").strip(),
        "name_en": str(contact.get("name_en") or "").strip(),
        "salutation": str(contact.get("salutation") or "").strip(),
        "salutation_short": str(contact.get("salutation_short") or "").strip(),
        "position": str(contact.get("position") or "").strip(),
        "department": str(contact.get("department") or "").strip(),
        "lang": str(contact.get("lang") or "").strip(),
    }
    derivable_keys = {"contact_name", "name_en", "salutation", "salutation_short", "position"}
    has_identity_seed = bool(identity_ref["salutation"] or identity_ref["contact_name"] or identity_ref["name_en"])

    if not evidence["snippets"] and not (has_identity_seed and any(k in derivable_keys for k in target_fields)):
        return {
            "id": contact["id"],
            "cli_id": contact.get("cli_id", ""),
            "cli_name": contact.get("cli_name", ""),
            "email": contact.get("email", ""),
            "status": "no_mail",
            "reason": "收件箱/已发送中暂无该邮箱的往来邮件样本，且无已有称呼/姓名可推导",
            "current": current_vals,
            "suggested": {},
            "updates": {},
            "mail_used": 0,
        }

    field_specs = {
        "contact_name": "contact_name: 联系人纯真实姓名（不限语言，保留原名；可从邮件或已有「专属称呼」中抽离，必须去掉职位/敬称/公司或部门前缀，如 '김동현 과장님'→'김동현'、'박귀환 대표님'→'박귀환'、'안나영 과장님'→'안나영'、'최원우부장님 (영업관리팀)'→'최원우'、'Donghyun Kim'、'张伟'；绝不要填 'Sale2'/'(주)xxx 구매팀' 这类非人名；找不到留空）",
        "name_en": "name_en: 英文名/罗马音名。优先使用邮件签名、发件名或邮箱前缀中的真实英文名（如 'Donghyun Kim'、'Anna'）；若邮件未提供英文名，请根据已抽离出的韩文/中文/日文真实姓名按标准罗马音/拼音规则推导规范英文名（如 '김동현'→'Donghyun Kim'、'박귀환'→'Gwihwan Park'、'한영웅'→'Youngwoong Han'、'张伟'→'Wei Zhang'）；仅在完全无法确定真实姓名时留空",
        "salutation": "salutation: 最适合写邮件开头的完整专属称呼（如韩语 '김동현 과장님'/'박귀환 대표님'/'홍규정님'，英语 'Mr. Kim'/'Anna'，日语 '横田様'，中文 '张经理'）",
        "salutation_short": "salutation_short: 商务专属简称（由完整称呼/姓名+职位提炼）。韩语规则：有职级时采用「姓+职级+님」，如 '김동현 과장님'→'김과장님'、'박귀환 대표님'→'박대표님'、'한영웅 부장님'→'한부장님'、'안승현 대리님'→'안대리님'（注意：若只有姓名没有职级如 '김홍석님'，保持 '김홍석님'，切勿简写成不礼貌的 '김님'）；中文如 '张伟经理'→'张经理'；日语如 '佐藤部長様'→'佐藤様'；英语如 'Mr. Donghyun Kim'→'Mr. Kim' 或直呼名",
        "position": "position: 职位/头衔（可从邮件签名或专属称呼提取，如 '부장'、'과장'、'차장'、'대표'、'대리'、'주임'、'Purchasing Manager'、'采购经理'；无证据留空）",
        "department": "department: 所属部门（如 '자재관리팀'、'영업관리팀'、'구매팀'、'SMT사업부'、'采购部'；无证据留空）",
        "phone": "phone: 直线电话或手机号（从签名档提取，如 '+82-10-xxxx-xxxx'；无证据留空）",
        "role_tag": "role_tag: 业务角色标签，从「采购、决策人、品质、研发、销售、财务、物流、综合」中选 1~2 个用逗号分隔",
        "lang": "lang: 该联系人往来邮件主要使用的语种，严格只能填 KR / EN / ZH / JP 之一",
        "is_key": "is_key: 是否重点联系人（整数 1 或 0）。频繁主导询价/报价/下单/确认出货、或担任采购/管理决策职位且往来较活跃判 1，仅偶尔被抄送或非采购无关角色判 0",
        "remark": "remark: 用 1 句简短中文概括其关注物料/业务职责（不超过 40 字，无明显特征留空）",
    }
    spec_lines = "\n".join(f"- {field_specs[k]}" for k in target_fields)

    mail_blocks = []
    for i, sn in enumerate(evidence["snippets"], start=1):
        mail_blocks.append(
            f"[邮件{i}] 日期:{sn['date']} | 该邮箱角色:{sn['role']} | From:{sn['from_name']} <{sn['from']}>\n"
            f"主题:{sn['subject']}\n正文节选:\n{sn['body']}"
        )
    mail_section = "\n\n".join(mail_blocks) if mail_blocks else "（暂无历史往来邮件，请仅基于上方「已有联系人档案参考」完成姓名抽离、专属简称提炼与英文名罗马音推导；无法确认的字段请留空字符串 \"\"）"

    system_prompt = (
        "你是电子元器件外贸 ERP 的资深 CRM 数据整理专家，精通韩/日/英/中商务称呼与姓名罗马音规范。"
        "请综合「历史往来邮件」（发件签名档、To/CC 显示名、邮件开头称呼）以及「已有联系人档案参考」（例如已有专属称呼 `김동현 과장님` 可抽离姓名 `김동현`、提炼专属简称 `김과장님`、推导英文名 `Donghyun Kim`），"
        "提取/推导指定字段并以纯 JSON 格式输出。严禁凭空编造不存在的人名、电话或部门；没有依据的字段必须输出空字符串 \"\"。"
    )
    user_prompt = (
        f"目标联系人邮箱: {contact.get('email')}\n"
        f"所属客户公司: {contact.get('cli_name')} / {contact.get('cli_full_name') or ''} / 英文:{contact.get('cli_name_en') or ''} / 区域:{contact.get('region') or ''}\n"
        f"历史往来统计: 共 {evidence['total_count']} 封（其中本人发出 {evidence['from_count']} 封）\n"
        f"已有联系人档案参考: {json.dumps(identity_ref, ensure_ascii=False)}\n\n"
        f"请仅输出一个 JSON 对象，包含以下字段和一个简短中文提取/推导依据字段 reason（不超过 45 字）：\n"
        f"{spec_lines}\n"
        f"- reason: 简短中文说明提取或推导依据\n\n"
        f"=== 历史往来邮件样本 ===\n"
        + mail_section
    )

    ok, raw_out, meta = call_active_ai_agent(
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        max_tokens=900,
        temperature=0.1,
        timeout=65,
        account_id=account_id,
        allow_tools=False,
    )
    if not ok:
        return {
            "id": contact["id"],
            "cli_id": contact.get("cli_id", ""),
            "cli_name": contact.get("cli_name", ""),
            "email": contact.get("email", ""),
            "status": "error",
            "reason": f"AI 调用失败: {raw_out}",
            "current": current_vals,
            "suggested": {},
            "updates": {},
            "mail_used": len(evidence["snippets"]),
        }

    parsed = _extract_json_obj(raw_out)
    if not parsed:
        return {
            "id": contact["id"],
            "cli_id": contact.get("cli_id", ""),
            "cli_name": contact.get("cli_name", ""),
            "email": contact.get("email", ""),
            "status": "error",
            "reason": "AI 返回结果未能解析为 JSON",
            "current": current_vals,
            "suggested": {},
            "updates": {},
            "mail_used": len(evidence["snippets"]),
        }

    suggested: dict[str, Any] = {}
    updates: dict[str, Any] = {}

    for k in target_fields:
        raw_v = parsed.get(k)
        if k == "is_key":
            if raw_v in (1, "1", True, "true", "True", "是"):
                sv = 1
            elif raw_v in (0, "0", False, "false", "False", "否"):
                sv = 0
            else:
                continue
            suggested[k] = sv
            cur_v = int(current_vals.get(k) or 0)
            if overwrite:
                if sv != cur_v:
                    updates[k] = sv
            else:
                # 仅补充模式下，只有当前不是重点(0)而 AI 判为重点(1)才建议升级，不自动降级已有重点标记
                if cur_v == 0 and sv == 1:
                    updates[k] = 1
        elif k == "lang":
            lv = _clean_ai_str(raw_v).upper()
            if lv in ("KO", "KOREAN", "韩语", "韩文"):
                lv = "KR"
            elif lv in ("ENGLISH", "英语", "英文"):
                lv = "EN"
            elif lv in ("CN", "CHINESE", "中文"):
                lv = "ZH"
            elif lv in ("JA", "JAPANESE", "日语", "日文"):
                lv = "JP"
            if lv not in _VALID_LANGS:
                continue
            suggested[k] = lv
            cur_v = str(current_vals.get(k) or "").strip().upper()
            if (overwrite or not cur_v) and lv != cur_v:
                updates[k] = lv
        else:
            sv = _clean_ai_str(raw_v)
            if not sv:
                continue
            suggested[k] = sv
            cur_v = str(current_vals.get(k) or "").strip()
            if (overwrite or not cur_v) and sv != cur_v:
                updates[k] = sv

    reason = _clean_ai_str(parsed.get("reason")) or f"基于 {len(evidence['snippets'])} 封历史往来邮件提取"
    return {
        "id": contact["id"],
        "cli_id": contact.get("cli_id", ""),
        "cli_name": contact.get("cli_name", ""),
        "email": contact.get("email", ""),
        "status": "matched" if updates else "unchanged",
        "reason": reason,
        "current": current_vals,
        "suggested": suggested,
        "updates": updates,
        "mail_used": len(evidence["snippets"]),
        "model_used": f"{meta.get('account_name') or meta.get('provider') or ''} / {meta.get('model') or ''}".strip(" /"),
    }


def pick_contacts_for_auto_enrich(
    fields: list[str],
    cli_id: str = "",
    limit: int = 20,
    overwrite: bool = False,
) -> list[dict[str, Any]]:
    """当用户未手动勾选联系人时，按筛选条件挑选有往来邮件且缺失指定字段的活跃联系人。"""
    ensure_cli_contact_table()
    target_fields = [f for f in fields if f in ALLOWED_ENRICH_KEYS]
    derivable_keys = {"contact_name", "name_en", "salutation", "salutation_short", "position"}
    if any(k in derivable_keys for k in target_fields):
        source_cond = "(COALESCE(cc.mail_count, 0) > 0 OR TRIM(COALESCE(cc.salutation, '')) != '' OR TRIM(COALESCE(cc.contact_name, '')) != '')"
    else:
        source_cond = "COALESCE(cc.mail_count, 0) > 0"
    where = ["cc.status = 'active'", source_cond]
    params: list[Any] = []
    if cli_id:
        where.append("cc.cli_id = ?")
        params.append(cli_id.strip())

    if not overwrite and target_fields:
        missing_conds = []
        for k in target_fields:
            if k == "is_key":
                missing_conds.append("COALESCE(cc.is_key, 0) = 0")
            else:
                missing_conds.append(f"TRIM(COALESCE(cc.{k}, '')) = ''")
        if missing_conds:
            where.append("(" + " OR ".join(missing_conds) + ")")

    raw_lim = 0 if limit is None else int(limit)
    limit_sql = ""
    query_params = list(params)
    if raw_lim > 0:
        limit_sql = "LIMIT ?"
        query_params.append(min(10000, raw_lim))

    with get_db_connection() as conn:
        rows = conn.execute(
            f"""
            SELECT cc.*, c.cli_name, c.cli_full_name, c.cli_name_en, c.region, c.credit_level
            FROM uni_cli_contact cc
            JOIN uni_cli c ON cc.cli_id = c.cli_id
            WHERE {' AND '.join(where)}
            ORDER BY cc.mail_count DESC, cc.is_pi_recipient DESC, cc.id ASC
            {limit_sql}
            """,
            query_params,
        ).fetchall()
    return [dict(r) for r in rows]


def start_enrich_job(
    contact_ids: list[int],
    fields: list[str],
    account_id: str = "",
    overwrite: bool = False,
    auto_pick_missing: bool = False,
    cli_id: str = "",
    limit: int = 0,
    auto_save: bool = False,
    mode: str = "mail",
) -> tuple[bool, str, Optional[str]]:
    """启动后台 AI 匹配任务（mode='mail' 读过往邮件全面提取；mode='identity_only' 不读邮件极速批量修复姓名/英文名/专属简称）。"""
    clean_mode = "identity_only" if str(mode or "").strip().lower() == "identity_only" else "mail"
    if clean_mode == "identity_only":
        target_fields = [f for f in (fields or []) if f in IDENTITY_ONLY_KEYS]
        if not target_fields:
            return False, "请至少勾选「姓名 / 英文名 / 专属简称」中的 1 项", None
    else:
        target_fields = [f for f in (fields or []) if f in ALLOWED_ENRICH_KEYS]
        if not target_fields:
            return False, "请至少勾选 1 个需要 AI 匹配的字段", None

    if contact_ids:
        contacts = get_cli_contacts_by_ids(contact_ids)
    elif auto_pick_missing:
        if clean_mode == "identity_only":
            contacts = pick_contacts_for_identity_repair(target_fields, cli_id=cli_id, limit=limit, overwrite=overwrite)
        else:
            contacts = pick_contacts_for_auto_enrich(target_fields, cli_id=cli_id, limit=limit, overwrite=overwrite)
    else:
        return False, "请先勾选要匹配的联系人，或选择自动挑选联系人", None

    if not contacts:
        msg_empty = "没有找到已有称呼/姓名可修复的联系人" if clean_mode == "identity_only" else "没有找到符合条件（含往来邮件或已有称呼）的联系人"
        return False, msg_empty, None

    models = list_enabled_ai_models()
    model_label = ""
    if account_id:
        m = next((x for x in models if x["id"] == account_id), None)
        if not m:
            return False, "所选 AI 模型账号不存在或已停用，请重新选择", None
        model_label = f"{m['name']} ({m['model']})"
    elif models:
        m = models[0]
        model_label = f"{m['name']} ({m['model']})"
    else:
        return False, "尚未启用任何 AI 模型，请先到「系统设置 → AI 模型设置」启用账号", None

    job_id = "ENRICH-" + uuid.uuid4().hex[:10].upper()
    job_state: dict[str, Any] = {
        "job_id": job_id,
        "mode": clean_mode,
        "status": "running",
        "stop_requested": False,
        "fields": target_fields,
        "overwrite": bool(overwrite),
        "auto_save": bool(auto_save),
        "account_id": account_id,
        "model_label": model_label,
        "total": len(contacts),
        "done": 0,
        "matched": 0,
        "saved": 0,
        "unchanged": 0,
        "no_mail": 0,
        "failed": 0,
        "results": [],
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "_futures": [],
        "_pool": None,
    }

    with _JOBS_LOCK:
        running_job = next((j for j in _ENRICH_JOBS.values() if j.get("status") == "running"), None)
        if running_job:
            return False, f"已有正在运行的 AI 匹配任务（{running_job['job_id']}，{running_job['done']}/{running_job['total']}），请先等待完成或点击「停止」", None
        # 清理旧任务，最多保留最近 20 条
        if len(_ENRICH_JOBS) >= 20:
            oldest = sorted(_ENRICH_JOBS.keys(), key=lambda k: _ENRICH_JOBS[k].get("created_at", ""))[:5]
            for k in oldest:
                if _ENRICH_JOBS[k].get("status") != "running":
                    _ENRICH_JOBS.pop(k, None)
        _ENRICH_JOBS[job_id] = job_state

    def _worker():
        if clean_mode == "identity_only":
            # 无邮件极速模式：每批 15 位联系人打包单次请求 AI，绝不查 uni_mail
            batch_size = 15
            try:
                for i in range(0, len(contacts), batch_size):
                    if job_state["stop_requested"]:
                        break
                    chunk = contacts[i : i + batch_size]
                    batch_results = analyze_identity_batch(chunk, target_fields, account_id, overwrite)
                    if job_state["stop_requested"]:
                        break
                    for item_res in batch_results:
                        if job_state["stop_requested"]:
                            break
                        if item_res.get("status") == "error":
                            print(f"[AI-Identity] {job_id} {item_res.get('email')} 失败: {item_res.get('reason')}")
                        did_auto_save = False
                        if auto_save and not job_state["stop_requested"] and item_res.get("status") == "matched" and item_res.get("updates"):
                            try:
                                save_ret = apply_enriched_updates([{"id": item_res["id"], "updates": item_res["updates"]}])
                                if save_ret.get("updated", 0) > 0:
                                    item_res["auto_saved"] = True
                                    did_auto_save = True
                            except Exception as save_exc:
                                print(f"[AI-Identity] {job_id} 自动写入 {item_res.get('email')} 失败: {save_exc}")
                        with _JOBS_LOCK:
                            if job_state["stop_requested"]:
                                break
                            job_state["done"] += 1
                            st = item_res.get("status")
                            if st == "matched":
                                job_state["matched"] += 1
                                if did_auto_save:
                                    job_state["saved"] += 1
                            elif st == "unchanged":
                                job_state["unchanged"] += 1
                            elif st == "no_mail":
                                job_state["no_mail"] += 1
                            else:
                                job_state["failed"] += 1
                            job_state["results"].append(item_res)
                    time.sleep(0.05)
                with _JOBS_LOCK:
                    job_state["status"] = "stopped" if job_state["stop_requested"] else "completed"
            except Exception as e:
                print(f"[AI-Identity] {job_id} 后台线程异常: {e}")
                with _JOBS_LOCK:
                    if job_state["status"] != "stopped":
                        job_state["status"] = "failed"
                        job_state["error"] = str(e)
            return

        # AGY CLI 单路串行（防止多个重量级子进程拖垮 CPU/内存），API 通道保守 2 并发保护主服务与数据库连接池
        max_workers = 1 if ("agy" in model_label.lower() or not account_id) else 2

        def _run_one(contact_item: dict[str, Any]) -> Optional[dict[str, Any]]:
            if job_state["stop_requested"]:
                return None
            return analyze_single_contact(contact_item, target_fields, account_id, overwrite)

        pool = ThreadPoolExecutor(max_workers=max_workers)
        with _JOBS_LOCK:
            job_state["_pool"] = pool
        try:
            future_map = {}
            for c in contacts:
                if job_state["stop_requested"]:
                    break
                fut = pool.submit(_run_one, c)
                future_map[fut] = c
            with _JOBS_LOCK:
                job_state["_futures"] = list(future_map.keys())
                if job_state["stop_requested"]:
                    for pending in future_map:
                        if not pending.done():
                            pending.cancel()

            for fut in as_completed(future_map):
                if job_state["stop_requested"]:
                    for pending in future_map:
                        if not pending.done():
                            pending.cancel()
                    break
                if fut.cancelled():
                    continue
                try:
                    item_res = fut.result()
                except Exception as exc:
                    if job_state["stop_requested"]:
                        break
                    c = future_map[fut]
                    print(f"[AI-Enrich] {job_id} 处理 {c.get('email')} 异常: {exc}")
                    item_res = {
                        "id": c["id"],
                        "cli_id": c.get("cli_id", ""),
                        "cli_name": c.get("cli_name", ""),
                        "email": c.get("email", ""),
                        "status": "error",
                        "reason": str(exc),
                        "current": {},
                        "suggested": {},
                        "updates": {},
                    }
                if item_res is None or job_state["stop_requested"]:
                    continue
                if item_res.get("status") == "error":
                    print(f"[AI-Enrich] {job_id} {item_res.get('email')} 失败: {item_res.get('reason')}")
                did_auto_save = False
                if auto_save and not job_state["stop_requested"] and item_res.get("status") == "matched" and item_res.get("updates"):
                    try:
                        save_ret = apply_enriched_updates([{"id": item_res["id"], "updates": item_res["updates"]}])
                        if save_ret.get("updated", 0) > 0:
                            item_res["auto_saved"] = True
                            did_auto_save = True
                    except Exception as save_exc:
                        print(f"[AI-Enrich] {job_id} 自动写入 {item_res.get('email')} 失败: {save_exc}")
                with _JOBS_LOCK:
                    if job_state["stop_requested"]:
                        break
                    job_state["done"] += 1
                    st = item_res.get("status")
                    if st == "matched":
                        job_state["matched"] += 1
                        if did_auto_save:
                            job_state["saved"] += 1
                    elif st == "unchanged":
                        job_state["unchanged"] += 1
                    elif st == "no_mail":
                        job_state["no_mail"] += 1
                    else:
                        job_state["failed"] += 1
                    job_state["results"].append(item_res)
                # 短暂礼让主线程与数据库连接池，防止全量批量匹配影响主服务响应
                time.sleep(0.05)
            with _JOBS_LOCK:
                job_state["status"] = "stopped" if job_state["stop_requested"] else "completed"
        except Exception as e:
            print(f"[AI-Enrich] {job_id} 后台线程异常: {e}")
            with _JOBS_LOCK:
                if job_state["status"] != "stopped":
                    job_state["status"] = "failed"
                    job_state["error"] = str(e)
        finally:
            with _JOBS_LOCK:
                job_state["_futures"] = []
                job_state["_pool"] = None
            # 若是主动中止，立刻取消所有未启动任务并不阻塞等待正在执行中的远端超时
            pool.shutdown(wait=not job_state["stop_requested"], cancel_futures=bool(job_state["stop_requested"]))

    threading.Thread(target=_worker, daemon=True, name=f"ai-enrich-{job_id}").start()
    return True, f"已启动 AI 自动匹配（共 {len(contacts)} 位联系人）", job_id


def get_enrich_job(job_id: str, since: int = 0) -> Optional[dict[str, Any]]:
    with _JOBS_LOCK:
        job = _ENRICH_JOBS.get(job_id)
        if not job:
            return None
        all_results = job["results"]
        start_idx = max(0, min(len(all_results), int(since or 0)))
        return {
            "job_id": job["job_id"],
            "status": job["status"],
            "fields": list(job["fields"]),
            "overwrite": job["overwrite"],
            "auto_save": job.get("auto_save", False),
            "model_label": job["model_label"],
            "total": job["total"],
            "done": job["done"],
            "matched": job["matched"],
            "saved": job.get("saved", 0),
            "unchanged": job["unchanged"],
            "no_mail": job["no_mail"],
            "failed": job["failed"],
            "results": list(all_results[start_idx:]),
            "start_index": start_idx,
            "next_index": len(all_results),
            "error": job.get("error", ""),
        }


def stop_enrich_job(job_id: str) -> bool:
    futures_to_cancel = []
    pool_ref = None
    with _JOBS_LOCK:
        job = _ENRICH_JOBS.get(job_id)
        if not job or job["status"] != "running":
            return False
        job["stop_requested"] = True
        job["status"] = "stopped"
        futures_to_cancel = list(job.get("_futures") or [])
        pool_ref = job.get("_pool")

    for fut in futures_to_cancel:
        try:
            if not fut.done():
                fut.cancel()
        except Exception:
            pass
    if pool_ref is not None:
        try:
            pool_ref.shutdown(wait=False, cancel_futures=True)
        except Exception:
            pass
    return True


def apply_enriched_updates(items: list[dict[str, Any]]) -> dict[str, Any]:
    """将用户预览确认后的 AI 建议字段批量写回 uni_cli_contact（严格白名单，绝不改 is_pi_recipient）。"""
    updated = 0
    errors: list[str] = []
    for raw in (items or []):
        cid = raw.get("id")
        if not str(cid or "").strip().isdigit():
            continue
        fields_dict = raw.get("updates") or {}
        if not isinstance(fields_dict, dict):
            continue
        safe_data: dict[str, Any] = {}
        for k, v in fields_dict.items():
            if k not in ALLOWED_ENRICH_KEYS:
                continue
            if k == "is_key":
                safe_data[k] = 1 if int(v or 0) == 1 else 0
            elif k == "lang":
                lv = str(v or "").strip().upper()
                if lv in _VALID_LANGS:
                    safe_data[k] = lv
            else:
                safe_data[k] = str(v or "").strip()
        if not safe_data:
            continue
        ok, msg = update_cli_contact(int(cid), safe_data, replace_pi=False)
        if ok:
            updated += 1
        else:
            errors.append(f"ID={cid}: {msg}")
    return {
        "success": True,
        "updated_count": updated,
        "errors": errors,
        "message": f"已成功应用 {updated} 位联系人的 AI 匹配结果" + (f"（{len(errors)} 条失败）" if errors else ""),
    }
