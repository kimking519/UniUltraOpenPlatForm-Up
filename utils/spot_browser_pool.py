"""三平台现货查询浏览器层（固定使用本机 ego lite 执行）。

报价订单右键「最优现货价」调用 pool_fetch_page(platform_key, url, ...)：
1. 通过 ego-browser CLI 连接正在运行的 ego lite（默认 Profile 1，带用户登录会话），在其内打开立创/云汉/圣禾堂搜索页；
2. 抓取完成后在 Python 侧用 scrapling.parser.Selector 包装 HTML，兼容 price_engine 原有解析（.css/.get_all_text/html_content）；
3. 非验证码页抓完自动关闭临时标签页；遇到验证码时关闭标签并返回 captcha 标记（manual_verify=True 时把页面留在 ego lite 交人工处理），不弹旧的无头浏览器窗口；
4. 每个平台一把锁串行访问，三个平台之间并行，单平台异常不影响其他平台。
"""

from __future__ import annotations

import base64
import json
import os
import subprocess
import threading
import time
from typing import Any

EGO_BROWSER_EXE = os.environ.get(
    "SPOT_EGO_BROWSER_EXE",
    r"C:\Program Files\Citro Labs\ego lite\Application\Current\ego-browser.exe",
)
EGO_PROFILE_ID = os.environ.get("SPOT_EGO_PROFILE_ID", "Profile 1")

PLATFORM_POOL_CFG: dict[str, dict[str, Any]] = {
    "lcsc": {"label": "立创", "ready_timeout_ms": 11000},
    "ickey": {"label": "云汉", "ready_timeout_ms": 12000},
    "bomman": {"label": "圣禾堂", "ready_timeout_ms": 12000},
}

_PLATFORM_LOCKS: dict[str, threading.Lock] = {k: threading.Lock() for k in PLATFORM_POOL_CFG}

# 与旧版抓取池一致的验证码/拦截判定口径（price_engine 亦调用）
_JS_FETCH_SCRIPT = r"""
const platform = __PLATFORM_JSON__;
const url = __URL_JSON__;
const readyTimeoutMs = __TIMEOUT_JSON__;
const profileId = __PROFILE_JSON__;
const spaceName = __SPACE_JSON__;

const task = await createTaskSpace(spaceName, { profileId });
const p1 = task.page("p1");
let html = "";
let finalUrl = "";
let handoff = false;
try {
  await p1.goto(url).catch(() => {});
  const startAt = Date.now();
  while (Date.now() - startAt < readyTimeoutMs) {
    const st = await p1.evaluate((pk) => {
      const t = document.body ? document.body.innerText : '';
      const href = location.href;
      if (pk === 'lcsc') {
        const el = document.getElementById('__NEXT_DATA__');
        return {
          ready: !!(el && el.textContent.includes('productRecordList')),
          stop: href.includes('passport.jlc.com/login') || t.includes('请按住滑块') || t.includes('拖动到最右边')
        };
      }
      if (pk === 'ickey') {
        const els = Array.from(document.querySelectorAll('.site-product-item'));
        const ok = els.some(e => /库[ ]?存/.test(e.innerText || ''));
        const geo = els.length === 0 && (!!document.querySelector('.geetest_subitem') || t.includes('Click to verify') || t.includes('登录后搜索'));
        return {
          ready: ok || geo || t.includes('相关的结果约 0 条'),
          stop: t.includes('请按住滑块') || t.includes('拖动到最右边') || t.includes('Click to verify')
        };
      }
      return {
        ready: ((t.includes('¥') || t.includes('￥')) && (t.includes('库存') || t.includes('起订'))),
        stop: t.includes('请按住滑块') || t.includes('拖动到最右边')
      };
    }, platform);
    if (st.ready || st.stop) break;
    await new Promise(r => setTimeout(r, 300));
  }
  await new Promise(r => setTimeout(r, 350));
  html = await p1.evaluate(() => "<!DOCTYPE html>\n" + document.documentElement.outerHTML);
  finalUrl = await p1.evaluate(() => location.href);
} catch (e) {
  console.log("__SPOT_ERROR__" + String(e && e.message || e));
}

if (html.length > 0) {
  console.log("__SPOT_HTML_B64__" + Buffer.from(html, "utf8").toString("base64"));
}
console.log("__SPOT_META__" + JSON.stringify({ url: finalUrl, htmlLen: html.length }));
"""


def _is_captcha_html(html: str) -> bool:
    from utils.price_engine import _is_captcha_page
    return _is_captcha_page(html)


def _is_blocked_html(platform_key: str, html: str) -> bool:
    import re as _re
    if _is_captcha_html(html):
        return True
    if platform_key == "ickey" and html:
        has_rows = bool(_re.search(r'class="[^"]*\bsite-product-item\b', html))
        if not has_rows:
            markers = ("Click to verify", "Select in this order", "请按顺序点击", "登录后搜索", "geetest_subitem", "点击完成验证")
            if any(m in html for m in markers):
                return True
    return False


def _is_lcsc_login_redirect(html: str) -> bool:
    return bool(html) and ("productRecordList" not in html) and ("passport.jlc.com/login" in html or len(html) < 40000)


def _handoff_in_ego(platform_key: str, url: str) -> None:
    """人工核验模式：在 ego lite 中打开页面并交还控制权，供用户手动完成滑块/验证。"""
    label = PLATFORM_POOL_CFG.get(platform_key, {}).get("label", platform_key)
    script = f"""
const task = await createTaskSpace("ERP-现货人工核验-{int(time.time())}", {{ profileId: {json.dumps(EGO_PROFILE_ID)} }});
const p1 = task.page("p1");
await p1.goto({json.dumps(url)}).catch(() => {{}});
await task.handOff();
console.log("__SPOT_HANDOFF_OK__");
"""
    try:
        subprocess.run(
            [EGO_BROWSER_EXE, "nodejs"],
            input=script.encode("utf-8"),
            capture_output=True,
            timeout=30,
        )
    except Exception as e:
        print(f"[SpotEgo] 人工核验交接异常（{label}）: {e}")


def _ego_fetch_once(platform_key: str, url: str, timeout_s: float = 50.0) -> str:
    """在 ego lite 打开 url 并返回渲染后的完整 HTML；失败抛异常或返回空串。"""
    if platform_key not in PLATFORM_POOL_CFG:
        raise ValueError(f"未知现货平台: {platform_key}")
    cfg = PLATFORM_POOL_CFG[platform_key]
    script = (
        _JS_FETCH_SCRIPT
        .replace("__PLATFORM_JSON__", json.dumps(platform_key))
        .replace("__URL_JSON__", json.dumps(url))
        .replace("__TIMEOUT_JSON__", json.dumps(cfg["ready_timeout_ms"]))
        .replace("__PROFILE_JSON__", json.dumps(EGO_PROFILE_ID))
        .replace("__SPACE_JSON__", json.dumps(f"ERP-现货-{platform_key}-{int(time.time() * 1000)}"))
        + f"""
await task.finish({{ keep: [] }}).catch(() => {{}});
"""
    )

    proc = subprocess.Popen(
        [EGO_BROWSER_EXE, "nodejs"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    out_chunks: list[bytes] = []

    def _reader():
        try:
            if proc.stdout:
                for chunk in iter(lambda: proc.stdout.read(65536), b""):
                    if not chunk:
                        break
                    out_chunks.append(chunk)
        except Exception:
            pass

    rt = threading.Thread(target=_reader, daemon=True)
    rt.start()
    try:
        proc.stdin.write(script.encode("utf-8"))
        proc.stdin.close()
        proc.wait(timeout=timeout_s)
    except Exception:
        try:
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, timeout=8)
        except Exception:
            proc.kill()
        raise
    finally:
        rt.join(timeout=5)

    out = b"".join(out_chunks).decode("utf-8", errors="replace")
    b64_line = ""
    for line in out.splitlines():
        if line.startswith("__SPOT_HTML_B64__"):
            b64_line = line[len("__SPOT_HTML_B64__"):].strip()
    if not b64_line:
        tail = out[-400:].replace("\n", " ")
        raise RuntimeError(f"ego lite 未返回页面 HTML：{tail}")
    return base64.b64decode(b64_line).decode("utf-8", errors="replace")


def _fetch_with_locks(platform_key: str, url: str, manual_verify: bool, job_id: str):
    from scrapling.parser import Selector

    try:
        html = _ego_fetch_once(platform_key, url)
    except Exception as e:
        print(f"[SpotEgo] {platform_key} ego 抓取异常: {type(e).__name__}: {str(e)[:150]}")
        return None, False

    if not html:
        return None, False

    # 立创极端情况下短暂空壳页：重开一次即可，不做无头兜底（固定 ego lite）
    if platform_key == "lcsc" and _is_lcsc_login_redirect(html) and not _is_blocked_html(platform_key, html):
        time.sleep(0.8)
        try:
            html2 = _ego_fetch_once(platform_key, url)
            if html2 and len(html2) > len(html):
                html = html2
        except Exception:
            pass

    if _is_blocked_html(platform_key, html) or (platform_key == "lcsc" and _is_lcsc_login_redirect(html)):
        if manual_verify:
            _handoff_in_ego(platform_key, url)
        return None, True

    return Selector(html), False


def pool_fetch_page(platform_key: str, url: str, manual_verify: bool = False, job_id: str = ""):
    """固定在本机 ego lite 中打开页面并抓取。返回 (Selector_page_or_None, captcha_bool)。"""
    if platform_key not in PLATFORM_POOL_CFG:
        return None, False
    lock = _PLATFORM_LOCKS[platform_key]
    with lock:
        return _fetch_with_locks(platform_key, url, manual_verify, job_id)
