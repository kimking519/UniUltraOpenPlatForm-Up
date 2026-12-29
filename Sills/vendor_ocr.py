import base64
import io
import json
import re
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Optional

from Sills.db_buy import find_purchase_candidates_by_models
from Sills.db_vendor import get_vendor_by_id, get_all_vendors

VISION_PROVIDERS = {"kimi", "kimi_code", "gemini"}

SUPPLIER_OCR_FIELDS = [
    "vendor_name", "short_name", "credit_code", "vendor_type", "contact_name", "phone",
    "address", "website", "qq", "wechat", "email", "brand_line", "main_category",
    "tax_rate", "invoice_type", "payment_terms", "currency", "bank_account_name",
    "bank_name", "bank_account", "vendor_level", "lead_time", "moq", "remark",
]

SYSTEM_PROMPT = (
    "你是专业的电子元器件行业资料与供应商报价单 OCR 提取助手。"
    "请仔细识别用户提供的截图（可能是微信/QQ聊天记录、报价单、名片、发票抬头或Excel截图），提取供应商资料与报价明细。"
    "注意区分交易双方：主动报出价格、库存、货期、公司收款账户的一方是供应商（卖方）；不要把询价采购方（如 UniUltra / unicornsemi / 独角兽半导体）误当作供应商。"
    "只输出一个合法的 JSON 对象，禁止输出 Markdown 代码块标记或任何解释文字。"
)

USER_PROMPT_TEMPLATE = """请从截图中提取以下字段并输出严格 JSON：
{{
  "vendor_name": "供应商公司全称或常用名（必填，尽力识别）",
  "short_name": "供应商简称",
  "credit_code": "统一社会信用代码（18位数字或大写字母，没有则留空字符串，不要编造）",
  "vendor_type": "原厂/代理商/贸易商/现货平台/其他（可判断时填）",
  "contact_name": "供应商联系人或业务员姓名/昵称",
  "phone": "联系电话",
  "wechat": "微信号",
  "qq": "QQ号",
  "email": "邮箱",
  "address": "地址",
  "website": "官网或店铺网址",
  "tax_rate": "税率数字如13（不带%号，没有则空字符串）",
  "invoice_type": "发票类型（如增值税专票，没有则空字符串）",
  "payment_terms": "付款方式或账期",
  "currency": "报价默认币种：RMB/USD/KRW/JPY/HKD（人民币/CNY填RMB，若按行币种判断即可填RMB）",
  "bank_name": "开户银行",
  "bank_account": "银行账号（纯数字字符串，不要空格和分隔符）",
  "bank_account_name": "开户户名",
  "brand_line": "主营品牌",
  "lead_time": "常规货期",
  "quote_date": "截图或报价单上的报价日期/聊天日期，格式YYYY-MM-DD（无法确定则空字符串）",
  "order_hints": ["截图里出现的客户PO号、订单号、UNI开头单号、询价单号等线索字符串，没有则为空数组"],
  "items": [
    {{
      "model": "产品型号（务必精确到完整后缀字符，如 STM32F103C8T6）",
      "brand": "品牌",
      "qty": 数量数字,
      "price": 单价数字,
      "currency": "该行币种 RMB/USD/KRW 等",
      "dc": "批号或DC",
      "delivery": "货期或交期",
      "is_shipping": false
    }}
  ]
}}
规则：
1. items 只放元器件/型号报价行；纯运费行可放一条但 is_shipping 设为 true。完全没有型号行则 items 为 []。
2. 所有识别不出的字段一律填空字符串 ""，绝不编造信用代码、银行账号或电话。
3. price 和 qty 必须是纯数字（不要带¥或逗号），没有数量填 0，没有单价填 0。
4. 银行账号、信用代码、电话等长数字必须以字符串形式输出。
{extra_hint_block}"""


def list_vision_accounts() -> list[dict]:
    """加载 config/ai_agents.json 中全部已启用模型（含 agy 本地 CLI 账号与所有带 api_key 的通道）"""
    try:
        cfg = json.load(open("config/ai_agents.json", encoding="utf-8"))
    except Exception:
        cfg = {}
    out = []
    for a in cfg.get("accounts") or []:
        if not a.get("enabled"):
            continue
        p = str(a.get("provider") or "").strip().lower()
        has_key = bool(str(a.get("api_key") or "").strip())
        if p != "agy" and not has_key:
            continue
        model_name = str(a.get("model") or "").strip()
        acc_name = str(a.get("name") or p).strip()
        label = f"{acc_name}（{model_name}）" if model_name else acc_name
        out.append({
            "id": a.get("id"),
            "provider": p,
            "model": model_name,
            "name": acc_name,
            "label": label,
        })
    return out


def prepare_image_data_url(raw_bytes: bytes, mime: str = "image/jpeg", max_side: int = 2000) -> str:
    """压缩超大截图并矫正 EXIF 方向，减少 base64 体积与上传耗时；PIL 失败时退回原图"""
    try:
        from PIL import Image, ImageOps
        img = Image.open(io.BytesIO(raw_bytes))
        img = ImageOps.exif_transpose(img)
        if img.mode not in ("RGB", "L"):
            bg = Image.new("RGB", img.size, (255, 255, 255))
            if img.mode == "RGBA":
                bg.paste(img, mask=img.split()[-1])
            else:
                bg.paste(img)
            img = bg
        elif img.mode == "L":
            img = img.convert("RGB")
        img.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=88, optimize=True)
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        return f"data:image/jpeg;base64,{b64}"
    except Exception:
        b64 = base64.b64encode(raw_bytes).decode("ascii")
        return f"data:{mime or 'image/jpeg'};base64,{b64}"


def _post_vision_agy_cli(full_prompt: str, url_list: list[str], timeout: int = 180) -> str:
    """通过本机 agy CLI 读取临时落盘的多张截图并输出严格 JSON"""
    import os
    import shutil
    import subprocess
    import tempfile

    agy_bin = shutil.which("agy")
    if not agy_bin:
        raise RuntimeError("本机未找到 agy 命令，请确认已安装并登录 AGY CLI")

    tmp_dir = tempfile.mkdtemp(prefix="uni_vendor_ocr_")
    img_paths = []
    try:
        for idx, du in enumerate(url_list, 1):
            m = re.match(r"^data:image/([a-zA-Z0-9+.-]+);base64,(.+)$", du, flags=re.S)
            if not m:
                continue
            ext = "jpg" if "jpeg" in m.group(1).lower() else m.group(1).lower().split("+")[0]
            raw = base64.b64decode(m.group(2))
            fp = os.path.join(tmp_dir, f"screenshot_{idx}.{ext}")
            with open(fp, "wb") as f:
                f.write(raw)
            img_paths.append(fp)

        if not img_paths:
            raise ValueError("未找到可识别的图片文件")

        files_block = "\n".join(f"- {p}" for p in img_paths)
        cli_prompt = (
            f"{SYSTEM_PROMPT}\n\n"
            f"请使用 read_file 工具依次查看以下全部 {len(img_paths)} 张本地截图文件，综合合并识别后严格只输出一个合法 JSON 对象（不要输出任何 Markdown 标记或额外说明）：\n"
            f"{files_block}\n\n{full_prompt}"
        )
        proc = subprocess.run(
            [
                agy_bin,
                "-p",
                cli_prompt,
                "--effort",
                "low",
                "--disable-slash-commands",
                "--dangerously-skip-permissions",
            ],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=max(int(timeout or 180), 180),
        )
        out = (proc.stdout or "").strip()
        if proc.returncode == 0 and out:
            return out
        err = (proc.stderr or "").strip() or out or f"exit={proc.returncode}"
        raise RuntimeError(f"AGY CLI 执行失败：{err[:220]}")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def _post_vision(account: dict, full_prompt: str, data_urls: Any, timeout: int = 180) -> str:
    import json as _json
    from Sills.ai_agent_config import PROVIDER_CATALOG, resolve_model_temperature

    cfg = json.load(open("config/ai_agents.json", encoding="utf-8"))
    acc_full = next((a for a in cfg.get("accounts") or [] if a.get("id") == account["id"]), None) or {}
    provider = account["provider"]
    model = account["model"]
    api_key = str(acc_full.get("api_key") or "").strip()
    url_list = [data_urls] if isinstance(data_urls, str) else [u for u in (data_urls or []) if u]

    # 1. AGY 本地 CLI 模式（无需 api_key）
    if provider == "agy" and not api_key:
        return _post_vision_agy_cli(full_prompt, url_list, timeout=timeout)

    # 2. OpenAI 兼容多模态接口
    base_url = str(acc_full.get("base_url") or "").strip().rstrip("/")
    if not base_url:
        cat = PROVIDER_CATALOG.get(provider) or {}
        base_url = str(cat.get("default_base_url") or "").strip().rstrip("/")
    if not base_url:
        base_url = "https://api.moonshot.cn/v1" if provider == "kimi" else "https://api.kimi.com/coding/v1"
    endpoint = base_url if base_url.endswith("/chat/completions") else f"{base_url}/chat/completions"

    user_content: list[dict[str, Any]] = [{"type": "text", "text": full_prompt}]
    for u in url_list:
        user_content.append({"type": "image_url", "image_url": {"url": u}})

    body: dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_content},
        ],
        "max_tokens": 6000,
    }
    t = resolve_model_temperature(provider, model, 1.0)
    if t is not None:
        body["temperature"] = t

    req = urllib.request.Request(
        endpoint,
        data=_json.dumps(body).encode("utf-8"),
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
            "User-Agent": "UniUltraERP/1.0",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
    obj = _json.loads(raw)
    msg = ((obj.get("choices") or [{}])[0] or {}).get("message") or {}
    content = (msg.get("content") or "").strip()
    if not content:
        raise ValueError("AI 返回内容为空")
    return content


def _extract_json_obj(text: str) -> dict:
    s = (text or "").strip()
    s = re.sub(r"^```(?:json)?\s*", "", s, flags=re.I)
    s = re.sub(r"\s*```$", "", s)
    start = s.find("{")
    end = s.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("AI 回复中未找到 JSON 对象")
    return json.loads(s[start:end + 1])


def _norm_model(m: Any) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(m or "").upper())


def _num(v: Any) -> float:
    try:
        return float(str(v).replace(",", "").replace("¥", "").strip() or 0)
    except Exception:
        return 0.0


def _match_existing_vendor(sup: dict, all_vendors: list[dict]) -> dict:
    cc = str(sup.get("credit_code") or "").strip()
    name = str(sup.get("vendor_name") or "").strip()
    short = str(sup.get("short_name") or "").strip()
    if cc:
        for v in all_vendors:
            if str(v.get("credit_code") or "").strip() == cc:
                return {"vendor_id": v["vendor_id"], "vendor_name": v["vendor_name"], "match_type": "信用代码匹配"}
    if name:
        for v in all_vendors:
            if str(v.get("vendor_name") or "").strip() == name:
                return {"vendor_id": v["vendor_id"], "vendor_name": v["vendor_name"], "match_type": "名称完全匹配"}
        nl = name.lower()
        for v in all_vendors:
            vn = str(v.get("vendor_name") or "").lower()
            if nl and (nl in vn or vn in nl) and len(vn) >= 2:
                return {"vendor_id": v["vendor_id"], "vendor_name": v["vendor_name"], "match_type": "名称模糊匹配"}
    if short:
        for v in all_vendors:
            if str(v.get("short_name") or "").strip() == short:
                return {"vendor_id": v["vendor_id"], "vendor_name": v["vendor_name"], "match_type": "简称匹配"}
    return {"vendor_id": "", "vendor_name": "", "match_type": ""}


def _score_buy_against_item(b: dict, item: dict, hints: list[str], quote_date: str) -> tuple[int, list[str], bool]:
    bm = str(b.get("buy_mpn") or "").strip()
    om = str(item.get("model") or "").strip()
    nb, nm = _norm_model(bm), _norm_model(om)
    tags = []
    exact = False
    mscore = 0
    if nm and nb:
        if nm == nb:
            mscore, exact = 60, True
            tags.append("型号完全一致")
        elif min(len(nm), len(nb)) >= 6 and (nm in nb or nb in nm):
            mscore = 40
            tags.append("型号前缀/包含匹配")
        elif min(len(nm), len(nb)) >= 5 and (nm[:8] in nb or nb[:8] in nm):
            mscore = 30
            tags.append("型号主体相近")
    score = mscore

    oq = _num(item.get("qty"))
    bq = _num(b.get("buy_qty"))
    if oq > 0 and bq > 0:
        if abs(oq - bq) < 1e-6:
            score += 12
            tags.append("数量吻合")
        elif abs(oq - bq) / max(oq, bq) <= 0.08:
            score += 5
            tags.append("数量接近")

    ob = str(item.get("brand") or "").strip().upper()
    bb = str(b.get("buy_brand") or "").strip().upper()
    if ob and bb and (ob in bb or bb in ob):
        score += 6
        tags.append("品牌吻合")

    op = _num(item.get("price"))
    bp = _num(b.get("buy_price_rmb"))
    icur = str(item.get("currency") or "RMB").upper()
    if op > 0 and bp > 0 and icur in ("RMB", "CNY"):
        diff = abs(op - bp) / max(op, bp)
        if diff <= 0.05:
            score += 8
            tags.append("RMB单价接近")
        elif diff <= 0.15:
            score += 3

    if quote_date and str(b.get("buy_date") or "")[:10] == quote_date[:10]:
        score += 10
        tags.append("日期相同")

    hint_hit = False
    if hints:
        hay = _norm_model(" ".join(b.get("customer_order_nos") or []) + " " + str(b.get("order_no") or "") + " " + str(b.get("order_id") or ""))
        for h in hints:
            hn = _norm_model(h)
            if len(hn) >= 5 and hn in hay:
                score += 45
                hint_hit = True
                tags.append(f"单号线索命中({h[:20]})")
                break
    return score, tags, exact or hint_hit


def build_matches(sup: dict, items: list[dict], hints: list[str], quote_date: str) -> list[dict]:
    models = []
    for it in items:
        m = str(it.get("model") or "").strip()
        if m and not it.get("is_shipping") and m.upper() not in ("SHIPMENTFEE", "运费", "快递费"):
            models.append(m)
    if not models:
        models = [str(it.get("model") or "").strip() for it in items if str(it.get("model") or "").strip()]
    raw_buys = find_purchase_candidates_by_models(models, limit=350)
    if not raw_buys:
        return []

    scored = []
    for b in raw_buys:
        best_score = 0
        best_tags: list[str] = []
        best_item_idx = -1
        for idx, it in enumerate(items):
            if it.get("is_shipping"):
                continue
            sc, tg, _ = _score_buy_against_item(b, it, hints, quote_date)
            if sc > best_score:
                best_score, best_tags, best_item_idx = sc, tg, idx
        if best_score < 30:
            continue
        row = dict(b)
        row["score"] = best_score
        row["match_reason"] = "、".join(best_tags) if best_tags else "型号关键词匹配"
        row["matched_item_index"] = best_item_idx
        row["default_checked"] = False
        scored.append(row)

    scored.sort(key=lambda r: str(r.get("buy_date") or ""), reverse=True)
    scored.sort(key=lambda r: int(r.get("score") or 0), reverse=True)

    # 默认勾选：每个型号行最高分 >= 55 的候选，按 buy_id 去重
    used_buy: set[str] = set()
    chosen_items: set[int] = set()
    for r in scored:
        ii = r.get("matched_item_index")
        bid = r.get("buy_id")
        if ii is None or ii < 0 or bid in used_buy or ii in chosen_items:
            continue
        if int(r.get("score") or 0) >= 55:
            r["default_checked"] = True
            used_buy.add(bid)
            chosen_items.add(ii)
    return scored[:50]


def _parse_combined_images(images: list[dict], account_id: str, extra_hint: str, all_vendors: list[dict]) -> dict:
    """将多张截图合并为单次多模态 AI 请求，综合提取并去重合并为 1 份供应商资料与报价明细"""
    valid_imgs = [im for im in (images or []) if str(im.get("data_url") or "").startswith("data:image")]
    if not valid_imgs:
        return {"image_name": "截图", "success": False, "error": "无效的图片数据格式"}

    if len(valid_imgs) == 1:
        name = valid_imgs[0].get("name") or "截图"
    else:
        name = f"合并识别 {len(valid_imgs)} 张截图（{valid_imgs[0].get('name') or '图1'} 等）"
    data_urls = [im["data_url"] for im in valid_imgs]

    accounts = list_vision_accounts()
    if not accounts:
        return {"image_name": name, "success": False, "error": "未找到已启用且支持视觉识别的 API 账号（请在设置中启用 Kimi API 或 KimiCode 账号）"}

    if account_id:
        chosen = [a for a in accounts if a["id"] == account_id]
        ordered = chosen if chosen else accounts[:3]
    else:
        ordered = accounts[:3]

    extra_lines = []
    if len(valid_imgs) > 1:
        extra_lines.append(
            f"本次共提供 {len(valid_imgs)} 张同一批次/同一供应商的截图（可能分别包含公司名片、开票抬头、聊天记录、报价单或收款账户），"
            "请综合阅读全部图片并去重合并，只输出 1 个最完整的 JSON 对象（items 合并所有图片中的型号报价行并去重）。"
        )
    if extra_hint and extra_hint.strip():
        extra_lines.append(f"补充提示（用户手输，供参考）：{extra_hint.strip()}")
    extra_block = "\n".join(extra_lines)
    full_prompt = USER_PROMPT_TEMPLATE.format(extra_hint_block=extra_block)

    last_err = ""
    for acc in ordered:
        t0 = time.time()
        try:
            raw_text = _post_vision(acc, full_prompt, data_urls)
            data = _extract_json_obj(raw_text)
            break
        except urllib.error.HTTPError as e:
            try:
                eb = e.read().decode("utf-8", errors="replace")[:200]
            except Exception:
                eb = str(e)
            last_err = f"{acc['label']} 请求失败(HTTP {e.code})：{eb}"
        except Exception as e:
            last_err = f"{acc['label']} 解析异常：{e}"
    else:
        return {"image_name": name, "success": False, "error": last_err or "所有视觉模型均调用失败"}

    elapsed_ms = int((time.time() - t0) * 1000)
    raw_sup = data if isinstance(data, dict) else {}
    supplier: dict[str, str] = {}
    for k in SUPPLIER_OCR_FIELDS:
        v = raw_sup.get(k)
        if v is None or isinstance(v, (dict, list)):
            continue
        s = str(v).strip()
        if k == "tax_rate" and s.endswith("%"):
            s = s[:-1].strip()
        if k == "currency" and s.upper() in ("CNY", "人民币", "￥", "¥"):
            s = "RMB"
        if k == "bank_account":
            s = re.sub(r"\s+", "", s)
        supplier[k] = s
    if not supplier.get("vendor_name") and raw_sup.get("supplier_name"):
        supplier["vendor_name"] = str(raw_sup.get("supplier_name") or "").strip()
    if not supplier.get("vendor_name") and raw_sup.get("company"):
        supplier["vendor_name"] = str(raw_sup.get("company") or "").strip()

    items = []
    for it in (raw_sup.get("items") or [])[:120]:
        if not isinstance(it, dict):
            continue
        model = str(it.get("model") or "").strip()
        if not model:
            continue
        items.append({
            "model": model,
            "brand": str(it.get("brand") or "").strip(),
            "qty": _num(it.get("qty")),
            "price": _num(it.get("price")),
            "currency": str(it.get("currency") or supplier.get("currency") or "RMB").strip(),
            "dc": str(it.get("dc") or "").strip(),
            "delivery": str(it.get("delivery") or "").strip(),
            "is_shipping": bool(it.get("is_shipping")),
        })

    hints = [str(h).strip() for h in (raw_sup.get("order_hints") or []) if str(h or "").strip()]
    if extra_hint:
        hints.extend(re.findall(r"UNI[-A-Z0-9]*\d{8,}\d*", extra_hint, flags=re.I))
    quote_date = str(raw_sup.get("quote_date") or "").strip()

    existing = _match_existing_vendor(supplier, all_vendors)
    matches = build_matches(supplier, items, hints, quote_date)

    return {
        "image_name": name,
        "image_count": len(valid_imgs),
        "success": True,
        "model_used": acc.get("label", ""),
        "elapsed_ms": elapsed_ms,
        "supplier": supplier,
        "items": items,
        "order_hints": hints[:20],
        "quote_date": quote_date,
        "existing_vendor": existing,
        "matches": matches,
        "error": "",
    }


def parse_vendor_screenshots(images: list[dict], account_id: str = "", extra_hint: str = "") -> list[dict]:
    all_vendors = get_all_vendors()
    images = (images or [])[:12]
    if not images:
        return []
    return [_parse_combined_images(images, account_id, extra_hint, all_vendors)]
