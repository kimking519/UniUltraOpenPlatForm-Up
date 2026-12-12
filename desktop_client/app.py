"""
UniUltra 桌面客户端（零数据瘦客户端空壳）
- 仅通过 Windows 原生 Edge WebView2 嵌入公司内网 UniUltra 网页服务
- 不包含任何数据库、源码、密码或业务数据，可安全打包分发给公司内网同事
- 使用 WebView2 原生 ZoomFactor 实现与浏览器完全一致的等比缩放（无底部留白）
- 支持 Ctrl + / - / 0、Ctrl + 滚轮缩放，F5 / Ctrl+R 刷新，Ctrl+Shift+R 强刷，Alt+左右 前进后退
- 支持 Windows 单实例防重开
"""
import ctypes
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

import webview


DEFAULT_CONFIG = {
    "app_title": "UniUltra 开放平台",
    "server_url": "http://127.0.0.1:8001",
    "width": 1440,
    "height": 900,
    "min_width": 1024,
    "min_height": 680,
    "zoom": 1.0,
    "check_timeout": 3,
}

_MUTEX_HANDLE = None


def get_app_dir() -> Path:
    """获取程序运行目录（用于读取外置 config.json）"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def get_resource_path(filename: str) -> Path:
    """获取打包资源目录（兼容 PyInstaller --onefile 的 _MEIPASS）"""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        p = Path(sys._MEIPASS) / filename
        if p.exists():
            return p
    return get_app_dir() / filename


def load_config() -> dict:
    """从同目录 config.json 读取内网服务地址与窗口配置"""
    cfg = DEFAULT_CONFIG.copy()
    cfg_path = get_app_dir() / "config.json"
    if cfg_path.exists():
        try:
            with cfg_path.open("r", encoding="utf-8") as f:
                user_cfg = json.load(f)
            if isinstance(user_cfg, dict):
                cfg.update(user_cfg)
        except Exception:
            pass
    cfg["server_url"] = str(cfg.get("server_url", "")).strip().rstrip("/")
    try:
        z = float(cfg.get("zoom", 1.0))
        cfg["zoom"] = max(0.5, min(2.0, z))
    except (TypeError, ValueError):
        cfg["zoom"] = 1.0
    return cfg


def ensure_single_instance(window_title: str) -> bool:
    """Windows 单实例检测：若已有窗口在运行，激活前置已有窗口并退出"""
    global _MUTEX_HANDLE
    if os.name != "nt":
        return True
    try:
        kernel32 = ctypes.windll.kernel32
        user32 = ctypes.windll.user32
        mutex_name = "Local\\UniUltraDesktopClientMutex_v1"
        _MUTEX_HANDLE = kernel32.CreateMutexW(None, False, mutex_name)
        ERROR_ALREADY_EXISTS = 183
        if kernel32.GetLastError() == ERROR_ALREADY_EXISTS:
            hwnd = user32.FindWindowW(None, window_title)
            if hwnd:
                SW_RESTORE = 9
                user32.ShowWindow(hwnd, SW_RESTORE)
                user32.SetForegroundWindow(hwnd)
            return False
    except Exception:
        pass
    return True


def is_server_reachable(url: str, timeout: float = 3.0) -> bool:
    """检测内网服务是否可连接（返回任意 HTTP 状态码均视为服务在线）"""
    try:
        req = urllib.request.Request(url, method="HEAD")
        with urllib.request.urlopen(req, timeout=timeout):
            return True
    except urllib.error.HTTPError:
        return True
    except Exception:
        return False


def build_offline_html(server_url: str) -> str:
    """服务不可达时的友好提示页面"""
    safe_url = server_url.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return f"""<!DOCTYPE html>
<html lang="zh">
<head>
<meta charset="UTF-8">
<title>无法连接到服务器</title>
<style>
  body {{
    margin: 0; height: 100vh; display: flex; align-items: center; justify-content: center;
    font-family: 'Segoe UI', 'Microsoft YaHei', sans-serif;
    background: linear-gradient(135deg, #0F172A 0%, #1E293B 100%); color: #F1F5F9;
  }}
  .card {{
    width: 440px; padding: 36px; border-radius: 16px;
    background: rgba(30, 41, 59, 0.88); border: 1px solid rgba(148, 163, 184, 0.25);
    box-shadow: 0 20px 40px rgba(0, 0, 0, 0.35); text-align: center;
  }}
  h2 {{ margin: 0 0 12px; font-size: 20px; }}
  p {{ margin: 8px 0; color: #94A3B8; font-size: 14px; line-height: 1.6; }}
  .url {{
    margin: 16px 0; padding: 10px 12px; border-radius: 8px;
    background: rgba(15, 23, 42, 0.7); color: #A5B4FC; font-family: Consolas, monospace; font-size: 13px;
    word-break: break-all;
  }}
  button {{
    margin-top: 14px; padding: 10px 26px; border: none; border-radius: 10px;
    background: linear-gradient(135deg, #6366F1 0%, #8B5CF6 100%); color: #fff;
    font-size: 14px; font-weight: 600; cursor: pointer;
  }}
  button:hover {{ filter: brightness(1.08); }}
</style>
</head>
<body>
  <div class="card">
    <h2>无法连接到 UniUltra 内网服务</h2>
    <p>当前无法访问以下服务器地址：</p>
    <div class="url">{safe_url}</div>
    <p>请确认已连接公司内网，或确认服务器程序已启动。<br>如需修改服务器地址，请编辑同目录的 <b>config.json</b>。</p>
    <button onclick="window.location.href='{safe_url}/'">重新连接</button>
  </div>
</body>
</html>"""


class DesktopApi:
    """暴露给页面的原生桌面能力：WebView2 原生等比缩放与强制刷新"""

    def __init__(self, default_zoom: float = 1.0):
        self._win = None
        self._zoom = default_zoom

    def bind_window(self, win):
        self._win = win

    def _get_webview2(self):
        if not self._win or not getattr(self._win, "native", None):
            return None
        return getattr(self._win.native, "webview", None)

    def set_zoom(self, factor: float) -> float:
        """通过 WebView2 原生 ZoomFactor 等比缩放（宽高同步自适应，无底部留白）"""
        z = round(max(0.5, min(2.0, float(factor))), 2)
        self._zoom = z
        wv = self._get_webview2()
        if wv is not None:
            try:
                from System import Action

                def _apply():
                    wv.ZoomFactor = z

                wv.Invoke(Action(_apply))
            except Exception:
                pass
        return z

    def get_zoom(self) -> float:
        return self._zoom

    def hard_reload(self) -> bool:
        """强制刷新（忽略缓存，等同浏览器 Ctrl+Shift+R）"""
        wv = self._get_webview2()
        if wv is not None:
            try:
                from System import Action

                def _reload():
                    if wv.CoreWebView2:
                        wv.CoreWebView2.CallDevToolsProtocolMethodAsync(
                            "Page.reload", '{"ignoreCache": true}'
                        )
                    else:
                        wv.Reload()

                wv.Invoke(Action(_reload))
                return True
            except Exception:
                pass
        return False


def build_desktop_script(default_zoom: float) -> str:
    """注入桌面端快捷键：WebView2 原生等比缩放 + F5/Ctrl+R/Ctrl+Shift+R 刷新 + Alt+左右前进后退"""
    return f"""
    (function() {{
        if (window.__uniDesktopHooked) return;
        window.__uniDesktopHooked = true;

        // 清除旧版可能遗留的 CSS zoom，完全交由 WebView2 原生 ZoomFactor 处理
        document.documentElement.style.zoom = '';

        const STORAGE_KEY = 'uniultra_desktop_zoom';
        const DEFAULT_ZOOM = {default_zoom:.2f};
        const MIN_ZOOM = 0.5;
        const MAX_ZOOM = 2.0;
        const STEP = 0.05;
        let hudTimer = null;

        function getSavedZoom() {{
            const raw = parseFloat(localStorage.getItem(STORAGE_KEY));
            if (!isNaN(raw) && raw >= MIN_ZOOM && raw <= MAX_ZOOM) return raw;
            return DEFAULT_ZOOM;
        }}

        function showHud(text) {{
            let hud = document.getElementById('__uni-desktop-hud');
            if (!hud) {{
                hud = document.createElement('div');
                hud.id = '__uni-desktop-hud';
                hud.style.cssText = [
                    'position:fixed', 'top:16px', 'right:16px', 'z-index:999999',
                    'padding:6px 14px', 'border-radius:10px',
                    'background:rgba(15,23,42,0.88)', 'color:#F8FAFC',
                    'font:600 13px/1.4 system-ui,-apple-system,sans-serif',
                    'box-shadow:0 8px 20px rgba(0,0,0,0.28)',
                    'pointer-events:none', 'transition:opacity 0.2s ease'
                ].join(';');
                document.body.appendChild(hud);
            }}
            hud.textContent = text;
            hud.style.opacity = '1';
            clearTimeout(hudTimer);
            hudTimer = setTimeout(() => {{ hud.style.opacity = '0'; }}, 1100);
        }}

        function applyNativeZoom(z, notify) {{
            const clamped = Math.round(Math.max(MIN_ZOOM, Math.min(MAX_ZOOM, z)) * 100) / 100;
            localStorage.setItem(STORAGE_KEY, String(clamped));
            if (window.pywebview && window.pywebview.api && window.pywebview.api.set_zoom) {{
                window.pywebview.api.set_zoom(clamped);
            }}
            if (notify) showHud('缩放 ' + Math.round(clamped * 100) + '%');
        }}

        // 页面加载后立即应用已保存的原生缩放比例
        const initialZoom = getSavedZoom();
        if (window.pywebview && window.pywebview.api) {{
            applyNativeZoom(initialZoom, false);
        }} else {{
            window.addEventListener('pywebviewready', function() {{
                applyNativeZoom(getSavedZoom(), false);
            }}, {{ once: true }});
        }}

        window.addEventListener('keydown', function(e) {{
            // F5 / Ctrl+F5 / Ctrl+R / Ctrl+Shift+R 刷新
            if (e.key === 'F5') {{
                e.preventDefault();
                if (e.ctrlKey && window.pywebview && window.pywebview.api && window.pywebview.api.hard_reload) {{
                    window.pywebview.api.hard_reload();
                }} else {{
                    window.location.reload();
                }}
                return;
            }}
            if (e.ctrlKey && !e.altKey && (e.key === 'r' || e.key === 'R')) {{
                e.preventDefault();
                if (e.shiftKey && window.pywebview && window.pywebview.api && window.pywebview.api.hard_reload) {{
                    window.pywebview.api.hard_reload();
                }} else {{
                    window.location.reload();
                }}
                return;
            }}
            // Alt + 左/右 前进后退
            if (e.altKey && !e.ctrlKey) {{
                if (e.key === 'ArrowLeft') {{ e.preventDefault(); window.history.back(); return; }}
                if (e.key === 'ArrowRight') {{ e.preventDefault(); window.history.forward(); return; }}
            }}
            // Ctrl + / - / 0 原生等比缩放
            if (e.ctrlKey && !e.altKey) {{
                if (e.key === '+' || e.key === '=' || e.code === 'NumpadAdd') {{
                    e.preventDefault();
                    applyNativeZoom(getSavedZoom() + STEP, true);
                }} else if (e.key === '-' || e.key === '_' || e.code === 'NumpadSubtract') {{
                    e.preventDefault();
                    applyNativeZoom(getSavedZoom() - STEP, true);
                }} else if (e.key === '0' || e.code === 'Numpad0') {{
                    e.preventDefault();
                    applyNativeZoom(DEFAULT_ZOOM, true);
                }}
            }}
        }}, true);

        // Ctrl + 滚轮 原生等比缩放
        window.addEventListener('wheel', function(e) {{
            if (!e.ctrlKey) return;
            e.preventDefault();
            const delta = e.deltaY < 0 ? STEP : -STEP;
            applyNativeZoom(getSavedZoom() + delta, true);
        }}, {{ passive: false, capture: true }});
    }})();
    """


def get_storage_path() -> str:
    """为桌面端提供独立的 WebView2 缓存目录（仅存登录态与主题/缩放偏好，不存业务数据）"""
    local_app_data = os.environ.get("LOCALAPPDATA") or str(Path.home())
    cache_dir = Path(local_app_data) / "UniUltraDesktop" / "webview_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    return str(cache_dir)


def main():
    cfg = load_config()
    url = cfg["server_url"]
    title = cfg["app_title"]

    if not ensure_single_instance(title):
        sys.exit(0)

    width = int(cfg["width"])
    height = int(cfg["height"])
    min_size = (int(cfg["min_width"]), int(cfg["min_height"]))
    timeout = float(cfg.get("check_timeout", 3))
    default_zoom = float(cfg.get("zoom", 1.0))

    webview.settings["ALLOW_DOWNLOADS"] = True
    api = DesktopApi(default_zoom=default_zoom)

    if is_server_reachable(url, timeout=timeout):
        win = webview.create_window(
            title=title,
            url=f"{url}/",
            js_api=api,
            width=width,
            height=height,
            min_size=min_size,
            zoomable=True,
            text_select=True,
        )
    else:
        win = webview.create_window(
            title=title,
            html=build_offline_html(url),
            js_api=api,
            width=width,
            height=height,
            min_size=min_size,
            zoomable=True,
            text_select=True,
        )

    api.bind_window(win)
    desktop_js = build_desktop_script(default_zoom)
    win.events.loaded += lambda: win.evaluate_js(desktop_js)

    icon_path = get_resource_path("icon.ico")
    start_kwargs = {
        "gui": "edgechromium",
        "private_mode": False,
        "storage_path": get_storage_path(),
    }
    if icon_path.exists():
        start_kwargs["icon"] = str(icon_path)

    webview.start(**start_kwargs)


if __name__ == "__main__":
    main()
