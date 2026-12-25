"""交互式滑块/人机验证弹窗助手（仅用于用户在页面上手动点击触发的现货查价）。

优化点：
1. 使用与无头抓取相同的 Scrapling StealthySession（Patchright 内核），并复用同一 user_data_dir，
   使人工验证通过后的 Cookie 与 localStorage 直接保留给后续无头抓取；
2. 每 0.8 秒轮询一次可见文本，一旦滑块提示消失且商品数据渲染完成即关闭窗口（不再傻等 networkidle）；
3. 用户可点顶部「我已完成验证」按钮加速确认，也可直接关闭窗口跳过（立即返回不空等）；
4. 通过后同步备份 Cookie 到 .cache/price_cookies.json。
"""

from __future__ import annotations

import json as _json
import time
from pathlib import Path
from threading import Lock
from typing import Optional

_INTERACTIVE_LOCK = Lock()
PROFILE_DIR = Path(__file__).resolve().parent.parent / ".cache" / "price_verify_profile"
COOKIE_FILE = PROFILE_DIR.parent / "price_cookies.json"

_BANNER_JS = """
(label) => {
    if (window.__uniUserVerified === undefined) window.__uniUserVerified = false;
    const old = document.getElementById('uni-verify-banner');
    if (old) old.remove();
    if (!document.body) return;
    const bar = document.createElement('div');
    bar.id = 'uni-verify-banner';
    bar.style.cssText = 'position:fixed;top:0;left:0;right:0;z-index:2147483647;background:#4F46E5;color:#fff;padding:12px 18px;font:600 15px/1.4 sans-serif;box-shadow:0 4px 16px rgba(0,0,0,0.3);display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;';
    const txt = document.createElement('span');
    txt.textContent = '【UniUltra ERP】' + label + ' 需人工验证：完成滑块后窗口会自动关闭继续（也可完成后点右侧按钮）。';
    const btn = document.createElement('button');
    btn.id = 'uni-verify-done-btn';
    btn.textContent = window.__uniUserVerified ? '已收到确认，正在提取...' : '我已完成验证，点此继续';
    btn.style.cssText = 'background:#10B981;color:#fff;border:none;padding:7px 14px;border-radius:6px;font-size:14px;cursor:pointer;font-weight:700;';
    btn.onclick = function () { window.__uniUserVerified = true; btn.textContent = '已收到确认，正在提取...'; };
    bar.appendChild(txt);
    bar.appendChild(btn);
    document.body.appendChild(bar);
}
"""


def _selector_from_html(html: str):
    from scrapling.parser import Selector
    return Selector(html)


def save_cookies_from_context(ctx) -> None:
    try:
        cookies = ctx.cookies() or []
        COOKIE_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = COOKIE_FILE.with_suffix('.tmp')
        tmp.write_text(_json.dumps(cookies, ensure_ascii=False), encoding='utf-8')
        tmp.replace(COOKIE_FILE)
    except Exception as e:
        print(f"[InteractiveCaptcha] 保存 Cookie 失败: {e}")


def load_saved_cookies_for_url(url: str) -> list:
    try:
        if not COOKIE_FILE.exists():
            return []
        from urllib.parse import urlparse
        host = (urlparse(url).hostname or '').lower()
        data = _json.loads(COOKIE_FILE.read_text(encoding='utf-8') or '[]')
        out = []
        for c in data:
            cd = str(c.get('domain') or '').lower().lstrip('.')
            if cd and (host == cd or host.endswith('.' + cd)):
                cc = dict(c)
                if cc.get('expires') in (-1, 0):
                    cc.pop('expires', None)
                out.append(cc)
        return out
    except Exception:
        return []


def solve_captcha_page(url: str, platform_label: str, timeout_sec: int = 90, profile_dir: Optional[str] = None, platform_key: str = "") -> Optional[object]:
    """在指定浏览器用户目录上弹出有界面窗口供人工滑块验证，返回验证后的 Selector；失败/超时返回 None。"""
    from utils.price_engine import _is_captcha_page

    with _INTERACTIVE_LOCK:
        try:
            from scrapling.engines._browsers._stealth import StealthySession
        except Exception as e:
            print(f"[InteractiveCaptcha] 导入 StealthySession 失败: {e}")
            return None

        udir = str(profile_dir or PROFILE_DIR)
        Path(udir).mkdir(parents=True, exist_ok=True)
        deadline = time.time() + max(20, int(timeout_sec))
        captcha_prompts = ("请按住滑块", "拖动到最右边", "滑块验证", "请完成滑块验证", "为保护您的账号安全，请完成")

        try:
            with StealthySession(
                headless=False,
                disable_resources=False,
                timeout=25000,
                retries=1,
                user_data_dir=udir,
                load_dom=False,
                network_idle=False,
            ) as session:
                ctx = session.context
                pages = ctx.pages or []
                page = pages[0] if pages else ctx.new_page()

                try:
                    page.goto(url, wait_until="domcontentloaded", timeout=25000)
                except Exception as e:
                    print(f"[InteractiveCaptcha] 导航提示（继续检测当前页面）: {str(e)[:100]}")

                ready_streak = 0
                while time.time() < deadline:
                    time.sleep(0.8)
                    try:
                        if page.is_closed() or not (ctx.pages or []):
                            print(f"[InteractiveCaptcha] 用户关闭了 {platform_label} 验证窗口")
                            return None

                        try:
                            page.evaluate(_BANNER_JS, platform_label)
                        except Exception:
                            pass

                        html = page.content() or ""
                        try:
                            txt = page.inner_text("body", timeout=2000) or ""
                        except Exception:
                            txt = ""
                        txt_clean = " ".join(txt.split())

                        manual_ok = False
                        try:
                            manual_ok = bool(page.evaluate("() => window.__uniUserVerified === true"))
                        except Exception:
                            manual_ok = False

                        captcha_by_text = any(k in txt_clean for k in captcha_prompts) or _is_captcha_page(html)
                        import re as _re
                        if platform_key == "lcsc":
                            looks_like_products = "productRecordList" in html
                        elif platform_key == "ickey":
                            looks_like_products = bool(_re.search(r'class="[^"]*\bsite-product-item\b', html))
                        else:
                            looks_like_products = ("¥" in txt_clean or "￥" in txt_clean) and "库存" in txt_clean and len(txt_clean) > 400
                        ready = (not captcha_by_text) and (looks_like_products or (manual_ok and len(txt_clean) > 200))
                        if not ready:
                            ready_streak = 0
                            continue

                        ready_streak += 1
                        if ready_streak < 2:
                            continue

                        try:
                            page.evaluate("() => { const b = document.getElementById('uni-verify-banner'); if (b) b.remove(); }")
                        except Exception:
                            pass
                        html_final = page.content() or html
                        if _is_captcha_page(html_final):
                            ready_streak = 0
                            continue
                        save_cookies_from_context(ctx)
                        print(f"[InteractiveCaptcha] {platform_label} 验证通过，已返回商品页", flush=True)
                        return _selector_from_html(html_final)
                    except Exception as poll_err:
                        msg = str(poll_err or "")
                        if "closed" in msg.lower():
                            return None
                        continue

                print(f"[InteractiveCaptcha] {platform_label} 人工验证超时（{timeout_sec} 秒）", flush=True)
                return None
        except Exception as e:
            print(f"[InteractiveCaptcha] 无法弹出交互验证窗口: {e}")
            return None
