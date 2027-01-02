"""UniUltra 超轻量系统性能健康度监控引擎（零数据库表改动、纯内存环形缓冲 <1MB）。

核心设计原则（最小化资源占用）：
1. PID 树缓存低频采样：默认 15s 采样一次；仅每 4 轮（60s）刷新一次 UniUltra.exe + WebView2 进程树发现，
   其余轮次仅按缓存 PID 列表读取 cpu_percent(interval=None) 与 memory_info().rss，CPU 占用 < 0.1%。
2. 固定长度环形队列（collections.deque）：趋势 720 点（约 3 小时）、前端卡顿 300 条、后端慢接口 200 条，永不泄漏内存。
3. 支持随时暂停/恢复采样、调整采样间隔（15/30/60s）与一键清空统计。
"""

from __future__ import annotations

import os
import threading
import time
from collections import defaultdict, deque
from datetime import datetime
from typing import Any, Optional

import psutil

_LOCK = threading.RLock()
_STARTED = False
_STOP_EVENT = threading.Event()
_ENABLED = True
_INTERVAL_SEC = 15

# 固定容量环形缓冲区（总内存 < 1MB）
_HISTORY: deque[dict[str, Any]] = deque(maxlen=720)
_JANK_EVENTS: deque[dict[str, Any]] = deque(maxlen=300)
_SLOW_REQUESTS: deque[dict[str, Any]] = deque(maxlen=200)

# 增量统计窗口计数器
_TOTAL_REQUESTS = 0
_TOTAL_SLOW_REQUESTS = 0
_TOTAL_JANK_COUNT = 0
_BOOT_TIME = time.time()

# PID 树与 psutil.Process 对象缓存（保留对象以便 cpu_percent(interval=None) 精确计算差值）
_SELF_PID = os.getpid()
_SELF_PROC = psutil.Process(_SELF_PID)
_CLIENT_PROCS: dict[int, psutil.Process] = {}
_CLIENT_ROLES: dict[int, str] = {}
_SCAN_TICK = 0
_LAST_SNAPSHOT: dict[str, Any] = {}


def _now_str() -> str:
    return datetime.now().strftime("%H:%M:%S")


def _now_full() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _list_procs_fast_win32() -> Optional[tuple[dict[int, int], dict[int, str], set[int]]]:
    """Windows 原生 CreateToolhelp32Snapshot 极速枚举进程树（单次内核调用 <10ms，避免逐个 OpenProcess）。"""
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        TH32CS_SNAPPROCESS = 0x00000002

        class PROCESSENTRY32W(ctypes.Structure):
            _fields_ = [
                ("dwSize", wintypes.DWORD),
                ("cntUsage", wintypes.DWORD),
                ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.c_void_p),
                ("th32ModuleID", wintypes.DWORD),
                ("cntThreads", wintypes.DWORD),
                ("th32ParentProcessID", wintypes.DWORD),
                ("pcPriClassBase", ctypes.c_long),
                ("dwFlags", wintypes.DWORD),
                ("szExeFile", wintypes.WCHAR * 260),
            ]

        kernel32 = ctypes.windll.kernel32
        snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
        if snap == wintypes.HANDLE(-1).value:
            return None
        try:
            entry = PROCESSENTRY32W()
            entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
            parent_map: dict[int, int] = {}
            name_map: dict[int, str] = {}
            root_pids: set[int] = set()
            ok = kernel32.Process32FirstW(snap, ctypes.byref(entry))
            while ok:
                pid = int(entry.th32ProcessID)
                ppid = int(entry.th32ParentProcessID)
                pname = str(entry.szExeFile or "")
                if pid > 0:
                    parent_map[pid] = ppid
                    name_map[pid] = pname
                    if pname.lower() == "uniultra.exe":
                        root_pids.add(pid)
                ok = kernel32.Process32NextW(snap, ctypes.byref(entry))
            return parent_map, name_map, root_pids
        finally:
            kernel32.CloseHandle(snap)
    except Exception:
        return None


# 外部浏览器进程名：从客户端外部打开的浏览器整棵进程树不计入 UniUltra.exe 客户端内存
_EXTERNAL_BROWSER_NAMES = {
    "chrome.exe", "msedge.exe", "firefox.exe", "opera.exe", "brave.exe", "vivaldi.exe",
    "360chrome.exe", "360se.exe", "qqbrowser.exe", "sogouexplorer.exe", "iexplore.exe",
}


def _refresh_client_process_tree() -> None:
    """扫描本机 UniUltra.exe 及其派生的 msedgewebview2.exe / Python 等内部子进程（剔除外部浏览器整棵分支）。"""
    global _CLIENT_PROCS, _CLIENT_ROLES
    fast = _list_procs_fast_win32()
    if fast is not None:
        parent_map, name_map, root_pids = fast
    else:
        root_pids = set()
        parent_map = {}
        name_map = {}
        for proc in psutil.process_iter(["pid", "ppid", "name"]):
            try:
                info = proc.info
                pid = int(info.get("pid") or 0)
                ppid = int(info.get("ppid") or 0)
                pname = str(info.get("name") or "")
                if pid <= 0:
                    continue
                parent_map[pid] = ppid
                name_map[pid] = pname
                if pname.lower() == "uniultra.exe":
                    root_pids.add(pid)
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue

    if not root_pids:
        _CLIENT_PROCS = {}
        _CLIENT_ROLES = {}
        return

    # 向上追溯父链，收集所有归属于 UniUltra.exe 的后代进程（含 PyInstaller 子进程 + msedgewebview2.exe 渲染/GPU/网络进程）
    tree_pids: set[int] = set(root_pids)
    for pid in list(parent_map.keys()):
        if pid in tree_pids:
            continue
        cur = pid
        depth = 0
        while cur and depth < 8:
            pp = parent_map.get(cur, 0)
            if pp in root_pids:
                tree_pids.add(pid)
                break
            if pp == cur or pp <= 0:
                break
            cur = pp
            depth += 1

    # 剔除外部浏览器进程及其所有子进程，防止外部 Chrome 浏览器子进程树被算进客户端内存
    ext_roots = {pid for pid in tree_pids if name_map.get(pid, "").lower() in _EXTERNAL_BROWSER_NAMES}
    if ext_roots:
        children_map: dict[int, list[int]] = {}
        for cid, ppid in parent_map.items():
            children_map.setdefault(ppid, []).append(cid)
        excluded: set[int] = set(ext_roots)
        stack = list(ext_roots)
        while stack:
            cur = stack.pop()
            for child_pid in children_map.get(cur, ()):
                if child_pid not in excluded:
                    excluded.add(child_pid)
                    stack.append(child_pid)
        tree_pids -= excluded

    new_procs: dict[int, psutil.Process] = {}
    new_roles: dict[int, str] = {}
    for pid in tree_pids:
        p = _CLIENT_PROCS.get(pid)
        if p is None:
            try:
                p = psutil.Process(pid)
                p.cpu_percent(interval=None)  # 预热基准
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        new_procs[pid] = p
        pname = name_map.get(pid, "")
        if pname.lower() == "uniultra.exe":
            new_roles[pid] = "主进程 (UniUltra.exe)"
        elif "webview2" in pname.lower():
            new_roles[pid] = "WebView2 内核子进程"
        else:
            new_roles[pid] = pname or "子进程"

    _CLIENT_PROCS = new_procs
    _CLIENT_ROLES = new_roles


def _sample_once(force_rescan: bool = False) -> dict[str, Any]:
    """执行一次低开销采样并写入环形历史队列。"""
    global _SCAN_TICK, _LAST_SNAPSHOT
    t_now = time.time()
    ts_short = _now_str()

    # 每 4 轮（默认 60s）或当前无缓存时刷新进程树发现
    if force_rescan or _SCAN_TICK % 4 == 0 or not _CLIENT_PROCS:
        _refresh_client_process_tree()
    _SCAN_TICK += 1

    # 1. 采样 UniUltra.exe 进程树
    exe_cpu_total = 0.0
    exe_mem_bytes = 0
    exe_threads = 0
    exe_handles = 0
    exe_oldest_create: Optional[float] = None
    exe_children: list[dict[str, Any]] = []
    dead_pids: list[int] = []

    for pid, proc in list(_CLIENT_PROCS.items()):
        try:
            with proc.oneshot():
                cpu = float(proc.cpu_percent(interval=None) or 0.0)
                pmi = proc.memory_info()
                # 客户端进程内存采用私有内存（Private Bytes）口径：不含多进程共享 DLL 重复计算，避免 RSS 相加虚高
                mem = int(getattr(pmi, "private", None) or pmi.rss or 0)
                th = int(proc.num_threads() or 0)
                hd = int(proc.num_handles() if hasattr(proc, "num_handles") else 0)
                ct = float(proc.create_time() or 0.0)
                pname = proc.name()
            exe_cpu_total += cpu
            exe_mem_bytes += mem
            exe_threads += th
            exe_handles += hd
            if ct > 0 and (exe_oldest_create is None or ct < exe_oldest_create):
                exe_oldest_create = ct
            exe_children.append({
                "pid": pid,
                "name": pname,
                "role": _CLIENT_ROLES.get(pid, pname),
                "cpu_pct": round(cpu, 1),
                "mem_mb": round(mem / (1024 * 1024), 1),
                "threads": th,
                "handles": hd,
            })
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            dead_pids.append(pid)

    for dp in dead_pids:
        _CLIENT_PROCS.pop(dp, None)
        _CLIENT_ROLES.pop(dp, None)

    exe_children.sort(key=lambda x: x["mem_mb"], reverse=True)
    exe_mem_mb = round(exe_mem_bytes / (1024 * 1024), 1)
    exe_cpu_pct = round(exe_cpu_total, 1)
    exe_uptime_sec = int(t_now - exe_oldest_create) if exe_oldest_create else 0

    # 2. 采样 ERP 后端服务自身 (main.py)
    srv_cpu_pct = 0.0
    srv_mem_mb = 0.0
    srv_threads = 0
    srv_handles = 0
    try:
        with _SELF_PROC.oneshot():
            srv_cpu_pct = round(float(_SELF_PROC.cpu_percent(interval=None) or 0.0), 1)
            srv_mem_mb = round(int(_SELF_PROC.memory_info().rss or 0) / (1024 * 1024), 1)
            srv_threads = int(_SELF_PROC.num_threads() or 0)
            srv_handles = int(_SELF_PROC.num_handles() if hasattr(_SELF_PROC, "num_handles") else 0)
    except Exception:
        pass

    # 3. 整机水位（无阻塞）
    sys_cpu_pct = round(float(psutil.cpu_percent(interval=None) or 0.0), 1)
    vm = psutil.virtual_memory()
    sys_mem_pct = round(float(vm.percent or 0.0), 1)
    sys_mem_used_gb = round(vm.used / (1024 ** 3), 2)
    sys_mem_total_gb = round(vm.total / (1024 ** 3), 2)

    # 4. 近 60s 卡顿与慢请求脉冲
    cutoff_60 = t_now - 60.0
    with _LOCK:
        jank_1m = sum(1 for e in _JANK_EVENTS if e["epoch"] >= cutoff_60)
        slow_1m = sum(1 for e in _SLOW_REQUESTS if e["epoch"] >= cutoff_60)
        point = {
            "ts": ts_short,
            "epoch": round(t_now, 1),
            "exe_mem_mb": exe_mem_mb,
            "exe_cpu": exe_cpu_pct,
            "srv_mem_mb": srv_mem_mb,
            "srv_cpu": srv_cpu_pct,
            "sys_cpu": sys_cpu_pct,
            "sys_mem_pct": sys_mem_pct,
            "jank_1m": jank_1m,
            "slow_1m": slow_1m,
        }
        _HISTORY.append(point)
        _LAST_SNAPSHOT = {
            "sampled_at": _now_full(),
            "client": {
                "running": len(exe_children) > 0,
                "process_count": len(exe_children),
                "cpu_pct": exe_cpu_pct,
                "mem_mb": exe_mem_mb,
                "threads": exe_threads,
                "handles": exe_handles,
                "uptime_sec": exe_uptime_sec,
                "processes": exe_children[:20],
            },
            "server": {
                "pid": _SELF_PID,
                "cpu_pct": srv_cpu_pct,
                "mem_mb": srv_mem_mb,
                "threads": srv_threads,
                "handles": srv_handles,
                "uptime_sec": int(t_now - _BOOT_TIME),
            },
            "system": {
                "cpu_pct": sys_cpu_pct,
                "mem_pct": sys_mem_pct,
                "mem_used_gb": sys_mem_used_gb,
                "mem_total_gb": sys_mem_total_gb,
                "cpu_cores": psutil.cpu_count(logical=True) or 1,
            },
        }
        return dict(_LAST_SNAPSHOT)


def _monitor_loop() -> None:
    # 预热自身与整机 CPU 基准
    try:
        _SELF_PROC.cpu_percent(interval=None)
        psutil.cpu_percent(interval=None)
    except Exception:
        pass
    time.sleep(1.0)
    while not _STOP_EVENT.is_set():
        if _ENABLED:
            try:
                _sample_once()
            except Exception:
                pass
        # 分段睡眠以便切换间隔或停止时即时响应
        wait_s = max(5, int(_INTERVAL_SEC))
        _STOP_EVENT.wait(wait_s)


def start_perf_monitor() -> None:
    """启动低频后台性能采样守护线程（幂等）。"""
    global _STARTED
    with _LOCK:
        if _STARTED:
            return
        _STARTED = True
        _STOP_EVENT.clear()
        th = threading.Thread(target=_monitor_loop, daemon=True, name="uniultra_perf_monitor")
        th.start()


# 依赖外网 HTTP / IMAP / SMTP / LLM 响应的接口不计入本地慢接口告警
_EXTERNAL_IO_PREFIXES = (
    "/api/exchange/save_latest",
    "/api/exchange/fetch_latest",
    "/api/mail/sync",
    "/api/mail/refresh",
    "/api/mail/send",
    "/api/operator/chat",
    "/api/operator/sessions/",
    "/api/offer/spot-price",
    "/api/vendor/ocr",
)


def record_request_timing(method: str, path: str, status_code: int, duration_ms: float) -> None:
    """记录请求总次数，并对 >= 500ms 的本地慢接口写入内存环形缓冲（纳秒级常规路径开销）。"""
    global _TOTAL_REQUESTS, _TOTAL_SLOW_REQUESTS
    p = str(path or "/")
    is_ext = p.startswith(_EXTERNAL_IO_PREFIXES)
    with _LOCK:
        _TOTAL_REQUESTS += 1
        if duration_ms >= 500.0 and not is_ext:
            _TOTAL_SLOW_REQUESTS += 1
            _SLOW_REQUESTS.append({
                "ts": _now_full(),
                "epoch": time.time(),
                "method": str(method or "GET")[:10],
                "path": p[:120],
                "status": int(status_code or 0),
                "duration_ms": round(float(duration_ms), 1),
            })


def record_frontend_janks(events: list[dict[str, Any]]) -> int:
    """接收前端 PerformanceObserver('longtask') 批量上报的主线程卡顿事件。"""
    global _TOTAL_JANK_COUNT
    if not events:
        return 0
    now_ep = time.time()
    now_str = _now_full()
    accepted = 0
    with _LOCK:
        for ev in events[:30]:
            if not isinstance(ev, dict):
                continue
            try:
                dur = float(ev.get("duration_ms") or 0)
            except (TypeError, ValueError):
                continue
            if dur < 100.0 or dur > 120000.0:
                continue
            page = str(ev.get("page") or "/").strip()[:100] or "/"
            client = str(ev.get("client") or "browser").strip()[:32]
            level = "severe" if dur >= 300.0 else "moderate"
            _JANK_EVENTS.append({
                "ts": str(ev.get("ts") or now_str)[:19],
                "epoch": now_ep,
                "page": page,
                "duration_ms": round(dur, 1),
                "level": level,
                "client": client,
            })
            _TOTAL_JANK_COUNT += 1
            accepted += 1
    return accepted


def set_perf_config(enabled: Optional[bool] = None, interval_sec: Optional[int] = None) -> dict[str, Any]:
    global _ENABLED, _INTERVAL_SEC
    with _LOCK:
        if enabled is not None:
            _ENABLED = bool(enabled)
        if interval_sec is not None:
            iv = int(interval_sec)
            if iv in (15, 30, 60):
                _INTERVAL_SEC = iv
        return {"enabled": _ENABLED, "interval_sec": _INTERVAL_SEC}


def clear_perf_stats() -> None:
    global _TOTAL_REQUESTS, _TOTAL_SLOW_REQUESTS, _TOTAL_JANK_COUNT
    with _LOCK:
        _HISTORY.clear()
        _JANK_EVENTS.clear()
        _SLOW_REQUESTS.clear()
        _TOTAL_REQUESTS = 0
        _TOTAL_SLOW_REQUESTS = 0
        _TOTAL_JANK_COUNT = 0


def _compute_health_score(
    snap: dict[str, Any],
    recent_janks: list[dict[str, Any]],
    recent_slow: list[dict[str, Any]],
) -> tuple[int, str, list[str]]:
    score = 100
    tips: list[str] = []

    cli = snap.get("client") or {}
    srv = snap.get("server") or {}
    sys_info = snap.get("system") or {}

    exe_mem = float(cli.get("mem_mb") or 0)
    exe_cpu = float(cli.get("cpu_pct") or 0)
    srv_mem = float(srv.get("mem_mb") or 0)
    sys_mem_pct = float(sys_info.get("mem_pct") or 0)

    if cli.get("running"):
        if exe_mem > 2500:
            score -= 25
            tips.append(f"UniUltra.exe 进程树内存偏高（{exe_mem:.0f} MB），建议关闭多余标签页或重启客户端释放 WebView2 内存。")
        elif exe_mem > 1600:
            score -= 10
            tips.append(f"UniUltra.exe 进程树内存占用较高（{exe_mem:.0f} MB），可适时刷新大列表页面或关闭闲置子窗口。")
        if exe_cpu > 40:
            score -= 15
            tips.append(f"UniUltra.exe CPU 占用偏高（{exe_cpu:.1f}%），可能存在页面高频渲染或大表格滚动。")
    else:
        tips.append("当前本机未检测到 UniUltra.exe 进程（若正在浏览器访问或局域网其他电脑使用客户端，属正常现象）。")

    if srv_mem > 1500:
        score -= 20
        tips.append(f"ERP 后端内存占用偏高（{srv_mem:.0f} MB），建议排查大文件解析或定时任务缓存。")
    elif srv_mem > 800:
        score -= 10
        tips.append(f"ERP 后端内存占用中等偏高（{srv_mem:.0f} MB）。")

    if sys_mem_pct >= 90:
        score -= 10
        tips.append(f"本机物理内存使用率已达 {sys_mem_pct:.1f}%，整机内存紧张可能引发界面卡顿。")

    severe_janks = [e for e in recent_janks if e.get("level") == "severe"]
    if severe_janks:
        deduct = min(25, (len(severe_janks) // 3 + 1) * 5) if len(severe_janks) >= 2 else 3
        score -= deduct
        # 找出最卡页面
        by_page: dict[str, int] = defaultdict(int)
        for e in severe_janks:
            by_page[e["page"]] += 1
        top_page, top_cnt = max(by_page.items(), key=lambda kv: kv[1])
        tips.append(f"近 10 分钟检测到 {len(severe_janks)} 次严重界面卡顿（>300ms），高频页面为 {top_page}（{top_cnt} 次）。")

    very_slow = [r for r in recent_slow if float(r.get("duration_ms") or 0) >= 1000]
    if very_slow:
        deduct = min(20, (len(very_slow) // 3 + 1) * 5) if len(very_slow) >= 2 else 3
        score -= deduct
        top_api = max(very_slow, key=lambda r: float(r.get("duration_ms") or 0))
        tips.append(f"近 10 分钟有 {len(very_slow)} 次后端慢接口（>1s），最慢为 {top_api['path']}（{top_api['duration_ms']:.0f}ms）。")

    score = max(0, min(100, int(score)))
    if score >= 85:
        level = "healthy"
        if not any("偏高" in t or "卡顿" in t or "慢接口" in t for t in tips):
            tips.insert(0, "系统运行流畅，客户端与后端资源占用均处于健康区间。")
    elif score >= 65:
        level = "warning"
    else:
        level = "critical"
    return score, level, tips


def get_perf_snapshot(force_sample: bool = False) -> dict[str, Any]:
    """返回供数据中心「系统性能健康度」面板展示的完整聚合快照。"""
    if force_sample or not _LAST_SNAPSHOT:
        _sample_once(force_rescan=force_sample)

    now_ep = time.time()
    cutoff_10m = now_ep - 600.0

    with _LOCK:
        snap = dict(_LAST_SNAPSHOT)
        history = list(_HISTORY)
        janks = list(_JANK_EVENTS)
        slows = list(_SLOW_REQUESTS)
        total_req = _TOTAL_REQUESTS
        total_slow = _TOTAL_SLOW_REQUESTS
        total_jank = _TOTAL_JANK_COUNT
        cfg = {"enabled": _ENABLED, "interval_sec": _INTERVAL_SEC}

    recent_janks = [e for e in janks if e["epoch"] >= cutoff_10m]
    recent_slows = [r for r in slows if r["epoch"] >= cutoff_10m]

    # 按页面聚合前端卡顿排行
    page_agg: dict[str, dict[str, Any]] = {}
    for e in janks:
        pg = e["page"]
        cur = page_agg.setdefault(pg, {
            "page": pg,
            "count": 0,
            "severe_count": 0,
            "max_ms": 0.0,
            "total_ms": 0.0,
            "last_ts": "",
        })
        cur["count"] += 1
        if e.get("level") == "severe":
            cur["severe_count"] += 1
        dur = float(e.get("duration_ms") or 0)
        cur["max_ms"] = max(cur["max_ms"], dur)
        cur["total_ms"] = round(cur["total_ms"] + dur, 1)
        cur["last_ts"] = e.get("ts") or cur["last_ts"]
    jank_by_page = sorted(page_agg.values(), key=lambda x: (x["severe_count"], x["count"], x["max_ms"]), reverse=True)[:15]

    # 按接口聚合后端慢请求排行
    api_agg: dict[str, dict[str, Any]] = {}
    for r in slows:
        key = f"{r['method']} {r['path']}"
        cur = api_agg.setdefault(key, {
            "endpoint": key,
            "count": 0,
            "max_ms": 0.0,
            "total_ms": 0.0,
            "last_ts": "",
        })
        cur["count"] += 1
        dur = float(r.get("duration_ms") or 0)
        cur["max_ms"] = max(cur["max_ms"], dur)
        cur["total_ms"] = round(cur["total_ms"] + dur, 1)
        cur["last_ts"] = r.get("ts") or cur["last_ts"]
    slow_by_api = []
    for v in sorted(api_agg.values(), key=lambda x: (x["count"], x["max_ms"]), reverse=True)[:15]:
        v["avg_ms"] = round(v["total_ms"] / max(1, v["count"]), 1)
        slow_by_api.append(v)

    score, level, tips = _compute_health_score(snap, recent_janks, recent_slows)

    return {
        "success": True,
        "health": {
            "score": score,
            "level": level,
            "tips": tips,
        },
        "config": cfg,
        "sampled_at": snap.get("sampled_at") or _now_full(),
        "client": snap.get("client") or {},
        "server": snap.get("server") or {},
        "system": snap.get("system") or {},
        "jank_summary": {
            "total_count": total_jank,
            "recent_10m_count": len(recent_janks),
            "recent_10m_severe": sum(1 for e in recent_janks if e.get("level") == "severe"),
            "max_ms": round(max((float(e["duration_ms"]) for e in janks), default=0.0), 1),
            "top_page": jank_by_page[0]["page"] if jank_by_page else "-",
            "by_page": jank_by_page,
            "recent_events": list(reversed(janks[-30:])),
        },
        "slow_api_summary": {
            "total_requests": total_req,
            "total_slow_count": total_slow,
            "recent_10m_count": len(recent_slows),
            "max_ms": round(max((float(r["duration_ms"]) for r in slows), default=0.0), 1),
            "top_endpoint": slow_by_api[0]["endpoint"] if slow_by_api else "-",
            "by_endpoint": slow_by_api,
            "recent_events": list(reversed(slows[-30:])),
        },
        "history": history[-240:],
    }
