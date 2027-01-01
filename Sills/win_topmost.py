"""Windows 本机窗口置顶 / 取消置顶工具（Win32 SetWindowPos，供普通浏览器弹出的 UniQQ 窗口使用）。"""

import os
from typing import Any


def set_uniqq_topmost(topmost: bool, model: str = "") -> dict[str, Any]:
    """把标题匹配 UniQQ/QQ 且匹配指定型号的可见顶层窗口设为置顶或取消置顶。"""
    if os.name != "nt":
        return {"success": False, "message": "窗口置顶仅支持 Windows 系统"}

    import ctypes
    import ctypes.wintypes as wt

    user32 = ctypes.windll.user32
    matches: list[int] = []
    titles: dict[int, str] = {}

    WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)

    def _cb(hwnd, lparam):
        try:
            if user32.IsWindowVisible(hwnd):
                n = user32.GetWindowTextLengthW(hwnd)
                if n and n < 512:
                    buf = ctypes.create_unicode_buffer(n + 1)
                    user32.GetWindowTextW(hwnd, buf, n + 1)
                    titles[int(hwnd)] = buf.value
        except Exception:
            pass
        return True

    cb = WNDENUMPROC(_cb)
    user32.EnumWindows(cb, 0)

    m_clean = str(model or "").strip().upper()
    for hwnd, title in titles.items():
        t_up = title.upper()
        t_low = title.lower()
        is_uniqq_title = ("uniqq" in t_low) or ("临时会话" in title) or ("群发助手" in title) or ("qq" in t_low and "商通" not in title and "企点" not in title)
        if not is_uniqq_title:
            continue
        # 排除 ERP 主页面本身（标题含「报价订单」「UniUltra」且无临时会话/UniQQ标识时不算）
        if "uniqq" not in t_low and "临时会话" not in title and "群发助手" not in title:
            continue
        if m_clean and m_clean not in t_up:
            continue
        matches.append(hwnd)

    SWP_NOMOVE = 0x0001
    SWP_NOSIZE = 0x0002
    HWND_TOPMOST = -1
    HWND_NOTOPMOST = -2
    flag = HWND_TOPMOST if topmost else HWND_NOTOPMOST

    for hwnd in matches:
        try:
            user32.SetWindowPos(hwnd, flag, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE)
        except Exception:
            pass

    if not matches:
        return {"success": False, "message": "未找到匹配的 UniQQ 窗口（请确认窗口未被最小化隐藏）", "matched": 0}
    return {"success": True, "topmost": bool(topmost), "matched": len(matches)}
