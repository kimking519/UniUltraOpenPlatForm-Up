"""三平台现货查询常驻浏览器池：每平台独立线程持有持久化 StealthySession，避免每次重开浏览器与弹窗连环触发。

设计要点：
1. Patchright/Scrapling 同步 API 要求同一线程内使用，因此每个平台固定一个专属守护线程与任务队列；
2. 每个平台使用独立 user_data_dir（.cache/spot_profile/<platform>），跨批次、跨两轮复用 Cookie 与本地存储；
3. 人工验证弹窗在同一 user_data_dir 上以有界面模式打开（先关无头会话释放目录锁），验证通过后重启无头会话直接继承；
4. 同一 job_id 内每平台最多弹一次人工验证窗口，避免第1轮/第2轮/多个型号连环弹窗卡死；
5. 导航使用 domcontentloaded + 短条件等待，不等待整页 network_idle，单平台异常不影响其他平台。
"""

from __future__ import annotations

import queue
import threading
import time
from pathlib import Path
from typing import Any, Optional

_ROOT = Path(__file__).resolve().parent.parent
PROFILE_ROOT = _ROOT / ".cache" / "spot_profile"

PLATFORM_POOL_CFG: dict[str, dict[str, Any]] = {
    "lcsc": {
        "label": "立创",
        "disable_resources": False,
        "action_timeout_ms": 5500,
    },
    "ickey": {
        "label": "云汉",
        "disable_resources": False,
        "action_timeout_ms": 8000,
    },
    "bomman": {
        "label": "圣禾堂",
        "disable_resources": True,
        "action_timeout_ms": 6500,
    },
}

_POPUP_LOCK = threading.Lock()
_POPUP_TRIED: set[tuple[str, str]] = set()
_POOLS: dict[str, "_PlatformWorker"] = {}
_POOLS_LOCK = threading.Lock()


def _claim_popup_once(platform_key: str, job_id: str) -> bool:
    scope = str(job_id or "").strip() or "manual_default_scope"
    with _POPUP_LOCK:
        key = (scope, platform_key)
        if key in _POPUP_TRIED:
            return False
        _POPUP_TRIED.add(key)
        if len(_POPUP_TRIED) > 5000:
            for k in list(_POPUP_TRIED)[:2500]:
                _POPUP_TRIED.discard(k)
        return True


def _fast_goto_setup(page) -> None:
    if getattr(page, "_uni_fast_goto", False):
        return
    orig_goto = page.goto

    def fast_goto(url, **kw):
        kw["wait_until"] = "domcontentloaded"
        kw.setdefault("timeout", 12000)
        return orig_goto(url, **kw)

    page.goto = fast_goto
    try:
        page._uni_fast_goto = True
    except Exception:
        pass


def _page_action_for(platform_key: str):
    timeout_ms = int(PLATFORM_POOL_CFG[platform_key]["action_timeout_ms"])

    def _act(page):
        try:
            if platform_key == "lcsc":
                page.wait_for_function(
                    "() => { const el = document.getElementById('__NEXT_DATA__'); if (el && el.textContent.includes('productRecordList')) return true; const t = document.body ? document.body.innerText : ''; return location.href.includes('passport.jlc.com/login') || t.includes('请按住滑块') || t.includes('拖动到最右边'); }",
                    timeout=timeout_ms,
                )
            elif platform_key == "ickey":
                page.wait_for_function(
                    "() => { const els = Array.from(document.querySelectorAll('.site-product-item')); const ok = els.some(e => /库[ ]?存/.test(e.innerText || '')); const t = document.body ? document.body.innerText : ''; const geo = els.length === 0 && (!!document.querySelector('.geetest_subitem') || t.includes('Click to verify') || t.includes('登录后搜索')); return ok || geo || t.includes('请按住滑块') || t.includes('拖动到最右边') || t.includes('相关的结果约 0 条'); }",
                    timeout=timeout_ms,
                )
            elif platform_key == "bomman":
                page.wait_for_function(
                    "() => { const t = document.body ? document.body.innerText : ''; return ((t.includes('¥') || t.includes('￥')) && (t.includes('库存') || t.includes('起订'))) || t.includes('请按住滑块') || t.includes('拖动到最右边'); }",
                    timeout=timeout_ms,
                )
        except Exception:
            pass

    return _act


def _is_blocked_html(platform_key: str, html: str) -> bool:
    import re as _re
    from utils.price_engine import _is_captcha_page
    if _is_captcha_page(html):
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


class _PlatformWorker:
    def __init__(self, platform_key: str):
        self.platform_key = platform_key
        self.cfg = PLATFORM_POOL_CFG[platform_key]
        self.user_data_dir = str(PROFILE_ROOT / platform_key)
        self._tasks: queue.Queue = queue.Queue()
        self._thread: threading.Thread | None = None
        self._session = None
        self._start_lock = threading.Lock()
        self._last_url = ""

    def _ensure_thread(self) -> None:
        with self._start_lock:
            if self._thread is not None and self._thread.is_alive():
                return
            Path(self.user_data_dir).mkdir(parents=True, exist_ok=True)
            self._thread = threading.Thread(target=self._run_loop, name=f"spot-browser-{self.platform_key}", daemon=True)
            self._thread.start()

    def _close_session(self) -> None:
        if self._session is not None:
            try:
                self._session.close()
            except Exception:
                pass
            self._session = None

    def _prepare_cookies_for_url(self, url: str) -> None:
        try:
            ctx = self._session.context
            from utils.interactive_captcha import load_saved_cookies_for_url
            existing = ctx.cookies() or []
            saved = load_saved_cookies_for_url(url)
            if self.platform_key == "lcsc":
                # 立创 ft_rid 为一次性挑战令牌，跨会话残留会触发 302 跳登录，每次导航前剔除并补齐已验证 Cookie
                keep = [c for c in existing if c.get("name") != "ft_rid"]
                by_key = {(str(c.get("name")), str(c.get("domain")), str(c.get("path"))): c for c in keep}
                for c in saved:
                    k = (str(c.get("name")), str(c.get("domain")), str(c.get("path")))
                    by_key.setdefault(k, c)
                merged = list(by_key.values())
                ctx.clear_cookies()
                if merged:
                    ctx.add_cookies(merged)
            elif len(existing) < 5 and saved:
                ctx.add_cookies(saved)
        except Exception as e:
            print(f"[SpotPool] {self.platform_key} Cookie 准备跳过: {e}")

    def _ensure_session(self):
        if self._session is not None:
            try:
                _ = self._session.context.pages
                return self._session
            except Exception:
                self._close_session()

        from scrapling.engines._browsers._stealth import StealthySession
        s = StealthySession(
            headless=True,
            disable_resources=bool(self.cfg["disable_resources"]),
            timeout=16000,
            retries=1,
            user_data_dir=self.user_data_dir,
            load_dom=False,
            network_idle=False,
        )
        s.start()
        self._session = s
        url_map = {
            "lcsc": "https://so.szlcsc.com/",
            "ickey": "https://search.ickey.cn/",
            "bomman": "https://www.bomman.com/",
        }
        self._prepare_cookies_for_url(url_map.get(self.platform_key, "https://www.bomman.com/"))
        return s

    def _run_loop(self) -> None:
        try:
            import atexit
            atexit.register(self._close_session)
        except Exception:
            pass
        while True:
            task = self._tasks.get()
            if task is None:
                break
            fn, args, kwargs, out_q = task
            try:
                out_q.put((True, fn(*args, **kwargs)))
            except Exception as e:
                self._close_session()
                out_q.put((False, e))

    def submit(self, fn, *args, timeout: float = 30.0, **kwargs):
        self._ensure_thread()
        out_q: queue.Queue = queue.Queue(maxsize=1)
        self._tasks.put((fn, args, kwargs, out_q))
        ok, val = out_q.get(timeout=timeout)
        if not ok:
            raise val
        return val

    def _fetch_once(self):
        s = self._ensure_session()
        self._prepare_cookies_for_url(self._last_url)
        return s.fetch(
            self._last_url,
            timeout=16000,
            load_dom=False,
            network_idle=False,
            page_setup=_fast_goto_setup,
            page_action=_page_action_for(self.platform_key),
            wait=150,
        )

    def _do_fetch(self, url: str, manual_verify: bool, job_id: str):
        self._last_url = url
        page = self._fetch_once()
        html = ""
        try:
            html = str(getattr(page, "html_content", "") or "")
        except Exception:
            html = ""

        if self.platform_key == "lcsc" and _is_lcsc_login_redirect(html) and not _is_blocked_html(self.platform_key, html):
            self._close_session()
            page = self._fetch_once()
            html = str(getattr(page, "html_content", "") or "")

        if self.platform_key == "lcsc" and _is_lcsc_login_redirect(html) and not _is_blocked_html(self.platform_key, html):
            return None, False

        if not _is_blocked_html(self.platform_key, html):
            return page, False

        if not manual_verify:
            return None, True

        if not _claim_popup_once(self.platform_key, job_id):
            return None, True

        self._close_session()
        from utils.interactive_captcha import solve_captcha_page
        try:
            solved = solve_captcha_page(url, self.cfg["label"], timeout_sec=90, profile_dir=self.user_data_dir, platform_key=self.platform_key)
        except Exception as e:
            print(f"[SpotPool] {self.platform_key} 人工验证异常: {e}")
            solved = None

        try:
            self._close_session()
        except Exception:
            pass

        if solved is not None:
            s_html = str(getattr(solved, "html_content", "") or "")
            if s_html and not _is_blocked_html(self.platform_key, s_html):
                return solved, False
        return None, True

    def fetch(self, url: str, manual_verify: bool = False, job_id: str = ""):
        budget = 110.0 if manual_verify else 30.0
        try:
            return self.submit(self._do_fetch, url, manual_verify, job_id, timeout=budget)
        except Exception as e:
            print(f"[SpotPool] {self.platform_key} 抓取异常: {type(e).__name__}: {str(e)[:120]}")
            return None, False


def pool_fetch_page(platform_key: str, url: str, manual_verify: bool = False, job_id: str = ""):
    """返回 (page_obj_or_None, captcha_bool)。captcha_bool=True 表示被验证码/拦截挡住且未完成人工验证。"""
    with _POOLS_LOCK:
        worker = _POOLS.get(platform_key)
        if worker is None:
            worker = _PlatformWorker(platform_key)
            _POOLS[platform_key] = worker
    page, is_captcha = worker.fetch(url, manual_verify=manual_verify, job_id=job_id)
    return page, is_captcha
