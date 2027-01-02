"""QQNT UIA 自动化助手（配合 --force-renderer-accessibility）：
1. 唤起 QQ 并精准定位聊天输入框（ProseMirror / ExEditor-qq-msg-editor）粘贴询价语句；
2. 自动防重复询价：读取当前聊天记录，若近期已询过同一型号则跳过粘贴并提示；
3. 自动识别异常状态：检测「添加好友 / 需验证 / 无法发起临时会话」等提示或缺失输入框，自动返回异常原因；
4. 可选「填入并发送」模式（默认关闭，仅在用户显式开启时触发回车发送）；
5. 读取当前 QQ 对话框聊天记录（用于一键抓取供应商报价并 AI 回填 ERP 报价单）。
"""

import ctypes
import os
import re
import threading
import time
from ctypes import wintypes

_OP_LOCK = threading.Lock()
_OP_SEQ = 0

_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_CF_UNICODETEXT = 13
_GMEM_MOVEABLE = 0x0002

_SEARCH_KEYWORDS = ("搜索", "查找", "search", "筛选", "过滤")
_SKIP_CLASSES = ("chat-msg-area", "ml-area", "recent-contact-list", "v-list-area", "contact-list")
_EDITOR_CLASS_HINTS = ("exeditor-qq-msg-editor", "prosemirror", "qq-msg-editor__root", "qq-msg-editor")
_ABNORMAL_KEYWORDS = (
    "添加好友",
    "加为好友",
    "申请加为好友",
    "发送好友申请",
    "需要验证",
    "验证信息",
    "对方已拒绝",
    "无法发起临时会话",
    "未开通临时会话",
    "临时会话已关闭",
    "不能发起临时会话",
    "已被对方拉黑",
)


def _log_uia(msg: str) -> None:
    try:
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        log_dir = os.path.join(base, "UniUltraDesktop")
        os.makedirs(log_dir, exist_ok=True)
        with open(os.path.join(log_dir, "qq_uia.log"), "a", encoding="utf-8") as f:
            f.write(f"[{time.strftime('%H:%M:%S')}] {msg}\n")
    except Exception:
        pass


def _set_clipboard_text(text: str) -> bool:
    """使用 Win32 API 写入 Unicode 文本到系统剪贴板（重试防占用）。"""
    if os.name != "nt" or not text:
        return False
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.EmptyClipboard.argtypes = []
    user32.EmptyClipboard.restype = wintypes.BOOL
    user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    user32.SetClipboardData.restype = wintypes.HANDLE
    user32.CloseClipboard.argtypes = []
    user32.CloseClipboard.restype = wintypes.BOOL
    kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalUnlock.restype = wintypes.BOOL

    raw = (str(text) + "\0").encode("utf-16-le")
    for _ in range(5):
        if user32.OpenClipboard(None):
            try:
                user32.EmptyClipboard()
                hmem = kernel32.GlobalAlloc(_GMEM_MOVEABLE, len(raw))
                if not hmem:
                    return False
                ptr = kernel32.GlobalLock(hmem)
                if not ptr:
                    return False
                try:
                    ctypes.memmove(ptr, raw, len(raw))
                finally:
                    kernel32.GlobalUnlock(hmem)
                if user32.SetClipboardData(_CF_UNICODETEXT, hmem):
                    return True
                return False
            finally:
                user32.CloseClipboard()
        time.sleep(0.05)
    return False


def _get_hwnd_process_name(hwnd: int) -> str:
    """获取窗口句柄对应的可执行文件名（小写，例如 'qq.exe'）。"""
    if not hwnd or os.name != "nt":
        return ""
    try:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
        if not pid.value:
            return ""
        hproc = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
        if not hproc:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(512)
            size = wintypes.DWORD(len(buf))
            if kernel32.QueryFullProcessImageNameW(hproc, 0, buf, ctypes.byref(size)):
                return os.path.basename(buf.value).lower()
        finally:
            kernel32.CloseHandle(hproc)
    except Exception:
        pass
    return ""


def _get_foreground_qq_hwnd() -> int:
    """若当前前台窗口属于 QQ.exe，返回其 HWND，否则返回 0。"""
    if os.name != "nt":
        return 0
    try:
        hwnd = int(ctypes.windll.user32.GetForegroundWindow() or 0)
        if hwnd and _get_hwnd_process_name(hwnd) == "qq.exe":
            return hwnd
    except Exception:
        pass
    return 0


def _find_best_qq_window(auto):
    """查找当前可见的最大 QQ.exe 主/会话窗口（用于用户点击 UniQQ 小窗上的「抓报价」时读取 QQ 对话）。"""
    fg = _get_foreground_qq_hwnd()
    if fg:
        w = auto.ControlFromHandle(fg)
        if w is not None:
            return w
    root = auto.GetRootControl()
    best = None
    best_area = 0
    for w in root.GetChildren():
        try:
            hwnd = w.NativeWindowHandle
            if _get_hwnd_process_name(hwnd) != "qq.exe":
                continue
            r = w.BoundingRectangle
            rw = r.right - r.left
            rh = r.bottom - r.top
            if rw >= 260 and rh >= 240:
                area = rw * rh
                if area > best_area:
                    best_area = area
                    best = w
        except Exception:
            pass
    return best


def _find_qq_chat_input(auto, qq_win):
    """通过 UIA 在 QQNT 窗口中精准定位聊天输入框（优先匹配 ProseMirror / ExEditor-qq-msg-editor）。"""
    try:
        win_rect = qq_win.BoundingRectangle
        win_top = win_rect.top
        win_bottom = win_rect.bottom
        win_h = max(1, win_bottom - win_top)
        min_top_y = win_top + int(win_h * 0.32)
    except Exception:
        min_top_y = 0

    candidates = []
    queue = [(qq_win, 0)]
    visited = 0
    max_nodes = 2000
    max_depth = 24

    while queue and visited < max_nodes:
        ctrl, depth = queue.pop(0)
        visited += 1
        try:
            ctype = ctrl.ControlTypeName
            cls = str(ctrl.ClassName or "")
            cls_low = cls.lower()
            name = str(ctrl.Name or "").strip()

            if name == "资料卡" or any(sk in cls_low for sk in _SKIP_CLASSES):
                continue

            if any(h in cls_low for h in _EDITOR_CLASS_HINTS):
                rect = ctrl.BoundingRectangle
                w = rect.right - rect.left
                h = rect.bottom - rect.top
                if w >= 120 and h >= 26:
                    if "prosemirror" in cls_low or "exeditor-qq-msg-editor" in cls_low:
                        return ctrl
                    candidates.append((10000 + rect.bottom * 2 + w, ctrl))

            if ctype in ("EditControl", "DocumentControl"):
                name_low = name.lower()
                if not any(kw in name_low for kw in _SEARCH_KEYWORDS) and ctrl.IsEnabled and ctrl.IsKeyboardFocusable:
                    rect = ctrl.BoundingRectangle
                    w = rect.right - rect.left
                    h = rect.bottom - rect.top
                    if w >= 140 and h >= 26 and (not min_top_y or rect.top >= min_top_y):
                        score = rect.bottom * 2 + w
                        if ctype == "EditControl":
                            score += 300
                        if "输入" in name or "消息" in name or "chat" in name_low:
                            score += 500
                        candidates.append((score, ctrl))
        except Exception:
            pass

        if depth < max_depth:
            try:
                for ch in ctrl.GetChildren():
                    queue.append((ch, depth + 1))
            except Exception:
                pass

    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0], reverse=True)
    return candidates[0][1]


def _read_qq_messages_from_window(qq_win, max_messages: int = 35) -> tuple[list[str], str]:
    """从 QQNT 窗口的 ml-area 消息列表中读取近期文本消息，同时检测弹窗/消息内的异常状态关键词。"""
    messages: list[str] = []
    abnormal_reason = ""
    ml_ctrl = None

    # 第一步：找 ml-area（消息区）同时检查是否有好友验证/无法发起会话等弹窗文本
    queue = [(qq_win, 0)]
    visited = 0
    while queue and visited < 1200:
        ctrl, depth = queue.pop(0)
        visited += 1
        try:
            cls_low = str(ctrl.ClassName or "").lower()
            name = str(ctrl.Name or "").strip()
            if name == "资料卡" or "recent-contact-list" in cls_low:
                continue
            if "ml-area" in cls_low or "chat-msg-area" in cls_low:
                ml_ctrl = ctrl
                continue
            # 检查弹窗标题/按钮/提示文本是否包含加好友或拒绝临时会话
            if name and len(name) <= 40 and ctrl.ControlTypeName in ("TextControl", "ButtonControl", "WindowControl"):
                for kw in _ABNORMAL_KEYWORDS:
                    if kw in name:
                        abnormal_reason = name
                        break
        except Exception:
            pass
        if depth < 18:
            try:
                for ch in ctrl.GetChildren():
                    queue.append((ch, depth + 1))
            except Exception:
                pass

    # 第二步：在 ml-area 内按 DOM 顺序提取消息文本（保留底部最新消息）
    if ml_ctrl is not None:
        all_texts: list[str] = []
        stack = [(ml_ctrl, 0)]
        scanned = 0
        while stack and scanned < 1500:
            ctrl, depth = stack.pop()
            scanned += 1
            try:
                ctype = ctrl.ControlTypeName
                name = str(ctrl.Name or "").strip()
                if ctype in ("TextControl", "EditControl", "HyperlinkControl") and name:
                    # 过滤极短装饰符
                    if len(name) >= 2:
                        all_texts.append(name)
            except Exception:
                pass
            if depth < 14:
                try:
                    children = ctrl.GetChildren()
                    for ch in reversed(children):
                        stack.append((ch, depth + 1))
                except Exception:
                    pass
        # 去重相邻重复并取最后 max_messages 条
        dedup: list[str] = []
        for t in all_texts:
            if not dedup or dedup[-1] != t:
                dedup.append(t)
        messages = dedup[-max_messages:]
        # 检查最后 3 条系统提示里是否明确提示无法发起临时会话
        for tail_msg in messages[-3:]:
            for kw in ("无法发起临时会话", "未开通临时会话", "不能发起临时会话", "已被对方拉黑", "对方已拒绝"):
                if kw in tail_msg:
                    abnormal_reason = tail_msg[:50]
                    break
            if abnormal_reason:
                break

    return messages, abnormal_reason


def _normalize_model_token(s: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(s or "").upper())


def _check_duplicate_model(messages: list[str], model: str) -> str:
    """检查近期消息中是否已询问过同一型号；命中则返回对应消息摘要，否则返回空字符串。"""
    m_raw = str(model or "").strip().upper()
    m_norm = _normalize_model_token(m_raw)
    if len(m_norm) < 4:
        return ""
    for msg in reversed(messages[-25:]):
        up = msg.upper()
        if m_raw in up or m_norm in _normalize_model_token(up):
            return msg[:90]
    return ""


def open_qq_and_fill_sync(
    url: str,
    text: str = "",
    model: str = "",
    check_duplicate: bool = True,
    auto_send: bool = False,
    force_fill: bool = False,
    timeout_sec: float = 4.2,
) -> dict:
    """唤起 QQ 并通过 UIA 完成：异常检测 -> 防重复询价 -> 精准填入输入框 -> 可选自动发送。
    由 pywebview JS-API 在独立线程调用，不阻塞主 UI 线程，并返回结构化结果给前端展示。
    """
    global _OP_SEQ
    raw_url = str(url or "").strip()
    if not raw_url:
        return {"success": False, "status": "invalid_url", "message": "无效链接"}
    low = raw_url.lower()
    if not (low.startswith("tencent://") or low.startswith("http://") or low.startswith("https://")):
        return {"success": False, "status": "invalid_url", "message": "不支持的协议"}

    clean_text = str(text or "").strip()
    clean_model = str(model or "").strip()

    with _OP_LOCK:
        _OP_SEQ += 1
        seq = _OP_SEQ

    if clean_text:
        _set_clipboard_text(clean_text)

    try:
        if os.name == "nt":
            os.startfile(raw_url)
        else:
            import webbrowser
            webbrowser.open(raw_url)
    except Exception as e:
        return {"success": False, "status": "launch_failed", "message": str(e)}

    if os.name != "nt":
        return {"success": True, "status": "opened", "message": "已唤起外部链接"}

    try:
        import uiautomation as auto
    except Exception as e:
        _log_uia(f"import uiautomation failed: {e}")
        return {"success": True, "status": "opened_no_uia", "message": "已唤起 QQ（UIA 未就绪）"}

    # 等待 QQ 窗口切到前台
    deadline = time.monotonic() + max(1.5, float(timeout_sec))
    qq_hwnd = 0
    while time.monotonic() < deadline:
        with _OP_LOCK:
            if seq != _OP_SEQ:
                return {"success": False, "status": "cancelled", "message": "已切换至新 QQ"}
        qq_hwnd = _get_foreground_qq_hwnd()
        if qq_hwnd:
            break
        time.sleep(0.16)

    if not qq_hwnd:
        _log_uia("timeout waiting for QQ.exe foreground window")
        return {"success": True, "status": "timeout", "message": "已唤起链接，未检测到 QQ 前台窗口"}

    time.sleep(0.35)
    with _OP_LOCK:
        if seq != _OP_SEQ:
            return {"success": False, "status": "cancelled", "message": "已切换至新 QQ"}

    try:
        with auto.UIAutomationInitializerInThread():
            target_ctrl = None
            qq_win = None
            for _ in range(4):
                with _OP_LOCK:
                    if seq != _OP_SEQ:
                        return {"success": False, "status": "cancelled", "message": "已切换至新 QQ"}
                cur_hwnd = _get_foreground_qq_hwnd()
                if not cur_hwnd:
                    return {"success": False, "status": "lost_focus", "message": "QQ 窗口已切出前台"}
                qq_win = auto.ControlFromHandle(cur_hwnd)
                if qq_win is not None:
                    target_ctrl = _find_qq_chat_input(auto, qq_win)
                    if target_ctrl is not None:
                        break
                time.sleep(0.28)

            # 读取聊天记录与异常弹窗状态
            messages: list[str] = []
            abnormal_reason = ""
            if qq_win is not None:
                messages, abnormal_reason = _read_qq_messages_from_window(qq_win, max_messages=30)

            peer_name = ""
            if target_ctrl is not None:
                try:
                    peer_name = str(target_ctrl.Name or "").strip()
                except Exception:
                    peer_name = ""

            # 1) 异常状态识别（弹出加好友/验证窗 或 找不到聊天输入框）
            if target_ctrl is None:
                reason = abnormal_reason or "未检测到聊天输入框（可能需加好友或无法发起会话）"
                _log_uia(f"ABNORMAL no input: {reason}")
                return {
                    "success": False,
                    "status": "abnormal",
                    "abnormal_reason": reason,
                    "peer_name": peer_name,
                    "message": reason,
                }
            if abnormal_reason and any(k in abnormal_reason for k in ("无法发起临时会话", "未开通临时会话", "不能发起临时会话", "已被对方拉黑", "对方已拒绝")):
                _log_uia(f"ABNORMAL banner: {abnormal_reason}")
                return {
                    "success": False,
                    "status": "abnormal",
                    "abnormal_reason": abnormal_reason,
                    "peer_name": peer_name,
                    "message": abnormal_reason,
                }

            # 2) 自动防重复询价（检测到近期消息已包含当前型号 -> 跳过填入与发送）
            if check_duplicate and not force_fill and clean_model and messages:
                dup_snippet = _check_duplicate_model(messages, clean_model)
                if dup_snippet:
                    _log_uia(f"DUPLICATE model={clean_model} peer={peer_name!r} snippet={dup_snippet!r}")
                    return {
                        "success": True,
                        "status": "duplicate",
                        "peer_name": peer_name,
                        "duplicate_snippet": dup_snippet,
                        "message": f"近期已向「{peer_name or '该供应商'}」询过 {clean_model}，已跳过自动填入",
                    }

            if not clean_text:
                return {"success": True, "status": "opened", "peer_name": peer_name, "message": "已唤起 QQ 窗口"}

            with _OP_LOCK:
                if seq != _OP_SEQ:
                    return {"success": False, "status": "cancelled", "message": "已切换至新 QQ"}

            _set_clipboard_text(clean_text)

            # 3) 聚焦并点击 ProseMirror 输入框，粘贴询价语句
            try:
                target_ctrl.SetFocus()
            except Exception:
                pass
            try:
                rect = target_ctrl.BoundingRectangle
                cx = int(rect.left + min(120, max(24, (rect.right - rect.left) // 3)))
                cy = int(rect.top + min(36, max(14, (rect.bottom - rect.top) // 3)))
                if cx > 0 and cy > 0:
                    auto.Click(cx, cy, waitTime=0.06)
            except Exception:
                pass

            time.sleep(0.08)
            with _OP_LOCK:
                if seq != _OP_SEQ:
                    return {"success": False, "status": "cancelled", "message": "已切换至新 QQ"}
            if not _get_foreground_qq_hwnd():
                return {"success": False, "status": "lost_focus", "message": "QQ 窗口已切出前台"}

            auto.SendKeys("{Ctrl}v", waitTime=0.06)

            # 4) 可选：自动按回车发送（默认关闭）
            if auto_send:
                time.sleep(0.22)
                with _OP_LOCK:
                    if seq != _OP_SEQ:
                        return {"success": False, "status": "cancelled", "message": "已切换至新 QQ"}
                if _get_foreground_qq_hwnd():
                    auto.SendKeys("{Enter}", waitTime=0.05)
                    _log_uia(f"OK pasted+sent into {peer_name!r} ({len(clean_text)} chars)")
                    return {
                        "success": True,
                        "status": "sent",
                        "peer_name": peer_name,
                        "message": f"已向「{peer_name or 'QQ'}」自动填入并发送",
                    }

            _log_uia(f"OK pasted into {peer_name!r} ({len(clean_text)} chars)")
            return {
                "success": True,
                "status": "filled",
                "peer_name": peer_name,
                "message": f"已填入「{peer_name or 'QQ'}」输入框（请核对后按回车发送）",
            }
    except Exception as e:
        _log_uia(f"UIA error: {e}")
        return {"success": False, "status": "error", "message": f"UIA 异常：{e}"}


def open_qq_and_fill_async(url: str, text: str = "", timeout_sec: float = 4.2) -> bool:
    """兼容旧调用：异步触发，不等待返回。"""
    threading.Thread(
        target=open_qq_and_fill_sync,
        args=(url, text, "", False, False, True, timeout_sec),
        daemon=True,
    ).start()
    return True


def _read_qq_profile_card(qq_win) -> dict:
    """读取 QQNT 右侧「资料卡」内的完整未截断信息（昵称、企业简称、QQ号、企业电话、企业地址、签名/简介）。"""
    profile = {
        "nickname": "",
        "company": "",
        "qq_no": "",
        "phone": "",
        "address": "",
        "signature": "",
    }
    card_ctrl = None
    queue = [(qq_win, 0)]
    visited = 0
    while queue and visited < 1600:
        ctrl, depth = queue.pop(0)
        visited += 1
        try:
            cls_low = str(ctrl.ClassName or "").lower()
            name = str(ctrl.Name or "").strip()
            if "ml-area" in cls_low or "recent-contact-list" in cls_low:
                continue
            if name == "资料卡":
                card_ctrl = ctrl
                break
        except Exception:
            pass
        if depth < 18:
            try:
                for ch in ctrl.GetChildren():
                    queue.append((ch, depth + 1))
            except Exception:
                pass

    if card_ctrl is None:
        return profile

    texts: list[str] = []
    stack = [(card_ctrl, 0)]
    scanned = 0
    while stack and scanned < 400 and len(texts) < 60:
        ctrl, depth = stack.pop()
        scanned += 1
        try:
            nm = str(ctrl.Name or "").strip()
            if nm and ctrl.ControlTypeName in ("TextControl", "EditControl"):
                texts.append(nm)
        except Exception:
            pass
        if depth < 14:
            try:
                for ch in reversed(ctrl.GetChildren()):
                    stack.append((ch, depth + 1))
            except Exception:
                pass

    label_map = {
        "昵称": "nickname",
        "签名": "signature",
        "个性签名": "signature",
        "简介": "signature",
        "QQ号": "qq_no",
        "QQ": "qq_no",
        "企业简称": "company",
        "企业名称": "company",
        "公司": "company",
        "企业地址": "address",
        "地址": "address",
        "企业电话": "phone",
        "电话": "phone",
    }
    i = 0
    while i < len(texts):
        t = texts[i]
        if t.startswith("@") and len(t) > 1 and not profile["company"]:
            profile["company"] = t[1:].strip()
        elif t in label_map and i + 1 < len(texts):
            key = label_map[t]
            val = texts[i + 1].strip()
            if val and val not in label_map and not profile[key]:
                profile[key] = val
            i += 1
        i += 1

    # 若未读到独立昵称但顶部第一个文本有效，用作兜底昵称
    if not profile["nickname"] and texts:
        first = texts[0]
        if first not in label_map and not first.startswith("@") and first != "企业认证":
            profile["nickname"] = first

    return profile


def read_current_qq_chat() -> dict:
    """读取当前打开的 QQ 聊天窗口对方名称、右侧资料卡简介与最近聊天记录，用于 AI 一键提取报价与供应商建档。"""
    if os.name != "nt":
        return {"success": False, "message": "仅支持 Windows 桌面端"}
    try:
        import uiautomation as auto
    except Exception as e:
        return {"success": False, "message": f"UIA 模块未就绪：{e}"}

    try:
        with auto.UIAutomationInitializerInThread():
            qq_win = _find_best_qq_window(auto)
            if qq_win is None:
                return {"success": False, "message": "未找到打开的 QQ 聊天窗口，请先打开 QQ 对话框"}
            editor = _find_qq_chat_input(auto, qq_win)
            peer_name = ""
            if editor is not None:
                try:
                    peer_name = str(editor.Name or "").strip()
                except Exception:
                    peer_name = ""
            profile = _read_qq_profile_card(qq_win)
            if not peer_name and profile.get("nickname"):
                peer_name = profile["nickname"]
            messages, _ = _read_qq_messages_from_window(qq_win, max_messages=35)
            if not messages and not any(profile.values()):
                return {
                    "success": False,
                    "peer_name": peer_name,
                    "profile": profile,
                    "message": "未读取到聊天记录或资料卡（请确认 QQ 启动参数已加 --force-renderer-accessibility 且已打开具体聊天窗口）",
                }
            return {
                "success": True,
                "peer_name": peer_name,
                "profile": profile,
                "messages": messages,
                "raw_text": "\n".join(messages),
            }
    except Exception as e:
        _log_uia(f"read_current_qq_chat error: {e}")
        return {"success": False, "message": f"读取 QQ 聊天记录失败：{e}"}
