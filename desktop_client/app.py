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
import threading
import urllib.error
import urllib.request
from pathlib import Path

import webview


DEFAULT_CONFIG = {
    "app_title": "天聚ERP平台",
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
                SW_SHOW = 5
                SW_RESTORE = 9
                user32.ShowWindow(hwnd, SW_SHOW)
                if user32.IsIconic(hwnd):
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
    <h2>无法连接到 天聚ERP平台 服务</h2>
    <p>当前无法访问以下服务器地址：</p>
    <div class="url">{safe_url}</div>
    <p>请确认已连接公司内网，或确认服务器程序已启动。<br>如需修改服务器地址，请编辑同目录的 <b>config.json</b>。</p>
    <button onclick="window.location.href='{safe_url}/'">重新连接</button>
  </div>
</body>
</html>"""


class DesktopApi:
    """暴露给页面的原生桌面能力：WebView2 原生等比缩放、强制刷新与多窗口打开"""

    def __init__(
        self,
        default_zoom: float = 1.0,
        server_url: str = "",
        app_title: str = "天聚ERP平台",
        default_width: int = 1440,
        default_height: int = 900,
        min_size: tuple = (1024, 680),
    ):
        self._win = None
        self._zoom = default_zoom
        self._server_url = (server_url or "").rstrip("/")
        self._app_title = app_title
        self._default_width = default_width
        self._default_height = default_height
        self._min_size = min_size
        self._compact_mode = False
        self._normal_bounds = None

    def bind_window(self, win):
        self._win = win

    def open_new_window(
        self,
        target_url: str = "/",
        page_title: str = "",
        dedupe_key: str = "",
        import_payload_json: str = "",
        on_top: bool = False,
    ) -> bool:
        """在同一 WebView2 进程内打开独立子窗口（共享登录态）。

        传 dedupe_key（如 uniqq:<型号>）时按 key 去重：同型号窗口已开则聚焦已有窗口并注入参数，不重复新建。
        """
        try:
            try:
                from window_registry import (
                    find_open_window,
                    focus_window,
                    inject_import_to_window,
                    register_window,
                )
            except ImportError:
                from desktop_client.window_registry import (
                    find_open_window,
                    focus_window,
                    inject_import_to_window,
                    register_window,
                )

            dkey = (dedupe_key or "").strip()
            if dkey:
                exist = find_open_window(dkey)
                if exist is not None:
                    focus_window(exist)
                    if import_payload_json:
                        inject_import_to_window(exist, import_payload_json)
                    return True

            raw = (target_url or "/").strip()
            if raw.startswith("http://") or raw.startswith("https://"):
                full_url = raw
            else:
                if not raw.startswith("/"):
                    raw = "/" + raw
                full_url = f"{self._server_url}{raw}" if self._server_url else raw

            win_title = f"{page_title} - {self._app_title}" if page_title else self._app_title
            child_api = DesktopApi(
                default_zoom=self._zoom,
                server_url=self._server_url,
                app_title=self._app_title,
                default_width=self._default_width,
                default_height=self._default_height,
                min_size=self._min_size,
            )

            is_uniqq = "uniqq" in str(target_url or "").lower()
            child_kwargs = {
                "title": win_title,
                "url": full_url,
                "js_api": child_api,
                "width": self._default_width,
                "height": self._default_height,
                "min_size": (240, 260) if is_uniqq else self._min_size,
                "resizable": True,
                "zoomable": True,
                "text_select": True,
                "background_color": "#0F172A",
            }
            # UniQQ 等工具窗口默认系统级置顶，可在窗口内按钮关闭
            if on_top or is_uniqq:
                child_kwargs["on_top"] = True
            # 相对当前窗口轻微错开，方便一眼看到新弹出的独立窗口
            if self._win is not None:
                try:
                    cx = int(self._win.x) + 36
                    cy = int(self._win.y) + 36
                    child_kwargs["x"] = cx
                    child_kwargs["y"] = cy
                except Exception:
                    pass

            child_win = webview.create_window(**child_kwargs)
            child_api.bind_window(child_win)
            if dkey:
                register_window(dkey, child_win)
            desktop_js = build_desktop_script(self._zoom)

            def _on_child_loaded():
                try:
                    child_win.evaluate_js(desktop_js)
                except Exception:
                    pass
                try:
                    child_win.set_title(win_title)
                except Exception:
                    pass

            child_win.events.loaded += lambda: _on_child_loaded()
            if is_uniqq:
                def _save_compact_if_active(*_a):
                    try:
                        if child_api._compact_mode:
                            child_api._persist_current_compact_bounds()
                    except Exception:
                        pass

                try:
                    child_win.events.resized += _save_compact_if_active
                    child_win.events.moved += _save_compact_if_active
                    child_win.events.closing += _save_compact_if_active
                except Exception:
                    pass
            return True
        except Exception:
            return False

    def set_window_on_top(self, on_top: bool = True) -> bool:
        """在 WinForms UI 线程安全设置当前调用窗口（UniQQ 子窗口自身）是否置顶；避免跨线程崩溃。"""
        try:
            win = self._win
            if win is None:
                return False
            flag = bool(on_top)
            native = getattr(win, "native", None)
            if native is not None and os.name == "nt":
                def _apply_topmost():
                    try:
                        native.TopMost = flag
                    except Exception:
                        pass

                try:
                    if getattr(native, "InvokeRequired", False):
                        from System import Action
                        native.BeginInvoke(Action(_apply_topmost))
                    else:
                        _apply_topmost()
                    return True
                except Exception:
                    pass
            win.on_top = flag
            return True
        except Exception:
            return False

    def open_external_url(self, url: str = "") -> bool:
        """通过系统 ShellExecute 异步唤起 tencent:// 或外部网页，避免在 WebView2 进程内弹出子窗口或阻塞协议确认框导致崩溃。"""
        try:
            raw = str(url or "").strip()
            if not raw:
                return False
            low = raw.lower()
            if not (low.startswith("tencent://") or low.startswith("http://") or low.startswith("https://")):
                return False

            def _launch():
                try:
                    if os.name == "nt":
                        os.startfile(raw)
                    else:
                        import webbrowser
                        webbrowser.open(raw)
                except Exception:
                    pass

            threading.Thread(target=_launch, daemon=True).start()
            return True
        except Exception:
            return False

    def open_qq_and_fill(
        self,
        url: str = "",
        text: str = "",
        model: str = "",
        check_duplicate: bool = True,
        auto_send: bool = False,
        force_fill: bool = False,
    ):
        """唤起 QQ 并通过 UIA 完成异常检测、防重复询价、精准填入输入框与可选自动发送。"""
        try:
            try:
                from qq_uia_helper import open_qq_and_fill_sync
            except ImportError:
                from desktop_client.qq_uia_helper import open_qq_and_fill_sync
            return open_qq_and_fill_sync(
                url=url,
                text=text,
                model=model,
                check_duplicate=bool(check_duplicate),
                auto_send=bool(auto_send),
                force_fill=bool(force_fill),
            )
        except Exception as e:
            self.open_external_url(url)
            return {"success": False, "status": "fallback", "message": str(e)}

    def read_qq_chat(self):
        """读取当前 QQ 聊天窗口的对方名称与最近聊天记录，用于 AI 提取报价。"""
        try:
            try:
                from qq_uia_helper import read_current_qq_chat
            except ImportError:
                from desktop_client.qq_uia_helper import read_current_qq_chat
            return read_current_qq_chat()
        except Exception as e:
            return {"success": False, "message": str(e)}

    def _compact_state_path(self) -> Path:
        return get_user_data_dir() / "uniqq_compact_state.json"

    def _load_compact_bounds(self, default_w: int = 300, default_h: int = 620) -> dict:
        res = {"x": None, "y": None, "width": max(240, int(default_w)), "height": max(260, int(default_h))}
        p = self._compact_state_path()
        if p.exists():
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    w = int(data.get("width", res["width"]))
                    h = int(data.get("height", res["height"]))
                    if 240 <= w <= 1600 and 260 <= h <= 1600:
                        res["width"] = w
                        res["height"] = h
                    if data.get("x") is not None and data.get("y") is not None:
                        x, y = int(data["x"]), int(data["y"])
                        if _is_valid_window_pos(x, y, res["width"], res["height"]):
                            res["x"] = x
                            res["y"] = y
            except Exception:
                pass
        return res

    def _persist_current_compact_bounds(self) -> None:
        win = self._win
        if win is None:
            return
        native = getattr(win, "native", None)
        x = y = w = h = None
        if native is not None:
            try:
                ws = str(getattr(native, "WindowState", "Normal"))
                if ws == "Normal":
                    x, y = int(native.Left), int(native.Top)
                    w, h = int(native.Width), int(native.Height)
            except Exception:
                pass
        if w is None or h is None:
            try:
                x, y = int(win.x), int(win.y)
                w, h = int(win.width), int(win.height)
            except Exception:
                return
        if w < 240 or h < 260 or not _is_valid_window_pos(x, y, w, h):
            return
        p = self._compact_state_path()
        tmp = p.with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps({"x": x, "y": y, "width": w, "height": h}, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, p)
        except Exception:
            try:
                if tmp.exists():
                    tmp.unlink()
            except Exception:
                pass

    def set_window_compact_mode(self, compact: bool = True, width: int = 300, height: int = 620) -> bool:
        """切换 UniQQ 精简小窗模式：支持手动调整大小并持久化记忆，还原时恢复原窗口尺寸与位置。"""
        try:
            win = self._win
            if win is None:
                return False
            want = bool(compact)
            native = getattr(win, "native", None)

            if want:
                # 切入精简模式前记录当前常规窗口几何状态
                if not self._compact_mode:
                    self._normal_bounds = _read_native_window_state(
                        win,
                        {"x": None, "y": None, "width": self._default_width, "height": self._default_height, "maximized": False},
                        240,
                        260,
                    )
                target = self._load_compact_bounds(width, height)
                self._compact_mode = True

                if native is not None and os.name == "nt":
                    def _shrink():
                        try:
                            import System.Drawing as Drawing
                            import System.Windows.Forms as WinForms

                            native.MinimumSize = Drawing.Size(240, 260)
                            if native.WindowState != WinForms.FormWindowState.Normal:
                                native.WindowState = WinForms.FormWindowState.Normal
                            native.Width = int(target["width"])
                            native.Height = int(target["height"])
                            if target["x"] is not None and target["y"] is not None:
                                native.Left = int(target["x"])
                                native.Top = int(target["y"])
                            native.TopMost = True
                        except Exception:
                            pass

                    if getattr(native, "InvokeRequired", False):
                        from System import Action
                        native.BeginInvoke(Action(_shrink))
                    else:
                        _shrink()
                    return True

                try:
                    win.resize(int(target["width"]), int(target["height"]))
                    win.on_top = True
                except Exception:
                    pass
                return True
            else:
                # 退出精简模式前保存用户手动调整后的小窗大小与位置
                if self._compact_mode:
                    self._persist_current_compact_bounds()
                self._compact_mode = False
                restore = self._normal_bounds or {
                    "x": None,
                    "y": None,
                    "width": self._default_width,
                    "height": self._default_height,
                    "maximized": False,
                }

                if native is not None and os.name == "nt":
                    def _restore():
                        try:
                            import System.Windows.Forms as WinForms

                            native.Width = int(restore.get("width", self._default_width))
                            native.Height = int(restore.get("height", self._default_height))
                            if restore.get("x") is not None and restore.get("y") is not None:
                                native.Left = int(restore["x"])
                                native.Top = int(restore["y"])
                            if restore.get("maximized"):
                                native.WindowState = WinForms.FormWindowState.Maximized
                        except Exception:
                            pass

                    if getattr(native, "InvokeRequired", False):
                        from System import Action
                        native.BeginInvoke(Action(_restore))
                    else:
                        _restore()
                    return True

                try:
                    win.resize(int(restore.get("width", self._default_width)), int(restore.get("height", self._default_height)))
                except Exception:
                    pass
                return True
        except Exception:
            return False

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

        // ============ 全局 Ctrl+F 页内查找栏（零 DOM 侵入，支持大表格滚动定位） ============
        const findState = {{
            open: false,
            ranges: [],
            index: -1,
            timer: null,
        }};

        function ensureFindStyle() {{
            if (document.getElementById('__uni-find-style')) return;
            const st = document.createElement('style');
            st.id = '__uni-find-style';
            st.textContent = `
                ::highlight(uni-find-all) {{
                    background-color: #FEF08A;
                    color: #0F172A;
                }}
                ::highlight(uni-find-active) {{
                    background-color: #F97316;
                    color: #FFFFFF;
                }}
                #__uni-find-bar {{
                    position: fixed; top: 14px; right: 18px; z-index: 999998;
                    display: none; align-items: center; gap: 6px;
                    padding: 7px 10px; border-radius: 12px;
                    background: var(--card-bg-solid, #FFFFFF);
                    color: var(--text-main, #0F172A);
                    border: 1px solid var(--border, rgba(148,163,184,0.35));
                    box-shadow: 0 12px 28px rgba(15,23,42,0.22);
                    font-family: system-ui, -apple-system, 'Segoe UI', sans-serif;
                }}
                #__uni-find-bar.open {{ display: flex; }}
                #__uni-find-bar input[type="text"] {{
                    width: 210px !important; height: 28px !important;
                    padding: 0 8px !important; margin: 0 !important;
                    border: 1px solid var(--border, rgba(148,163,184,0.4)) !important;
                    border-radius: 7px !important;
                    background: var(--bg-main, #F1F5F9) !important;
                    color: var(--text-main, #0F172A) !important;
                    font-size: 13px !important; outline: none !important;
                    box-sizing: border-box !important;
                }}
                #__uni-find-bar input[type="text"]:focus {{
                    border-color: var(--primary, #6366F1) !important;
                    box-shadow: 0 0 0 2px rgba(99,102,241,0.16) !important;
                }}
                #__uni-find-count {{
                    min-width: 46px; text-align: center;
                    font-size: 12px; font-variant-numeric: tabular-nums;
                    color: var(--text-muted, #64748B); user-select: none;
                }}
                #__uni-find-bar button {{
                    width: 26px; height: 26px; padding: 0; border-radius: 6px;
                    border: 1px solid transparent; background: transparent;
                    color: var(--text-main, #0F172A); font-size: 13px;
                    cursor: pointer; display: inline-flex; align-items: center; justify-content: center;
                }}
                #__uni-find-bar button:hover {{
                    background: rgba(99,102,241,0.12); color: var(--primary, #6366F1);
                }}
            `;
            document.head.appendChild(st);
        }}

        function clearFindHighlights() {{
            if (window.CSS && CSS.highlights) {{
                CSS.highlights.delete('uni-find-all');
                CSS.highlights.delete('uni-find-active');
            }}
            findState.ranges = [];
            findState.index = -1;
        }}

        function updateFindCount(text) {{
            const el = document.getElementById('__uni-find-count');
            if (el) el.textContent = text;
        }}

        function applyFindHighlight() {{
            const total = findState.ranges.length;
            if (!total) {{
                if (window.CSS && CSS.highlights) {{
                    CSS.highlights.delete('uni-find-all');
                    CSS.highlights.delete('uni-find-active');
                }}
                const inp = document.getElementById('__uni-find-input');
                updateFindCount(inp && inp.value.trim() ? '0 / 0' : '');
                return;
            }}
            const idx = ((findState.index % total) + total) % total;
            findState.index = idx;
            updateFindCount((idx + 1) + ' / ' + total);

            if (window.CSS && CSS.highlights && typeof Highlight !== 'undefined') {{
                CSS.highlights.set('uni-find-all', new Highlight(...findState.ranges));
                CSS.highlights.set('uni-find-active', new Highlight(findState.ranges[idx]));
            }}

            const activeRange = findState.ranges[idx];
            const el = activeRange.startContainer && activeRange.startContainer.parentElement;
            if (el && el.scrollIntoView) {{
                el.scrollIntoView({{ behavior: 'smooth', block: 'center', inline: 'center' }});
            }}
        }}

        function runFind(query) {{
            clearFindHighlights();
            const q = (query || '').trim().toLowerCase();
            if (!q) {{
                updateFindCount('');
                return;
            }}
            const bar = document.getElementById('__uni-find-bar');
            const hud = document.getElementById('__uni-desktop-hud');
            const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT, {{
                acceptNode: function(node) {{
                    if (!node.nodeValue || !node.nodeValue.trim()) return NodeFilter.FILTER_REJECT;
                    const p = node.parentElement;
                    if (!p) return NodeFilter.FILTER_REJECT;
                    const tag = p.tagName;
                    if (tag === 'SCRIPT' || tag === 'STYLE' || tag === 'NOSCRIPT' || tag === 'TEXTAREA') {{
                        return NodeFilter.FILTER_REJECT;
                    }}
                    if ((bar && bar.contains(p)) || (hud && hud.contains(p))) return NodeFilter.FILTER_REJECT;
                    if (p.offsetParent === null && getComputedStyle(p).position !== 'fixed') return NodeFilter.FILTER_REJECT;
                    return NodeFilter.FILTER_ACCEPT;
                }}
            }});
            const ranges = [];
            let node;
            while ((node = walker.nextNode())) {{
                const text = node.nodeValue.toLowerCase();
                let pos = 0;
                while ((pos = text.indexOf(q, pos)) !== -1) {{
                    const r = document.createRange();
                    r.setStart(node, pos);
                    r.setEnd(node, pos + q.length);
                    ranges.push(r);
                    pos += q.length;
                    if (ranges.length >= 2000) break;
                }}
                if (ranges.length >= 2000) break;
            }}
            findState.ranges = ranges;
            findState.index = ranges.length ? 0 : -1;
            applyFindHighlight();
        }}

        function jumpFind(delta) {{
            if (!findState.ranges.length) {{
                const inp = document.getElementById('__uni-find-input');
                if (inp && inp.value.trim()) runFind(inp.value);
                return;
            }}
            findState.index += delta;
            applyFindHighlight();
        }}

        function closeFindBar() {{
            const bar = document.getElementById('__uni-find-bar');
            if (bar) bar.classList.remove('open');
            findState.open = false;
            clearFindHighlights();
            updateFindCount('');
        }}

        function openFindBar() {{
            ensureFindStyle();
            let bar = document.getElementById('__uni-find-bar');
            if (!bar) {{
                bar = document.createElement('div');
                bar.id = '__uni-find-bar';
                bar.innerHTML = `
                    <input type="text" id="__uni-find-input" placeholder="页面内查找 (Enter 下一个)...">
                    <span id="__uni-find-count"></span>
                    <button type="button" id="__uni-find-prev" title="上一个 (Shift+Enter)">↑</button>
                    <button type="button" id="__uni-find-next" title="下一个 (Enter)">↓</button>
                    <button type="button" id="__uni-find-close" title="关闭 (Esc)">×</button>
                `;
                document.body.appendChild(bar);

                const inp = bar.querySelector('#__uni-find-input');
                inp.addEventListener('input', function() {{
                    clearTimeout(findState.timer);
                    findState.timer = setTimeout(() => runFind(inp.value), 100);
                }});
                inp.addEventListener('keydown', function(e) {{
                    if (e.key === 'Enter') {{
                        e.preventDefault();
                        jumpFind(e.shiftKey ? -1 : 1);
                    }} else if (e.key === 'Escape') {{
                        e.preventDefault();
                        closeFindBar();
                    }}
                }});
                bar.querySelector('#__uni-find-prev').addEventListener('click', () => jumpFind(-1));
                bar.querySelector('#__uni-find-next').addEventListener('click', () => jumpFind(1));
                bar.querySelector('#__uni-find-close').addEventListener('click', closeFindBar);
            }}

            bar.classList.add('open');
            findState.open = true;
            const inp = bar.querySelector('#__uni-find-input');
            const sel = (window.getSelection ? String(window.getSelection()).trim() : '');
            if (sel && sel.length <= 60 && !sel.includes('\\n')) {{
                inp.value = sel;
            }}
            inp.focus();
            inp.select();
            if (inp.value.trim()) runFind(inp.value);
        }}

        window.addEventListener('keydown', function(e) {{
            if (e.ctrlKey && !e.altKey && (e.key === 'f' || e.key === 'F')) {{
                e.preventDefault();
                openFindBar();
                return;
            }}
            if (e.key === 'F3' && findState.open) {{
                e.preventDefault();
                jumpFind(e.shiftKey ? -1 : 1);
                return;
            }}
            if (e.key === 'Escape' && findState.open) {{
                e.preventDefault();
                closeFindBar();
            }}
        }}, true);
    }})();
    """


def get_user_data_dir() -> Path:
    """获取当前用户的本地数据目录（%LOCALAPPDATA%\\UniUltraDesktop）"""
    local_app_data = os.environ.get("LOCALAPPDATA") or str(Path.home())
    data_dir = Path(local_app_data) / "UniUltraDesktop"
    data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir


def get_storage_path() -> str:
    """为桌面端提供独立的 WebView2 缓存目录（仅存登录态与主题/缩放偏好，不存业务数据）"""
    cache_dir = get_user_data_dir() / "webview_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    return str(cache_dir)


def get_window_state_path() -> Path:
    """获取窗口位置与大小持久化文件路径"""
    return get_user_data_dir() / "window_state.json"


def _get_virtual_screen_rect():
    """获取 Windows 虚拟桌面范围 (vx, vy, vw, vh)，用于多屏拔插越界校验"""
    if os.name != "nt":
        return None
    try:
        user32 = ctypes.windll.user32
        vx = int(user32.GetSystemMetrics(76))  # SM_XVIRTUALSCREEN
        vy = int(user32.GetSystemMetrics(77))  # SM_YVIRTUALSCREEN
        vw = int(user32.GetSystemMetrics(78))  # SM_CXVIRTUALSCREEN
        vh = int(user32.GetSystemMetrics(79))  # SM_CYVIRTUALSCREEN
        if vw > 0 and vh > 0:
            return (vx, vy, vw, vh)
    except Exception:
        pass
    return None


def _is_valid_window_pos(x: int, y: int, width: int, height: int) -> bool:
    """校验窗口坐标是否有效且至少标题栏区域处于当前可见屏幕内"""
    if x <= -10000 or y <= -10000:
        return False
    rect = _get_virtual_screen_rect()
    if not rect:
        return True
    vx, vy, vw, vh = rect
    # 确保至少有 120px 宽度和 60px 顶部区域在虚拟屏幕内，避免副屏断开后窗口不可见
    return (
        x + width >= vx + 120
        and x <= vx + vw - 120
        and y >= vy - 10
        and y <= vy + vh - 60
    )


def load_window_state(default_width: int, default_height: int, min_width: int, min_height: int) -> dict:
    """读取上次关闭时保存的窗口位置、大小与最大化状态"""
    state = {
        "x": None,
        "y": None,
        "width": max(min_width, default_width),
        "height": max(min_height, default_height),
        "maximized": False,
    }
    state_path = get_window_state_path()
    if not state_path.exists():
        return state

    try:
        with state_path.open("r", encoding="utf-8") as f:
            raw = json.load(f)
        if not isinstance(raw, dict):
            return state
    except Exception:
        return state

    try:
        w = int(raw.get("width", state["width"]))
        h = int(raw.get("height", state["height"]))
        if w >= min_width:
            state["width"] = w
        if h >= min_height:
            state["height"] = h
    except (TypeError, ValueError):
        pass

    state["maximized"] = bool(raw.get("maximized", False))

    raw_x = raw.get("x")
    raw_y = raw.get("y")
    if raw_x is not None and raw_y is not None:
        try:
            x = int(raw_x)
            y = int(raw_y)
            if _is_valid_window_pos(x, y, state["width"], state["height"]):
                state["x"] = x
                state["y"] = y
        except (TypeError, ValueError):
            pass

    return state


def save_window_state(state: dict) -> None:
    """持久化窗口位置、大小与最大化状态"""
    state_path = get_window_state_path()
    tmp_path = state_path.with_suffix(".tmp")
    payload = {
        "x": state.get("x"),
        "y": state.get("y"),
        "width": int(state.get("width", DEFAULT_CONFIG["width"])),
        "height": int(state.get("height", DEFAULT_CONFIG["height"])),
        "maximized": bool(state.get("maximized", False)),
    }
    try:
        with tmp_path.open("w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        os.replace(tmp_path, state_path)
    except Exception:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except Exception:
            pass


def _read_native_window_state(win, fallback: dict, min_width: int, min_height: int) -> dict:
    """读取当前窗口真实几何状态（最大化/最小化时自动取 WinForms RestoreBounds）"""
    result = dict(fallback)
    native = getattr(win, "native", None)
    if native is not None:
        try:
            ws = str(getattr(native, "WindowState", "Normal"))
            if ws == "Maximized":
                result["maximized"] = True
                rb = getattr(native, "RestoreBounds", None)
                if rb is not None and int(rb.Width) >= min_width and int(rb.Height) >= min_height:
                    rx, ry, rw, rh = int(rb.X), int(rb.Y), int(rb.Width), int(rb.Height)
                    if _is_valid_window_pos(rx, ry, rw, rh):
                        result.update({"x": rx, "y": ry, "width": rw, "height": rh})
                return result
            if ws == "Minimized":
                # 最小化时保留上次记录的正常状态，避免覆盖为 -32000 异常坐标
                rb = getattr(native, "RestoreBounds", None)
                if rb is not None and int(rb.Width) >= min_width and int(rb.Height) >= min_height:
                    rx, ry, rw, rh = int(rb.X), int(rb.Y), int(rb.Width), int(rb.Height)
                    if _is_valid_window_pos(rx, ry, rw, rh):
                        result.update({"x": rx, "y": ry, "width": rw, "height": rh})
                return result

            # Normal 状态：直接读取当前真实位置与大小
            result["maximized"] = False
            nx, ny = int(native.Left), int(native.Top)
            nw, nh = int(native.Width), int(native.Height)
            if nw >= min_width and nh >= min_height and _is_valid_window_pos(nx, ny, nw, nh):
                result.update({"x": nx, "y": ny, "width": nw, "height": nh})
            return result
        except Exception:
            pass

    # 回退到 pywebview 属性
    try:
        wx, wy = int(win.x), int(win.y)
        ww, wh = int(win.width), int(win.height)
        if ww >= min_width and wh >= min_height and _is_valid_window_pos(wx, wy, ww, wh):
            result.update({"x": wx, "y": wy, "width": ww, "height": wh})
    except Exception:
        pass
    return result


def main():
    cfg = load_config()
    url = cfg["server_url"]
    title = cfg["app_title"]

    if not ensure_single_instance(title):
        sys.exit(0)

    default_width = int(cfg["width"])
    default_height = int(cfg["height"])
    min_width = int(cfg["min_width"])
    min_height = int(cfg["min_height"])
    min_size = (min_width, min_height)
    timeout = float(cfg.get("check_timeout", 3))
    default_zoom = float(cfg.get("zoom", 1.0))

    # 读取上次保存的窗口位置、大小与最大化状态
    win_state = load_window_state(default_width, default_height, min_width, min_height)

    webview.settings["ALLOW_DOWNLOADS"] = True
    api = DesktopApi(
        default_zoom=default_zoom,
        server_url=url,
        app_title=title,
        default_width=default_width,
        default_height=default_height,
        min_size=min_size,
    )

    window_kwargs = {
        "title": title,
        "js_api": api,
        "width": win_state["width"],
        "height": win_state["height"],
        "min_size": min_size,
        "maximized": win_state["maximized"],
        "zoomable": True,
        "text_select": True,
        "background_color": "#0F172A",
    }
    if win_state["x"] is not None and win_state["y"] is not None:
        window_kwargs["x"] = win_state["x"]
        window_kwargs["y"] = win_state["y"]

    if is_server_reachable(url, timeout=timeout):
        win = webview.create_window(url=f"{url}/", **window_kwargs)
    else:
        win = webview.create_window(html=build_offline_html(url), **window_kwargs)

    # 跟踪并持久化窗口位置与大小（移动/缩放实时更新内存态，关闭时落盘）
    icon_path = get_resource_path("icon.ico")
    tracked_state = dict(win_state)
    tray_state = {
        "allow_exit": False,
        "ready": False,
        "icon": None,
        "menu": None,
        "handlers": [],
        "shown_tip": False,
    }

    def _restore_window():
        """从系统托盘恢复并置顶主窗口（须在 WinForms UI 线程或通过 Invoke 调用）"""
        native = getattr(win, "native", None)
        if native is None:
            try:
                win.show()
            except Exception:
                pass
            return

        def _do_restore():
            try:
                import System.Windows.Forms as WinForms

                if not native.Visible:
                    native.Show()
                if native.WindowState == WinForms.FormWindowState.Minimized:
                    native.WindowState = WinForms.FormWindowState.Normal
                native.Activate()
                # 通过短暂置顶确保 Windows 焦点切换到前台
                native.TopMost = True
                native.TopMost = False
            except Exception:
                try:
                    win.show()
                except Exception:
                    pass

        try:
            if native.InvokeRequired:
                from System import Action
                native.Invoke(Action(_do_restore))
            else:
                _do_restore()
        except Exception:
            _do_restore()

    def _cleanup_tray():
        """释放系统托盘图标，避免退出后任务栏残留幽灵图标"""
        ico = tray_state.get("icon")
        if ico is not None:
            try:
                ico.Visible = False
                ico.Dispose()
            except Exception:
                pass
            tray_state["icon"] = None
        menu = tray_state.get("menu")
        if menu is not None:
            try:
                menu.Dispose()
            except Exception:
                pass
            tray_state["menu"] = None

    def _exit_app():
        """右键托盘菜单「退出」：保存窗口状态、销毁托盘并彻底退出进程"""
        nonlocal tracked_state
        tray_state["allow_exit"] = True
        tracked_state = _read_native_window_state(win, tracked_state, min_width, min_height)
        save_window_state(tracked_state)
        _cleanup_tray()
        try:
            win.destroy()
        except Exception:
            os._exit(0)

    def _setup_system_tray():
        """在 Windows 原生 WinForms UI 线程中挂载右下角系统托盘图标与右键菜单"""
        if os.name != "nt" or tray_state["ready"]:
            return
        native = getattr(win, "native", None)
        if native is None:
            return

        def _init_on_ui_thread():
            if tray_state["ready"]:
                return
            try:
                import System.Drawing as Drawing
                import System.Windows.Forms as WinForms

                menu = WinForms.ContextMenuStrip()

                def _on_show_click(s, e):
                    _restore_window()

                def _on_uniqq_click(s, e):
                    threading.Thread(
                        target=lambda: api.open_new_window(
                            "/uniqq/qq-session-tool.html",
                            "UniQQ 群发助手",
                            "uniqq:__BLANK__",
                            "",
                            True,
                        ),
                        daemon=True,
                    ).start()

                def _on_exit_click(s, e):
                    _exit_app()

                show_item = WinForms.ToolStripMenuItem("显示主窗口")
                show_item.Click += _on_show_click
                menu.Items.Add(show_item)

                uniqq_item = WinForms.ToolStripMenuItem("打开 UniQQ 群发助手")
                uniqq_item.Click += _on_uniqq_click
                menu.Items.Add(uniqq_item)

                menu.Items.Add(WinForms.ToolStripSeparator())

                exit_item = WinForms.ToolStripMenuItem("退出天聚ERP平台")
                exit_item.Click += _on_exit_click
                menu.Items.Add(exit_item)

                notify_icon = WinForms.NotifyIcon()
                if icon_path.exists():
                    notify_icon.Icon = Drawing.Icon(str(icon_path))
                elif getattr(native, "Icon", None) is not None:
                    notify_icon.Icon = native.Icon
                else:
                    notify_icon.Icon = Drawing.SystemIcons.Application
                notify_icon.Text = title[:63]
                notify_icon.ContextMenuStrip = menu
                notify_icon.Visible = True

                def _on_mouse_click(sender, args):
                    if args.Button == WinForms.MouseButtons.Left:
                        _restore_window()

                def _on_double_click(s, e):
                    _restore_window()

                notify_icon.MouseClick += _on_mouse_click
                notify_icon.DoubleClick += _on_double_click

                tray_state["menu"] = menu
                tray_state["icon"] = notify_icon
                tray_state["handlers"] = [
                    show_item, uniqq_item, exit_item, _on_show_click, _on_uniqq_click, _on_exit_click, _on_mouse_click, _on_double_click
                ]
                tray_state["ready"] = True
            except Exception:
                tray_state["ready"] = False

        try:
            if native.InvokeRequired:
                from System import Action
                native.Invoke(Action(_init_on_ui_thread))
            else:
                _init_on_ui_thread()
        except Exception:
            pass

    def _on_moved(x, y):
        nonlocal tracked_state
        tracked_state = _read_native_window_state(win, tracked_state, min_width, min_height)

    def _on_resized(width, height):
        nonlocal tracked_state
        tracked_state = _read_native_window_state(win, tracked_state, min_width, min_height)

    def _on_closing():
        nonlocal tracked_state
        tracked_state = _read_native_window_state(win, tracked_state, min_width, min_height)
        save_window_state(tracked_state)

        # 未主动点托盘「退出」且托盘已就绪时，拦截关闭并缩小隐藏到右下角托盘常驻后台
        if not tray_state["allow_exit"] and tray_state["ready"]:
            native = getattr(win, "native", None)
            try:
                if native is not None:
                    native.Hide()
                else:
                    win.hide()
                if not tray_state["shown_tip"] and tray_state.get("icon") is not None:
                    import System.Windows.Forms as WinForms
                    tray_state["shown_tip"] = True
                    tray_state["icon"].ShowBalloonTip(
                        2000,
                        title,
                        "已最小化到右下角托盘常驻后台，左键点击恢复，右键点击可退出。",
                        WinForms.ToolTipIcon.Info,
                    )
            except Exception:
                pass
            return False

        _cleanup_tray()
        return True

    win.events.shown += _setup_system_tray
    win.events.moved += _on_moved
    win.events.resized += _on_resized
    win.events.closing += _on_closing

    api.bind_window(win)
    desktop_js = build_desktop_script(default_zoom)
    win.events.loaded += lambda: win.evaluate_js(desktop_js)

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
