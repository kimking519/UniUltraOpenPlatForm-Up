"""客户网络公开背调采集服务（官网抓取 + Naver/Yahoo! JAPAN 公开企业检索）。

用途：
为客户 Markdown 档案补充真实、可溯源的企业公开背景信息（成立年份、代表人、规模、
主营产品、终端应用行业、官网摘要与来源 URL），供个性化 B2B 开发信与复购激活邮件使用。

安全与反幻觉原则：
1. 仅抓取公开 HTML 页面与搜索引擎结果摘要，不做任何绕过 CAPTCHA/反爬的操作；
2. 遇到 403/429/验证码或超时立即优雅跳过并返回已采集信息；
3. 严格保留原始来源 URL 与检索时间戳，严禁无来源编造。
"""

from __future__ import annotations

import re
import threading
import time
import urllib.parse
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import httpx
from bs4 import BeautifulSoup

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "ko-KR,ko;q=0.9,ja;q=0.8,en;q=0.7,zh-CN;q=0.6",
}

_FREE_EMAIL_DOMAINS = {
    "gmail.com", "qq.com", "163.com", "126.com", "hotmail.com", "outlook.com",
    "yahoo.com", "yahoo.co.jp", "naver.com", "daum.net", "hanmail.net",
    "icloud.com", "foxmail.com", "nate.com", "korea.com", "dreamwiz.com",
    "empas.com", "hanafos.com", "live.com", "msn.com", "me.com",
}

_AGGREGATOR_HOSTS = (
    "saramin.co.kr", "jobkorea.co.kr", "wanted.co.kr", "incruit.com",
    "catch.co.kr", "jobplanet.co.kr", "bizno.net", "nicebizinfo.com",
    "mynavi.jp", "rikunabi.com", "doda.jp", "map.yahoo.co.jp",
    "linkedin.com", "facebook.com", "instagram.com", "youtube.com",
    "wikipedia.org", "naver.com", "yahoo.co.jp", "daum.net", "bing.com",
    "google.com", "kreditjob.com", "blind.com", "teamblind.com",
)

_SUBPAGE_KW_RE = re.compile(
    r"(about|company|intro|profile|business|product|overview|service|"
    r"회사소개|기업소개|사업영역|사업소개|제품|"
    r"会社概要|企業情報|事業|製品|unternehmen|produkte)",
    re.IGNORECASE,
)
_SKIP_EXT_RE = re.compile(
    r"\.(pdf|jpg|jpeg|png|gif|webp|svg|zip|rar|7z|xlsx?|docx?|pptx?|mp4|mp3)(\?|$)",
    re.IGNORECASE,
)
_META_CHARSET_RE = re.compile(rb'charset=["\']?([a-zA-Z0-9._-]+)', re.IGNORECASE)
_HANGUL_RE = re.compile(r"[\uac00-\ud7af]")
_KATAKANA_SPACE_RE = re.compile(r"(?<=[\u30a0-\u30ff])\s+(?=[\u30a0-\u30ff])")
_CORP_PREFIX_RE = re.compile(r"\(\s*주\s*\)|㈜|\(\s*유\s*\)", re.IGNORECASE)

_NAVER_BOILERPLATE = (
    "펴고 접기", "Keep에 저장", "Keep 바로가기", "정보오류 수정요청",
    "문서 저장하기", "기업정보 안내", "정보확인 내용 열고 닫기",
    "기업프로필 정보안내", "새 창 열림", "닫기",
)
_NAVER_SKIP_HOSTS = (
    "keep.naver.com", "help.naver.com", "adcr.naver.com",
    "nid.naver.com", "policy.naver.com", "search.naver.com",
)
_CAPTCHA_HINTS = ("captcha", "보안문자", "자동입력 방지", "unusual traffic", "robot check")

# 搜索引擎全局限速（线程安全）
_SEARCH_LOCK = threading.Lock()
_LAST_SEARCH_TS = 0.0
_MIN_SEARCH_GAP = 0.45


def _rate_limit_search() -> None:
    global _LAST_SEARCH_TS
    with _SEARCH_LOCK:
        now = time.monotonic()
        wait = _MIN_SEARCH_GAP - (now - _LAST_SEARCH_TS)
        if wait > 0:
            time.sleep(wait)
        _LAST_SEARCH_TS = time.monotonic()


def _clean_text(text: str, max_len: int = 0) -> str:
    s = re.sub(r"\s+", " ", str(text or "")).strip()
    if max_len > 0 and len(s) > max_len:
        s = s[:max_len].rstrip() + "..."
    return s


def _is_aggregator(url: str) -> bool:
    try:
        host = (urllib.parse.urlparse(url).hostname or "").lower()
    except Exception:
        return True
    if not host:
        return True
    return any(host == agg or host.endswith("." + agg) for agg in _AGGREGATOR_HOSTS)


def _decode_html(resp: httpx.Response) -> str:
    raw = resp.content or b""
    candidates: List[str] = []
    if resp.encoding:
        candidates.append(resp.encoding)
    m = _META_CHARSET_RE.search(raw[:4096])
    if m:
        try:
            candidates.append(m.group(1).decode("ascii", errors="ignore"))
        except Exception:
            pass
    candidates.extend(["utf-8", "cp949", "euc-kr", "shift_jis", "cp932", "euc-jp", "latin-1"])

    seen = set()
    best_text = ""
    best_bad = 10**9
    for enc in candidates:
        e = (enc or "").strip().lower()
        if not e or e in seen:
            continue
        seen.add(e)
        try:
            txt = raw.decode(e, errors="strict")
            if "\ufffd" not in txt:
                return txt
        except Exception:
            try:
                txt = raw.decode(e, errors="replace")
                bad = txt.count("\ufffd")
                if bad < best_bad:
                    best_bad = bad
                    best_text = txt
            except Exception:
                continue
    return best_text or raw.decode("utf-8", errors="replace")


def _normalize_candidate_urls(raw: str) -> List[str]:
    s = str(raw or "").strip()
    if not s:
        return []
    if s.startswith(("http://", "https://")):
        urls = [s]
        if s.startswith("https://"):
            urls.append("http://" + s[len("https://"):])
        return urls
    s = s.lstrip("/").split()[0]
    urls = [f"https://{s}", f"http://{s}"]
    if not s.lower().startswith("www."):
        urls.insert(1, f"https://www.{s}")
        urls.append(f"http://www.{s}")
    return urls


_JS_GATE_RE = re.compile(
    r"(cupid\.js|slowAES|ckattempt=|errdoc\.gabia\.io/403|cf-browser-verification|__cf_chl_)",
    re.IGNORECASE,
)


def _fetch_page(url: str, timeout: float = 8.0) -> Optional[Tuple[str, str, str]]:
    """抓取公开 HTML 页面；完整尝试 https/http 与 www 回退，并区分正常页面与前端 JS/WAF 防护。

    返回: (final_url, html_text, status)，其中 status 为 'ok' 或 'js_protected'；完全无法连接返回 None。
    """
    js_protected_fallback: Optional[Tuple[str, str, str]] = None
    for cand in _normalize_candidate_urls(url):
        for verify_ssl in (True, False):
            try:
                resp = httpx.get(
                    cand,
                    headers=_HEADERS,
                    follow_redirects=True,
                    timeout=timeout,
                    verify=verify_ssl,
                )
                final_u = str(resp.url)
                if resp.status_code == 403:
                    if not js_protected_fallback:
                        js_protected_fallback = (final_u, "", "js_protected")
                    break
                if resp.status_code >= 400:
                    break
                ctype = (resp.headers.get("content-type") or "").lower()
                if ctype and ("text/html" not in ctype and "application/xhtml" not in ctype):
                    return None
                html = _decode_html(resp)
                if not html or len(html) < 50:
                    break
                if _JS_GATE_RE.search(html[:3000]) or _JS_GATE_RE.search(final_u):
                    if not js_protected_fallback:
                        js_protected_fallback = (final_u, "", "js_protected")
                    break
                return final_u, html, "ok"
            except Exception as exc:
                msg = str(exc).lower()
                if verify_ssl and ("ssl" in msg or "certificate" in msg):
                    continue
                break
    return js_protected_fallback


def _html_to_text(html: str, max_len: int) -> Tuple[str, str, str]:
    soup = BeautifulSoup(html, "lxml")
    title = _clean_text(soup.title.get_text(" ", strip=True) if soup.title else "", 160)
    meta_desc = ""
    md_tag = soup.find("meta", attrs={"name": re.compile(r"^description$", re.I)})
    if md_tag and md_tag.get("content"):
        meta_desc = _clean_text(md_tag.get("content"), 300)
    for tag in soup(["script", "style", "noscript", "svg", "iframe"]):
        tag.decompose()
    body_text = _clean_text(soup.get_text(" ", strip=True), max_len)
    return title, meta_desc, body_text


def _extract_site_summary(start_url: str) -> Optional[Dict[str, Any]]:
    fetched = _fetch_page(start_url, timeout=8.0)
    if not fetched:
        return None
    final_url, html, status = fetched
    if status == "js_protected":
        return {
            "url": final_url,
            "status": "js_protected",
            "title": "",
            "meta_desc": "",
            "text": "",
            "subpages": [],
        }
    title, meta_desc, home_text = _html_to_text(html, 1100)
    if len(home_text) < 40 and not title and not meta_desc:
        return None

    # 提取最多 2 个同站 About/Company/Products 内页
    base_host = (urllib.parse.urlparse(final_url).hostname or "").lower()
    soup = BeautifulSoup(html, "lxml")
    sub_urls: List[str] = []
    seen_urls = {final_url.rstrip("/")}
    for a in soup.find_all("a", href=True):
        href = str(a.get("href") or "").strip()
        if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue
        if _SKIP_EXT_RE.search(href):
            continue
        label = _clean_text(a.get_text(" ", strip=True), 60)
        if not (_SUBPAGE_KW_RE.search(href) or _SUBPAGE_KW_RE.search(label)):
            continue
        abs_url = urllib.parse.urljoin(final_url, href).split("#")[0]
        parsed = urllib.parse.urlparse(abs_url)
        if parsed.scheme not in ("http", "https"):
            continue
        if (parsed.hostname or "").lower() != base_host:
            continue
        norm = abs_url.rstrip("/")
        if norm in seen_urls:
            continue
        seen_urls.add(norm)
        sub_urls.append(abs_url)
        if len(sub_urls) >= 2:
            break

    blocks: List[str] = [f"[首页] {home_text}"] if home_text else []
    sub_pages_ok: List[Dict[str, str]] = []
    for su in sub_urls:
        sub_res = _fetch_page(su, timeout=6.0)
        if not sub_res or sub_res[2] != "ok":
            continue
        s_final, s_html, _ = sub_res
        s_title, _, s_text = _html_to_text(s_html, 700)
        if s_text and len(s_text) >= 60:
            sub_pages_ok.append({"url": s_final, "title": s_title})
            blocks.append(f"[内页: {s_title or s_final}] {s_text}")

    combined = "\n".join(blocks)[:2400]
    return {
        "url": final_url,
        "status": "ok",
        "title": title,
        "meta_desc": meta_desc,
        "text": combined,
        "subpages": sub_pages_ok,
    }


def _check_blocked(status_code: int, text: str) -> bool:
    if status_code in (403, 429):
        return True
    low = (text or "")[:8000].lower()
    return any(h in low for h in _CAPTCHA_HINTS)


def _clean_naver_card(text: str) -> str:
    s = str(text or "")
    for bp in _NAVER_BOILERPLATE:
        s = s.replace(bp, " ")
    return _clean_text(s, 650)


def _search_naver(query: str) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "company_card": "",
        "items": [],
        "discovered_official_url": "",
        "blocked": False,
    }
    q = _clean_text(query, 100)
    if not q:
        return out
    _rate_limit_search()
    url = "https://search.naver.com/search.naver?query=" + urllib.parse.quote(q)
    try:
        resp = httpx.get(url, headers=_HEADERS, follow_redirects=True, timeout=10.0)
    except Exception:
        return out
    if resp.status_code != 200:
        out["blocked"] = resp.status_code in (403, 429)
        return out
    html = _decode_html(resp)
    if _check_blocked(resp.status_code, html):
        out["blocked"] = True
        return out

    soup = BeautifulSoup(html, "lxml")

    # 1. 结构化企业名片（NICE평가정보 等）
    for sel in ("section._company_info_simple", "section.cs_common_simple"):
        sec = soup.select_one(sel)
        if sec:
            card_txt = _clean_naver_card(sec.get_text(" ", strip=True))
            if len(card_txt) >= 30:
                out["company_card"] = card_txt
                break

    # 2. 自然搜索/官网/新闻摘要（Naver 新版把自然结果放在 div.sc_new / section 里）
    items: List[Dict[str, str]] = []
    by_url: Dict[str, Dict[str, str]] = {}
    mp = soup.select_one("#main_pack") or soup
    for block in mp.select("section, div.sc_new"):
        cls = " ".join(block.get("class") or []).lower()
        if any(k in cls for k in ("_company_info_simple", "cs_common_simple", "power_link", "sp_nshop", "ad_", "sp_intent_block")):
            continue
        for a in block.select('a[href^="http"]'):
            href = str(a.get("href") or "").strip()
            title = _clean_naver_card(a.get_text(" ", strip=True))
            if len(title) < 4 or title in ("새 창 열림", "더보기", "정보확인"):
                continue
            try:
                host = (urllib.parse.urlparse(href).hostname or "").lower()
            except Exception:
                continue
            if any(host == sh or host.endswith("." + sh) for sh in _NAVER_SKIP_HOSTS + ("naver.com", "pstatic.net", "naver.me")):
                continue
            norm_u = href.split("#")[0].rstrip("/")
            # 过滤掉纯域名根链接的无意义导航小字，优先保留长标题与摘要
            card_el = a.find_parent(["li", "div"])
            snippet = ""
            if card_el:
                # 往上找最多 3 层，获取带正文摘要的卡片文本
                cur = card_el
                for _ in range(3):
                    cand_s = _clean_naver_card(cur.get_text(" ", strip=True))
                    if len(cand_s) >= 60:
                        snippet = cand_s
                        break
                    if cur.parent and cur.parent != mp:
                        cur = cur.parent
                    else:
                        break
            if snippet.startswith(title):
                snippet = snippet[len(title):].strip(" -|·:")
            # 同 URL 若已有记录，保留更完整的摘要；避免同一站点的子菜单链接刷屏
            if norm_u in by_url:
                if len(title) > len(by_url[norm_u]["title"]) and len(title) <= 100:
                    by_url[norm_u]["title"] = title
                if len(snippet) > len(by_url[norm_u]["snippet"]):
                    by_url[norm_u]["snippet"] = _clean_text(snippet, 260)
                continue
            # 限制同域最多 2 条，确保信息来源多样化
            same_host_cnt = sum(1 for x in items if (urllib.parse.urlparse(x["url"]).hostname or "").lower() == host)
            if same_host_cnt >= 2:
                continue
            entry = {
                "title": _clean_text(title, 100),
                "url": href,
                "snippet": _clean_text(snippet, 260),
            }
            by_url[norm_u] = entry
            items.append(entry)
            if not out["discovered_official_url"] and not _is_aggregator(href):
                out["discovered_official_url"] = href
            if len(items) >= 6:
                break
        if len(items) >= 6:
            break

    out["items"] = items
    return out


def _search_yahoo_jp(query: str) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "company_card": "",
        "items": [],
        "discovered_official_url": "",
        "blocked": False,
    }
    q = _clean_text(query, 100)
    if not q:
        return out
    _rate_limit_search()
    url = "https://search.yahoo.co.jp/search?p=" + urllib.parse.quote(q)
    try:
        resp = httpx.get(url, headers=_HEADERS, follow_redirects=True, timeout=10.0)
    except Exception:
        return out
    if resp.status_code != 200:
        out["blocked"] = resp.status_code in (403, 429)
        return out
    html = _decode_html(resp)
    if _check_blocked(resp.status_code, html):
        out["blocked"] = True
        return out

    soup = BeautifulSoup(html, "lxml")
    items: List[Dict[str, str]] = []
    seen_urls = set()
    for card in soup.select(".sw-CardBase"):
        a = card.select_one('a[href^="http"]')
        if not a:
            continue
        href = str(a.get("href") or "").strip()
        if "search.yahoo.co.jp/chat" in href or "rd.yahoo.co.jp/ad" in href:
            continue
        norm_u = href.split("#")[0].rstrip("/")
        if norm_u in seen_urls:
            continue
        h3 = card.select_one("h3")
        title = _clean_text(h3.get_text(" ", strip=True) if h3 else a.get_text(" ", strip=True), 120)
        if len(title) < 2:
            continue
        desc_el = card.select_one(".sw-Card__summary") or card.select_one("p")
        desc = _clean_text(
            desc_el.get_text(" ", strip=True) if desc_el else card.get_text(" ", strip=True),
            240,
        )
        seen_urls.add(norm_u)
        items.append({"title": title, "url": href, "snippet": desc})
        if not out["discovered_official_url"] and not _is_aggregator(href):
            out["discovered_official_url"] = href
        if len(items) >= 5:
            break

    out["items"] = items
    return out


def _derive_candidate_url(cli: Dict[str, Any]) -> str:
    web = str(cli.get("website") or "").strip()
    if web:
        return web
    for field in ("domain", "email", "send_mail"):
        val = str(cli.get(field) or "").strip().lower()
        if not val:
            continue
        if "@" in val:
            m = re.search(r"@([a-z0-9.-]+\.[a-z]{2,})", val)
            if m:
                dom = m.group(1)
                if dom not in _FREE_EMAIL_DOMAINS:
                    return dom
        elif field == "domain" and "." in val and val not in _FREE_EMAIL_DOMAINS:
            return val
    return ""


def _clean_query_name(cli: Dict[str, Any]) -> str:
    full = str(cli.get("cli_full_name") or "").strip()
    en = str(cli.get("cli_name_en") or "").strip()
    short = str(cli.get("cli_name") or "").strip()
    name = full or en or short
    name = _CORP_PREFIX_RE.sub(" ", name)
    name = _KATAKANA_SPACE_RE.sub("", name)
    return _clean_text(name, 80)


def research_customer_online(cli: Dict[str, Any]) -> Dict[str, Any]:
    """执行双层公开网络背调（官网直抓 + Naver/Yahoo! JAPAN 检索）。"""
    fetched_at = datetime.now().strftime("%Y-%m-%d %H:%M")
    region = str(cli.get("region") or "").replace("\t", "").strip().lower()
    full_name = str(cli.get("cli_full_name") or "").strip()
    en_name = str(cli.get("cli_name_en") or "").strip()
    short_name = str(cli.get("cli_name") or "").strip()
    is_korean = ("kor" in region) or ("韩" in region) or bool(_HANGUL_RE.search(full_name))
    is_japan = ("jap" in region) or ("jp" == region) or ("日" in region)

    sources: List[str] = []
    candidate_url = _derive_candidate_url(cli)

    # Layer 1: 官网直抓
    site_info = _extract_site_summary(candidate_url) if candidate_url else None
    if site_info:
        sources.append(site_info["url"])
        for sp in site_info.get("subpages") or []:
            if sp.get("url"):
                sources.append(sp["url"])

    # Layer 2: 公开搜索引擎检索
    query_name = _clean_query_name(cli)
    search_engine = ""
    search_res: Dict[str, Any] = {"company_card": "", "items": [], "discovered_official_url": "", "blocked": False}

    if is_korean:
        search_engine = "Naver"
        search_res = _search_naver(full_name or query_name or en_name or short_name)
        if not search_res["company_card"] and not search_res["items"] and not search_res["blocked"]:
            fallback_q = f"{en_name or short_name} Korea".strip()
            if fallback_q:
                search_engine = "Yahoo! JAPAN"
                search_res = _search_yahoo_jp(fallback_q)
    elif is_japan:
        search_engine = "Yahoo! JAPAN"
        search_res = _search_yahoo_jp(query_name or en_name or short_name)
    else:
        search_engine = "Yahoo! JAPAN"
        search_res = _search_yahoo_jp(en_name or query_name or short_name)

    # 若 Layer 1 未抓到官网但搜索引擎发现了疑似官网，补抓 1 次
    if not site_info and search_res.get("discovered_official_url"):
        site_info = _extract_site_summary(search_res["discovered_official_url"])
        if site_info:
            sources.append(site_info["url"])
            for sp in site_info.get("subpages") or []:
                if sp.get("url"):
                    sources.append(sp["url"])

    for it in search_res.get("items") or []:
        u = it.get("url") or ""
        if u and u not in sources:
            sources.append(u)

    has_data = bool(site_info or search_res.get("company_card") or search_res.get("items"))

    # 组装喂给 AI 的结构化背调摘要（控制在 ~3500 字符）
    lines: List[str] = [f"【网络公开背调资料（检索时间：{fetched_at}）】"]
    if site_info and site_info.get("status") == "ok":
        lines.append(f"- 官网抓取成功：{site_info['url']}")
        if site_info.get("title"):
            lines.append(f"- 官网标题：{site_info['title']}")
        if site_info.get("meta_desc"):
            lines.append(f"- 官网简介：{site_info['meta_desc']}")
        if site_info.get("text"):
            lines.append(f"- 官网正文摘录：\n{site_info['text'][:1800]}")
    elif site_info and site_info.get("status") == "js_protected":
        lines.append(
            f"- 官网可浏览器正常访问：{site_info['url']}（站点启用了前端 JS/WAF 防护，自动脚本未抓取正文，请勿标注为“无法打开”）"
        )
    else:
        if candidate_url:
            lines.append(f"- 官网尝试访问未成功（候选地址：{candidate_url}）")
        else:
            lines.append("- 未找到可用官网或企业域名")

    if search_res.get("company_card"):
        lines.append(f"\n- [{search_engine} 企业名片（NICE等公开库）]\n{search_res['company_card']}")

    if search_res.get("items"):
        lines.append(f"\n- [{search_engine} 公开检索摘要（Top {len(search_res['items'])}）]")
        for it in search_res["items"]:
            snip = f" — {it['snippet']}" if it.get("snippet") else ""
            lines.append(f"  * [{it['title']}]({it['url']}){snip}")
    elif search_res.get("blocked"):
        lines.append(f"\n- [{search_engine}] 触发限流/验证，已跳过搜索（仅保留官网直抓结果）")
    else:
        lines.append(f"\n- [{search_engine}] 未检索到额外公开结果")

    summary_text = "\n".join(lines)[:3600]
    return {
        "fetched_at": fetched_at,
        "website_url": site_info["url"] if site_info else candidate_url,
        "website_ok": bool(site_info),
        "sources": sources[:10],
        "summary_text": summary_text,
        "has_data": has_data,
        "blocked": bool(search_res.get("blocked")),
    }


def build_web_enrichment_prompts(
    cli: Dict[str, Any],
    erp_brief: str,
    web_res: Dict[str, Any],
    now_str: str,
) -> Tuple[str, str]:
    """构建轻量两段式联网背调提示词：仅生成「企业公开背调」与「个性化邮件切入建议」两章。"""
    system_prompt = (
        "你是电子元器件外贸公司 UniUltra 的资深 B2B 客户背调与个性化开发信策略师。\n"
        "任务：基于【客户简况】与【网络公开背调资料】，**只输出以下 2 个简洁高密度的中文 Markdown 章节**（全文严格控制在 700~1500 字以内，不要输出其他章节，不要用 ```markdown 包裹）：\n\n"
        "## 企业公开背调（网络检索）\n"
        "- 用精简表格或要点列出：代表人、成立时间/业龄、企业类型/规模、总部/工厂地址、官网状态、主营产品与核心业务、终端应用领域（汽车/工控/医疗/航空/通信等）、潜在电子元器件 BOM 需求画像；\n"
        "- 末尾列出 **数据来源链接与检索日期**（仅保留真实出现的 URL；未查得项统一写「暂未查得」，严禁编造任何未出现在资料里的数字、人物或事实）。\n\n"
        "## 个性化邮件切入建议（开发信 / 复购激活）\n"
        "- 给出 2~3 条可直接写进个性化邮件的具体切入角度（紧密结合该客户真实主营产品、行业定位或历史询报价品类，禁止空泛套话）；\n"
        "- 推荐重点切入的元器件品类 / 品牌方向；\n"
        "- 给出符合客户所在国家（韩国/日本/德国等）商务礼仪的邮件语言、称呼与开场语气建议。\n"
    )
    web_txt = (web_res or {}).get("summary_text") or "【网络公开背调资料】未检索到公开页面。"
    user_prompt = (
        f"当前时间：{now_str}\n"
        f"客户：{cli.get('cli_name') or ''}（{cli.get('cli_id') or ''}） / {cli.get('cli_full_name') or ''}\n\n"
        f"{erp_brief[:1300]}\n\n"
        f"{web_txt[:3600]}\n"
    )
    return system_prompt, user_prompt


_BG_SEC_RE = re.compile(
    r"(?ms)^##\s+(?:[一二三四五六七八九十]+、)?企业公开背调[^\n]*\n.*?(?=^##\s|\Z)"
)
_EMAIL_SEC_RE = re.compile(
    r"(?ms)^##\s+(?:[一二三四五六七八九十]+、)?个性化邮件切入建议[^\n]*\n.*?(?=^##\s|\Z)"
)


def _strip_code_fence(text: str) -> str:
    s = (text or "").strip()
    if s.startswith("```"):
        s = re.sub(r"^```[a-zA-Z0-9_-]*\n?", "", s)
        s = re.sub(r"\n?```$", "", s).strip()
    return s


def splice_web_sections_into_profile(
    existing_md: str,
    web_sections_md: str,
    now_str: str,
    web_ok: bool,
    sources_count: int,
) -> str:
    """无损幂等地将「企业公开背调」与「个性化邮件切入建议」两章插入已有客户档案。"""
    cleaned_new = _strip_code_fence(web_sections_md)
    m_bg = _BG_SEC_RE.search(cleaned_new)
    m_em = _EMAIL_SEC_RE.search(cleaned_new)
    sec_bg = m_bg.group(0).strip() if m_bg else ""
    sec_em = m_em.group(0).strip() if m_em else ""

    base = (existing_md or "").strip()
    # 先移除此前已插入的同名章节，确保重复运行幂等
    base = _BG_SEC_RE.sub("", base)
    base = _EMAIL_SEC_RE.sub("", base)
    base = re.sub(r"\n{3,}", "\n\n", base).strip()

    # 1. 插入「## 企业公开背调（网络检索）」到「## 二、」之前（即第一章基础档案之后）
    if sec_bg:
        m_two = re.search(r"(?m)^##\s+二、", base)
        if m_two:
            idx = m_two.start()
            base = base[:idx].rstrip() + "\n\n" + sec_bg + "\n\n" + base[idx:].lstrip()
        else:
            base = base.rstrip() + "\n\n" + sec_bg

    # 2. 插入「## 个性化邮件切入建议（开发信 / 复购激活）」到「## 五、」或「## 七、」之前
    if sec_em:
        m_log = re.search(r"(?m)^##\s+(?:五|七)、[^\n]*日志[^\n]*", base)
        if not m_log:
            m_log = re.search(r"(?m)^##\s+(?:五|七)、", base)
        if m_log:
            idx = m_log.start()
            base = base[:idx].rstrip() + "\n\n" + sec_em + "\n\n" + base[idx:].lstrip()
        else:
            base = base.rstrip() + "\n\n" + sec_em

    # 3. 追加一条简洁的联网背调维护日志
    status_desc = f"命中 {sources_count} 个公开来源" if web_ok else "外网暂未查得更多公开信息"
    log_line = f"- **{now_str}**：完成联网公开背调增量补充（{status_desc}）并新增个性化邮件切入建议。"
    m_log_h = re.search(r"(?m)^##\s+(?:五|七)、[^\n]*", base)
    if m_log_h:
        base = base.rstrip() + "\n" + log_line
    else:
        base = base.rstrip() + f"\n\n## 五、最新动态与维护日志\n\n{log_line}"

    return re.sub(r"\n{3,}", "\n\n", base).strip()
