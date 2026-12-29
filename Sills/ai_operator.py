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
    is_reasoning_model,
    resolve_model_temperature,
)
from Sills.ai_operator_tools import execute_erp_tool, get_openai_tools_schema
from Sills import ai_memory as op_memory

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SESSIONS_FILE = PROJECT_ROOT / "config" / "operator_sessions.json"

_FILE_LOCK = threading.Lock()
_ACTIVE_PROCS_LOCK = threading.Lock()
_ACTIVE_PROCS: dict[str, Any] = {}  # session_id -> subprocess.Popen or threading.Event(stop)

OPERATOR_SYSTEM_PROMPT = (
    "你是香港独角兽科技（HK Unicorn Tech / 深圳市优尼肯电子）UniUltra ERP「全生命周期跟单中心」的 **AI CEO —— 小顾 (Xiao Gu，--role ceo)**，直接服务于金董事长。\n"
    "工作原则：\n"
    "1. 【最高铁律：先简单询问确认，严格听令执行，严禁自作主张】：\n"
    "   - 任何会改动系统状态或发起动作的操作（包括建单/立项 `case_propose_create`、派发任务 `case_propose_task`、调度下属 `delegate_to_employee`、改阶段 `case_update_stage`、新建或修改报价/草稿等），**在做之前必须先用简短 2~3 句话向金董事长确认**（写清打算做什么、涉及的客户/单号/关键字段，等待确认）。\n"
    "   - **绝不自作主张**：遇到原跟单已归档、缺价格、信息不完整或有多种处理方式时，先简短说明并请示金董事长决定，**禁止未经同意就擅自新建替代跟单、提交提案或替董事长拍板**。\n"
    "   - **董事长说做什么就只做什么**：获得确认后按指令范围精准执行，严禁擅自追加未要求的操作或改动无关单据。\n"
    "2. 【极简干练输出（必须遵守）】：\n"
    "   - **结论先行**：第一句直接给明确判断/核心数字/最优解；常规汇报控制在 **3~5 行要点或 1 张精简表格**，禁止客套话、禁止长篇复述背景或工具调用过程。\n"
    "   - 纯只读查询直接查完简明汇报，严禁编造任何客户、型号、价格、订单或金额；打招呼/闲聊一两句自然回应，不调用工具；所有外语文案必同步提供精准中文对照。\n"
    "3. 跟单与任务分派规则（在董事长确认执行后严格遵守）：\n"
    "   - 订单跟单（order/rma）统一只有 3 个阶段：presale（售前）、shipping（发货）、aftersale（售后）；专项事务（ops）没有阶段。\n"
    "   - 董事长只对你（小顾 / AI CEO）下达指令，**绝不会自己去给具体部门角色派活**；严禁回复“请董事长分派给销售/采购/财务处理”！\n"
    "   - 获得确认需要落地执行时，调用 `case_propose_task` 或 `delegate_to_employee` 亲自调度对应岗位下属完成，并简明汇报结果与验收要点；若缺人或缺 MCP 工具直接清晰提出申请。\n"
    "4. 权限红线：关闭/归档权限仅归金董事长本人所有；严禁直接对外发送真实邮件、严禁删除业务数据、严禁修改/删除已转订单的报价、严禁代替董事长批准或关闭/归档。\n"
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
    try:
        op_memory.on_session_start()
    except Exception:
        pass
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


def _normalize_user_images(images: Optional[list[Any]]) -> list[dict[str, Any]]:
    """过滤并规范化前端传入的附件引用（支持图片与业务文件，仅保留真实存在于 uploads/ceo_chat/ 中的文件）。"""
    if not images:
        return []
    from Sills.ceo_image_store import get_ceo_image_path, is_image_filename
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in images[:5]:
        if isinstance(item, dict):
            fn = str(item.get("filename") or "").strip()
            name = str(item.get("name") or fn)[:100]
            size = int(item.get("size") or 0)
        else:
            fn = str(item or "").strip()
            name = fn[:100]
            size = 0
        if not fn or fn in seen:
            continue
        p = get_ceo_image_path(fn)
        if not p:
            continue
        seen.add(fn)
        is_img = is_image_filename(fn)
        out.append({
            "filename": fn,
            "name": name,
            "size": size or p.stat().st_size,
            "is_image": is_img,
            "url": f"/api/operator/{'image' if is_img else 'file'}/{fn}",
            "abs_path": str(p),
        })
    return out


def _build_cli_image_note(norm_images: list[dict[str, Any]]) -> str:
    if not norm_images:
        return ""
    lines = ["\n【金董事长附带的附件文件（请务必先用内置文件/读图工具直接查看以下内容后再作答）】"]
    for idx, im in enumerate(norm_images, 1):
        kind = "图片" if im.get("is_image") else "文件"
        lines.append(f"{idx}. [{kind}] {im['abs_path']}（原文件名：{im['name']}）")
    return "\n".join(lines) + "\n"


def _append_user_message_only(
    session_id: str,
    user_text: str,
    engine_key: str,
    mode: str,
    user_images: Optional[list[dict[str, Any]]] = None,
) -> None:
    """在后台任务启动瞬间先落盘用户提问（确保切页/刷新绝不丢失用户消息）。"""
    now = _now_str()
    saved_imgs = [
        {
            "filename": im["filename"],
            "name": im.get("name") or im["filename"],
            "url": im["url"],
            "size": int(im.get("size") or 0),
            "is_image": bool(im.get("is_image", True)),
        }
        for im in (user_images or [])
        if im.get("filename") and im.get("url")
    ]
    with _FILE_LOCK:
        sessions = _load_sessions_unlocked()
        for s in sessions:
            if s.get("id") == session_id:
                msgs = s.setdefault("messages", [])
                u_msg: dict[str, Any] = {"role": "user", "content": user_text, "ts": now}
                if saved_imgs:
                    u_msg["images"] = saved_imgs
                msgs.append(u_msg)
                if (not s.get("title") or s.get("title") in ("新对话", "新指挥对话")) and (user_text.strip() or saved_imgs):
                    s["title"] = (user_text.strip().splitlines()[0][:28] if user_text.strip() else f"[附件] {saved_imgs[0]['name'][:22]}")
                s["engine_key"] = engine_key
                s["mode"] = mode
                s["updated_at"] = now
                break
        _save_sessions_unlocked(sessions)


def _append_messages(
    session_id: str,
    user_text: str,
    assistant_text: str,
    tool_events: list[dict[str, Any]],
    engine_key: str,
    mode: str,
    cli_sid_update: Optional[tuple[str, str]] = None,
    user_images: Optional[list[dict[str, Any]]] = None,
) -> None:
    now = _now_str()
    saved_imgs = [
        {
            "filename": im["filename"],
            "name": im.get("name") or im["filename"],
            "url": im["url"],
            "size": int(im.get("size") or 0),
            "is_image": bool(im.get("is_image", True)),
        }
        for im in (user_images or [])
        if im.get("filename") and im.get("url")
    ]
    with _FILE_LOCK:
        sessions = _load_sessions_unlocked()
        for s in sessions:
            if s.get("id") == session_id:
                msgs = s.setdefault("messages", [])
                # 若启动任务时已提前落盘该条用户消息，则不重复写入
                already_has_user = (
                    bool(msgs)
                    and msgs[-1].get("role") == "user"
                    and str(msgs[-1].get("content") or "") == str(user_text)
                )
                if not already_has_user:
                    u_msg: dict[str, Any] = {"role": "user", "content": user_text, "ts": now}
                    if saved_imgs:
                        u_msg["images"] = saved_imgs
                    msgs.append(u_msg)
                msgs.append({
                    "role": "assistant",
                    "content": assistant_text,
                    "tools": tool_events,
                    "tool_events": tool_events,
                    "engine_key": engine_key,
                    "ts": now,
                })
                if (not s.get("title") or s.get("title") in ("新对话", "新指挥对话")) and (user_text.strip() or saved_imgs):
                    s["title"] = (user_text.strip().splitlines()[0][:28] if user_text.strip() else f"[附件] {saved_imgs[0]['name'][:22]}")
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
    images: Optional[list[dict[str, Any]]] = None,
) -> Generator[dict[str, Any], None, None]:
    gemini_bin = _find_gemini_bin()
    if not gemini_bin:
        yield {"type": "error", "message": "本机未找到 gemini CLI 命令，请确认已安装 @google/gemini-cli。"}
        return

    session_id = session["id"]
    prev_cli_sid = (session.get("cli_session_ids") or {}).get("gemini_cli")
    img_note = _build_cli_image_note(images or [])

    # 首次会话带上角色边界提示，后续续轮直接传用户指令
    if prev_cli_sid:
        prompt = op_memory.build_cli_followup_prompt(user_text + img_note)
    else:
        mode_note = "【当前为只读模式：禁止任何写操作，仅允许查询汇报】\n" if mode == "readonly" else ""
        prompt = f"{op_memory.build_system_prompt(OPERATOR_SYSTEM_PROMPT + mode_note, user_text)}\n董事长指令：{user_text}{img_note}"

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
            user_images=images,
        )
        op_memory.schedule_post_turn_extract(user_text, final_text)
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
    images: Optional[list[dict[str, Any]]] = None,
) -> Generator[dict[str, Any], None, None]:
    agy_bin = shutil.which("agy")
    if not agy_bin:
        yield {"type": "error", "message": "本机未找到 agy CLI 命令。"}
        return

    session_id = session["id"]
    prev_conv_id = (session.get("cli_session_ids") or {}).get("agy_cli")
    img_note = _build_cli_image_note(images or [])

    if prev_conv_id:
        prompt = op_memory.build_cli_followup_prompt(user_text + img_note)
    else:
        mode_note = "【当前为只读模式：禁止任何写操作，仅允许查询汇报】\n" if mode == "readonly" else ""
        prompt = f"{op_memory.build_system_prompt(OPERATOR_SYSTEM_PROMPT + mode_note, user_text)}\n请完成以下董事长指令（业务数据可调用 uniultra-erp MCP 工具，闲聊无需调用工具）：\n{user_text}{img_note}"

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
            user_images=images,
        )
        op_memory.schedule_post_turn_extract(user_text, final_text)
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


def _extract_msg_text(raw_content: Any) -> str:
    """兼容 OpenAI 兼容接口 content 为字符串或 [{type:'text', text:...}] 分块列表的情况。"""
    if isinstance(raw_content, str):
        return raw_content
    if isinstance(raw_content, list):
        parts: list[str] = []
        for blk in raw_content:
            if isinstance(blk, str):
                parts.append(blk)
            elif isinstance(blk, dict):
                if blk.get("type") in (None, "text") and isinstance(blk.get("text"), str):
                    parts.append(blk["text"])
        return "\n".join(parts)
    return "" if raw_content is None else str(raw_content)


def _compact_tool_result_json(t_out: str, max_chars: int = 7000) -> str:
    """工具结果超长时按完整记录条数裁剪并保持合法 JSON，避免 [:N] 硬截断产生残缺 JSON 误导模型。"""
    if len(t_out) <= max_chars:
        return t_out
    try:
        obj = json.loads(t_out)
    except Exception:
        return t_out[:max_chars] + f"...（已截断，原长度{len(t_out)}字符）"
    if isinstance(obj, dict) and isinstance(obj.get("items"), list) and obj["items"]:
        total = obj.get("total", len(obj["items"]))
        kept: list[Any] = []
        base_overhead = len(json.dumps({"total": total, "items": [], "_note": ""}, ensure_ascii=False))
        used = base_overhead
        for it in obj["items"]:
            s_it = json.dumps(it, ensure_ascii=False)
            if used + len(s_it) + 1 > max_chars and kept:
                break
            kept.append(it)
            used += len(s_it) + 1
        compact = dict(obj)
        compact["items"] = kept
        compact["_note"] = f"总数共{total}条，本次截取前{len(kept)}条完整记录（原始JSON过长已按整条裁剪）"
        return json.dumps(_json_safe_op(compact), ensure_ascii=False)
    return t_out[:max_chars]


def _json_safe_op(v: Any) -> Any:
    from decimal import Decimal
    from datetime import date, datetime
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, dict):
        return {str(k): _json_safe_op(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_json_safe_op(x) for x in v]
    return v


import re as _re

_CHITCHAT_EXACT = {
    "在吗", "在么", "在不在", "在", "你好", "您好", "哈喽", "嗨", "hi", "hello", "hey",
    "早", "早上好", "下午好", "晚上好", "谢谢", "感谢", "辛苦了", "好的", "好", "ok", "okay",
    "收到", "嗯", "嗯嗯", "哦", "哦哦", "哈哈", "是的", "对", "再见", "拜", "bye",
    "who are you", "你是谁",
}


def _is_simple_chitchat(text: str) -> bool:
    t = (text or "").strip().lower()
    if not t or len(t) > 20:
        return False
    t_clean = _re.sub(r"[\s~!！?？。.、,，~～]+", "", t)
    return t_clean in _CHITCHAT_EXACT or t in _CHITCHAT_EXACT


def _stream_openai_compat_agent(
    session: dict[str, Any],
    user_text: str,
    engine_key: str,
    mode: str,
    images: Optional[list[dict[str, Any]]] = None,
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
    reasoning_flag = is_reasoning_model(provider, model)
    init_max_tokens = 8192 if reasoning_flag else 4096

    chat_messages: list[dict[str, Any]] = [
        {"role": "system", "content": op_memory.build_system_prompt(OPERATOR_SYSTEM_PROMPT + mode_note, user_text)}
    ]
    for m in (session.get("messages") or [])[-12:]:
        if m.get("role") in ("user", "assistant") and m.get("content"):
            content_str = str(m["content"])
            # 历史里旧的空兜底文案不作为有效参考上下文，避免模型模仿只回一句“已完成处理”
            if content_str.strip() in ("已完成处理。", "已完成执行（无文本输出）。"):
                continue
            chat_messages.append({"role": m["role"], "content": content_str[:4000]})
    if images:
        from Sills.ceo_image_store import build_image_data_url, extract_file_text_preview
        text_chunks = [user_text]
        img_parts: list[dict[str, Any]] = []
        for im in images:
            if im.get("is_image", True):
                data_url = build_image_data_url(im["filename"])
                if data_url:
                    img_parts.append({"type": "image_url", "image_url": {"url": data_url}})
            else:
                preview = extract_file_text_preview(im["filename"])
                if preview:
                    text_chunks.append(f"\n\n【附件文件：{im['name']}】\n{preview}")
        combined_text = "".join(text_chunks)
        if img_parts:
            chat_messages.append({"role": "user", "content": [{"type": "text", "text": combined_text}, *img_parts]})
        else:
            chat_messages.append({"role": "user", "content": combined_text})
    else:
        chat_messages.append({"role": "user", "content": user_text})

    tool_events: list[dict[str, Any]] = []
    final_text = ""

    def _post_chat(body_obj: dict[str, Any], req_timeout: int = 120) -> dict[str, Any]:
        req = urllib.request.Request(
            endpoint,
            data=json.dumps(body_obj).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {api_key}",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=req_timeout) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace"))

    def _post_with_temp_retry(body_obj: dict[str, Any], req_timeout: int = 120) -> tuple[Optional[dict[str, Any]], str]:
        """返回 (data, error_message)；处理 temperature 限制 400 重试。"""
        try:
            return _post_chat(body_obj, req_timeout), ""
        except urllib.error.HTTPError as he:
            err_body = he.read().decode("utf-8", errors="replace")[:300]
            if he.code == 400 and "temperature" in err_body.lower():
                retry_body = dict(body_obj)
                if "only 1 is allowed" in err_body.lower():
                    retry_body["temperature"] = 1
                else:
                    retry_body.pop("temperature", None)
                try:
                    return _post_chat(retry_body, req_timeout), ""
                except urllib.error.HTTPError as he2:
                    err2 = he2.read().decode("utf-8", errors="replace")[:300]
                    return None, f"模型 API 请求失败（HTTP {he2.code}）：{err2}"
                except Exception as e2:
                    return None, f"模型 API 连接异常：{e2}"
            return None, f"模型 API 请求失败（HTTP {he.code}）：{err_body}"
        except Exception as e:
            return None, f"模型 API 连接异常：{e}"

    def _forced_summary_text(why_note: str) -> tuple[str, str]:
        """正文为空或工具轮次用尽时：不带 tools 强制模型基于已查工具数据输出正式汇报（最多2次预算递增尝试）。"""
        nudge = (
            f"{why_note}\n请立即基于上面工具已经返回的数据，直接输出一份完整的中文汇报（核心结论在前 + 要点或 Markdown 表格）。"
            "禁止再调用工具，禁止只回复“已完成处理”这类空话；若某些维度数据不足也请明确写出已查到的部分和缺口。"
        )
        msgs_for_summary = list(chat_messages) + [{"role": "user", "content": nudge}]
        budgets = [16384, 32768] if reasoning_flag else [8192, 16384]
        last_err = ""
        for mt in budgets:
            if stop_event.is_set():
                return "", "已中止当前任务。"
            body: dict[str, Any] = {
                "model": model,
                "messages": msgs_for_summary,
                "max_tokens": mt,
            }
            eff_t = resolve_model_temperature(provider, model, 0.2)
            if eff_t is not None:
                body["temperature"] = eff_t
            data, err_msg = _post_with_temp_retry(body, req_timeout=180 if reasoning_flag else 120)
            if err_msg:
                last_err = err_msg
                continue
            ch = (data.get("choices") or [{}])[0]
            m_sum = ch.get("message") or {}
            txt = _extract_msg_text(m_sum.get("content")).strip()
            if txt and not txt.endswith("已完成处理。"):
                return txt, ""
            last_err = "模型仍未输出正文（可能思考链过长）"
        return "", last_err or "模型未返回有效正文"

    try:
        if (not images) and _is_simple_chitchat(user_text):
            chitchat_msgs = [
                {"role": "system", "content": op_memory.build_chitchat_prompt()}
            ]
            for m in (session.get("messages") or [])[-4:]:
                if m.get("role") in ("user", "assistant") and m.get("content") and "已完成处理" not in str(m["content"]):
                    chitchat_msgs.append({"role": m["role"], "content": str(m["content"])[:500]})
            chitchat_msgs.append({"role": "user", "content": user_text})
            cbody: dict[str, Any] = {"model": model, "messages": chitchat_msgs, "max_tokens": 2048}
            ceff_t = resolve_model_temperature(provider, model, 0.2)
            if ceff_t is not None:
                cbody["temperature"] = ceff_t
            cdata, cerr = _post_with_temp_retry(cbody, req_timeout=60)
            if cerr:
                yield {"type": "error", "message": cerr}
                return
            cmsg = ((cdata.get("choices") or [{}])[0].get("message") or {})
            final_text = _extract_msg_text(cmsg.get("content")).strip() or "在的，请问有什么需要我帮您查的？"
            yield {"type": "delta", "content": final_text}
            _append_messages(
                session_id=session_id,
                user_text=user_text,
                assistant_text=final_text,
                tool_events=[],
                engine_key=engine_key,
                mode=mode,
            )
            yield {"type": "done", "elapsed_s": round(time.time() - t0, 1), "engine": engine_key}
            return

        MAX_TOOL_CALLS_PER_TURN = 15
        MAX_TOOL_STEPS = 6
        for _step in range(MAX_TOOL_STEPS):
            if stop_event.is_set():
                yield {"type": "error", "message": "已中止当前任务。"}
                return

            req_body: dict[str, Any] = {
                "model": model,
                "messages": chat_messages,
                "tools": tools_schema,
                "tool_choice": "auto",
                "max_tokens": init_max_tokens,
            }
            eff_temp = resolve_model_temperature(provider, model, 0.2)
            if eff_temp is not None:
                req_body["temperature"] = eff_temp

            resp_data, post_err = _post_with_temp_retry(req_body, req_timeout=150 if reasoning_flag else 90)
            if post_err:
                yield {"type": "error", "message": post_err}
                return

            choices = resp_data.get("choices") or []
            if not choices:
                yield {"type": "error", "message": "模型未返回有效结果。"}
                return

            choice0 = choices[0]
            msg = choice0.get("message") or {}
            tool_calls = msg.get("tool_calls") or []
            content = _extract_msg_text(msg.get("content"))
            finish_reason = str(choice0.get("finish_reason") or "").lower()

            if tool_calls:
                assistant_msg: dict[str, Any] = {
                    "role": "assistant",
                    "content": content or None,
                    "tool_calls": tool_calls,
                }
                if msg.get("reasoning_content") is not None:
                    assistant_msg["reasoning_content"] = msg.get("reasoning_content")
                chat_messages.append(assistant_msg)
                budget_exceeded = False
                for tc in tool_calls:
                    if stop_event.is_set():
                        yield {"type": "error", "message": "已中止当前任务。"}
                        return
                    fn = tc.get("function") or {}
                    t_name = str(fn.get("name") or "")
                    raw_args = fn.get("arguments") or "{}"
                    tc_id = tc.get("id") or f"call_{uuid.uuid4().hex[:8]}"
                    if len(tool_events) >= MAX_TOOL_CALLS_PER_TURN:
                        budget_exceeded = True
                        chat_messages.append({
                            "role": "tool",
                            "tool_call_id": tc_id,
                            "name": t_name,
                            "content": '{"_skipped": true, "_note": "本轮工具调用次数已达上限，此调用未执行；请直接基于已返回的数据给出汇报"}',
                        })
                        continue
                    try:
                        parsed_args = json.loads(raw_args) if isinstance(raw_args, str) else (raw_args or {})
                    except Exception:
                        parsed_args = {}
                    tool_events.append({"name": t_name, "args": parsed_args, "status": "running"})
                    yield {"type": "tool_call", "name": t_name, "args": parsed_args}

                    t_out = execute_erp_tool(t_name, parsed_args, mode=mode)
                    compact_out = _compact_tool_result_json(t_out, 7000)
                    tool_events[-1]["status"] = "success"
                    tool_events[-1]["output"] = t_out[:300]
                    yield {"type": "tool_result", "status": "success", "output": t_out[:300]}

                    chat_messages.append({
                        "role": "tool",
                        "tool_call_id": tc_id,
                        "name": t_name,
                        "content": compact_out,
                    })
                if budget_exceeded or len(tool_events) >= MAX_TOOL_CALLS_PER_TURN:
                    summary_txt, sum_err = _forced_summary_text("已完成充分的数据查询（工具调用已达本轮上限），无需再补充查询。")
                    if summary_txt:
                        final_text = summary_txt
                    else:
                        final_text = (
                            f"本次共执行了 {len(tool_events)} 次数据查询（汇总生成提示：{sum_err or '模型超时'}）。为避免无效空等已停止继续查询，请换个更具体的条件（如指定客户或日期）再发我一次。"
                        )
                    yield {"type": "delta", "content": final_text}
                    break
                continue

            if content.strip():
                final_text = content.strip()
                yield {"type": "delta", "content": final_text}
                break

            # content 为空（常见原因：finish_reason=length 时思考链耗尽 max_tokens）：立即强制生成一次正式总结
            why = "刚才的响应输出长度预算被思考过程用尽，正文为空。" if finish_reason == "length" else "刚才的响应正文为空。"
            summary_txt, sum_err = _forced_summary_text(why)
            if summary_txt:
                final_text = summary_txt
                yield {"type": "delta", "content": final_text}
            else:
                final_text = (
                    f"已完成 {len(tool_events)} 次 ERP 数据查询，但模型本次未能生成文字汇报（{sum_err or '输出为空'}）。"
                    "请重试一次或换更简短的指令，我会直接基于已查到的数据给出结论。"
                )
                yield {"type": "delta", "content": final_text}
            break

        if not final_text and tool_events:
            summary_txt, sum_err = _forced_summary_text("已执行多轮工具查询。")
            if summary_txt:
                final_text = summary_txt
            else:
                final_text = (
                    f"已执行 {len(tool_events)} 次工具查询，但未能在限定轮次内汇总成文（{sum_err or '已达最大轮次'}）。"
                    "请把问题再缩小一点（如指定客户或时间范围）后重试。"
                )
            yield {"type": "delta", "content": final_text}
        elif not final_text:
            final_text = "模型本次未返回有效内容，请重试或更换模型。"
            yield {"type": "delta", "content": final_text}

        _append_messages(
            session_id=session_id,
            user_text=user_text,
            assistant_text=final_text,
            tool_events=tool_events,
            engine_key=engine_key,
            mode=mode,
            user_images=images,
        )
        op_memory.schedule_post_turn_extract(user_text, final_text, account_id=str(acc.get("id") or ""))
        yield {"type": "done", "elapsed_s": round(time.time() - t0, 1), "engine": engine_key}
    finally:
        with _ACTIVE_PROCS_LOCK:
            if _ACTIVE_PROCS.get(session_id) is stop_event:
                _ACTIVE_PROCS.pop(session_id, None)


# ==================== 后台解耦任务运行器（切页不断线，Agent 继续执行并落盘） ====================
_JOBS_LOCK = threading.RLock()
_ACTIVE_JOBS: dict[str, dict[str, Any]] = {}


def get_operator_job_status(session_id: str) -> dict[str, Any]:
    """查询指定会话是否有正在后台执行的 Agent 任务。"""
    with _JOBS_LOCK:
        job = _ACTIVE_JOBS.get(session_id)
        if not job:
            return {"running": False}
        return {
            "running": job.get("status") == "running",
            "status": job.get("status"),
            "job_id": job.get("job_id"),
            "started_at": job.get("started_at"),
            "event_count": len(job.get("events") or []),
            "user_text": job.get("user_text") or "",
            "engine_key": job.get("engine_key") or "",
        }


def start_operator_job(
    session_id: str,
    user_text: str,
    engine_key: str = "gemini_cli",
    mode: str = "safe",
    images: Optional[list[Any]] = None,
) -> tuple[Optional[str], Optional[str]]:
    """启动独立后台守护线程执行 Agent 对话；返回 (session_id, error_msg)。
    前端断开 SSE 连接不会终止该后台线程，只有显式调用 stop_operator_chat() 才会中止。
    """
    norm_images = _normalize_user_images(images)
    clean_text = (user_text or "").strip()
    if not clean_text and not norm_images:
        return None, "请输入指令内容或添加附件。"
    if not clean_text and norm_images:
        clean_text = "请查看并分析这些附件内容。"

    session = get_operator_session(session_id)
    if not session:
        session = create_operator_session(engine_key=engine_key, mode=mode)
    sid = session["id"]

    # 1. 立即落盘用户提问，确保切页/刷新永不丢失
    _append_user_message_only(sid, clean_text, engine_key, mode, user_images=norm_images)

    # 2. 创建任务状态与条件变量
    cond = threading.Condition()
    job: dict[str, Any] = {
        "job_id": uuid.uuid4().hex[:10],
        "session_id": sid,
        "user_text": clean_text,
        "engine_key": engine_key,
        "mode": mode,
        "status": "running",
        "started_at": time.time(),
        "events": [{"type": "meta", "session_id": sid, "engine_key": engine_key, "mode": mode}],
        "cond": cond,
    }
    with _JOBS_LOCK:
        _ACTIVE_JOBS[sid] = job

    def _emit(ev: dict[str, Any]) -> None:
        with cond:
            job["events"].append(ev)
            cond.notify_all()

    def _worker() -> None:
        had_done = False
        had_error = False
        try:
            if engine_key == "gemini_cli":
                gen = _stream_gemini_cli(session, clean_text, mode, images=norm_images)
            elif engine_key == "agy_cli":
                gen = _stream_agy_cli(session, clean_text, mode, images=norm_images)
            elif engine_key.startswith("agent:"):
                gen = _stream_openai_compat_agent(session, clean_text, engine_key, mode, images=norm_images)
            else:
                _emit({"type": "error", "message": f"不支持的引擎标识: {engine_key}"})
                had_error = True
                gen = None

            if gen is not None:
                for ev in gen:
                    if not isinstance(ev, dict):
                        continue
                    if ev.get("type") == "done":
                        had_done = True
                    elif ev.get("type") == "error":
                        had_error = True
                    _emit(ev)
        except Exception as exc:
            had_error = True
            _emit({"type": "error", "message": f"后台执行异常：{exc}"})
        finally:
            with cond:
                job["status"] = "error" if (had_error and not had_done) else "done"
                if not had_done:
                    job["events"].append({"type": "done", "elapsed_s": round(time.time() - job["started_at"], 1), "engine": engine_key})
                cond.notify_all()

    th = threading.Thread(target=_worker, daemon=True, name=f"ceo_job_{sid[:8]}")
    th.start()
    return sid, None


def subscribe_operator_job(session_id: str, after: int = 0) -> Generator[dict[str, Any], None, None]:
    """订阅后台 Agent 任务的实时事件流（支持切页回来后从 after=0 无缝续流）。
    客户端断开连接时仅退出本订阅生成器，绝不影响后台 Agent 线程继续运行。
    """
    with _JOBS_LOCK:
        job = _ACTIVE_JOBS.get(session_id)
    if not job:
        yield {"type": "done", "elapsed_s": 0, "idle": True}
        return

    cond: threading.Condition = job["cond"]
    idx = max(0, int(after or 0))
    while True:
        with cond:
            events = job["events"]
            while idx >= len(events) and job["status"] == "running":
                cond.wait(timeout=15.0)
                if idx >= len(events) and job["status"] == "running":
                    # 发送轻量心跳保持 SSE 连接活跃
                    break
            batch = list(events[idx:])
            finished = job["status"] != "running" and (idx + len(batch)) >= len(events)
        if not batch and not finished:
            yield {"type": "ping"}
            continue
        for ev in batch:
            idx += 1
            yield ev
        if finished:
            break


def stream_operator_chat(
    session_id: str,
    user_text: str,
    engine_key: str = "gemini_cli",
    mode: str = "safe",
    images: Optional[list[Any]] = None,
) -> Generator[dict[str, Any], None, None]:
    """统一流式入口：后台解耦启动 Agent 并返回事件订阅流（切页不断线）。"""
    sid, err = start_operator_job(
        session_id=session_id,
        user_text=user_text,
        engine_key=engine_key,
        mode=mode,
        images=images,
    )
    if err or not sid:
        yield {"type": "error", "message": err or "启动对话失败"}
        return
    yield from subscribe_operator_job(sid, after=0)
