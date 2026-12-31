"""老客户 AI 个性化营销邮件引擎（固定骨架 + AI 微槽位 + 6 道自动质检门禁）。

核心防幻觉设计：
1. 80% 邮件骨架（卖点、交期承诺、CTA、底部 HTML 签名）由业务事先审定锁死，AI 无权修改；
2. 硬事实（公司名、联系人、历史品牌/料号）由 Python 直接从数据库确定性填入，AI 不拼写料号；
3. AI 仅生成 1 句 15~35 词的「个性化开场定制句（ai_hook）」和可选短主题后缀；
4. 6 道程序自动质检门禁：拦截编造价格/陌生料号、语种错误、占位符残留、AI 模板腔/垃圾词；
5. 资料不足自动走安全兜底句，黑名单/冷却期/近期已回复客户直接跳过不消耗 Token。
"""

from __future__ import annotations

import html as _html
import json
import os
import re
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from Sills.ai_agent_config import call_active_ai_agent, get_active_ai_agent
from Sills.base import gen_unique_id, get_db_connection
from Sills.db_email_log import get_recently_sent_emails
from Sills.db_email_task import get_task_by_id
from Sills.db_email_task_item import (
    create_ai_marketing_task,
    get_blacklisted_email_set,
    get_recent_replied_email_set,
    get_task_item_by_id,
    get_task_item_stats,
    get_task_items,
    list_old_customer_recipients,
    save_task_items,
    update_task_item,
)
from Sills.db_mail_sync import get_signature

# 默认老客户骨架预设（带 {{AI_开场定制句}} 槽位）
DEFAULT_SKELETONS: Dict[str, Dict[str, Any]] = {
    "old_reactivate": {
        "label": "老客户复购 / 现货交期同步",
        "subject_tpl": "{历史品牌} supply & lead time update - {公司名}",
        "body_tpl": (
            "Hi {联系人},\n\n"
            "{{AI_开场定制句}}\n\n"
            "We recently updated our direct allocation and spot stock for {历史品牌} and related components, "
            "with shorter lead times for regular production orders.\n\n"
            "If you have any upcoming BOM or tight-lead-time part numbers this week, "
            "feel free to reply with 1-2 MPNs and we can share a quick backup quote for reference."
        ),
        "fallback_hooks": {
            "en": "Hope your current production schedule at {公司名} is going smoothly.",
            "ko": "{公司名}의 최근 생산 및 자재 수급 일정이 순조롭게 진행되고 있기를 바랍니다.",
            "ja": "{公司名}様の最近の生産・調達スケジュールが順調に進んでおりますことをお祈り申し上げます。",
            "zh": "希望 {公司名} 近期生产与备料进展顺利，同步一下我们最新的优势渠道交期。",
        },
    },
    "dormant_quote": {
        "label": "沉睡询价唤醒",
        "subject_tpl": "Quick follow-up on {历史品牌} pricing - {公司名}",
        "body_tpl": (
            "Hi {联系人},\n\n"
            "{{AI_开场定制句}}\n\n"
            "Market pricing and factory lead times on several {历史品牌} series have eased recently, "
            "so we wanted to check if your team still has active demand or needs a refreshed comparison quote.\n\n"
            "Just reply with the part numbers if you'd like an updated sheet."
        ),
        "fallback_hooks": {
            "en": "Touching base regarding the components we previously quoted for {公司名}.",
            "ko": "이전에 {公司名}에 견적 드렸던 부품 건 관련하여 최신 납기 및 단가 동향을 공유드립니다.",
            "ja": "以前{公司名}様へお見積りいたしました部品につきまして、最新の納期・市況をご案内いたします。",
            "zh": "跟进一下之前为 {公司名} 报过价的物料需求，近期渠道交期与价格有明显优化。",
        },
    },
}

_BANNED_PHRASES = (
    "i hope this email finds you well",
    "hope this email finds you well",
    "we are a leading distributor",
    "best-in-class",
    "synergy",
    "free!!!",
    "100% guarantee",
    "hot stock!!!",
    "act now",
    "limited time offer",
)
_RESIDUAL_PLACEHOLDER_RE = re.compile(r"\{\{[^}]+\}\}|\{[公司名联系人历史品牌料号a-zA-Z_]+\}|\[(?:Name|Company|MPN|Brand)\]", re.IGNORECASE)
_PRICE_PROMISE_RE = re.compile(r"(?:\$|USD|RMB|CNY|KRW|JPY|¥|₩)\s*\d+(?:\.\d+)?", re.IGNORECASE)
_MPN_LIKE_RE = re.compile(r"\b[A-Z]{2,}[0-9]{2,}[A-Z0-9#\-/]{1,}\b")
_HANGUL_RE = re.compile(r"[\uac00-\ud7af]")
_KANA_RE = re.compile(r"[\u3040-\u30ff]")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")

# 批量生成后台任务状态表
_GEN_LOCK = threading.Lock()
_GEN_JOBS: Dict[str, Dict[str, Any]] = {}
_GEN_STOP_EVENTS: Dict[str, threading.Event] = {}


def infer_language_from_region(region: str, language_mode: str = "auto") -> str:
    """按语种策略和客户地区推断目标语言代码（ko/ja/en/zh）。"""
    mode = (language_mode or "auto").strip().lower()
    if mode in ("en", "ko", "ja", "zh"):
        return mode
    reg = (region or "").strip().lower()
    if any(k in reg for k in ("韩", "korea", "kr", "한국")):
        return "ko"
    if any(k in reg for k in ("日", "japan", "jp", "日本")):
        return "ja"
    if any(k in reg for k in ("中", "china", "香港", "台湾", "hk", "tw", "cn")):
        return "zh"
    return "en"


def build_old_customer_context(recipient: Dict[str, Any], language_mode: str = "auto") -> Dict[str, Any]:
    """聚合老客户四维业务上下文（本地 Markdown 档案 + 历史报价 + 历史订单 + 近期往来邮件）。"""
    cli_id = str(recipient.get("cli_id") or "").strip()
    region = str(recipient.get("region") or "").strip()
    lang = infer_language_from_region(region, language_mode)

    profile_excerpt = ""
    profile_path = str(recipient.get("profile_doc_path") or "").strip()
    if profile_path and os.path.isfile(profile_path):
        try:
            with open(profile_path, "r", encoding="utf-8", errors="replace") as f:
                profile_excerpt = f.read(1400).strip()
        except Exception:
            profile_excerpt = ""

    offers: List[Dict[str, Any]] = []
    orders: List[Dict[str, Any]] = []
    mails: List[Dict[str, Any]] = []

    if cli_id:
        with get_db_connection() as conn:
            try:
                rows = conn.execute(
                    """
                    SELECT quoted_mpn, quoted_brand, offer_date, status
                    FROM uni_offer
                    WHERE cli_id = ?
                    ORDER BY created_at DESC
                    LIMIT 8
                    """,
                    (cli_id,),
                ).fetchall()
                offers = [{k: ("" if v is None else str(v)) for k, v in dict(r).items()} for r in rows]
            except Exception:
                pass

            try:
                rows = conn.execute(
                    """
                    SELECT order_no, order_date, status
                    FROM uni_order
                    WHERE cli_id = ?
                    ORDER BY created_at DESC
                    LIMIT 4
                    """,
                    (cli_id,),
                ).fetchall()
                orders = [{k: ("" if v is None else str(v)) for k, v in dict(r).items()} for r in rows]
            except Exception:
                pass

            try:
                rows = conn.execute(
                    """
                    SELECT subject, is_sent, COALESCE(received_at, sent_at, created_at) AS dt
                    FROM uni_mail
                    WHERE cli_id = ? AND COALESCE(is_deleted, 0) = 0
                    ORDER BY id DESC
                    LIMIT 4
                    """,
                    (cli_id,),
                ).fetchall()
                mails = [{k: ("" if v is None else str(v)) for k, v in dict(r).items()} for r in rows]
            except Exception:
                pass

    known_brands: List[str] = []
    known_mpns: List[str] = []
    for o in offers:
        b = (o.get("quoted_brand") or "").strip()
        m = (o.get("quoted_mpn") or "").strip()
        if b and b not in known_brands:
            known_brands.append(b)
        if m and m not in known_mpns:
            known_mpns.append(m)

    badges: List[str] = []
    if profile_excerpt:
        badges.append("客户档案")
    if offers:
        badges.append(f"历史报价({len(offers)})")
    if orders:
        badges.append(f"历史订单({len(orders)})")
    if mails:
        badges.append(f"往来邮件({len(mails)})")

    summary_parts = []
    if known_brands:
        summary_parts.append("常询品牌: " + ", ".join(known_brands[:4]))
    if known_mpns:
        summary_parts.append("代表料号: " + ", ".join(known_mpns[:3]))
    if orders:
        summary_parts.append(f"最近订单: {orders[0].get('order_no')} ({orders[0].get('order_date', '')[:10]})")
    if mails and mails[0].get("subject"):
        summary_parts.append(f"最近邮件: {mails[0]['subject'][:40]}")
    if not summary_parts:
        summary_parts.append("资料较少（自动走安全兜底）")

    has_rich_context = bool(profile_excerpt or offers or orders or mails)

    return {
        "cli_id": cli_id,
        "contact_id": str(recipient.get("contact_id") or ""),
        "email": str(recipient.get("email") or "").strip().lower(),
        "company_name": str(recipient.get("company_name") or recipient.get("cli_name") or "").strip(),
        "contact_name": str(recipient.get("contact_name") or "").strip(),
        "region": region,
        "language": lang,
        "profile_excerpt": profile_excerpt,
        "offers": offers,
        "orders": orders,
        "mails": mails,
        "known_brands": known_brands,
        "known_mpns": known_mpns,
        "source_badges": badges if badges else ["基础资料"],
        "context_summary": " | ".join(summary_parts),
        "has_rich_context": has_rich_context,
    }


def _default_contact_salutation(ctx: Dict[str, Any]) -> str:
    short = (ctx.get("salutation_short") or "").strip()
    if short:
        return short
    sal = (ctx.get("salutation") or "").strip()
    if sal:
        return sal
    cname = (ctx.get("contact_name") or "").strip()
    if cname:
        return cname
    lang = ctx.get("language", "en")
    if lang == "ko":
        return "담당자님"
    if lang == "ja":
        return "担当者様"
    return "Project Manager"


def _apply_deterministic_fields(text: str, ctx: Dict[str, Any]) -> str:
    """将硬事实占位符（公司名/联系人/历史品牌/历史料号）由 Python 确定性填充。"""
    company = ctx.get("company_name") or ""
    contact = _default_contact_salutation(ctx)
    brands_str = " / ".join((ctx.get("known_brands") or [])[:2]) or "electronic components"
    mpns_str = ", ".join((ctx.get("known_mpns") or [])[:2]) or "your regular parts"

    out = str(text or "")
    out = out.replace("{公司名}", company).replace("@#", company)
    out = out.replace("{联系人}", contact).replace("{称呼}", contact).replace("{简称}", contact).replace("%#", contact)
    out = out.replace("{历史品牌}", brands_str)
    out = out.replace("{历史料号}", mpns_str)
    return out


def get_safe_fallback_hook(strategy: str, ctx: Dict[str, Any], custom_fallback: str = "") -> str:
    """获取安全兜底开场句（已填好公司名等硬事实）。"""
    if (custom_fallback or "").strip():
        return _apply_deterministic_fields(custom_fallback.strip(), ctx)
    preset = DEFAULT_SKELETONS.get(strategy) or DEFAULT_SKELETONS["old_reactivate"]
    lang = ctx.get("language", "en")
    tpl = preset["fallback_hooks"].get(lang) or preset["fallback_hooks"]["en"]
    return _apply_deterministic_fields(tpl, ctx)


def render_skeleton_email(
    subject_tpl: str,
    body_tpl: str,
    ctx: Dict[str, Any],
    hook_text: str,
    append_signature: bool = True,
    signature_html: Optional[str] = None,
    highlight_ai: bool = False,
    subject_override: str = "",
) -> Tuple[str, str]:
    """用确定性硬事实 + 受控短槽位渲染最终标题与轻量 HTML 正文。"""
    raw_subj = subject_override.strip() if subject_override and subject_override.strip() else subject_tpl
    subject = _apply_deterministic_fields(raw_subj, ctx).strip()
    subject = re.sub(r"\s+", " ", subject)

    raw_body = _apply_deterministic_fields(body_tpl, ctx)
    is_html_tpl = bool(re.search(r"<(?:div|p|br|table|span|a)\b", raw_body, re.IGNORECASE))

    safe_hook_escaped = _html.escape(hook_text.strip())
    if highlight_ai:
        hook_html = (
            f'<span class="ai-hook-hl" style="background:rgba(59,130,246,0.16);'
            f'border-bottom:2px solid #3b82f6;padding:1px 4px;border-radius:4px;">'
            f"{safe_hook_escaped}</span>"
        )
    else:
        hook_html = safe_hook_escaped

    slot_marker = "{{AI_开场定制句}}"
    if is_html_tpl:
        if slot_marker in raw_body:
            body_html = raw_body.replace(slot_marker, hook_html)
        else:
            body_html = f"<div style=\"margin-bottom:10px;\">{hook_html}</div>" + raw_body
    else:
        placeholder_token = "__UNI_AI_HOOK_SLOT__"
        if slot_marker in raw_body:
            temp = raw_body.replace(slot_marker, placeholder_token)
        else:
            temp = placeholder_token + "\n\n" + raw_body
        escaped = _html.escape(temp).replace("\r\n", "\n").replace("\n", "<br>")
        body_html = (
            '<div style="font-family:Arial,Helvetica,sans-serif;font-size:13.5px;'
            'line-height:1.65;color:#111827;">'
            + escaped.replace(placeholder_token, hook_html)
            + "</div>"
        )

    if append_signature:
        sig = signature_html if signature_html is not None else get_signature()
        if sig and sig.strip():
            body_html = body_html + '<div style="margin-top:16px;">' + sig + "</div>"

    return subject, body_html


def run_quality_gate(
    subject: str,
    ai_hook: str,
    body_html: str,
    ctx: Dict[str, Any],
    campaign_brief: str = "",
) -> Tuple[str, List[str]]:
    """6 道程序化自动质检门禁，返回 ('pass' | 'warning', warnings_list)。"""
    warnings: List[str] = []
    hook = (ai_hook or "").strip()
    subj = (subject or "").strip()

    # 1. 占位符残留校验
    plain_body = re.sub(r"<[^>]+>", " ", body_html or "")
    if _RESIDUAL_PLACEHOLDER_RE.search(subj) or _RESIDUAL_PLACEHOLDER_RE.search(plain_body):
        warnings.append("存在未替换的占位符残留")

    # 2. 长度校验
    if not hook or len(hook) < 10:
        warnings.append("AI 开场句过短或为空")
    elif len(hook) > 280:
        warnings.append(f"AI 开场句偏长（{len(hook)} 字符）")
    if len(subj) < 4 or len(subj) > 110:
        warnings.append("邮件主题长度异常")

    # 3. 禁用 AI 模板腔与垃圾词校验
    low_hook = hook.lower()
    low_subj = subj.lower()
    for phrase in _BANNED_PHRASES:
        if phrase in low_hook or phrase in low_subj:
            warnings.append(f"命中垃圾词或 AI 模板腔：{phrase}")
            break
    if "!!!" in subj or "!!!" in hook:
        warnings.append("包含连续感叹号（易进垃圾箱）")

    # 4. 防编造价格与陌生料号校验
    allowed_corpus = " ".join([
        campaign_brief or "",
        ctx.get("profile_excerpt") or "",
        " ".join(ctx.get("known_mpns") or []),
        " ".join(ctx.get("known_brands") or []),
    ]).upper()
    if _PRICE_PROMISE_RE.search(hook) and not _PRICE_PROMISE_RE.search(campaign_brief or ""):
        warnings.append("AI 开场句疑似编造具体价格/币种承诺")
    for mpn in _MPN_LIKE_RE.findall(hook):
        if mpn.upper() not in allowed_corpus:
            warnings.append(f"出现上下文中不存在的料号：{mpn}")
            break

    # 5. 语种匹配校验
    lang = ctx.get("language", "en")
    if lang == "en":
        if _CJK_RE.search(hook) or _HANGUL_RE.search(hook) or _KANA_RE.search(hook):
            warnings.append("目标语种为英文，但开场句混入中日韩字符")
    elif lang == "ko":
        if _CJK_RE.search(hook):
            warnings.append("目标语种为韩语，但开场句混入中文字符")
    elif lang == "ja":
        if not _KANA_RE.search(hook) and _CJK_RE.search(hook):
            warnings.append("目标语种为日语，但开场句缺少日文假名（疑似纯中文）")
    elif lang == "zh":
        if not _CJK_RE.search(hook):
            warnings.append("目标语种为中文，但开场句不含中文")

    return ("warning" if warnings else "pass"), warnings


def _call_ai_for_micro_hook(
    ctx: Dict[str, Any],
    campaign_brief: str,
    strategy: str,
    account_id: str,
    extra_instruction: str = "",
) -> Tuple[bool, str, str, str]:
    """仅向 AI 请求 1 句受控短开场（ai_hook），返回 (ok, hook, model_label, err)。"""
    lang_map = {
        "en": "English (concise, natural B2B peer tone)",
        "ko": "Korean (polite business Korean, 존댓말)",
        "ja": "Japanese (polite business Japanese, 敬語)",
        "zh": "Simplified Chinese (简洁专业外贸商务中文)",
    }
    target_lang_desc = lang_map.get(ctx.get("language", "en"), lang_map["en"])

    system_prompt = (
        "You write ONLY ONE short personalized opening sentence (15-35 words) for an existing B2B "
        "electronic components customer email.\n"
        "STRICT RULES:\n"
        "1. Output ONLY strict JSON: {\"ai_hook\": \"...\"}\n"
        "2. Write strictly in the requested target language.\n"
        "3. Sound like a sharp human account manager who knows their past inquiries/orders.\n"
        "4. NEVER invent part numbers, stock quantities, or prices not present in the provided context.\n"
        "5. NEVER use clichés like 'I hope this email finds you well', 'leading distributor', 'synergy', or exclamation spam.\n"
        "6. Do NOT include greeting ('Hi ...') or sign-off; output ONLY the single opening sentence."
    )

    user_parts = [
        f"Target Language: {target_lang_desc}",
        f"Strategy: {strategy}",
        f"Customer Company: {ctx.get('company_name')} (Region: {ctx.get('region') or 'Unknown'})",
        f"Past Quoted Brands: {', '.join(ctx.get('known_brands') or []) or 'None'}",
        f"Past Quoted MPNs (do not alter suffixes): {', '.join((ctx.get('known_mpns') or [])[:4]) or 'None'}",
        f"Recent Email Subjects: {' ; '.join(m.get('subject','')[:50] for m in (ctx.get('mails') or [])[:3]) or 'None'}",
        f"Campaign Focus from Sales Manager: {campaign_brief or 'General supply & lead-time update'}",
    ]
    if ctx.get("profile_excerpt"):
        user_parts.append("Customer Profile Summary:\n" + ctx["profile_excerpt"][:700])
    if extra_instruction:
        user_parts.append(f"Revision Instruction: {extra_instruction}")

    ok, raw_text, meta = call_active_ai_agent(
        system_prompt=system_prompt,
        user_prompt="\n".join(user_parts),
        max_tokens=400,
        temperature=0.35,
        timeout=45,
        prefer_provider="",
        account_id=account_id,
        allow_tools=False,
    )
    model_label = f"{meta.get('account_name', '')} ({meta.get('model', '')})".strip(" ()")
    if not ok:
        return False, "", model_label, raw_text

    cleaned = raw_text.strip()
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", cleaned)
    if fence:
        cleaned = fence.group(1).strip()
    hook = ""
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            hook = str(parsed.get("ai_hook") or "").strip()
    except Exception:
        # 兜底提取第一行非空文本
        lines = [ln.strip().strip('"').strip("'") for ln in cleaned.splitlines() if ln.strip()]
        hook = lines[0] if lines else ""

    if not hook:
        return False, "", model_label, "AI 返回内容为空"
    return True, hook, model_label, ""


def generate_single_customer_item(
    recipient: Dict[str, Any],
    subject_tpl: str,
    body_tpl: str,
    campaign_brief: str,
    strategy: str = "old_reactivate",
    language_mode: str = "auto",
    account_id: str = "",
    fallback_hook_tpl: str = "",
    append_signature: bool = True,
    signature_html: Optional[str] = None,
    highlight_ai: bool = False,
    extra_instruction: str = "",
) -> Dict[str, Any]:
    """为单个老客户生成一对一邮件条目并执行 6 道自动质检（最多自动重试 1 次）。"""
    ctx = build_old_customer_context(recipient, language_mode=language_mode)
    safe_hook = get_safe_fallback_hook(strategy, ctx, fallback_hook_tpl)

    # 规则 6：老客户既无档案又无报价/订单/邮件历史 → 直接走安全兜底，绝不让 AI 硬编
    if not ctx["has_rich_context"] and not extra_instruction:
        subj, body_html = render_skeleton_email(
            subject_tpl, body_tpl, ctx, safe_hook,
            append_signature=append_signature, signature_html=signature_html, highlight_ai=highlight_ai,
        )
        q_status, warnings = run_quality_gate(subj, safe_hook, body_html, ctx, campaign_brief)
        return {
            "item_id": gen_unique_id("EI"),
            **{k: ctx[k] for k in ("cli_id", "contact_id", "email", "company_name", "contact_name", "region", "language", "context_summary", "source_badges")},
            "ai_hook": safe_hook,
            "subject": subj,
            "body_html": body_html,
            "used_fallback": True,
            "quality_status": q_status,
            "quality_warnings": warnings,
            "review_status": "warning" if q_status == "warning" else "approved",
            "ai_model": "安全兜底模板（资料不足）",
            "error_msg": "",
        }

    hook = ""
    model_label = ""
    last_err = ""
    q_status = "warning"
    warnings: List[str] = []
    subj = ""
    body_html = ""

    # 最多尝试 2 次（首轮 + 质检未通过自动纠正重试 1 次）
    retry_note = extra_instruction
    for _attempt in range(2):
        ok, cand_hook, model_label, err = _call_ai_for_micro_hook(
            ctx=ctx,
            campaign_brief=campaign_brief,
            strategy=strategy,
            account_id=account_id,
            extra_instruction=retry_note,
        )
        if not ok:
            last_err = err
            break
        hook = cand_hook
        subj, body_html = render_skeleton_email(
            subject_tpl, body_tpl, ctx, hook,
            append_signature=append_signature, signature_html=signature_html, highlight_ai=highlight_ai,
        )
        q_status, warnings = run_quality_gate(subj, hook, body_html, ctx, campaign_brief)
        if q_status == "pass":
            break
        retry_note = (extra_instruction + " ; " if extra_instruction else "") + "Fix issues: " + "; ".join(warnings)

    if not hook:
        # AI 调用异常时使用安全兜底并标黄提醒
        subj, body_html = render_skeleton_email(
            subject_tpl, body_tpl, ctx, safe_hook,
            append_signature=append_signature, signature_html=signature_html, highlight_ai=highlight_ai,
        )
        return {
            "item_id": gen_unique_id("EI"),
            **{k: ctx[k] for k in ("cli_id", "contact_id", "email", "company_name", "contact_name", "region", "language", "context_summary", "source_badges")},
            "ai_hook": safe_hook,
            "subject": subj,
            "body_html": body_html,
            "used_fallback": True,
            "quality_status": "warning",
            "quality_warnings": [f"AI 生成异常已切安全兜底：{last_err[:120]}"],
            "review_status": "warning",
            "ai_model": model_label or "fallback",
            "error_msg": last_err[:200],
        }

    return {
        "item_id": gen_unique_id("EI"),
        **{k: ctx[k] for k in ("cli_id", "contact_id", "email", "company_name", "contact_name", "region", "language", "context_summary", "source_badges")},
        "ai_hook": hook,
        "subject": subj,
        "body_html": body_html,
        "used_fallback": False,
        "quality_status": q_status,
        "quality_warnings": warnings,
        "review_status": "warning" if q_status == "warning" else "approved",
        "ai_model": model_label,
        "error_msg": "",
    }


def generate_sample_preview(params: Dict[str, Any]) -> Dict[str, Any]:
    """Step 2：自动挑选最多 5 个代表性老客户试跑样本，返回带高亮 AI 句的渲染预览。"""
    pool = list_old_customer_recipients(
        region=str(params.get("region") or ""),
        has_profile_only=bool(params.get("has_profile_only", False)),
        has_history_only=bool(params.get("has_history_only", False)),
        search_kw=str(params.get("search_kw") or ""),
        limit=500,
    )
    recipients = pool["recipients"]
    if not recipients:
        return {"success": False, "message": "当前筛选条件下没有可发送的老客户邮箱"}

    # 优先选覆盖不同地区且有档案/历史数据的代表性样本，不足 5 个再补齐
    rich = [r for r in recipients if r["has_profile"] or (r["quote_count"] + r["order_count"]) > 0]
    sparse = [r for r in recipients if r not in rich]
    picked: List[Dict[str, Any]] = []
    seen_regions = set()
    for r in rich:
        reg = r.get("region") or ""
        if reg not in seen_regions and len(picked) < 4:
            picked.append(r)
            seen_regions.add(reg)
    for r in rich + sparse:
        if len(picked) >= 5:
            break
        if r not in picked:
            picked.append(r)

    sig_html = get_signature() if params.get("append_signature", True) else ""
    samples = []
    for r in picked:
        item = generate_single_customer_item(
            recipient=r,
            subject_tpl=str(params.get("subject_tpl") or ""),
            body_tpl=str(params.get("body_tpl") or ""),
            campaign_brief=str(params.get("campaign_brief") or ""),
            strategy=str(params.get("strategy") or "old_reactivate"),
            language_mode=str(params.get("language_mode") or "auto"),
            account_id=str(params.get("account_id") or ""),
            fallback_hook_tpl=str(params.get("fallback_hook_tpl") or ""),
            append_signature=bool(params.get("append_signature", True)),
            signature_html=sig_html,
            highlight_ai=True,
        )
        samples.append(item)

    return {
        "success": True,
        "total_matched": pool["total"],
        "samples": samples,
    }


def start_batch_generation(params: Dict[str, Any]) -> Tuple[bool, str, Optional[str]]:
    """Step 3：创建 AI 个性化老客户任务并在后台并发生成全部草稿与自动质检。"""
    task_name = str(params.get("task_name") or "").strip() or f"老客户AI营销_{datetime.now().strftime('%m%d_%H%M')}"
    account_ids = params.get("account_ids") or []
    if not account_ids:
        return False, "请至少选择一个发件人账号", None

    pool = list_old_customer_recipients(
        region=str(params.get("region") or ""),
        has_profile_only=bool(params.get("has_profile_only", False)),
        has_history_only=bool(params.get("has_history_only", False)),
        search_kw=str(params.get("search_kw") or ""),
        limit=int(params.get("max_recipients") or 500),
    )
    recipients = pool["recipients"]
    if not recipients:
        return False, "当前筛选条件下没有可发送的老客户邮箱", None

    interval_min = max(5, int(params.get("interval_min") or 25))
    interval_max = max(interval_min, int(params.get("interval_max") or 75))
    skip_enabled = 1 if params.get("skip_enabled", True) else 0
    skip_days = max(1, int(params.get("skip_days") or 7))
    replied_skip_days = max(0, int(params.get("replied_skip_days") or 14))
    daily_limit = max(10, int(params.get("daily_limit_per_account") or 200))

    meta = {
        "ai_personalized": True,
        "strategy": str(params.get("strategy") or "old_reactivate"),
        "language_mode": str(params.get("language_mode") or "auto"),
        "campaign_brief": str(params.get("campaign_brief") or ""),
        "ai_account_id": str(params.get("account_id") or ""),
        "fallback_hook_tpl": str(params.get("fallback_hook_tpl") or ""),
        "append_signature": bool(params.get("append_signature", True)),
        "interval_min": interval_min,
        "interval_max": interval_max,
        "replied_skip_days": replied_skip_days,
    }

    ok, task_id_or_err = create_ai_marketing_task(
        task_name=task_name,
        account_ids=account_ids,
        subject_tpl=str(params.get("subject_tpl") or ""),
        body_tpl=str(params.get("body_tpl") or ""),
        meta=meta,
        total_count=len(recipients),
        send_interval=int((interval_min + interval_max) / 2),
        skip_enabled=skip_enabled,
        skip_days=skip_days,
        daily_limit_per_account=daily_limit,
    )
    if not ok:
        return False, task_id_or_err, None

    task_id = task_id_or_err
    stop_ev = threading.Event()
    with _GEN_LOCK:
        _GEN_STOP_EVENTS[task_id] = stop_ev
        _GEN_JOBS[task_id] = {
            "task_id": task_id,
            "running": True,
            "status": "running",
            "total": len(recipients),
            "done": 0,
            "approved": 0,
            "warning": 0,
            "skipped": 0,
            "message": "正在初始化黑名单与冷却过滤...",
        }

    def _worker() -> None:
        try:
            blacklist = get_blacklisted_email_set()
            recent_sent = get_recently_sent_emails(skip_days) if skip_enabled else set()
            recent_replied = get_recent_replied_email_set(replied_skip_days) if replied_skip_days > 0 else set()
            sig_html = get_signature() if meta["append_signature"] else ""

            items: List[Dict[str, Any]] = []
            to_generate: List[Dict[str, Any]] = []

            for r in recipients:
                em = str(r.get("email") or "").strip().lower()
                skip_reason = ""
                if em in blacklist:
                    skip_reason = "命中邮件黑名单"
                elif em in recent_sent:
                    skip_reason = f"最近 {skip_days} 天内已发送（冷却跳过）"
                elif em in recent_replied:
                    skip_reason = f"最近 {replied_skip_days} 天内有来信/已回复（防打扰跳过）"

                if skip_reason:
                    items.append({
                        "item_id": gen_unique_id("EI"),
                        "cli_id": r.get("cli_id", ""),
                        "contact_id": r.get("contact_id", ""),
                        "email": em,
                        "company_name": r.get("company_name", ""),
                        "contact_name": r.get("contact_name", ""),
                        "region": r.get("region", ""),
                        "language": infer_language_from_region(r.get("region", ""), meta["language_mode"]),
                        "context_summary": skip_reason,
                        "source_badges": ["自动跳过"],
                        "ai_hook": "",
                        "subject": "(已自动跳过)",
                        "body_html": "",
                        "used_fallback": False,
                        "quality_status": "skipped",
                        "quality_warnings": [skip_reason],
                        "review_status": "skipped",
                        "ai_model": "",
                        "error_msg": "",
                    })
                else:
                    to_generate.append(r)

            with _GEN_LOCK:
                _GEN_JOBS[task_id]["done"] = len(items)
                _GEN_JOBS[task_id]["skipped"] = len(items)
                _GEN_JOBS[task_id]["message"] = f"已过滤 {len(items)} 封，正在生成 {len(to_generate)} 封个性化草稿..."

            # 判断并发度：API 模型 3 并发提速，AGY CLI 串行防资源竞争
            chosen_acc = get_active_ai_agent(account_id=meta["ai_account_id"])
            is_agy_cli = bool(
                chosen_acc
                and str(chosen_acc.get("provider") or "").lower() == "agy"
                and not str(chosen_acc.get("api_key") or "").strip()
            )
            max_workers = 1 if is_agy_cli else 3

            def _gen_one(rec: Dict[str, Any]) -> Optional[Dict[str, Any]]:
                if stop_ev.is_set():
                    return None
                return generate_single_customer_item(
                    recipient=rec,
                    subject_tpl=str(params.get("subject_tpl") or ""),
                    body_tpl=str(params.get("body_tpl") or ""),
                    campaign_brief=meta["campaign_brief"],
                    strategy=meta["strategy"],
                    language_mode=meta["language_mode"],
                    account_id=meta["ai_account_id"],
                    fallback_hook_tpl=meta["fallback_hook_tpl"],
                    append_signature=meta["append_signature"],
                    signature_html=sig_html,
                    highlight_ai=False,
                )

            with ThreadPoolExecutor(max_workers=max_workers) as ex:
                futs = [ex.submit(_gen_one, rec) for rec in to_generate]
                for fut in as_completed(futs):
                    res = fut.result()
                    if res is None:
                        continue
                    items.append(res)
                    with _GEN_LOCK:
                        job = _GEN_JOBS[task_id]
                        job["done"] = len(items)
                        if res["review_status"] == "approved":
                            job["approved"] += 1
                        elif res["review_status"] == "warning":
                            job["warning"] += 1
                        else:
                            job["skipped"] += 1
                        job["message"] = f"已完成 {job['done']}/{job['total']}（通过 {job['approved']} · 预警 {job['warning']} · 跳过 {job['skipped']}）"

            save_task_items(task_id, items, replace=True)
            with _GEN_LOCK:
                job = _GEN_JOBS[task_id]
                job["running"] = False
                job["status"] = "stopped" if stop_ev.is_set() else "done"
                job["message"] = f"生成完成：自动通过 {job['approved']} 封，规则预警 {job['warning']} 封，自动跳过 {job['skipped']} 封"
        except Exception as e:
            with _GEN_LOCK:
                if task_id in _GEN_JOBS:
                    _GEN_JOBS[task_id]["running"] = False
                    _GEN_JOBS[task_id]["status"] = "error"
                    _GEN_JOBS[task_id]["message"] = f"批量生成异常：{e}"

    threading.Thread(target=_worker, daemon=True).start()
    return True, "后台生成已启动", task_id


def get_batch_generation_status(task_id: str) -> Dict[str, Any]:
    with _GEN_LOCK:
        job = dict(_GEN_JOBS.get(task_id) or {})
    stats = get_task_item_stats(task_id)
    if not job:
        job = {
            "task_id": task_id,
            "running": False,
            "status": "done" if stats["total"] > 0 else "idle",
            "total": stats["total"],
            "done": stats["total"],
            "approved": stats["approved"],
            "warning": stats["warning"],
            "skipped": stats["skipped"],
            "message": "",
        }
    job["stats"] = stats
    return job


def stop_batch_generation(task_id: str) -> bool:
    with _GEN_LOCK:
        ev = _GEN_STOP_EVENTS.get(task_id)
    if ev:
        ev.set()
        return True
    return False


def _load_task_meta(task_id: str) -> Tuple[Optional[Dict[str, Any]], Dict[str, Any]]:
    task = get_task_by_id(task_id)
    if not task:
        return None, {}
    try:
        meta = json.loads(task.get("placeholders") or "{}")
        if not isinstance(meta, dict):
            meta = {}
    except Exception:
        meta = {}
    return task, meta


def apply_safe_fallback_to_item(item_id: str) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
    """将单条预警草稿一键切换为安全兜底模板并放行（approved）。"""
    item = get_task_item_by_id(item_id)
    if not item:
        return False, "草稿条目不存在", None
    task, meta = _load_task_meta(item["task_id"])
    if not task:
        return False, "所属任务不存在", None

    ctx = build_old_customer_context(item, language_mode=meta.get("language_mode", "auto"))
    safe_hook = get_safe_fallback_hook(meta.get("strategy", "old_reactivate"), ctx, meta.get("fallback_hook_tpl", ""))
    sig_html = get_signature() if meta.get("append_signature", True) else ""
    subj, body_html = render_skeleton_email(
        task.get("subject", ""),
        task.get("body", ""),
        ctx,
        safe_hook,
        append_signature=bool(meta.get("append_signature", True)),
        signature_html=sig_html,
        highlight_ai=False,
    )
    update_task_item(
        item_id,
        {
            "ai_hook": safe_hook,
            "subject": subj,
            "body_html": body_html,
            "used_fallback": True,
            "quality_status": "pass",
            "quality_warnings": [],
            "review_status": "approved",
            "ai_model": "安全兜底模板",
            "error_msg": "",
        },
    )
    return True, "已切换为安全模板并放行", get_task_item_by_id(item_id)


def apply_safe_fallback_to_all_warnings(task_id: str) -> int:
    """将任务中全部规则预警条目一键切换为安全模板并放行。"""
    items, _ = get_task_items(task_id, status_filter="warning", page=1, page_size=1000)
    count = 0
    for it in items:
        ok, _, _ = apply_safe_fallback_to_item(it["item_id"])
        if ok:
            count += 1
    return count


def rewrite_single_item(item_id: str, extra_instruction: str = "") -> Tuple[bool, str, Optional[Dict[str, Any]]]:
    """对单条草稿执行 AI 重写并重新跑 6 道质检。"""
    item = get_task_item_by_id(item_id)
    if not item:
        return False, "草稿条目不存在", None
    task, meta = _load_task_meta(item["task_id"])
    if not task:
        return False, "所属任务不存在", None

    sig_html = get_signature() if meta.get("append_signature", True) else ""
    regenerated = generate_single_customer_item(
        recipient=item,
        subject_tpl=task.get("subject", ""),
        body_tpl=task.get("body", ""),
        campaign_brief=meta.get("campaign_brief", ""),
        strategy=meta.get("strategy", "old_reactivate"),
        language_mode=meta.get("language_mode", "auto"),
        account_id=meta.get("ai_account_id", ""),
        fallback_hook_tpl=meta.get("fallback_hook_tpl", ""),
        append_signature=bool(meta.get("append_signature", True)),
        signature_html=sig_html,
        highlight_ai=False,
        extra_instruction=extra_instruction,
    )
    update_task_item(
        item_id,
        {
            "ai_hook": regenerated["ai_hook"],
            "subject": regenerated["subject"],
            "body_html": regenerated["body_html"],
            "used_fallback": regenerated["used_fallback"],
            "quality_status": regenerated["quality_status"],
            "quality_warnings": regenerated["quality_warnings"],
            "review_status": regenerated["review_status"],
            "ai_model": regenerated["ai_model"],
            "error_msg": regenerated["error_msg"],
        },
    )
    return True, "已完成单封重写与质检", get_task_item_by_id(item_id)
