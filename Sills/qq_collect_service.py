"""询价记录右键「AI询价」QQ 采集服务。

流程：选择 Agent 账号后，由所选 Agent（AGY CLI 或 Kimi/DeepSeek 等 API 工具调用）触发确定性采集：
在 ego lite（Profile 1，已登录且安装插件的浏览器）中注入 IC网/华强网插件自身的
helper.js + original.js 完成供应商 QQ 采集；结果参数落盘保留（同平台同型号只留最新一份），
不自动打开外部浏览器，由用户通过卡片按钮/右键/右上角入口在独立宿主窗口中打开 UniQQ。
"""

import json
import os
import queue
import random
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional

_PROJECT_ROOT_DIR = str(Path(__file__).resolve().parent.parent)
if _PROJECT_ROOT_DIR not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT_DIR)

from Sills.ai_agent_config import get_active_ai_agent, list_enabled_ai_models, resolve_model_temperature
from Sills.qq_collect_history import JOB_ID_RE, prune_superseded_results

PROJECT_ROOT = Path(__file__).resolve().parent.parent
VENV_PYTHON = str(PROJECT_ROOT / "venv" / "Scripts" / "python.exe")
if not os.path.exists(VENV_PYTHON):
    import sys
    VENV_PYTHON = sys.executable

EGO_BROWSER_EXE = os.environ.get(
    "QQ_COLLECT_EGO_BROWSER",
    r"C:\Program Files\Citro Labs\ego lite\Application\Current\ego-browser.exe",
)
CHROME_EXE = os.environ.get(
    "QQ_COLLECT_CHROME",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
)
UNIADD_HTML = os.environ.get(
    "QQ_COLLECT_UNIADD_HTML",
    str(PROJECT_ROOT / "static" / "uniqq" / "qq-session-tool.html"),
)
EGO_PROFILE_ID = os.environ.get("QQ_COLLECT_EGO_PROFILE", "Profile 1")

IC_EXT_DIR = os.environ.get(
    "QQ_COLLECT_IC_EXT_DIR",
    r"E:\WorkPlace\1_AIemployee\自动化脚本\IC网 一键拷贝 谷歌插件 ic-original-snippet-helper",
)
HQEW_EXT_DIR = os.environ.get(
    "QQ_COLLECT_HQEW_EXT_DIR",
    r"E:\WorkPlace\1_AIemployee\自动化脚本\华强网一键拷贝 谷歌插件hqew-original-helper",
)

JOB_DIR = PROJECT_ROOT / "data" / "qq_collect_jobs"

class _JobCancelled(Exception):
    """任务被用户新发起的同型号任务取代取消。"""
SCRIPT_SELF = Path(__file__).resolve()

SOURCE_META = {
    "ic": {"label": "IC网", "suffix": "IC网采集"},
    "hqew": {"label": "华强网", "suffix": "华强网采集"},
}

DEFAULT_FILTERS: dict[str, Any] = {
    "exact_match": True,
    "max_pages": 0,
    "min_stock": 0,
    "min_batch": 0,
    "include_kw": "",
    "exclude_kw": "",
    "brand_kw": "",
    "pub_days": 0,
}


def normalize_filters(raw: Any) -> tuple[Optional[dict[str, Any]], str]:
    """校验并规范化筛选条件：数值项 0 表示不限制，关键词限 200 字符内。"""
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        return None, "筛选条件格式不正确"
    out = dict(DEFAULT_FILTERS)
    out["exact_match"] = bool(raw.get("exact_match", True))

    int_fields = {
        "max_pages": ("页数限制", 1000),
        "min_stock": ("库存最低数量", 999999999),
        "min_batch": ("最低批号限制", 999999),
        "pub_days": ("发布日期限定天数", 36500),
    }
    for key, (label, cap) in int_fields.items():
        val = raw.get(key, 0)
        if val is None or (isinstance(val, str) and not val.strip()):
            out[key] = 0
            continue
        if isinstance(val, bool):
            return None, f"{label}必须是正整数"
        try:
            iv = int(str(val).strip())
        except Exception:
            return None, f"{label}必须是正整数"
        if str(val).strip() not in (str(iv), f"+{iv}"):
            try:
                if float(val) != iv:
                    return None, f"{label}必须是整数"
            except Exception:
                return None, f"{label}必须是正整数"
        if iv < 0 or iv > cap:
            return None, f"{label}超出允许范围（0 表示不限制，最大 {cap}）"
        out[key] = iv

    for key, label in (("include_kw", "说明关键词"), ("exclude_kw", "排除关键词"), ("brand_kw", "厂商关键词")):
        val = raw.get(key, "")
        val = "" if val is None else str(val).strip()
        if len(val) > 200 or re.search(r"[\r\n\x00]", val):
            return None, f"{label}过长（最多 200 字符）或含非法换行"
        out[key] = val
    return out, ""

from Sills.qq_collect_templates import IC_DRIVER_JS, HQEW_DRIVER_JS


# ==================== 确定性核心：ego lite 跑插件 + Chrome 打开 UniQQ ====================

_QQ_PATTERN = re.compile(r"^\d{5,12}$")


def _norm_path(p: str | Path) -> str:
    return str(p).replace("\\", "/")


def _read_json_file(p: Path) -> Optional[dict[str, Any]]:
    try:
        if p.is_file():
            return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        pass
    return None


def _kill_process_tree(proc: subprocess.Popen) -> None:
    try:
        if proc.poll() is not None:
            return
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, timeout=10)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def _start_stdout_reader(proc: subprocess.Popen, sink: list[str]) -> threading.Thread:
    def _reader():
        try:
            if proc.stdout:
                for chunk in iter(lambda: proc.stdout.read(4096), ""):
                    if not chunk:
                        break
                    sink.append(chunk.decode("utf-8", errors="replace") if isinstance(chunk, bytes) else chunk)
                    if len(sink) > 200:
                        del sink[:100]
        except Exception:
            pass

    t = threading.Thread(target=_reader, daemon=True)
    t.start()
    return t


def _wait_proc_with_progress(
    proc: subprocess.Popen,
    timeout_s: int,
    progress_file: Path,
    progress_cb: Optional[Callable[[dict[str, Any]], None]],
    on_progress_extra: Optional[Callable[[], dict[str, Any]]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> int:
    start = time.time()
    last_prog_mtime = 0.0
    while True:
        if cancel_event is not None and cancel_event.is_set():
            _kill_process_tree(proc)
            raise _JobCancelled("任务已被新发起的任务替代取消")
        rc = proc.poll()
        try:
            mtime = progress_file.stat().st_mtime
            if mtime != last_prog_mtime and progress_cb:
                last_prog_mtime = mtime
                info = _read_json_file(progress_file)
                if info:
                    if on_progress_extra:
                        info.update(on_progress_extra())
                    progress_cb(info)
        except Exception:
            pass
        if rc is not None:
            return rc
        if time.time() - start > timeout_s:
            _kill_process_tree(proc)
            raise TimeoutError(f"子进程执行超时（{timeout_s} 秒）")
        time.sleep(1.0)


def _build_driver_js(
    source: str,
    mpn: str,
    result_file: Path,
    progress_file: Path,
    space_tag: str,
    filters: Optional[dict[str, Any]] = None,
) -> str:
    tpl = IC_DRIVER_JS if source == "ic" else HQEW_DRIVER_JS
    ext_dir = IC_EXT_DIR if source == "ic" else HQEW_EXT_DIR
    f_norm = filters if isinstance(filters, dict) else dict(DEFAULT_FILTERS)
    return (
        tpl.replace("__EXT_DIR_JSON__", json.dumps(_norm_path(ext_dir), ensure_ascii=False))
        .replace("__PART_JSON__", json.dumps(mpn, ensure_ascii=False))
        .replace("__FILTERS_JSON__", json.dumps(f_norm, ensure_ascii=False))
        .replace("__RESULT_FILE_JSON__", json.dumps(_norm_path(result_file), ensure_ascii=False))
        .replace("__PROGRESS_FILE_JSON__", json.dumps(_norm_path(progress_file), ensure_ascii=False))
        .replace("__PROFILE_JSON__", json.dumps(EGO_PROFILE_ID, ensure_ascii=False))
        .replace("__SPACE_TAG_JSON__", json.dumps(space_tag, ensure_ascii=False))
    )


def _has_uniqq_chrome_window() -> bool:
    try:
        import ctypes
        import ctypes.wintypes as wt
        user32 = ctypes.windll.user32
        found = []

        @ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
        def _enum_cb(hwnd, _lp):
            if user32.IsWindowVisible(hwnd):
                n = user32.GetWindowTextLengthW(hwnd)
                if n > 0:
                    buf = ctypes.create_unicode_buffer(n + 1)
                    user32.GetWindowTextW(hwnd, buf, n + 1)
                    if "QQ 临时会话工具" in buf.value and "Chrome" in buf.value:
                        found.append(buf.value)
            return True

        user32.EnumWindows(_enum_cb, 0)
        return bool(found)
    except Exception:
        return False


def open_uniadd_in_chrome(name: str, qqs: list[str]) -> tuple[bool, str]:
    """在 Google Chrome 新开窗口打开 UniQQ 并通过 #icImport= 导入 QQ 列表，校验窗口真实出现。"""
    if not os.path.exists(CHROME_EXE):
        return False, f"未找到谷歌浏览器程序：{CHROME_EXE}"
    uniadd_uri = Path(UNIADD_HTML).as_uri()
    payload = json.dumps({"name": name, "qqs": qqs}, ensure_ascii=False, separators=(",", ":"))
    uniadd_url = uniadd_uri + "#icImport=" + urllib.parse.quote(payload, safe="")
    if len(uniadd_url) > 28000:
        return False, f"QQ 数量（{len(qqs)}）编码后超出 Chrome 命令行 URL 长度限制"
    try:
        subprocess.Popen([CHROME_EXE, "--new-window", uniadd_url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.time() + 10
        while time.time() < deadline:
            if _has_uniqq_chrome_window():
                time.sleep(1.0)
                return True, ""
            time.sleep(0.5)
        return False, "已调用 Chrome，但 10 秒内未检测到 UniQQ 窗口（可能 Chrome 提示确认打开本地文件）"
    except Exception as e:
        return False, f"启动谷歌浏览器失败：{e}"


def run_collect_core(
    source: str,
    mpn: str,
    progress_cb: Optional[Callable[[dict[str, Any]], None]] = None,
    result_file: str | Path | None = None,
    filters: Optional[dict[str, Any]] = None,
    cancel_event: Optional[threading.Event] = None,
    inquiry: str = "",
) -> dict[str, Any]:
    """确定性执行核心：在 ego lite 跑插件采集 QQ 并落盘参数（不自动打开外部浏览器）。"""
    f_norm, f_err = normalize_filters(filters)
    if f_norm is None:
        return {"status": "error", "reason": "invalid_filters", "count": 0, "message": f_err}
    if source not in SOURCE_META:
        return {"status": "error", "reason": "invalid_source", "count": 0, "message": f"不支持的采集来源：{source}"}
    mpn = str(mpn or "").strip()
    if not mpn or len(mpn) > 100 or re.search(r"[\r\n\x00]", mpn):
        return {"status": "error", "reason": "invalid_mpn", "count": 0, "message": "型号为空或格式非法（不超过100字符且不含换行）"}

    JOB_DIR.mkdir(parents=True, exist_ok=True)
    r_path = (Path(result_file) if result_file else JOB_DIR / f"direct_{int(time.time() * 1000)}_{random.randint(100, 999)}.json").resolve()
    p_path = Path(str(r_path) + ".progress.json")

    # 幂等保护：AGY 若重复执行命令，直接返回已完成结果，不重复跑 ego 或重复开 Chrome 标签
    cached = _read_json_file(r_path)
    if cached and (cached.get("done_marker") or "chrome_opened" in cached):
        if not cached.get("inquiry"):
            cached["inquiry"] = str(inquiry or "").strip()[:500] or f"你好，{mpn}，这个料有吗？"
        return cached

    if not os.path.exists(EGO_BROWSER_EXE):
        return {"status": "error", "reason": "ego_missing", "count": 0, "message": f"未找到 ego-browser 程序：{EGO_BROWSER_EXE}"}
    ext_dir = Path(IC_EXT_DIR if source == "ic" else HQEW_EXT_DIR)
    for fname in ("helper.js", "original.js"):
        if not (ext_dir / fname).is_file():
            return {"status": "error", "reason": "ext_missing", "count": 0, "message": f"插件脚本缺失：{ext_dir / fname}"}

    for fp in (r_path, p_path):
        try:
            if fp.exists():
                fp.unlink()
        except Exception:
            pass

    label = SOURCE_META[source]["label"]
    if progress_cb:
        progress_cb({"stage": f"启动 ego-browser 驱动 {label} 插件"})

    core_res = None
    tail = ""
    # 仅在脚本未跑完（未打印 __QQ_DRIVER_DONE__ 且未写结果文件）时允许重试 1 次，避免触发平台限速
    for attempt in (1, 2):
        if cancel_event is not None and cancel_event.is_set():
            return {"status": "cancelled", "reason": "cancelled", "count": 0, "chrome_opened": False, "message": "已被新任务替代取消"}
        space_tag = f"{int(time.time())}-{random.randint(1000, 9999)}-a{attempt}"
        js_code = _build_driver_js(source, mpn, r_path, p_path, space_tag, f_norm)
        if progress_cb:
            progress_cb({"stage": f"启动 ego-browser 驱动 {label} 插件" + ("（第2次尝试）" if attempt > 1 else "")})
        proc = subprocess.Popen(
            [EGO_BROWSER_EXE, "nodejs"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        out_sink: list[str] = []
        reader = _start_stdout_reader(proc, out_sink)
        err_msg = None
        try:
            proc.stdin.write(js_code.encode("utf-8"))
            proc.stdin.close()
            _wait_proc_with_progress(proc, 215, p_path, progress_cb, cancel_event=cancel_event)
        except _JobCancelled:
            _kill_process_tree(proc)
            return {"status": "cancelled", "reason": "cancelled", "count": 0, "chrome_opened": False, "message": "已被新任务替代取消"}
        except Exception as e:
            _kill_process_tree(proc)
            err_msg = str(e)
        finally:
            reader.join(timeout=3)

        out_txt = "".join(out_sink)
        tail = out_txt[-600:]
        core_res = _read_json_file(r_path)
        if core_res is not None or "__QQ_DRIVER_DONE__" in out_txt:
            break
        if attempt == 1:
            time.sleep(3)

    if core_res is None:
        reason_txt = f"ego 驱动异常：{err_msg}" if err_msg else f"未生成采集结果文件。输出尾部：{tail}"
        return {"status": "error", "reason": "ego_driver_exception" if err_msg else "no_driver_result", "count": 0, "message": reason_txt}

    qqs = [q for q in dict.fromkeys(str(x).strip() for x in (core_res.get("qqs") or [])) if _QQ_PATTERN.match(q)]
    core_res["qqs"] = qqs
    core_res["count"] = len(qqs)
    core_res["chrome_opened"] = False
    core_res["mpn"] = mpn
    core_res["source"] = source
    core_res["uniqq_saved"] = bool(qqs)
    core_res["inquiry"] = str(inquiry or "").strip()[:500] or f"你好，{mpn}，这个料有吗？"

    if qqs:
        if progress_cb:
            progress_cb({"stage": "正在保存 QQ 结果参数到本地"})
        try:
            pages = max(1, int(core_res.get("pages") or 1))
        except Exception:
            pages = 1
        finished_txt = "已取完" if (core_res.get("finished") or core_res.get("reason") == "all_done") else "未取完"
        ts = datetime.now().strftime("%Y%m%d%H%M%S")
        # 与参考会话更新后的插件 sendModelToUniAdd 标题格式保持一致
        core_res["name"] = f"{mpn} | {SOURCE_META[source]['suffix']} | {len(qqs)}个 | 已取{pages}页 | {finished_txt} | {ts}"

    r_path.write_text(json.dumps(core_res, ensure_ascii=False), encoding="utf-8")
    if qqs:
        try:
            if r_path.parent.resolve() == JOB_DIR.resolve():
                prune_superseded_results(source, mpn, r_path.stem)
        except Exception:
            pass
    return core_res


# ==================== Agent 适配层 ====================

def list_available_agents() -> dict[str, Any]:
    """返回已启用的 AI Agent 账号（脱敏，无 api_key）。"""
    models = list_enabled_ai_models()
    default_id = next((m["id"] for m in models if m.get("is_default")), models[0]["id"] if models else "")
    return {"agents": models, "default_id": default_id}


def _model_summary_for_agent(core_res: dict[str, Any]) -> str:
    summary = {k: core_res.get(k) for k in ("status", "reason", "count", "uniqq_saved", "message")}
    return json.dumps(summary, ensure_ascii=False)


QQ_COLLECT_TOOL_SCHEMA = [
    {
        "type": "function",
        "function": {
            "name": "execute_qq_plugin_collect",
            "description": "在 ego lite 浏览器中运行指定平台的QQ采集插件，并将采集到的QQ参数保存到本机结果文件（不自动打开任何外部浏览器，用户后续手动在独立窗口打开 UniQQ 导入）。每次任务只执行一次。",
            "parameters": {
                "type": "object",
                "properties": {
                    "source": {"type": "string", "description": "采集平台：ic 表示 IC网，hqew 表示华强网"},
                    "mpn": {"type": "string", "description": "要搜索的芯片型号"},
                },
                "required": ["source", "mpn"],
            },
        },
    }
]


def _post_chat_json(endpoint: str, api_key: str, body_obj: dict[str, Any], timeout_s: int = 90) -> dict[str, Any]:
    def _send(obj: dict[str, Any]) -> bytes:
        req = urllib.request.Request(
            endpoint,
            data=json.dumps(obj, ensure_ascii=False).encode("utf-8"),
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {api_key}",
                "User-Agent": "UniUltraERP/1.0",
            },
        )
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            return resp.read()

    try:
        raw = _send(body_obj)
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="replace")[:400]
        if e.code == 400 and ("temperature" in err_body.lower() or "tools" in err_body.lower() and "tool_choice" in body_obj):
            retry_obj = {k: v for k, v in body_obj.items() if k not in ("temperature", "tool_choice")}
            raw = _send(retry_obj)
        else:
            raise RuntimeError(f"HTTP {e.code}: {err_body or e.reason}") from e
    return json.loads(raw.decode("utf-8", errors="replace"))


def _build_qq_task_spec(source: str, mpn: str, result_file: Path, filters: Optional[dict[str, Any]], cancel_event: Optional[threading.Event] = None, inquiry: str = "") -> dict[str, Any]:
    meta_label = SOURCE_META[source]["label"]
    inquiry_clean = str(inquiry or "").strip()[:500] or f"你好，{mpn}，这个料有吗？"

    def _make_core(cb):
        return run_collect_core(source, mpn, cb, result_file, filters, cancel_event=cancel_event, inquiry=inquiry_clean)

    return {
        "tool_schema": QQ_COLLECT_TOOL_SCHEMA,
        "tool_name": "execute_qq_plugin_collect",
        "system_prompt": (
            "你是天聚ERP平台的 QQ 采集执行员。用户要求为单个型号采集供应商 QQ。"
            f"本次目标来源为「{meta_label}」（source={source}），型号为「{mpn}」。"
            "你必须调用工具 execute_qq_plugin_collect 恰好执行一次采集，"
            "拿到工具返回结果后用 1~2 句简洁中文汇报采集数量，并说明结果参数已保存在本机，用户可点击卡片按钮或右上角「UniQQ / 采集记录」在独立窗口打开 UniQQ（不要列 QQ 明细）。"
            "严禁自行打开谷歌浏览器或 UniQQ 网页，也严禁声称「已在浏览器/Chrome 打开」。"
            "注意：若工具返回 reason=page_limit，代表已按用户设定的限页数正常完成，请汇报「按限页数完成前 N 页采集」，严禁说成部分失败或异常。"
        ),
        "user_prompt": f"请现在执行：来源={source}（{meta_label}），型号={mpn}。",
        "make_core": _make_core,
        "to_model_text": _model_summary_for_agent,
        "fallback_reply": lambda r: f"{meta_label} 型号 {mpn} 获得 {r.get('count', 0)} 个 QQ" + ("，结果参数已保存（点卡片按钮或右上角「UniQQ / 采集记录」可在独立窗口打开 UniQQ）" if r.get("uniqq_saved") else ""),
        "agy_prompt_hint": f"{meta_label} 型号 {mpn} 在 ego lite 采集到多少个 QQ，并说明结果已保存在本机、可点击卡片按钮在独立窗口打开 UniQQ（不要罗列 QQ 明细；严禁自行打开浏览器或声称已在浏览器打开）",
        "cli_extra": {"kind": "qq", "source": source, "mpn": mpn, "filters": filters if isinstance(filters, dict) else dict(DEFAULT_FILTERS), "inquiry": inquiry_clean},
    }


def _run_via_api_agent(
    account: dict[str, Any],
    spec: dict[str, Any],
    core_once: Callable[[], dict[str, Any]],
    progress_cb: Optional[Callable[[dict[str, Any]], None]],
) -> tuple[dict[str, Any], str]:
    provider = str(account.get("provider") or "").strip().lower()
    api_key = str(account.get("api_key") or "").strip()
    base_url = str(account.get("base_url") or "").strip().rstrip("/")
    model = str(account.get("model") or "").strip()
    if not base_url and provider != "agy":
        base_url = {
            "kimi": "https://api.moonshot.cn/v1",
            "kimi_code": "https://api.kimi.com/coding/v1",
            "deepseek": "https://api.deepseek.com",
        }.get(provider, "https://generativelanguage.googleapis.com/v1beta/openai")
    if not base_url:
        base_url = "https://generativelanguage.googleapis.com/v1beta/openai"
    endpoint = base_url if base_url.endswith("/chat/completions") else f"{base_url}/chat/completions"

    state: dict[str, Any] = {"result": None}

    def _tracked_core() -> dict[str, Any]:
        if state["result"] is None:
            state["result"] = core_once()
        return state["result"]

    messages: list[dict[str, Any]] = [
        {"role": "system", "content": spec["system_prompt"]},
        {"role": "user", "content": spec["user_prompt"]},
    ]
    tool_schema = spec["tool_schema"]
    tool_name = spec["tool_name"]
    base_body: dict[str, Any] = {"model": model, "temperature": resolve_model_temperature(provider, model, 0.2)}
    max_tokens = 3000

    try:
        tool_called = False
        for _round in range(4):
            body = {**base_body, "messages": messages, "max_tokens": max_tokens}
            if _round < 3 and not tool_called:
                body["tools"] = tool_schema
                body["tool_choice"] = "auto"
            resp = _post_chat_json(endpoint, api_key, body, timeout_s=90)
            msg = ((resp.get("choices") or [{}])[0]).get("message") or {}
            tcs = msg.get("tool_calls") or []
            content = str(msg.get("content") or "").strip()

            if tcs and _round < 3 and (not tool_called or state["result"] is not None):
                messages.append({"role": "assistant", "content": content or "", "tool_calls": tcs})
                called_ours = False
                for tc in tcs:
                    tc_id = tc.get("id") or f"call_{_round}"
                    fn_name = (tc.get("function") or {}).get("name")
                    if fn_name == tool_name:
                        res_obj = _tracked_core()
                        called_ours = True
                        tool_text = spec["to_model_text"](res_obj)
                    else:
                        tool_text = json.dumps({"error": f"不支持的工具 {fn_name}"}, ensure_ascii=False)
                    messages.append({"role": "tool", "tool_call_id": tc_id, "content": tool_text})
                if called_ours or tool_called:
                    tool_called = True
                    continue

            if tool_called and state["result"] is not None:
                return state["result"], (content or "任务已执行完成。")

            # 模型未主动调用工具：直接执行确定性核心，再请模型做一次简短汇报
            res = _tracked_core()
            summary_note = spec["to_model_text"](res)
            messages.append({"role": "assistant", "content": content or "（模型未返回工具调用）"})
            messages.append({
                "role": "user",
                "content": f"系统已代为执行本次任务，工具返回结果为：{summary_note}\n请直接用 1~2 句中文向用户汇报该结果，不要再输出其他内容。",
            })
            sum_resp = _post_chat_json(endpoint, api_key, {**base_body, "messages": messages, "max_tokens": max_tokens}, timeout_s=60)
            sum_msg = ((sum_resp.get("choices") or [{}])[0]).get("message") or {}
            sum_text = str(sum_msg.get("content") or "").strip()
            return res, (sum_text or spec["fallback_reply"](res))

        res = _tracked_core()
        return res, spec["fallback_reply"](res)

    except _JobCancelled:
        raise
    except Exception as e:
        err_txt = str(e)[:200]
        if progress_cb:
            progress_cb({"stage": f"模型工具调用异常，切换直接执行任务（{err_txt[:50]}）"})
        res = _tracked_core()
        reply = f"Agent 工具调用异常（{err_txt}），已直接执行完成：{spec['fallback_reply'](res)}。"
        return res, reply


def _find_agy_bin() -> Optional[str]:
    found = shutil.which("agy")
    if found:
        return found
    local_default = r"C:\Users\96272\AppData\Local\agy\bin\agy.exe"
    return local_default if os.path.exists(local_default) else None


def _run_via_agy_cli(
    job_id: str,
    account: dict[str, Any],
    spec: dict[str, Any],
    core_once: Callable[[], dict[str, Any]],
    result_file: Path,
    progress_file: Path,
    progress_cb: Optional[Callable[[dict[str, Any]], None]],
) -> tuple[dict[str, Any], str]:
    agy_bin = _find_agy_bin()
    if not agy_bin:
        raise RuntimeError("本机未找到 agy 命令，请先安装并登录 agy CLI")

    job_file = Path(str(result_file) + ".job.json")
    job_payload = {
        "job_id": job_id,
        "result_file": _norm_path(result_file),
        "progress_file": _norm_path(progress_file),
    }
    job_payload.update(spec["cli_extra"])
    job_file.write_text(json.dumps(job_payload, ensure_ascii=False), encoding="utf-8")
    cmd_str = f'"{VENV_PYTHON}" "{SCRIPT_SELF}" --job-file "{job_file}"'

    prompt = (
        "你是受委派的终端命令执行员。请立即使用你的终端/shell 执行工具运行下面这一条命令，不要修改任何项目文件，"
        "不要自己写爬虫或另写脚本，也不要重复执行该命令（脚本内部已做幂等保护）：\n\n"
        f"{cmd_str}\n\n"
        "该命令可能需要 1~3 分钟执行（采集浏览器固定使用 ego lite），请耐心等待命令结束。"
        "严禁你自己打开谷歌浏览器或 UniQQ 网页（命令内部也只保存结果文件、不会自动弹窗）。"
        f"命令结束后，根据命令输出的结果用 1~2 句简洁中文汇报：{spec['agy_prompt_hint']}；如果失败则简要说明失败原因。"
    )

    proc = subprocess.Popen(
        [agy_bin, "-p", prompt, "--effort", "low", "--disable-slash-commands", "--dangerously-skip-permissions"],
        cwd=str(PROJECT_ROOT),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
    )
    out_lines: list[str] = []

    def _reader():
        try:
            if proc.stdout:
                for line in proc.stdout:
                    out_lines.append(line)
                    if len(out_lines) > 500:
                        del out_lines[:200]
        except Exception:
            pass

    reader = threading.Thread(target=_reader, daemon=True)
    reader.start()

    try:
        _wait_proc_with_progress(proc, 480, progress_file, progress_cb, cancel_event=spec.get("_cancel_event"))
    except _JobCancelled:
        _kill_process_tree(proc)
        raise
    except TimeoutError as e:
        _kill_process_tree(proc)
        reader.join(timeout=3)
        # 超时兜底直接跑确定性核心（core_once 内部锁保证不会与已完成的命令重复执行）
    reader.join(timeout=3)

    text_out = "".join(out_lines).strip()
    clean_base = text_out.split("AGY_ERROR")[0].strip() if "AGY_ERROR" in text_out else text_out
    core_res = _read_json_file(result_file)
    if core_res is None or not core_res.get("done_marker"):
        core_res = core_once()
        reply = f"AGY 未返回有效结果文件，已由系统直接执行完成：{spec['fallback_reply'](core_res)}。"
        return core_res, reply

    if "AGY_ERROR" in text_out or "RESOURCE_EXHAUSTED" in text_out:
        reply = f"AGY 模型额度已达上限（不影响本地任务执行），AGY 已执行完成命令：{spec['fallback_reply'](core_res)}。"
    else:
        clean_tail = " ".join(line.strip() for line in clean_base.splitlines() if line.strip())[-300:]
        reply = clean_tail or spec["fallback_reply"](core_res)
    return core_res, reply


def _run_agent_job(job_id: str, job: dict[str, Any]) -> dict[str, Any]:
    account = get_active_ai_agent(account_id=job["account_id"])
    if not account:
        raise RuntimeError("所选 AI Agent 账号已停用或不存在，请在系统设置中检查")

    r_path = Path(job["result_file"])
    p_path = Path(str(r_path) + ".progress.json")

    def _on_prog(info: dict[str, Any]) -> None:
        patch: dict[str, Any] = {
            "stage": str(info.get("stage") or "执行中"),
            "need_human": bool(info.get("needHuman", False)),
        }
        if isinstance(info.get("qqCount"), int):
            patch["live_qq_count"] = info["qqCount"]
        _update_job(job_id, **patch)

    cancel_event = _get_cancel_event(job_id)
    spec = _build_qq_task_spec(job["source"], job["mpn"], r_path, job.get("filters"), cancel_event, inquiry=job.get("inquiry", ""))
    spec["_cancel_event"] = cancel_event

    core_lock = threading.Lock()
    once_state: dict[str, Any] = {"done": False, "result": None}

    def core_once() -> dict[str, Any]:
        with core_lock:
            if not once_state["done"]:
                once_state["result"] = spec["make_core"](_on_prog)
                once_state["done"] = True
            return once_state["result"]

    provider = str(account.get("provider") or "agy").strip().lower()
    api_key = str(account.get("api_key") or "").strip()
    _update_job(job_id, agent_name=account.get("name") or provider, provider=provider, model=account.get("model") or "")

    try:
        if provider == "agy" and not api_key:
            _update_job(job_id, mode="agy_cli")
            res, reply = _run_via_agy_cli(job_id, account, spec, core_once, r_path, p_path, _on_prog)
        else:
            _update_job(job_id, mode="api_tool")
            res, reply = _run_via_api_agent(account, spec, core_once, _on_prog)
    except _JobCancelled:
        return {
            "status": "cancelled",
            "count": 0,
            "name": "",
            "chrome_opened": False,
            "agent_reply": "",
            "message": "已被新发起的任务替代取消",
        }

    if res.get("status") == "cancelled":
        return {
            "status": "cancelled",
            "count": 0,
            "name": "",
            "chrome_opened": False,
            "agent_reply": "",
            "message": res.get("message") or "已取消",
        }

    core_status = str(res.get("status") or "error")
    if core_status == "done":
        job_status = "done"
    elif core_status in ("partial", "rate_limited", "no_result"):
        job_status = "partial" if res.get("count") else "no_result"
    else:
        job_status = "error"
    return {
        "status": job_status,
        "count": int(res.get("count") or 0),
        "name": res.get("name") or "",
        "chrome_opened": bool(res.get("chrome_opened")),
        "uniqq_saved": bool(res.get("uniqq_saved")),
        "agent_reply": reply[:800],
        "message": res.get("message") or "",
    }


# ==================== 后台任务队列（串行，现货与 QQ 共用避免争抢 ego） ====================

_JOBS: dict[str, dict[str, Any]] = {}
_JOBS_LOCK = threading.Lock()
_CANCEL_EVENTS: dict[str, threading.Event] = {}


def _get_cancel_event(job_id: str) -> threading.Event:
    with _JOBS_LOCK:
        ev = _CANCEL_EVENTS.get(job_id)
        if ev is None:
            ev = threading.Event()
            _CANCEL_EVENTS[job_id] = ev
        return ev
_QUEUE: queue.Queue[str] = queue.Queue()
_WORKER_STARTED = False


def _update_job(job_id: str, **fields: Any) -> None:
    with _JOBS_LOCK:
        job = _JOBS.get(job_id)
        if job is not None:
            job.update(fields)
            job["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _worker_loop() -> None:
    while True:
        job_id = _QUEUE.get()
        try:
            with _JOBS_LOCK:
                job = _JOBS.get(job_id)
            if not job or job.get("status") == "cancelled":
                continue
            _update_job(job_id, status="running", stage="Agent 正在接收任务")
            result = _run_agent_job(job_id, job)
            with _JOBS_LOCK:
                cur = _JOBS.get(job_id)
                if cur and cur.get("status") != "cancelled":
                    cur.update(result)
                    cur["finished_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        except Exception as e:
            with _JOBS_LOCK:
                cur = _JOBS.get(job_id)
                if cur and cur.get("status") != "cancelled":
                    cur.update(status="error", message=str(e)[:300])
        finally:
            _QUEUE.task_done()


def _ensure_worker() -> None:
    global _WORKER_STARTED
    with _JOBS_LOCK:
        if not _WORKER_STARTED:
            _WORKER_STARTED = True
            threading.Thread(target=_worker_loop, daemon=True, name="ai-agent-task-worker").start()


def submit_qq_collect(source: str, mpn: str, account_id: str, filters: Any = None, inquiry: Any = None) -> dict[str, Any]:
    source = str(source or "").strip().lower()
    mpn = str(mpn or "").strip()
    account_id = str(account_id or "").strip()
    inquiry_clean = str(inquiry or "").strip()[:500] or f"你好，{mpn}，这个料有吗？"
    if source not in SOURCE_META:
        return {"success": False, "message": "不支持的采集来源（仅支持 ic 或 hqew）"}
    if not mpn or len(mpn) > 100 or re.search(r"[\r\n\x00]", mpn):
        return {"success": False, "message": "型号不能为空，且长度不能超过 100 字符、不能含换行符"}
    f_norm, f_err = normalize_filters(filters)
    if f_norm is None:
        return {"success": False, "message": f_err}
    if not account_id:
        return {"success": False, "message": "请先选择执行 Agent"}
    acc = get_active_ai_agent(account_id=account_id)
    if not acc:
        return {"success": False, "message": "所选 Agent 账号不存在或未启用，请在系统设置中确认"}

    replaced_ids: list[str] = []
    with _JOBS_LOCK:
        for jid, j in _JOBS.items():
            if (
                j.get("kind", "qq") == "qq"
                and j.get("source") == source
                and j.get("mpn") == mpn
                and j.get("status") in ("queued", "running")
            ):
                ev = _CANCEL_EVENTS.get(jid)
                if ev is not None:
                    ev.set()
                j.update(status="cancelled", stage="已被新任务替代", finished_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
                replaced_ids.append(jid)
        job_id = f"qq{int(time.time())}{random.randint(100, 999)}"
        JOB_DIR.mkdir(parents=True, exist_ok=True)
        _JOBS[job_id] = {
            "job_id": job_id,
            "kind": "qq",
            "source": source,
            "mpn": mpn,
            "account_id": account_id,
            "inquiry": inquiry_clean,
            "filters": f_norm,
            "status": "queued",
            "stage": "排队等待执行",
            "count": 0,
            "live_qq_count": 0,
            "need_human": False,
            "chrome_opened": False,
            "agent_reply": "",
            "message": "",
            "result_file": str(JOB_DIR / f"{job_id}.json"),
            "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }

    _CANCEL_EVENTS[job_id] = threading.Event()
    _ensure_worker()
    _QUEUE.put(job_id)
    return {"success": True, "job_id": job_id, "replaced_job_ids": replaced_ids}


def get_qq_collect_status(job_id: str) -> Optional[dict[str, Any]]:
    jid = str(job_id or "").strip()
    with _JOBS_LOCK:
        job = _JOBS.get(jid)
        if job:
            out = {k: v for k, v in job.items() if k not in ("result_file", "offer_ids") and not k.startswith("_")}
            if out.get("status") in ("queued", "running"):
                out.pop("results", None)
            return out
    # 服务重启后内存任务表为空：回退读取磁盘落盘的最新结果恢复终态卡片
    if not JOB_ID_RE.match(jid):
        return None
    cached = _read_json_file(JOB_DIR / f"{jid}.json")
    if not isinstance(cached, dict):
        return None
    qqs = cached.get("qqs")
    if not isinstance(qqs, list) or not qqs:
        return None
    st = str(cached.get("status") or "done")
    if st not in ("done", "partial"):
        st = "done"
    mpn = str(cached.get("mpn") or (str(cached.get("name") or "").split(" | ")[0]))
    source = str(cached.get("source") or ("hqew" if "华强" in str(cached.get("name") or "") else "ic"))
    return {
        "job_id": jid,
        "kind": "qq",
        "source": source,
        "mpn": mpn,
        "status": st,
        "stage": "已完成（已从本地保存结果恢复）",
        "count": len(qqs),
        "inquiry": str(cached.get("inquiry") or f"你好，{mpn}，这个料有吗？"),
        "live_qq_count": len(qqs),
        "need_human": False,
        "chrome_opened": False,
        "agent_reply": "",
        "message": "结果已从本地保存记录恢复（同一型号仅保留最新一次），可点击下方按钮打开 UniQQ",
        "recovered_from_disk": True,
    }


def _cli_main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="AI 任务核心执行入口（供 AGY 等 Agent 调用）")
    parser.add_argument("--job-file", required=True, help="任务 JSON 文件路径")
    args = parser.parse_args()
    r_file = Path(json.loads(Path(args.job_file).read_text(encoding="utf-8")).get("result_file") or "")
    existing = _read_json_file(r_file) if str(r_file) else None
    if existing and existing.get("done_marker"):
        res = existing
    else:
        cfg = json.loads(Path(args.job_file).read_text(encoding="utf-8"))
        if True:
            res = run_collect_core(cfg["source"], cfg["mpn"], None, cfg.get("result_file"), cfg.get("filters"), inquiry=cfg.get("inquiry", ""))
        if str(r_file):
            r_file.parent.mkdir(parents=True, exist_ok=True)
            r_file.write_text(json.dumps({**res, "done_marker": True}, ensure_ascii=False), encoding="utf-8")
    out = json.dumps(
        {k: res.get(k) for k in ("status", "reason", "count", "total", "applied_count", "fail_count", "chrome_opened", "uniqq_saved", "message")},
        ensure_ascii=False,
    )
    sys.stdout.buffer.write(("QQ_COLLECT_RESULT_JSON:" + out + "\n").encode("utf-8"))


if __name__ == "__main__":
    _cli_main()
