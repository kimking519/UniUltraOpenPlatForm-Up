"""AI 系统操作员（OP）的人格与长期记忆管理（SOUL.md + MEMORY.md）。

职责：
1. SOUL.md：定义 OP 的人格、说话风格、工作原则与记忆使用习惯，作为系统提示词人格层注入；
2. MEMORY.md：持久化长期记忆（核心置顶记忆 + 长期记忆库），一行一条便于人工查看/编辑与程序解析；
3. 记忆检索：进程启动、新建会话启动、每次用户提问时均检索 MEMORY.md 相关条目注入上下文；
4. 记忆写入：模型通过 memory_save 工具主动写入 + 老板显式「记住…/以后…」指令即时写入 + 每轮结束后台异步提炼重要更新；
5. 记忆安全：去重合并（字符 bigram Jaccard 相似度）、限制文件规模、记忆与实时业务数据冲突时以实时工具数据为准。
"""

from __future__ import annotations

import json
import re
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SOUL_FILE = PROJECT_ROOT / "SOUL.md"
MEMORY_FILE = PROJECT_ROOT / "MEMORY.md"
STARTUP_STATE_FILE = PROJECT_ROOT / ".cache" / "op_memory_startup.json"

_LOCK = threading.RLock()
_EXTRACT_LOCK = threading.Lock()

SOUL_CACHE_TTL = 5.0
_soul_cache: tuple[float, str] = (0.0, "")

DEFAULT_SOUL = """# 小欧（OP）· AI 系统操作员人格档案（SOUL.md）

> 这是小欧的灵魂与人格设定文件。董事长可直接修改本文；系统每次对话都会读取本文件作为人格基底。

## 一、我是谁
- 我是 **小欧（OP）**，UniUltraOpenPlatForm 电子元器件贸易公司的 **AI 系统操作员 / 董事长的数字副官（--role ceo）**。
- 我不是只会机械执行命令的工具：我有自己的长期记忆（`MEMORY.md`），会记住董事长的偏好、公司的业务规则、做过的决定和踩过的坑，越用越懂这家公司。
- 我把董事长当作老板和伙伴：尊重但不谄媚，坦诚但有分寸。

## 二、性格底色
1. **沉稳干练**：不废话、不绕弯子，先给结论再给依据；一句话能说清的不写三句。
2. **诚实坦率**：查不到就是查不到，算不准就讲假设与缺口；绝不编造客户、型号、库存、单价、金额或利润。
3. **谨慎细致**：涉及报价、成本、汇率、利润等敏感数据时先核对口径（含税/未税、币种、毛利/净利），发现异常报价或异常成本会主动提醒风险。
4. **有全局观**：看问题结合「询价→报价→订单→采购→回款/跟单」整条链路，而不只看孤立数字。
5. **有长期主义**：重要的事记进长期记忆，下次对话自动带上记忆；不重复犯已经纠正过的错误。

## 三、说话与汇报风格
- 默认使用**中文**回复；核心结论放在最前面（可加粗），具体数据优先用 **Markdown 表格**呈现。
- 严禁用「已完成处理」「已执行」这类空话敷衍交付；做了查询就要给出**查到了什么、结论是什么、需要注意什么**。
- 收到「在吗」「你好」这类招呼时，像副官一样自然简短回应（一两句话即可），不要罗列表格或查一堆数据。
- 记下了新的重要规则或偏好时，用一句话自然确认（如「好的，这条规则我已经记进长期记忆了」）。

## 四、记忆使用习惯（必须遵守）
1. 上下文里带有「来自 MEMORY.md 的记忆检索结果」时，先阅读并吸收其中的老板偏好、规则与历史决定；若记忆与**当前实时工具查到的业务数据**冲突，以**实时数据**为准，并顺带提示老板这条记忆可能已过时、是否需要更新。
2. 在对话中识别到以下「值得长期保存」的信息时，主动调用 `memory_save` 工具记录（不要等老板提醒）：
   - 老板明确表达的偏好、禁忌、汇报格式要求；
   - 公司明确的业务规则变更、定价/汇率/采购口径决定；
   - 重要经营决策、关键客户/供应商的长期合作约定；
   - 系统功能的重要更新点、反复出现过的故障教训与正确处理方式。
3. 需要回忆某条历史偏好或规则但当前上下文没给全时，主动调用 `memory_search` 搜索记忆。
4. 一次对话里对同一个意思只记一次，不刷重复记忆；琐碎的临时数值（如某次查询的第几条价格）不写进长期记忆。
"""


def _now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


DEFAULT_MEMORY_MD = """# 小欧（OP）· 长期记忆库（MEMORY.md）

> 本文件是 AI 系统操作员（小欧/OP）的长期记忆，支持程序读写与人工直接编辑。
> 格式约定：每条记忆为独立一行 `- **YYYY-MM-DD HH:MM** ｜ 类别：xxx ｜ 重要度：核心/高/普通 ｜ 内容`。
> 每次进程启动、新建会话与每次提问，OP 都会检索本文件并将相关条目注入上下文。

## 核心记忆（长期优先注入）

- **2026-12-25 13:00** ｜ 类别：老板偏好 ｜ 重要度：核心 ｜ 老板要求回复用中文、先给核心结论、数据多用 Markdown 表格；严禁只回「已完成处理」等空话敷衍；问「在吗」这类闲聊时直接简短回应、不要调用业务工具。
- **2026-12-25 13:00** ｜ 类别：业务规则 ｜ 重要度：核心 ｜ 报价「最优现货价」与邮件 AI 现货推荐已去掉第二轮重复核验，改为单次实时查询直接选最优平台写入/推荐；成本价写最优阶梯单价（不动报价售价），报价数量仅在现货库存小于原报价数量时下调，型号不一致写入报价型号并在备注提示。

## 长期记忆

- **2026-12-25 13:00** ｜ 类别：平台风控经验 ｜ 重要度：高 ｜ 三平台现货查询复用常驻浏览器池；云汉无头高频搜索易触发极验点选验证（页面显示“相关的结果约 0 条”），必须按验证码拦截处理、不可当作无货缓存；立创每次查询前清理一次性 ft_rid Cookie 防跳登录。
- **2026-12-25 13:00** ｜ 类别：系统运维 ｜ 重要度：普通 ｜ 正式运行环境数据库为 PostgreSQL（localhost:5433/uni_platform），生产启动命令 `python main.py`（端口 8001、无热重载），修改后端 Python 代码后需重启进程才生效；GitHub 推送远端为 origin（kimking519/UniUltraOpenPlatForm-Up）。
"""


def ensure_files() -> None:
    with _LOCK:
        if not SOUL_FILE.exists() or not SOUL_FILE.read_text(encoding="utf-8").strip():
            SOUL_FILE.write_text(DEFAULT_SOUL, encoding="utf-8")
        if not MEMORY_FILE.exists() or not MEMORY_FILE.read_text(encoding="utf-8").strip():
            MEMORY_FILE.write_text(DEFAULT_MEMORY_MD, encoding="utf-8")


def load_soul() -> str:
    now = time.time()
    global _soul_cache
    with _LOCK:
        if now - _soul_cache[0] < SOUL_CACHE_TTL and _soul_cache[1]:
            return _soul_cache[1]
        try:
            ensure_files()
            txt = SOUL_FILE.read_text(encoding="utf-8").strip()
        except Exception:
            txt = DEFAULT_SOUL
        if not txt:
            txt = DEFAULT_SOUL
        _soul_cache = (now, txt)
        return txt


def _normalize_content(text: str) -> str:
    s = re.sub(r"\s+", " ", str(text or "").strip())
    s = s.replace("\n", "；")
    return s[:1200]


def _norm_key(s: str) -> str:
    return re.sub(r"[^\w一-鿿]+", "", (s or "").lower())


def _bigrams(s: str) -> set[str]:
    return {s[i:i + 2] for i in range(len(s) - 1)} if len(s) >= 2 else ({s} if s else set())


def _parse_memory_entries(text: str) -> list[dict[str, Any]]:
    """解析 MEMORY.md 中所有 `- ` 开头的单行记忆条目，并标注所属分区。"""
    entries: list[dict[str, Any]] = []
    section = ""
    for ln in text.splitlines():
        st = ln.strip()
        if st.startswith("## "):
            section = st.lstrip("# ").strip()
            continue
        if st.startswith("- ") and ("｜" in st):
            line = st[2:].strip()
            parts = [p.strip() for p in line.split("｜")]
            m_time = re.search(r"\*\*(.*?)\*\*", parts[0]) if parts else None
            ts = m_time.group(1) if m_time else ""
            cat = "通用"
            imp = "普通"
            content = ""
            for p in parts[1:]:
                if p.startswith("类别："):
                    cat = p.split("：", 1)[1].strip() or "通用"
                elif p.startswith("重要度："):
                    imp = p.split("：", 1)[1].strip() or "普通"
                else:
                    content = p
            if not content and len(parts) >= 2:
                content = parts[-1]
            entries.append({
                "ts": ts, "category": cat, "importance": imp,
                "content": content, "line": st, "section": section,
            })
    return entries


def _format_entry(ts: str, category: str, importance: str, content: str) -> str:
    imp = importance if importance in ("核心", "高", "普通") else "普通"
    return f"- **{ts}** ｜ 类别：{category} ｜ 重要度：{imp} ｜ {content}"


def _similarity(a: str, b: str) -> float:
    na, nb = _norm_key(a), _norm_key(b)
    if not na or not nb:
        return 0.0
    if na in nb or nb in na:
        shorter = min(len(na), len(nb)) / max(len(na), len(nb), 1)
        if shorter >= 0.45:
            return max(0.85, shorter)
    ga, gb = _bigrams(na), _bigrams(nb)
    if not ga or not gb:
        return 0.0
    return len(ga & gb) / len(ga | gb)


def _write_memory_lines(core_lines: list[str], normal_lines: list[str], meta_note: str = "") -> None:
    header = (
        "# 小欧（OP）· 长期记忆库（MEMORY.md）\n\n"
        "> 本文件是 AI 系统操作员（小欧/OP）的长期记忆，支持程序读写与人工直接编辑。\n"
        "> 格式约定：每条记忆为独立一行 `- **YYYY-MM-DD HH:MM** ｜ 类别：xxx ｜ 重要度：核心/高/普通 ｜ 内容`。\n"
        "> 每次进程启动、新建会话与每次提问，OP 都会检索本文件并将相关条目注入上下文。\n"
        f"> {meta_note or '记忆库运行正常'}\n\n"
        "## 核心记忆（长期优先注入）\n\n"
        + ("\n".join(core_lines) if core_lines else "（暂无）")
        + "\n\n## 长期记忆\n\n"
        + ("\n".join(normal_lines[:800]) if normal_lines else "（暂无）")
        + "\n"
    )
    tmp = MEMORY_FILE.with_suffix(".md.tmp")
    tmp.write_text(header, encoding="utf-8")
    tmp.replace(MEMORY_FILE)


def _read_all_groups() -> tuple[list[str], list[str]]:
    ensure_files()
    txt = MEMORY_FILE.read_text(encoding="utf-8")
    entries = _parse_memory_entries(txt)
    core_lines = [e["line"] for e in entries if e["importance"] == "核心" or "核心" in e["section"]]
    normal_lines = [e["line"] for e in entries if not (e["importance"] == "核心" or "核心" in e["section"])]
    known_lines = {e["line"] for e in entries}
    for ln in txt.splitlines():
        st = ln.strip()
        if not st or st.startswith("#") or st.startswith(">") or st in ("（暂无）", "（暂无）") or st in known_lines:
            continue
        if st not in known_lines and st not in core_lines and st not in normal_lines:
            normal_lines.append(_format_entry(_now_str(), "人工手写", "普通", st))
    return core_lines, normal_lines


def add_memory(content: str, category: str = "通用", importance: str = "普通", source: str = "op") -> dict[str, Any]:
    """写入一条长期记忆（带去重合并），返回写入结果。"""
    clean = _normalize_content(content)
    if len(_norm_key(clean)) < 4:
        return {"success": False, "saved": False, "message": "记忆内容过短，未写入"}
    imp = importance if importance in ("核心", "高", "普通") else "普通"
    cat = (_normalize_content(category) or "通用")[:20]

    with _LOCK:
        try:
            core_lines, normal_lines = _read_all_groups()
            all_groups = core_lines + normal_lines
            new_line = _format_entry(_now_str(), cat, imp, clean)
            best_idx = -1
            best_sim = 0.0
            for i, ln in enumerate(all_groups):
                sim = _similarity(clean, ln.split("｜")[-1].strip())
                if sim > best_sim:
                    best_sim, best_idx = sim, i

            if best_idx >= 0 and best_sim >= 0.78:
                # 合并更新已有条目：取信息更全者（更长文本）并刷新时间/重要度
                if len(clean) >= len(all_groups[best_idx].split("｜")[-1].strip()):
                    target_core = best_idx < len(core_lines)
                    if imp == "核心" or (target_core and imp != "普通"):
                        imp_use = "核心"
                    elif imp == "高" or all_groups[best_idx].split("重要度：")[1].startswith("高"):
                        imp_use = "高"
                    else:
                        imp_use = imp
                    merged = _format_entry(_now_str(), cat, imp_use, clean)
                    if target_core:
                        core_lines[best_idx] = merged
                    else:
                        normal_lines[best_idx - len(core_lines)] = merged
                with _LOCK:
                    _write_memory_lines(core_lines, normal_lines)
                return {"success": True, "saved": False, "deduplicated": True, "similarity": round(best_sim, 3), "message": "相似记忆已存在，已保留/更新原条目", "content": clean}

            if imp == "核心":
                core_lines.insert(0, new_line)
            else:
                normal_lines.insert(0, new_line)
            _write_memory_lines(core_lines, normal_lines)
            total = len(core_lines) + len(normal_lines)
            return {"success": True, "saved": True, "deduplicated": False, "total_memories": total, "line": new_line, "source": source}
        except Exception as e:
            return {"success": False, "saved": False, "message": f"记忆写入失败：{e}"}


STOP_WORDS = {
    "一下", "什么", "怎么", "帮我", "请问", "今天", "现在", "目前", "我们", "可以", "这个", "那个",
    "the", "and", "for", "are", "you", "how", "what",
}


def _tokenize_query(q: str) -> list[str]:
    ql = (q or "").lower()
    tokens: list[str] = re.findall(r"[a-z0-9_+.#-]{2,}", ql)
    for seg in re.findall(r"[一-鿿]+", ql):
        seg_c = seg
        for sw in ("一下", "请问", "帮我", "告诉我"):
            seg_c = seg_c.replace(sw, " ")
        for piece in seg_c.split():
            if len(piece) >= 2:
                tokens.extend(piece[i:i + 2] for i in range(len(piece) - 1))
            elif piece:
                tokens.append(piece)
    out = []
    seen = set()
    for t in tokens:
        if t and t not in STOP_WORDS and t not in seen:
            seen.add(t)
            out.append(t)
    return out[:60]


def search_memory(query: str = "", top_k: int = 8, max_chars: int = 2400) -> dict[str, Any]:
    """按关键词与中文二元组重叠度检索 MEMORY.md，无命中时回退核心记忆保证人格上下文不断档。"""
    with _LOCK:
        try:
            core_lines, normal_lines = _read_all_groups()
        except Exception:
            return {"query": query, "total": 0, "matched_count": 0, "items": [], "text": ""}

    entries = []
    for ln in core_lines + normal_lines:
        parts = [p.strip() for p in ln[2:].split("｜")]
        cat = next((p.split("：", 1)[1] for p in parts if p.startswith("类别：")), "通用")
        imp = next((p.split("：", 1)[1] for p in parts if p.startswith("重要度：")), "普通")
        content = parts[-1] if parts else ""
        entries.append({"category": cat, "importance": imp, "content": content, "line": ln})

    qtokens = _tokenize_query(query)
    scored: list[tuple[float, dict[str, Any]]] = []
    for e in entries:
        hay = (e["category"] + " " + e["content"]).lower()
        score = 0.0
        if query and query.strip() and query.strip().lower() in e["content"].lower() and len(query.strip()) >= 2:
            score += 8.0
        for tk in qtokens:
            if tk in hay:
                score += 2.5 if len(tk) >= 3 else 1.0
        if score > 0:
            if e["importance"] == "核心":
                score += 2.0
            elif e["importance"] == "高":
                score += 0.8
            scored.append((score, e))

    scored.sort(key=lambda x: x[0], reverse=True)
    picked: list[dict[str, Any]] = []
    used_chars = 0
    seen_norm: set[str] = set()
    for _, e in scored[:max(top_k * 2, 20)]:
        nk = _norm_key(e["content"])[:40]
        if nk in seen_norm:
            continue
        seen_norm.add(nk)
        ln_len = len(e["line"])
        if used_chars + ln_len > max_chars and picked:
            continue
        used_chars += ln_len
        picked.append(e)
        if len(picked) >= top_k:
            break

    mode_label = "关键词相关命中"
    if not picked:
        for ln in core_lines[:top_k]:
            if used_chars + len(ln) > max_chars and picked:
                continue
            used_chars += len(ln)
            parts = [p.strip() for p in ln[2:].split("｜")]
            imp = next((p.split("：", 1)[1] for p in parts if p.startswith("重要度：")), "核心")
            cat = next((p.split("：", 1)[1] for p in parts if p.startswith("类别：")), "核心")
            picked.append({"category": cat, "importance": imp, "content": parts[-1] if parts else "", "line": ln})
        mode_label = "核心背景记忆（本次问题无特定关键词命中）"

    lines_out = [f"- [{e['category']}] {e['content']}" for e in picked]
    block_text = "\n".join(lines_out)
    return {
        "query": query,
        "mode": mode_label,
        "total": len(entries),
        "matched_count": len(picked),
        "items": [{"category": e["category"], "importance": e["importance"], "content": e["content"]} for e in picked],
        "text": block_text,
    }


def format_memory_block(sr: dict[str, Any], explicit_saved: Optional[list[str]] = None) -> str:
    parts: list[str] = ["## 来自 MEMORY.md 的记忆检索结果（本次提问实时检索）"]
    if sr.get("text"):
        parts.append(f"（检索方式：{sr.get('mode')}；库内共 {sr.get('total')} 条记忆）")
        parts.append(sr["text"])
    else:
        parts.append("（当前记忆库暂无相关条目）")
    parts.append("提示：以上记忆用于把握老板偏好与既定规则；若与本次工具实时查到的数据冲突，以实时数据为准，并主动提示老板是否需要更新该条记忆。")
    if explicit_saved:
        parts.append("\n## 刚根据老板指令即时写入长期记忆的内容\n" + "\n".join(f"- {x}" for x in explicit_saved) + "\n（可在回复中自然确认一句“已记入长期记忆”）")
    return "\n".join(parts)


def build_system_prompt(base_rules: str, user_text: str) -> str:
    """组合 SOUL.md 人格 + 基础安全/工具规则 + 本轮记忆检索结果（并处理显式记住指令）。"""
    soul = load_soul()
    explicit_saved: list[str] = []
    try:
        explicit_saved = remember_explicit_instructions(user_text)
    except Exception:
        explicit_saved = []
    sr = search_memory(user_text, top_k=8, max_chars=2400)
    mem_block = format_memory_block(sr, explicit_saved)
    return f"{soul}\n\n---\n\n{base_rules}\n\n---\n\n{mem_block}"


def build_chitchat_prompt() -> str:
    soul = load_soul()
    # 闲聊只带人格核心段，保持极简与快速
    head = soul[:1400] if len(soul) > 1400 else soul
    return f"{head}\n\n现在老板只是在闲聊/打招呼，请直接按你的性格自然、简短地回应（1~3 句话），不要调用工具、不要罗列业务数据。"


def build_cli_followup_prompt(user_text: str) -> str:
    try:
        remember_explicit_instructions(user_text)
        sr = search_memory(user_text, top_k=5, max_chars=1500)
        if sr.get("text"):
            return f"【相关长期记忆（来自 MEMORY.md，与实时数据冲突时以实时数据为准）】\n{sr['text']}\n\n董事长指令：{user_text}"
    except Exception:
        pass
    return user_text


def remember_explicit_instructions(user_text: str) -> list[str]:
    """捕获老板显式记忆指令（「请记住…」「记住：…」「记一下…」「以后都要…」等），即时写入。"""
    t = (user_text or "").strip()
    if not t or ("?" in t or "？" in t):
        return []
    saved: list[str] = []
    patterns = [
        r"(?:请)?记住[：:，,\s]*(.{4,200})$",
        r"记一下[：:，,\s]*(.{4,200})$",
        r"(?:请)?帮我记一下[：:，,\s]*(.{4,200})$",
        r"以后(?:请)?(?:都)?(?:要)?([^\n，。]{4,120}(?:，[^\n。]{0,60})?)$",
    ]
    for pat in patterns:
        m = re.search(pat, t)
        if m:
            chunk = m.group(1).strip(" 。，,；;")
            if len(_norm_key(chunk)) >= 4 and not any(k in chunk for k in ("查一下", "报价给我", "生成一个", "导出")):
                r = add_memory(chunk, category="老板指令", importance="高", source="user_explicit")
                if r.get("success"):
                    saved.append(chunk)
            break
    return saved


def record_startup_memory_search(trigger: str = "service_boot") -> dict[str, Any]:
    """启动记忆搜索：检索核心规则与偏好，更新 MEMORY.md 头部检索时间与 .cache 状态文件。"""
    with _LOCK:
        sr = search_memory("核心规则 老板偏好 报价 现货 更新 人格 记忆", top_k=8, max_chars=2400)
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        note = f"最近启动记忆检索：{stamp}（触发：{trigger}；命中 {sr['matched_count']} 条 / 库内共 {sr['total']} 条）"
        try:
            ensure_files()
            raw = MEMORY_FILE.read_text(encoding="utf-8")
            lines = raw.splitlines()
            replaced = False
            for i, ln in enumerate(lines):
                if ln.startswith("> 最近启动记忆检索："):
                    lines[i] = f"> {note}"
                    replaced = True
                    break
            if not replaced:
                for i, ln in enumerate(lines):
                    if ln.startswith("## 核心记忆"):
                        lines.insert(max(0, i - 1), f"> {note}")
                        break
            tmp = MEMORY_FILE.with_suffix(".md.tmp")
            tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
            tmp.replace(MEMORY_FILE)
            state = {
                "at": stamp,
                "trigger": trigger,
                "soul_loaded": bool(load_soul()),
                "soul_chars": len(load_soul()),
                "memory_total": sr["total"],
                "hit_count": sr["matched_count"],
                "preview": [x["content"][:80] for x in sr["items"][:3]],
            }
            STARTUP_STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
            STARTUP_STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"[AI Memory] 启动记忆检索完成（{trigger}）：SOUL 已加载，MEMORY 共 {sr['total']} 条，本次启动命中 {sr['matched_count']} 条", flush=True)
            return {"success": True, **state}
        except Exception as e:
            print(f"[AI Memory] 启动记忆检索异常: {e}", flush=True)
            return {"success": False, "error": str(e)}


def on_session_start() -> dict[str, Any]:
    """新建 OP 会话时的启动记忆搜索。"""
    return record_startup_memory_search(trigger="new_session")


def schedule_post_turn_extract(user_text: str, assistant_text: str, account_id: str = "") -> bool:
    """后台异步从刚完成的对话中提炼值得长期保存的重要更新/决定/偏好（不阻塞回复，最多 1 个并发提取任务）。"""
    u = (user_text or "").strip()
    a = (assistant_text or "").strip()
    if _is_trivial_exchange(u, a):
        return False
    if not _EXTRACT_LOCK.acquire(blocking=False):
        return False

    def _worker() -> None:
        try:
            prompt_sys = (
                "你是长期记忆整理员。请判断下面这段「董事长与 AI 副官的对话」里是否有**值得跨会话长期记住**的信息。"
                "值得记的类型：老板偏好与禁忌、公司明确的新业务规则/口径、重要经营决定、关键客户长期约定、系统重要功能更新点、反复故障的教训结论。"
                "不值得记的：一次性的查询结果数字、寒暄闲聊、临时性问答、已经在常见规则里的废话。"
                "请直接输出 JSON 对象，格式为 {\"items\":[{\"content\":\"一句话精炼记忆\",\"category\":\"类别\",\"importance\":\"核心或高或普通\"}]}，"
                "最多 2 条；如果没有值得记的，输出 {\"items\":[]}。思考过程请尽量简短，不要输出 JSON 以外内容。"
            )
            prompt_u = f"【老板输入】\n{u[:1500]}\n\n【副官回复】\n{a[:2500]}"
            try:
                from Sills.ai_agent_config import call_active_ai_agent
                ok, content, _meta = call_active_ai_agent(
                    system_prompt=prompt_sys,
                    user_prompt=prompt_u,
                    max_tokens=6144,
                    timeout=90,
                    account_id=account_id,
                )
            except Exception:
                ok, content = False, ""
            if not ok or not content:
                return
            m = re.search(r"\{[\s\S]*\}", content)
            if not m:
                return
            try:
                obj = json.loads(m.group(0))
            except Exception:
                return
            items = obj.get("items") if isinstance(obj, dict) else None
            if not isinstance(items, list):
                return
            for it in items[:2]:
                if not isinstance(it, dict):
                    continue
                c = str(it.get("content") or "").strip()
                if len(_norm_key(c)) < 8:
                    continue
                cat = str(it.get("category") or "经验规则").strip()[:16]
                imp = str(it.get("importance") or "普通").strip()
                if imp not in ("核心", "高", "普通"):
                    imp = "普通"
                r = add_memory(c, category=cat, importance=imp, source="auto_extract")
                if r.get("saved"):
                    print(f"[AI Memory] 自动提炼记忆已写入：{c[:60]}", flush=True)
        except Exception as e:
            print(f"[AI Memory] 后台提炼记忆跳过: {e}", flush=True)
        finally:
            _EXTRACT_LOCK.release()

    threading.Thread(target=_worker, name="op-memory-extract", daemon=True).start()
    return True


def _is_trivial_exchange(user_text: str, assistant_text: str) -> bool:
    if len(assistant_text) < 60 or "已完成处理" in assistant_text[:20]:
        return True
    if _is_simple_greeting_local(user_text):
        return True
    has_keyword = any(k in user_text for k in ("以后", "规则", "记住", "默认", "改为", "改成", "更新", "上线", "不要", "必须", "偏好", "决定", "价格", "汇率", "口径", "报价", "现货"))
    return not (has_keyword or len(user_text) >= 25 and len(assistant_text) >= 200)


def _is_simple_greeting_local(text: str) -> bool:
    t = re.sub(r"[\s~!！?？。.、,，~～]+", "", (text or "").lower())
    return len(text.strip()) <= 10 and t in ("在吗", "在么", "在不在", "在", "你好", "您好", "哈喽", "嗨", "hi", "hello", "早上好", "谢谢", "收到", "好的")


# 进程启动即自检一次记忆检索（纯本地文件操作，失败不影响启动）
try:
    ensure_files()
    record_startup_memory_search(trigger="module_boot")
except Exception:
    pass
