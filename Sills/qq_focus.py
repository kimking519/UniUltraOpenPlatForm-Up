"""将本机 QQ 主面板安全切到前台（只切窗口焦点，绝不模拟键盘或写剪贴板，避免误输入到聊天框）。"""

import ctypes
import ctypes.wintypes as wt
import subprocess


def focus_qq_main_window() -> dict:
    try:
        out = subprocess.run(
            ["tasklist", "/FO", "CSV", "/NH"],
            capture_output=True, text=True, encoding="gbk", errors="ignore", timeout=10,
        ).stdout
    except Exception as e:
        return {"success": False, "message": f"获取进程列表失败：{str(e)[:60]}"}

    qq_pids = set()
    for line in out.splitlines():
        if '"QQ.exe"' in line:
            parts = line.split('","')
            if len(parts) > 1:
                try:
                    qq_pids.add(int(parts[1].strip('"')))
                except Exception:
                    pass
    if not qq_pids:
        return {"success": False, "message": "未检测到 QQ 主程序运行，请先启动并登录 QQ"}

    user32 = ctypes.windll.user32
    wndenum = ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
    best = {"area": 0, "hwnd": 0}

    def _cb(hwnd, lparam):
        try:
            if not user32.IsWindowVisible(hwnd):
                return True
            pid = wt.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value not in qq_pids:
                return True
            r = wt.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(r))
            area = max(0, r.right - r.left) * max(0, r.bottom - r.top)
            # 主面板面积最大（排除小型弹窗/托盘提示）
            if area > best["area"]:
                best["area"] = area
                best["hwnd"] = int(hwnd)
        except Exception:
            pass
        return True

    user32.EnumWindows(wndenum(_cb), 0)
    hwnd = best["hwnd"]
    if not hwnd:
        return {"success": False, "message": "未找到可见的 QQ 主面板窗口"}

    try:
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        # SwitchToThisWindow 切应用窗口比 SetForegroundWindow 稳定，且不发任何按键
        try:
            user32.SwitchToThisWindow(wt.HWND(hwnd), True)
        except Exception:
            user32.SetForegroundWindow(hwnd)
        if user32.GetForegroundWindow() != hwnd:
            user32.SetWindowPos(hwnd, -1, 0, 0, 0, 0, 0x0001 | 0x0002)
            user32.SetWindowPos(hwnd, -2, 0, 0, 0, 0, 0x0001 | 0x0002)
            user32.SetForegroundWindow(hwnd)
        return {"success": True, "message": "QQ 主面板已置前"}
    except Exception as e:
        return {"success": False, "message": f"切换窗口失败：{str(e)[:60]}"}
