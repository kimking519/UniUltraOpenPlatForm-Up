"""火眼甄芯（https://www.iczhenxin.com/）一键核查服务。

通过本机 ego lite（Profile 1 已登录会话）搜索供应商公司并抓取详情页：
- 工商准确信息（公司全称、统一社会信用代码、办公地址、电话、企业QQ、主营品牌）
- 风险与评论（自身风险、关联风险、火眼点评、用户好评/中评/差评、标签及典型评价）
- 调用当前页面选中的 AI Agent 提炼精简的评论与风险可疑点摘要（失败时降级为规则提炼）
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import time
from datetime import datetime
from typing import Any
from urllib.parse import quote

from Sills.ai_agent_config import call_active_ai_agent
from Sills.db_supplier_quote import (
    create_vendor_from_quote,
    get_supplier_quote_by_id,
    update_supplier_quote,
)
from Sills.db_vendor import get_vendor_by_id, save_vendor_full
from utils.spot_browser_pool import EGO_BROWSER_EXE, EGO_PROFILE_ID

_EGO_HUOYAN_SCRIPT = r"""
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const keyword = __KW_JSON__;
const qqHint = __QQ_JSON__;
const directUrl = __DIRECT_URL_JSON__;
const profileId = __PROFILE_JSON__;
const spaceName = __SPACE_JSON__;

const task = await createTaskSpace(spaceName, { profileId });
const p1 = task.page("p1");
const out = { ok: false, candidates: [], detailUrl: "", detailTitle: "", detailText: "", error: "" };

try {
  let targetUrl = directUrl;
  if (!targetUrl) {
    const searchUrl = "https://www.iczhenxin.com/Search?kw=" + encodeURIComponent(keyword) + "&st=0";
    await p1.goto(searchUrl);
    await sleep(2200);
    const searchRes = await p1.evaluate((args) => {
      const { qq, kw } = args;
      const kwLow = String(kw || '').trim().toLowerCase();
      const seen = new Set();
      const cands = [];
      const links = Array.from(document.querySelectorAll('a[href*="/company/"]'));
      for (const a of links) {
        const href = a.getAttribute('href') || '';
        const m = href.match(/\/company\/\d+\.html/i);
        if (!m) continue;
        const cleanHref = m[0];
        const linkText = (a.innerText || '').replace(/\s+/g, ' ').trim();
        if (!linkText) continue; // 过滤纯图片广告位
        if (seen.has(cleanHref)) continue;
        seen.add(cleanHref);
        const card = a.closest('li, tr, .company-item, .search-item, .company-list-item, div') || a.parentElement;
        const cardText = (card ? card.innerText : linkText).replace(/\s+/g, ' ').trim();
        if (/^广告$/.test(linkText)) continue;
        const title = linkText.split(/\s+/)[0] || linkText.slice(0, 40);
        const qqMatched = !!(qq && cardText.includes(qq));
        const titleHit = !!(kwLow && title.toLowerCase().includes(kwLow));
        const cardHit = !!(kwLow && cardText.toLowerCase().includes(kwLow));
        let score = 0;
        if (qqMatched) score += 300;
        if (titleHit) score += 200;
        else if (cardHit) score += 100;
        cands.push({
          title: title.slice(0, 60),
          href: "https://www.iczhenxin.com" + cleanHref,
          snippet: cardText.slice(0, 160),
          qqMatched,
          score
        });
      }
      cands.sort((a, b) => b.score - a.score);
      return { url: location.href, cands: cands.slice(0, 6) };
    }, { qq: qqHint, kw: keyword });
    out.candidates = searchRes.cands || [];
    if (out.candidates.length > 0) {
      targetUrl = out.candidates[0].href;
    }
  }

  if (targetUrl) {
    await p1.goto(targetUrl);
    await sleep(2200);
    const det = await p1.evaluate(() => ({
      url: location.href,
      title: document.title || "",
      h1: (document.querySelector('h1') ? document.querySelector('h1').innerText : '').trim(),
      text: (document.body ? document.body.innerText : '').slice(0, 12000)
    }));
    out.detailUrl = det.url;
    out.detailTitle = det.h1 || det.title;
    out.detailText = det.text;
    out.ok = true;
  } else {
    out.error = "火眼甄芯未搜索到匹配的公司";
  }
} catch (e) {
  out.error = String(e && e.message || e);
} finally {
  try { await task.finish({ keep: [] }); } catch (_) {}
}
console.log("__HUOYAN_JSON__" + JSON.stringify(out));
"""


def _run_ego_huoyan(keyword: str, qq_hint: str = "", direct_url: str = "") -> dict[str, Any]:
    if not os.path.isfile(EGO_BROWSER_EXE):
        return {"ok": False, "error": f"未找到 ego-browser.exe：{EGO_BROWSER_EXE}"}

    space_name = f"ERP-一键火眼-{int(time.time())}"
    js_code = (
        _EGO_HUOYAN_SCRIPT
        .replace("__KW_JSON__", json.dumps(keyword, ensure_ascii=False))
        .replace("__QQ_JSON__", json.dumps(qq_hint, ensure_ascii=False))
        .replace("__DIRECT_URL_JSON__", json.dumps(direct_url, ensure_ascii=False))
        .replace("__PROFILE_JSON__", json.dumps(EGO_PROFILE_ID, ensure_ascii=False))
        .replace("__SPACE_JSON__", json.dumps(space_name, ensure_ascii=False))
    )

    tmp_file = None
    try:
        fd, tmp_file = tempfile.mkstemp(prefix="huoyan_", suffix=".mjs")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(js_code)
        file_url = "file:///" + tmp_file.replace("\\", "/")
        proc = subprocess.run(
            [EGO_BROWSER_EXE, "nodejs", "-e", f"await import('{file_url}')"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=55,
        )
        stdout = proc.stdout or ""
        for line in reversed(stdout.splitlines()):
            if line.startswith("__HUOYAN_JSON__"):
                return json.loads(line[len("__HUOYAN_JSON__") :])
        err = (proc.stderr or stdout or "").strip()
        return {"ok": False, "error": f"ego-lite 执行异常：{err[:240]}"}
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "访问火眼甄芯超时（55s），请确认 ego lite 正常打开"}
    except Exception as e:
        return {"ok": False, "error": f"调用 ego-lite 失败：{e}"}
    finally:
        if tmp_file and os.path.exists(tmp_file):
            try:
                os.remove(tmp_file)
            except Exception:
                pass


def _parse_huoyan_detail(detail_title: str, text: str) -> dict[str, Any]:
    """从火眼甄芯公司详情页正文提取结构化公司信息、风险与评论。"""
    raw = str(text or "")
    # 公司全称
    comp_name = re.sub(r"（企业诚信\+商友点评）.*$", "", str(detail_title or "")).strip()
    comp_name = re.sub(r"\s*[-—–]\s*火眼甄芯.*$", "", comp_name).strip()

    # 统一社会信用代码
    m_cc = re.search(r"统一社会信用代码\s*\n\s*([0-9A-Z]{15,20})", raw)
    credit_code = m_cc.group(1).strip() if m_cc else ""

    # 办公地址 / 注册地址
    m_addr = re.search(r"(?:办公地址|认证地址|注册地址)\s*\n\s*([^\n]{6,120})", raw)
    address = m_addr.group(1).strip() if m_addr else ""

    # QQ 列表
    qqs: list[str] = []
    m_qq_blk = re.search(r"QQ询价[：:]\s*([\s\S]{0,260}?)(?:询价认证|认证时间|经营品牌|成立时间)", raw)
    if m_qq_blk:
        for q in re.findall(r"\b(\d{6,12})\b", m_qq_blk.group(1)):
            if q not in qqs:
                qqs.append(q)

    # 电话 / 手机
    phones: list[str] = []
    m_contact_blk = re.search(r"联系方式\s*\n([\s\S]{0,360}?)(?:办公地址|公司图片|公司介绍)", raw)
    if m_contact_blk:
        for ph in re.findall(r"(?:0\d{2,3}-\d{7,8}|1[3-9]\d{9})", m_contact_blk.group(1)):
            if ph not in phones:
                phones.append(ph)

    # 经营品牌
    brands: list[str] = []
    m_br = re.search(r"经营品牌\s*\n([\s\S]{0,360}?)(?:成立时间|公司官网|联系方式)", raw)
    if m_br:
        for ln in m_br.group(1).splitlines():
            s = ln.strip()
            if s and not re.match(r"^\d+(\.\d+)?%$", s) and len(s) <= 40:
                brands.append(s)

    # 工商风险统计
    self_risk = int(m.group(1)) if (m := re.search(r"自身风险\s*\((\d+)\)", raw)) else 0
    related_risk = int(m.group(1)) if (m := re.search(r"关联风险\s*\((\d+)\)", raw)) else 0
    change_cnt = int(m.group(1)) if (m := re.search(r"变更提醒\s*\((\d+)\)", raw)) else 0

    # 好评/中评/差评
    good_cnt = int(m.group(1)) if (m := re.search(r"好评\s*\((\d+)\)", raw)) else 0
    mid_cnt = int(m.group(1)) if (m := re.search(r"中评\s*\((\d+)\)", raw)) else 0
    bad_cnt = int(m.group(1)) if (m := re.search(r"差评\s*\((\d+)\)", raw)) else 0
    total_reviews = int(m.group(1)) if (m := re.search(r"用户点评\s*(\d+)\s*条|全部\s*\((\d+)\)", raw)) else (good_cnt + mid_cnt + bad_cnt)
    if not total_reviews:
        m_all = re.search(r"全部\s*\((\d+)\)", raw)
        if m_all:
            total_reviews = int(m_all.group(1))

    # 火眼点评
    m_hy = re.search(r"火眼点评\s*\n([\s\S]{0,800}?)(?:在售库存|推荐人|信息聚合|工商信息)", raw)
    huoyan_comment = re.sub(r"\s+", " ", m_hy.group(1)).strip() if m_hy else ""

    # 用户评价区（含负面标签与正文）
    m_rev = re.search(r"用户评价\s*\n([\s\S]{0,2500})", raw)
    user_reviews_block = m_rev.group(1).strip() if m_rev else ""

    # 提取评价标签行（如 "库存不实 3 统货 1 没货乱报 1 态度差 1"）
    risk_tags = ""
    if user_reviews_block:
        for ln in user_reviews_block.splitlines()[:15]:
            s = ln.strip()
            if re.search(r"(库存不实|统货|翻新|散新|高仿|没货乱报|态度差|反价|跳票|没诚信|氧化|标签异常)\s*\d+", s):
                risk_tags = s
                break

    return {
        "company_name": comp_name,
        "credit_code": credit_code,
        "address": address,
        "qq_no": qqs[0] if qqs else "",
        "all_qqs": qqs,
        "phone": phones[0] if phones else "",
        "all_phones": phones,
        "brand_line": "、".join(brands[:6]),
        "self_risk": self_risk,
        "related_risk": related_risk,
        "change_cnt": change_cnt,
        "good_cnt": good_cnt,
        "mid_cnt": mid_cnt,
        "bad_cnt": bad_cnt,
        "total_reviews": total_reviews,
        "risk_tags": risk_tags,
        "huoyan_comment": huoyan_comment,
        "user_reviews_block": user_reviews_block[:1800],
    }


def _calc_rule_risk_score(parsed: dict[str, Any]) -> tuple[int, str]:
    """规则兜底计算风险等级（0-10分，分数越高风险越大）。"""
    score = 1
    score += min(4, int(parsed.get("self_risk") or 0) * 2 + int(parsed.get("related_risk") or 0))
    bad_cnt = int(parsed.get("bad_cnt") or 0)
    good_cnt = int(parsed.get("good_cnt") or 0)
    mid_cnt = int(parsed.get("mid_cnt") or 0)
    if bad_cnt > 0:
        score += min(4, bad_cnt)
        if good_cnt == 0 and bad_cnt >= 3:
            score += 2
    elif mid_cnt >= 3 and good_cnt == 0:
        score += 2
    tags = str(parsed.get("risk_tags") or "")
    if re.search(r"翻新|高仿|假货|统货|跳票|反价|没诚信|骗子", tags):
        score += 2
    elif re.search(r"库存不实|没货乱报|态度差|氧化|标签异常", tags):
        score += 1
    score = max(0, min(10, score))
    level = "高风险" if score >= 7 else ("中风险" if score >= 4 else "低风险")
    return score, level


def _summarize_risk_and_reviews(parsed: dict[str, Any], account_id: str = "") -> tuple[str, int, str]:
    """结合页面选中的 AI Agent 提炼简洁的评论与风险可疑点备注，并评估风险等级（满分10分）。"""
    today = datetime.now().strftime("%Y-%m-%d")
    rule_score, rule_level = _calc_rule_risk_score(parsed)

    def _build_remark(score: int, level: str, summary: str) -> str:
        header = (
            f"[火眼甄芯 {today}] "
            f"风险等级:{score}/10({level}) | "
            f"工商风险:自身{parsed['self_risk']}/关联{parsed['related_risk']} | "
            f"评价:好{parsed['good_cnt']}/中{parsed['mid_cnt']}/差{parsed['bad_cnt']}"
            + (f"({parsed['risk_tags']})" if parsed.get("risk_tags") else "")
        )
        return f"{header} | 要点:{summary}" if summary else header

    if not parsed.get("huoyan_comment") and not parsed.get("user_reviews_block"):
        return _build_remark(rule_score, rule_level, "暂无火眼点评与用户评论"), rule_score, rule_level

    system_prompt = (
        "你是电子元器件供应商风控审核助手。请根据火眼甄芯的「工商风险」「火眼点评」和「用户评价」，"
        "严格输出一个合法 JSON 对象（禁止输出 Markdown 代码块或任何解释）：\n"
        '{"risk_score": 0到10的整数（满分10分，分数越高风险越大：0-3低风险、4-6中风险、7-10高风险）, '
        '"risk_level": "低风险/中风险/高风险", '
        '"summary": "不超过110字的纯文本结论，精准指出核心风险可疑点与同行真实评价"}'
    )
    user_prompt = (
        f"公司：{parsed.get('company_name')}\n"
        f"自身风险：{parsed['self_risk']}，关联风险：{parsed['related_risk']}，变更：{parsed['change_cnt']}\n"
        f"评价统计：好评{parsed['good_cnt']} / 中评{parsed['mid_cnt']} / 差评{parsed['bad_cnt']}，标签：{parsed.get('risk_tags') or '无'}\n"
        f"火眼点评：{parsed.get('huoyan_comment') or '无'}\n"
        f"用户评论摘录：\n{parsed.get('user_reviews_block') or '无'}"
    )
    try:
        ok, ai_text, _ = call_active_ai_agent(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            account_id=str(account_id or "").strip(),
            allow_tools=False,
            timeout=30,
        )
        if ok and str(ai_text or "").strip():
            raw = str(ai_text).strip()
            m = re.search(r"\{[\s\S]*\}", raw)
            obj = json.loads(m.group(0)) if m else {}
            if isinstance(obj, dict) and obj.get("summary"):
                sc = obj.get("risk_score")
                try:
                    sc_int = max(0, min(10, int(round(float(sc)))))
                except Exception:
                    sc_int = rule_score
                lv = str(obj.get("risk_level") or "").strip()
                if lv not in ("低风险", "中风险", "高风险"):
                    lv = "高风险" if sc_int >= 7 else ("中风险" if sc_int >= 4 else "低风险")
                clean_ai = re.sub(r"\s+", " ", str(obj["summary"])).strip()[:140]
                return _build_remark(sc_int, lv, clean_ai), sc_int, lv
    except Exception:
        pass

    fallback = (parsed.get("huoyan_comment") or parsed.get("user_reviews_block") or "").replace("\n", " ").strip()
    fallback = re.sub(r"\s+", " ", fallback)[:110]
    return _build_remark(rule_score, rule_level, fallback), rule_score, rule_level


def check_supplier_on_huoyan(
    sq_id: str,
    account_id: str = "",
    custom_keyword: str = "",
    direct_url: str = "",
) -> dict[str, Any]:
    """对指定报价记录执行「一键火眼」核查（只查不写库，返回预览供用户确认）。"""
    rec = get_supplier_quote_by_id(sq_id)
    if not rec:
        return {"success": False, "message": f"未找到报价记录：{sq_id}"}

    kw = str(custom_keyword or "").strip() or str(rec.get("display_vendor_name") or "").strip() or str(rec.get("display_qq_no") or "").strip() or str(rec.get("qq_nickname") or "").strip()
    if not kw and not direct_url:
        return {"success": False, "message": "该报价记录缺少供应商名称与 QQ 号，无法在火眼甄芯搜索"}

    qq_hint = re.sub(r"\D", "", str(rec.get("display_qq_no") or ""))
    ego_res = _run_ego_huoyan(keyword=kw, qq_hint=qq_hint, direct_url=str(direct_url or "").strip())
    if not ego_res.get("ok"):
        return {
            "success": False,
            "message": ego_res.get("error") or "火眼甄芯查询失败",
            "search_url": f"https://www.iczhenxin.com/Search?kw={quote(kw)}&st=0",
            "candidates": ego_res.get("candidates") or [],
        }

    parsed = _parse_huoyan_detail(ego_res.get("detailTitle") or "", ego_res.get("detailText") or "")
    risk_remark, risk_score, risk_level = _summarize_risk_and_reviews(parsed, account_id=account_id)

    return {
        "success": True,
        "sq_id": sq_id,
        "is_old_vendor": int(rec.get("is_old_vendor") or 0),
        "vendor_id": str(rec.get("vendor_id") or ""),
        "keyword": kw,
        "detail_url": ego_res.get("detailUrl") or "",
        "candidates": ego_res.get("candidates") or [],
        "company": parsed,
        "risk_score": risk_score,
        "risk_level": risk_level,
        "risk_remark": risk_remark,
    }


def apply_huoyan_result(payload: dict[str, Any]) -> dict[str, Any]:
    """用户确认后将火眼核查得到的公司信息与风险评论备注写回报价记录（可选同步/新建供应商）。"""
    sq_id = str(payload.get("sq_id") or "").strip()
    rec = get_supplier_quote_by_id(sq_id)
    if not rec:
        return {"success": False, "message": f"未找到报价记录：{sq_id}"}

    is_old = bool(rec.get("is_old_vendor"))
    risk_remark = str(payload.get("risk_remark") or "").strip()
    old_remark = str(rec.get("remark") or "").strip()
    # 移除之前旧的 [火眼甄芯 ...] 片段避免重复堆叠
    cleaned_old = re.sub(r"\s*\[火眼甄芯[^\n]*$", "", old_remark).strip()
    new_remark = f"{cleaned_old}\n{risk_remark}".strip() if (cleaned_old and risk_remark) else (risk_remark or cleaned_old)

    update_data: dict[str, Any] = {"remark": new_remark[:500]}
    if not is_old:
        # 新供应商：允许把火眼准确公司信息直接补全到报价记录
        for k in ("vendor_name", "qq_no", "phone", "address"):
            v = str(payload.get(k) or "").strip()
            if v:
                update_data[k] = v

    ok, msg = update_supplier_quote(sq_id, update_data)
    if not ok:
        return {"success": False, "message": msg or "更新报价记录失败"}

    extra_msg = ""
    if not is_old and bool(payload.get("create_new_vendor", False)):
        v_ok, v_msg, new_vid = create_vendor_from_quote(sq_id)
        if v_ok and new_vid:
            # 顺带把信用代码与主营品牌补到新建供应商
            cc = str(payload.get("credit_code") or "").strip()
            bl = str(payload.get("brand_line") or "").strip()
            if cc or bl:
                save_vendor_full({"vendor_id": new_vid, "vendor_name": str(payload.get("vendor_name") or rec.get("vendor_name") or ""), "credit_code": cc, "brand_line": bl})
            extra_msg = f"（已新建供应商 {new_vid}）"
    elif is_old and bool(payload.get("sync_old_vendor", False)):
        vid = str(rec.get("vendor_id") or "").strip()
        existing_v = get_vendor_by_id(vid) if vid else None
        if existing_v:
            patch = {"vendor_id": vid, "vendor_name": existing_v.get("vendor_name") or ""}
            if str(payload.get("credit_code") or "").strip() and not existing_v.get("credit_code"):
                patch["credit_code"] = str(payload.get("credit_code")).strip()
            if str(payload.get("address") or "").strip() and not existing_v.get("address"):
                patch["address"] = str(payload.get("address")).strip()
            if str(payload.get("brand_line") or "").strip() and not existing_v.get("brand_line"):
                patch["brand_line"] = str(payload.get("brand_line")).strip()
            if len(patch) > 2:
                save_vendor_full(patch)
                extra_msg = f"（已补全老供应商 {vid} 缺失工商资料）"

    return {"success": True, "message": f"火眼信息与风控备注已写入{extra_msg}", "sq_id": sq_id}
