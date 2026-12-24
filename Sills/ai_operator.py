"""AI 系统操作员核心服务：会话管理 + 多引擎流式执行（Gemini CLI / AGY CLI / Kimi / DeepSeek / 通义 / Gemini API）。

特点：
1. 默认引擎为本机 Gemini CLI（挂载 uniultra-erp --role ceo MCP，免 API Key 直接走 Google AI Pro OAuth）；
2. 一键切换 AGY CLI 或 /settings 中已配置的所有主流模型 API（Kimi / DeepSeek / 通义千问 / Gemini API）；
3. API 模型通过 Function Calling 自动调用 Sills/ai_operator_tools.py 中的 ERP 工具，实现真正能干活；
4. 所有对话持久化到 config/operator_sessions.json（已加入 .gitignore），支持随时中止运行中的任务。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Generator, Optional

from Sills.ai_agent_config import (
    CONFIG_FILE as AI_AGENTS_CONFIG_FILE,
    PROVIDER_CATALOG,
    resolve_model_temperature,
)
from Sills.ai_operator_tools import execute_erp_tool, get_openai_tools_schema

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SESSIONS_FILE = PROJECT_ROOT / "config" / "operator_sessions.json"

_FILE_LOCK = threading.Lock()
_ACTIVE_PROCS_LOCK = threading.Lock()
_ACTIVE_PROCS: dict[str, Any] = {}  # session_id -> subprocess.Popen or threading.Event(stop)

OPERATOR_SYSTEM_PROMPT = (
    "你是 UniUltraOpenPlatForm 电子元器件贸易 ERP 的「AI 系统操作员（--role ceo）」，直接服务于董事长。\n"
    "工作原则：\n"
    "1. 接到指令后，优先调用 ERP 工具（MCP 或 Function Calling）查询真实数据，严禁编造任何客户、型号、价格、订单或金额。\n"
    "2. 回答简洁专业、结构清晰（多条数据尽量用 Markdown 表格呈现），用中文回复。\n"
    "3. 权限边界（--role ceo）：允许只读查询、创建邮件草稿、创建待办、创建或呈批审批工单；"
    "严禁直接对外发送真实邮件、严禁删除业务数据、严禁代替董事长批准工单。如董事长要求执行高危操作，请先清晰列出待确认参数并提示其确认或前往审批台拍板。\n"
)


def _now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _load_sessions_unlocked() -> list[dict[str, Any]]:
    if not SESSIONS_FILE.exists():
        return []
    try:
        data = json.loads(SESSIONS_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _save_sessions_unlocked(sessions: list[dict[str, Any]]) -> None:
    SESSIONS_FILE.parent.mkdir(parents=True, exist_ok=True)
    SESSIONS_FILE.write_text(json.dumps(sessions, ensure_ascii=False, indent=2), encoding="utf-8")


def list_operator_sessions() -> list[dict[str, Any]]:
    with _FILE_LOCK:
        sessions = _load_sessions_unlocked()
    sessions.sort(key=lambda s: s.get("updated_at") or "", reverse=True)
    return [
        {
            "id": s["id"],
            "title": s.get("title") or "新对话",
            "engine_key": s.get("engine_key") or "gemini_cli",
            "mode": s.get("mode") or "safe",
            "message_count": len(s.get("messages") or []),
            "updated_at": s.get("updated_at") or "",
        }
        for s in sessions
    ]


def get_operator_session(session_id: str) -> Optional[dict[str, Any]]:
    with _FILE_LOCK:
        for s in _load_sessions_unlocked():
            if s.get("id") == session_id:
                return dict(s)
    return None


def create_operator_session(title: str = "新对话", engine_key: str = "gemini_cli", mode: str = "safe") -> dict[str, Any]:
    now = _now_str()
    session = {
        "id": f"op_{uuid.uuid4().hex[:12]}",
        "title": (title or "新对话").strip()[:60],
        "engine_key": engine_key or "gemini_cli",
        "mode": mode or "safe",
        "cli_session_ids": {},
        "messages": [],
        "created_at": now,
        "updated_at": now,
    }
    with _FILE_LOCK:
        sessions = _load_sessions_unlocked()
        sessions.insert(0, session)
        _save_sessions_unlocked(sessions[:100])
    return session


def delete_operator_session(session_id: str) -> bool:
    stop_operator_chat(session_id)
    with _FILE_LOCK:
        sessions = _load_sessions_unlocked()
        next_list = [s for s in sessions if s.get("id") != session_id]
        if len(next_list) == len(sessions):
            return False
        _save_sessions_unlocked(next_list)
        return True


def _append_messages(
    session_id: str,
    user_text: str,
    assistant_text: str,
    tool_events: list[dict[str, Any]],
    engine_key: str,
    mode: str,
    cli_sid_update: Optional[tuple[str, str]] = None,
) -> None:
    now = _now_str()
    with _FILE_LOCK:
        sessions = _load_sessions_unlocked()
        for s in sessions:
            if s.get("id") == session_id:
                msgs = s.setdefault("messages", [])
                msgs.append({"role": "user", "content": user_text, "ts": now})
                msgs.append({
                    "role": "assistant",
                    "content": assistant_text,
                    "tools": tool_events,
                    "engine_key": engine_key,
                    "ts": now,
                })
                if (not s.get("title") or s.get("title") == "新对话") and user_text.strip():
                    s["title"] = user_text.strip().splitlines()[0][:28]
                s["engine_key"] = engine_key
                s["mode"] = mode
                s["updated_at"] = now
                if cli_sid_update:
                    s.setdefault("cli_session_ids", {})[cli_sid_update[0]] = cli_sid_update[1]
                break
        _save_sessions_unlocked(sessions)


def _load_raw_saved_agents() -> list[dict[str, Any]]:
    """读取 /settings 中已保存的原始账号列表（仅后端内部使用，绝不把 api_key 返回给前端）。"""
    if not AI_AGENTS_CONFIG_FILE.exists():
        return []
    try:
        data = json.loads(AI_AGENTS_CONFIG_FILE.read_text(encoding="utf-8"))
        accounts = data.get("accounts") if isinstance(data, dict) else []
        return accounts if isinstance(accounts, list) else []
    except Exception:
        return []


def _find_gemini_bin() -> Optional[str]:
    """查找本机 gemini CLI（优先 PATH，兜底扫描 Windows npm 全局目录）。"""
    found = shutil.which("gemini")
    if found:
        return found
    appdata = os.environ.get("APPDATA")
    candidates = []
    if appdata:
        candidates.append(Path(appdata) / "npm" / "gemini.cmd")
        candidates.append(Path(appdata) / "npm" / "gemini.exe")
    candidates.append(Path.home() / "AppData" / "Roaming" / "npm" / "gemini.cmd")
    for p in candidates:
        if p.is_file():
            return str(p)
    return None


def list_operator_engines() -> dict[str, Any]:
    """返回所有可选执行引擎（Gemini CLI 默认 + AGY CLI + /settings 中的 Kimi/DeepSeek/通义/Gemini API）。"""
    gemini_bin = _find_gemini_bin()
    agy_bin = shutil.which("agy")

    # 检查 Gemini CLI 的 MCP 挂载状态
    gemini_mcp_ready = False
    gemini_settings = Path.home() / ".gemini" / "settings.json"
    if gemini_settings.exists():
        try:
            cfg = json.loads(gemini_settings.read_text(encoding="utf-8"))
            gemini_mcp_ready = "uniultra-erp" in (cfg.get("mcpServers") or {})
        except Exception:
            pass

    engines: list[dict[str, Any]] = [
        {
            "key": "gemini_cli",
            "label": "Gemini CLI（默认 · 本地 MCP）",
            "provider": "gemini_cli",
            "available": bool(gemini_bin),
            "mcp_ready": gemini_mcp_ready,
            "badge": "CLI + MCP",
        },
        {
            "key": "agy_cli",
            "label": "AGY CLI（Antigravity · 本地 MCP）",
            "provider": "agy_cli",
            "available": bool(agy_bin),
            "mcp_ready": bool(agy_bin),
            "badge": "CLI + MCP",
        },
    ]

    # 从 /settings 读取已启用的 Kimi / DeepSeek / 通义 / Gemini API 等账号
    for acc in _load_raw_saved_agents():
        if not acc.get("enabled", True):
            continue
        provider = str(acc.get("provider") or "").lower()
        api_key = str(acc.get("api_key") or "").strip()
        if not api_key:
            continue
        pmeta = PROVIDER_CATALOG.get(provider, {})
        engines.append({
            "key": f"agent:{acc['id']}",
            "label": f"{acc.get('name') or pmeta.get('label', provider)}（{acc.get('model') or pmeta.get('default_model', '')}）",
            "provider": provider,
            "model": acc.get("model") or pmeta.get("default_model", ""),
            "available": True,
            "mcp_ready": True,
            "badge": f"{pmeta.get('short_label', provider)} · 工具模式",
        })

    return {
        "default_engine": "gemini_cli" if gemini_bin else ("agy_cli" if agy_bin else (engines[2]["key"] if len(engines) > 2 else "gemini_cli")),
        "engines": engines,
        "gemini_cli_available": bool(gemini_bin),
        "agy_cli_available": bool(agy_bin),
        "gemini_mcp_ready": gemini_mcp_ready,
    }


def _find_saved_agent_by_key(engine_key: str) -> Optional[dict[str, Any]]:
    if not engine_key.startswith("agent:"):
        return None
    target_id = engine_key.split(":", 1)[1]
    for acc in _load_raw_saved_agents():
        if acc.get("id") == target_id:
            return acc
    return None


def stop_operator_chat(session_id: str) -> bool:
    """中止指定会话正在运行的后台 CLI 进程或 API 循环。"""
    with _ACTIVE_PROCS_LOCK:
        handle = _ACTIVE_PROCS.pop(session_id, None)
    if handle is None:
        return False
    if isinstance(handle, threading.Event):
        handle.set()
        return True
    try:
        handle.terminate()
        return True
    except Exception:
        return False


def _stream_gemini_cli(
    session: dict[str, Any],
    user_text: str,
    mode: str,
) -> Generator[dict[str, Any], None, None]:
    gemini_bin = _find_gemini_bin()
    if not gemini_bin:
        yield {"type": "error", "message": "本机未找到 gemini CLI 命令，请确认已安装 @google/gemini-cli。"}
        return

    session_id = session["id"]
    prev_cli_sid = (session.get("cli_session_ids") or {}).get("gemini_cli")

    # 首次会话带上角色边界提示，后续续轮直接传用户指令
    if prev_cli_sid:
        prompt = user_text
    else:
        mode_note = "【当前为只读模式：禁止任何写操作，仅允许查询汇报】\n" if mode == "readonly" else ""
        prompt = f"{OPERATOR_SYSTEM_PROMPT}{mode_note}\n董事长指令：{user_text}"

    approval_mode = "plan" if mode == "readonly" else "yolo"
    cmd = [
        gemini_bin,
        "-o", "stream-json",
        "--approval-mode", approval_mode,
        "--allowed-mcp-server-names", "uniultra-erp",
        "--skip-trust",
        "-p", prompt,
    ]
    if prev_cli_sid:
        cmd.extend(["--resume", prev_cli_sid])

    t0 = time.time()
    proc = subprocess.Popen(
        cmd,
        cwd=str(PROJECT_ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
    )
    with _ACTIVE_PROCS_LOCK:
        _ACTIVE_PROCS[session_id] = proc

    full_text_parts: list[str] = []
    tool_events: list[dict[str, Any]] = []
    captured_cli_sid = prev_cli_sid

    try:
        assert proc.stdout is not None
        for raw_line in proc.stdout:
            line = raw_line.strip()
            if not line:
                continue
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue

            ev_type = str(ev.get("type") or "").lower()
            if ev_type == "init" and ev.get("session_id"):
                captured_cli_sid = str(ev["session_id"])
            elif ev_type == "message" and ev.get("role") == "assistant":
                chunk = str(ev.get("content") or "")
                if chunk:
                    full_text_parts.append(chunk)
                    yield {"type": "delta", "content": chunk}
            elif ev_type == "tool_use":
                t_name = str(ev.get("tool_name") or ev.get("name") or "tool")
                t_args = ev.get("parameters") or ev.get("args") or {}
                item = {"name": t_name, "args": t_args, "status": "running"}
                tool_events.append(item)
                yield {"type": "tool_call", "name": t_name, "args": t_args}
            elif ev_type == "tool_result":
                t_status = str(ev.get("status") or "success")
                out_preview = str(ev.get("output") or "")[:300]
                if tool_events:
                    tool_events[-1]["status"] = t_status
                    tool_events[-1]["output"] = out_preview
                yield {"type": "tool_result", "status": t_status, "output": out_preview}
            elif ev_type == "error":
                err_msg = str(ev.get("message") or ev.get("error") or "Gemini CLI 返回错误")
                yield {"type": "error", "message": err_msg}

        proc.wait(timeout=30)
        stderr_txt = (proc.stderr.read() if proc.stderr else "").strip()
        final_text = "".join(full_text_parts).strip()

        if not final_text and proc.returncode != 0:
            yield {"type": "error", "message": f"Gemini CLI 执行失败（rc={proc.returncode}）：{stderr_txt[:300] or '请检查是否已在终端运行 gemini 完成 Google 登录'}"}
            return

        if not final_text:
            final_text = "已完成执行（无文本输出）。"

        _append_messages(
            session_id=session_id,
            user_text=user_text,
            assistant_text=final_text,
            tool_events=tool_events,
            engine_key="gemini_cli",
            mode=mode,
            cli_sid_update=("gemini_cli", captured_cli_sid) if captured_cli_sid else None,
        )
        yield {"type": "done", "elapsed_s": round(time.time() - t0, 1), "engine": "gemini_cli"}
    finally:
        with _ACTIVE_PROCS_LOCK:
            if _ACTIVE_PROCS.get(session_id) is proc:
                _ACTIVE_PROCS.pop(session_id, None)
        if proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass


def _stream_agy_cli(
    session: dict[str, Any],
    user_text: str,
    mode: str,
) -> Generator[dict[str, Any], None, None]:
    agy_bin = shutil.which("agy")
    if not agy_bin:
        yield {"type": "error", "message": "本机未找到 agy CLI 命令。"}
        return

    session_id = session["id"]
    prev_conv_id = (session.get("cli_session_ids") or {}).get("agy_cli")

    if prev_conv_id:
        prompt = user_text
    else:
        mode_note = "【当前为只读模式：禁止任何写操作，仅允许查询汇报】\n" if mode == "readonly" else ""
        prompt = f"{OPERATOR_SYSTEM_PROMPT}{mode_note}\n请优先通过 uniultra-erp MCP 工具完成以下董事长指令：\n{user_text}"

    cmd = [
        agy_bin,
        "--dangerously-skip-permissions",
        "--output-format", "stream-json",
        "--print-timeout", "240s",
        "-p", prompt,
    ]
    if prev_conv_id:
        cmd.extend(["--conversation", prev_conv_id])

    t0 = time.time()
    proc = subprocess.Popen(
        cmd,
        cwd=str(PROJECT_ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
    )
    with _ACTIVE_PROCS_LOCK:
        _ACTIVE_PROCS[session_id] = proc

    full_text_parts: list[str] = []
    tool_events: list[dict[str, Any]] = []
    captured_conv_id = prev_conv_id

    try:
        assert proc.stdout is not None
        for raw_line in proc.stdout:
            line = raw_line.strip()
            if not line:
                continue
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                # 若返回纯文本行也透传
                full_text_parts.append(line + "\n")
                yield {"type": "delta", "content": line + "\n"}
                continue

            if ev.get("conversation_id") or ev.get("session_id"):
                captured_conv_id = str(ev.get("conversation_id") or ev.get("session_id"))

            # AGY CLI stream-json 使用 "event" 字段（init / step_update / result / error）
            ev_name = str(ev.get("event") or ev.get("type") or "").lower()

            if ev_name == "step_update":
                su = ev.get("step_update") if isinstance(ev.get("step_update"), dict) else {}
                if su.get("conversation_id"):
                    captured_conv_id = str(su["conversation_id"])
                step_type = str(su.get("step_type") or "").lower()
                state = str(su.get("state") or "").upper()
                delta_txt = su.get("text_delta") or su.get("delta") or ""
                if isinstance(delta_txt, str) and delta_txt:
                    full_text_parts.append(delta_txt)
                    yield {"type": "delta", "content": delta_txt}
                elif step_type and step_type not in ("user_input", "agent_response", "thinking"):
                    # 识别工具调用步骤（如 call_mcp_tool / tool_call 等）
                    t_name = str(su.get("tool_name") or su.get("name") or step_type)
                    t_args = su.get("tool_args") or su.get("arguments") or su.get("input") or {}
                    if state in ("RUNNING", "STARTED", "IN_PROGRESS", ""):
                        tool_events.append({"name": t_name, "args": t_args, "status": "running"})
                        yield {"type": "tool_call", "name": t_name, "args": t_args}
                    elif state in ("DONE", "COMPLETED", "SUCCESS", "ERROR", "FAILED"):
                        t_st = "error" if state in ("ERROR", "FAILED") else "success"
                        if tool_events:
                            tool_events[-1]["status"] = t_st
                        yield {"type": "tool_result", "status": t_st, "output": str(su.get("output") or "")[:300]}
            elif ev_name == "result":
                res_obj = ev.get("result")
                if isinstance(res_obj, dict):
                    if res_obj.get("conversation_id"):
                        captured_conv_id = str(res_obj["conversation_id"])
                    res_txt = str(res_obj.get("response") or res_obj.get("text") or "")
                else:
                    res_txt = str(res_obj or "")
                if res_txt and not "".join(full_text_parts).strip():
                    full_text_parts.append(res_txt)
                    yield {"type": "delta", "content": res_txt}
            elif ev_name == "error":
                err_obj = ev.get("error")
                err_msg = str(err_obj.get("message") if isinstance(err_obj, dict) else (err_obj or ev.get("message") or "AGY CLI 返回错误"))
                yield {"type": "error", "message": err_msg}
            elif ev_name in ("assistant", "message", "content_block_delta", "text"):
                chunk = (
                    ev.get("delta")
                    or ev.get("text")
                    or (ev.get("content") if isinstance(ev.get("content"), str) else "")
                )
                if chunk:
                    full_text_parts.append(chunk)
                    yield {"type": "delta", "content": chunk}
            elif ev_name in ("tool_use", "tool_call"):
                t_name = str(ev.get("tool_name") or ev.get("name") or "mcp_tool")
                t_args = ev.get("input") or ev.get("parameters") or ev.get("args") or {}
                tool_events.append({"name": t_name, "args": t_args, "status": "running"})
                yield {"type": "tool_call", "name": t_name, "args": t_args}
            elif ev_name == "tool_result":
                out_preview = str(ev.get("output") or ev.get("content") or "")[:300]
                if tool_events:
                    tool_events[-1]["status"] = "success"
                    tool_events[-1]["output"] = out_preview
                yield {"type": "tool_result", "status": "success", "output": out_preview}

        proc.wait(timeout=30)
        stderr_txt = (proc.stderr.read() if proc.stderr else "").strip()
        final_text = "".join(full_text_parts).strip()

        if not final_text and proc.returncode != 0:
            yield {"type": "error", "message": f"AGY CLI 执行失败（rc={proc.returncode}）：{stderr_txt[:300]}"}
            return

        if not final_text:
            final_text = "已完成执行（无文本输出）。"

        _append_messages(
            session_id=session_id,
            user_text=user_text,
            assistant_text=final_text,
            tool_events=tool_events,
            engine_key="agy_cli",
            mode=mode,
            cli_sid_update=("agy_cli", captured_conv_id) if captured_conv_id else None,
        )
        yield {"type": "done", "elapsed_s": round(time.time() - t0, 1), "engine": "agy_cli"}
    finally:
        with _ACTIVE_PROCS_LOCK:
            if _ACTIVE_PROCS.get(session_id) is proc:
                _ACTIVE_PROCS.pop(session_id, None)
        if proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass


def _stream_openai_compat_agent(
    session: dict[str, Any],
    user_text: str,
    engine_key: str,
    mode: str,
) -> Generator[dict[str, Any], None, None]:
    """Kimi / DeepSeek / 通义千问 / Gemini API 通过 OpenAI Function Calling 工具循环操作 ERP。"""
    acc = _find_saved_agent_by_key(engine_key)
    if not acc:
        yield {"type": "error", "message": "未找到对应的 AI 账号配置，请到「系统设置」检查。"}
        return

    provider = str(acc.get("provider") or "").lower()
    pmeta = PROVIDER_CATALOG.get(provider, {})
    api_key = str(acc.get("api_key") or "").strip()
    base_url = str(acc.get("base_url") or pmeta.get("default_base_url") or "").strip().rstrip("/")
    model = str(acc.get("model") or pmeta.get("default_model") or "").strip()
    if not api_key or not base_url:
        yield {"type": "error", "message": f"账号「{acc.get('name')}」缺少 API Key 或 Base URL。"}
        return

    endpoint = base_url if base_url.endswith("/chat/completions") else f"{base_url}/chat/completions"
    session_id = session["id"]
    stop_event = threading.Event()
    with _ACTIVE_PROCS_LOCK:
        _ACTIVE_PROCS[session_id] = stop_event

    t0 = time.time()
    tools_schema = get_openai_tools_schema(mode=mode)
    mode_note = "\n【当前为只读模式：禁止调用任何写操作】" if mode == "readonly" else ""

    # 拼装最近 10 轮历史消息保持上下文
    chat_messages: list[dict[str, Any]] = [
        {"role": "system", "content": OPERATOR_SYSTEM_PROMPT + mode_note}
    ]
    for m in (session.get("messages") or [])[-12:]:
        if m.get("role") in ("user", "assistant") and m.get("content"):
            chat_messages.append({"role": m["role"], "content": str(m["content"])[:4000]})
    chat_messages.append({"role": "user", "content": user_text})

    tool_events: list[dict[str, Any]] = []
    final_text = ""

    try:
        # 最多允许 6 轮工具调用闭环
        for _step in range(6):
            if stop_event.is_set():
                yield {"type": "error", "message": "已中止当前任务。"}
                return

            req_body: dict[str, Any] = {
                "model": model,
                "messages": chat_messages,
                "tools": tools_schema,
                "tool_choice": "auto",
                "max_tokens": 4096 if provider == "kimi_code" else 2048,
            }
            eff_temp = resolve_model_temperature(provider, model, 0.2)
            if eff_temp is not None:
                req_body["temperature"] = eff_temp

            def _do_post(body_obj: dict[str, Any]) -> dict[str, Any]:
                req = urllib.request.Request(
                    endpoint,
                    data=json.dumps(body_obj).encode("utf-8"),
                    headers={
                        "Content-Type": "application/json",
                        "Authorization": f"Bearer {api_key}",
                    },
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=90) as resp:
                    return json.loads(resp.read().decode("utf-8", errors="replace"))

            try:
                resp_data = _do_post(req_body)
            except urllib.error.HTTPError as he:
                err_body = he.read().decode("utf-8", errors="replace")[:300]
                if he.code == 400 and "temperature" in err_body.lower():
                    retry_body = dict(req_body)
                    if "only 1 is allowed" in err_body.lower():
                        retry_body["temperature"] = 1
                    else:
                        retry_body.pop("temperature", None)
                    try:
                        resp_data = _do_post(retry_body)
                    except urllib.error.HTTPError as he2:
                        err2 = he2.read().decode("utf-8", errors="replace")[:300]
                        yield {"type": "error", "message": f"模型 API 请求失败（HTTP {he2.code}）：{err2}"}
                        return
                    except Exception as e2:
                        yield {"type": "error", "message": f"模型 API 连接异常：{e2}"}
                        return
                else:
                    yield {"type": "error", "message": f"模型 API 请求失败（HTTP {he.code}）：{err_body}"}
                    return
            except Exception as e:
                yield {"type": "error", "message": f"模型 API 连接异常：{e}"}
                return

            choices = resp_data.get("choices") or []
            if not choices:
                yield {"type": "error", "message": "模型未返回有效结果。"}
                return

            msg = choices[0].get("message") or {}
            tool_calls = msg.get("tool_calls") or []
            content = str(msg.get("content") or "")

            if tool_calls:
                assistant_msg: dict[str, Any] = {
                    "role": "assistant",
                    "content": content or None,
                    "tool_calls": tool_calls,
                }
                if msg.get("reasoning_content") is not None:
                    assistant_msg["reasoning_content"] = msg.get("reasoning_content")
                chat_messages.append(assistant_msg)
                for tc in tool_calls:
                    if stop_event.is_set():
                        yield {"type": "error", "message": "已中止当前任务。"}
                        return
                    fn = tc.get("function") or {}
                    t_name = str(fn.get("name") or "")
                    raw_args = fn.get("arguments") or "{}"
                    try:
                        parsed_args = json.loads(raw_args) if isinstance(raw_args, str) else (raw_args or {})
                    except Exception:
                        parsed_args = {}
                    tool_events.append({"name": t_name, "args": parsed_args, "status": "running"})
                    yield {"type": "tool_call", "name": t_name, "args": parsed_args}

                    t_out = execute_erp_tool(t_name, parsed_args, mode=mode)
                    tool_events[-1]["status"] = "success"
                    tool_events[-1]["output"] = t_out[:300]
                    yield {"type": "tool_result", "status": "success", "output": t_out[:300]}

                    chat_messages.append({
                        "role": "tool",
                        "tool_call_id": tc.get("id") or f"call_{uuid.uuid4().hex[:8]}",
                        "name": t_name,
                        "content": t_out[:8000],
                    })
                continue

            final_text = content.strip() or "已完成处理。"
            yield {"type": "delta", "content": final_text}
            break

        if not final_text:
            final_text = "已达到最大工具调用轮次，请细化指令后继续。"
            yield {"type": "delta", "content": final_text}

        _append_messages(
            session_id=session_id,
            user_text=user_text,
            assistant_text=final_text,
            tool_events=tool_events,
            engine_key=engine_key,
            mode=mode,
        )
        yield {"type": "done", "elapsed_s": round(time.time() - t0, 1), "engine": engine_key}
    finally:
        with _ACTIVE_PROCS_LOCK:
            if _ACTIVE_PROCS.get(session_id) is stop_event:
                _ACTIVE_PROCS.pop(session_id, None)


def stream_operator_chat(
    session_id: str,
    user_text: str,
    engine_key: str = "gemini_cli",
    mode: str = "safe",
) -> Generator[dict[str, Any], None, None]:
    """统一流式入口：按 engine_key 自动路由到 Gemini CLI / AGY CLI / Kimi / DeepSeek / 通义 / Gemini API。"""
    clean_text = (user_text or "").strip()
    if not clean_text:
        yield {"type": "error", "message": "请输入指令内容。"}
        return

    session = get_operator_session(session_id)
    if not session:
        session = create_operator_session(engine_key=engine_key, mode=mode)

    yield {"type": "meta", "session_id": session["id"], "engine_key": engine_key, "mode": mode}

    if engine_key == "gemini_cli":
        yield from _stream_gemini_cli(session, clean_text, mode)
    elif engine_key == "agy_cli":
        yield from _stream_agy_cli(session, clean_text, mode)
    elif engine_key.startswith("agent:"):
        yield from _stream_openai_compat_agent(session, clean_text, engine_key, mode)
    else:
        yield {"type": "error", "message": f"不支持的引擎标识: {engine_key}"}
