"""pywebview 子窗口按业务键去重注册表：同型号已打开则聚焦已有窗口并注入参数，不重复新建。"""

import json
import threading
import time

_DEDUP_WINDOWS: dict = {}
_LOCK = threading.Lock()


def _is_win_alive(win) -> bool:
    if win is None:
        return False
    try:
        import webview
        return win in webview.windows
    except Exception:
        try:
            _ = win.state
            return True
        except Exception:
            return False


def find_open_window(dedupe_key: str):
    key = str(dedupe_key or "").strip()
    if not key:
        return None
    with _LOCK:
        win = _DEDUP_WINDOWS.get(key)
        if _is_win_alive(win):
            return win
        if win is not None:
            _DEDUP_WINDOWS.pop(key, None)
    return None


def register_window(dedupe_key: str, win) -> None:
    key = str(dedupe_key or "").strip()
    if not key or win is None:
        return

    def _on_closed(*_args, _k=key, _w=win):
        with _LOCK:
            if _DEDUP_WINDOWS.get(_k) is _w:
                _DEDUP_WINDOWS.pop(_k, None)

    with _LOCK:
        _DEDUP_WINDOWS[key] = win
    try:
        win.events.closed += _on_closed
    except Exception:
        pass


def focus_window(win) -> None:
    for method in ("restore", "show"):
        try:
            getattr(win, method)()
        except Exception:
            pass


def build_import_js(payload_json: str) -> str:
    data = json.loads(payload_json)
    if not isinstance(data, dict):
        raise ValueError("payload 必须为 JSON 对象")
    literal = json.dumps(data, ensure_ascii=False)
    return (
        f"(function(){{var p = {literal};"
        "if (typeof window.applyExternalImport === 'function') { window.applyExternalImport(p); return true; }"
        "location.hash = 'icImport=' + encodeURIComponent(JSON.stringify(p)); return true;})();"
    )


def inject_import_to_window(win, payload_json: str) -> bool:
    try:
        js = build_import_js(payload_json)
    except Exception:
        return False

    def _run():
        try:
            win.evaluate_js(js)
            return True
        except Exception:
            return False

    if _run():
        return True

    def _retry_later():
        time.sleep(2.0)
        _run()

    threading.Thread(target=_retry_later, daemon=True).start()
    return True
