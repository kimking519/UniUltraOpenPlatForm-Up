"""飞书机器人长连接桥接服务（Official lark-oapi WebSocket Long Connection）。

特点：
1. 无需公网服务器/域名/内网穿透，本机通过官方 WebSocket 长连接直连飞书；
2. 零数据库改表，配置保存在 config/feishu_bot.json；
3. 复用现有 AI CEO（Sills/ai_operator.py + Sills/ceo_image_store.py），支持文本、图片、Excel/PDF 文件；
4. 支持董事长 open_id 白名单（首次发消息可一键捕获绑定）与随时主动推送消息/卡片。
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import threading
import time
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CONFIG_FILE = PROJECT_ROOT / "config" / "feishu_bot.json"

_LOCK = threading.Lock()
_SEEN_MSG_IDS: deque[str] = deque(maxlen=500)
_SEEN_MSG_SET: set[str] = set()

_STATE: dict[str, Any] = {
    "status": "stopped",       # stopped | connecting | running | error
    "message": "未启动",
    "connected_at": "",
    "last_error": "",
    "last_event_at": "",
    "last_seen_open_id": "",
    "last_seen_chat_id": "",
    "msg_received_count": 0,
    "msg_sent_count": 0,
    "thread": None,
    "stop_flag": False,
    "generation": 0,
}


def _now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def load_feishu_config() -> dict[str, Any]:
    """读取飞书机器人配置（不暴露异常，缺失字段补默认值）。"""
    default_cfg: dict[str, Any] = {
        "enabled": False,
        "app_id": "",
        "app_secret": "",
        "allowed_open_ids": [],
        "default_open_id": "",
        "default_chat_id": "",
        "engine_key": "",
        "session_id": "",
        "updated_at": "",
    }
    if not CONFIG_FILE.exists():
        return default_cfg
    try:
        raw = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            default_cfg.update(raw)
            if not isinstance(default_cfg.get("allowed_open_ids"), list):
                default_cfg["allowed_open_ids"] = []
    except Exception:
        pass
    return default_cfg


def save_feishu_config(patch: dict[str, Any]) -> dict[str, Any]:
    """保存飞书机器人配置到 config/feishu_bot.json。"""
    cfg = load_feishu_config()
    for key in (
        "enabled",
        "app_id",
        "app_secret",
        "allowed_open_ids",
        "default_open_id",
        "default_chat_id",
        "engine_key",
        "session_id",
    ):
        if key not in patch:
            continue
        val = patch[key]
        if key == "enabled":
            cfg[key] = bool(val)
        elif key == "allowed_open_ids":
            if isinstance(val, str):
                items = [x.strip() for x in re.split(r"[,;\s]+", val) if x.strip()]
            elif isinstance(val, list):
                items = [str(x).strip() for x in val if str(x).strip()]
            else:
                items = []
            cfg[key] = list(dict.fromkeys(items))
        elif key == "app_secret":
            # 若前端传脱敏掩码（含 ****），保留原密钥不覆盖
            sval = str(val or "").strip()
            if sval and "****" not in sval:
                cfg[key] = sval
            elif not sval:
                cfg[key] = ""
        else:
            cfg[key] = str(val or "").strip()

    # 若绑定了白名单且尚未设置默认推送目标，默认取第一个白名单 open_id
    if cfg.get("allowed_open_ids") and not cfg.get("default_open_id"):
        cfg["default_open_id"] = cfg["allowed_open_ids"][0]

    cfg["updated_at"] = _now_str()
    CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    return cfg


def get_feishu_public_config() -> dict[str, Any]:
    """返回脱敏后的配置给前端展示。"""
    cfg = load_feishu_config()
    sec = cfg.get("app_secret") or ""
    masked = (sec[:4] + "****" + sec[-4:]) if len(sec) > 8 else ("****" if sec else "")
    return {
        "enabled": bool(cfg.get("enabled")),
        "app_id": cfg.get("app_id") or "",
        "app_secret_masked": masked,
        "has_secret": bool(sec),
        "allowed_open_ids": cfg.get("allowed_open_ids") or [],
        "default_open_id": cfg.get("default_open_id") or "",
        "default_chat_id": cfg.get("default_chat_id") or "",
        "engine_key": cfg.get("engine_key") or "",
        "session_id": cfg.get("session_id") or "",
        "updated_at": cfg.get("updated_at") or "",
    }


def get_feishu_status() -> dict[str, Any]:
    """返回当前飞书长连接运行状态。"""
    sdk_ok = False
    try:
        import lark_oapi  # noqa: F401
        sdk_ok = True
    except Exception:
        sdk_ok = False
    with _LOCK:
        return {
            "sdk_installed": sdk_ok,
            "status": _STATE["status"],
            "message": _STATE["message"],
            "connected_at": _STATE["connected_at"],
            "last_error": _STATE["last_error"],
            "last_event_at": _STATE["last_event_at"],
            "last_seen_open_id": _STATE["last_seen_open_id"],
            "last_seen_chat_id": _STATE["last_seen_chat_id"],
            "msg_received_count": _STATE["msg_received_count"],
            "msg_sent_count": _STATE["msg_sent_count"],
        }


def test_feishu_connection(app_id: str = "", app_secret: str = "") -> dict[str, Any]:
    """一键测试飞书凭证与机器人能力是否生效（可直接用输入框未保存的值测试）。"""
    import urllib.request
    import urllib.error

    cfg = load_feishu_config()
    aid = (app_id or "").strip() or (cfg.get("app_id") or "").strip()
    asec = (app_secret or "").strip()
    if not asec or "****" in asec:
        asec = (cfg.get("app_secret") or "").strip()

    if not aid or not asec:
        return {"success": False, "message": "请先填写 App ID 和 App Secret"}

    checks: list[str] = []
    # 1. 校验 App ID / App Secret -> 获取 tenant_access_token
    token = ""
    try:
        req = urllib.request.Request(
            "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal",
            data=json.dumps({"app_id": aid, "app_secret": asec}).encode("utf-8"),
            headers={"Content-Type": "application/json; charset=utf-8"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
        if data.get("code") != 0 or not data.get("tenant_access_token"):
            return {
                "success": False,
                "message": f"凭证校验失败 (code={data.get('code')}): {data.get('msg') or '请检查 App ID / App Secret 是否正确'}",
            }
        token = data["tenant_access_token"]
        checks.append("✅ App ID / App Secret 凭证有效")
    except Exception as exc:
        return {"success": False, "message": f"无法连接飞书接口：{exc}"}

    # 2. 校验机器人能力是否开启 -> bot/v3/info
    bot_name = ""
    bot_open_id = ""
    try:
        req2 = urllib.request.Request(
            "https://open.feishu.cn/open-apis/bot/v3/info",
            headers={"Authorization": f"Bearer {token}"},
            method="GET",
        )
        with urllib.request.urlopen(req2, timeout=8) as resp2:
            d2 = json.loads(resp2.read().decode("utf-8", errors="ignore"))
        if d2.get("code") == 0 and isinstance(d2.get("bot"), dict):
            bot_name = str(d2["bot"].get("app_name") or "").strip()
            bot_open_id = str(d2["bot"].get("open_id") or "").strip()
            checks.append(f"✅ 机器人已启用：{bot_name or '未命名'}")
        else:
            checks.append(f"⚠️ 机器人信息获取受限 (code={d2.get('code')}: {d2.get('msg')})，请确认已开启「机器人」能力并发布版本")
    except Exception as exc:
        checks.append(f"⚠️ 机器人信息查询失败：{exc}")

    # 3. 检查长连接与白名单状态
    st = get_feishu_status()
    if st["status"] == "running":
        checks.append("✅ 长连接在线监听中")
    else:
        checks.append(f"ℹ️ 长连接当前状态：{st['message']}（请勾选「启用长连接」并点「保存设置」）")

    allowed = cfg.get("allowed_open_ids") or []
    if allowed:
        checks.append(f"✅ 已绑定白名单（{len(allowed)} 人）")
    else:
        checks.append("ℹ️ 尚未绑定董事长 OpenID（保存并启动长连接后，在飞书给机器人发句话再点「一键绑定」）")

    return {
        "success": True,
        "bot_name": bot_name,
        "bot_open_id": bot_open_id,
        "checks": checks,
        "message": "\n".join(checks),
        "status": st,
    }


def _build_api_client(cfg: Optional[dict[str, Any]] = None):
    import lark_oapi as lark
    c = cfg or load_feishu_config()
    app_id = (c.get("app_id") or "").strip()
    app_secret = (c.get("app_secret") or "").strip()
    if not app_id or not app_secret:
        raise ValueError("尚未配置飞书 App ID 或 App Secret")
    return (
        lark.Client.builder()
        .app_id(app_id)
        .app_secret(app_secret)
        .log_level(lark.LogLevel.WARNING)
        .build()
    )


def _sanitize_feishu_markdown(text: str) -> str:
    """将通用 Markdown 规范为飞书卡片 2.0 友好格式（重点清理表格内 <br> 等原始 HTML 标签）。"""
    if not text:
        return ""
    lines = str(text).replace("\r\n", "\n").split("\n")
    out_lines: list[str] = []
    for ln in lines:
        stripped = ln.lstrip()
        if stripped.startswith("|"):
            # 飞书卡片 2.0 表格单元格不解析 <br>，转为简洁分隔符
            ln = re.sub(r"<br\s*/?>", " / ", ln, flags=re.IGNORECASE)
        else:
            ln = re.sub(r"<br\s*/?>", "\n", ln, flags=re.IGNORECASE)
        out_lines.append(ln)
    return "\n".join(out_lines).strip()


def _split_markdown_chunks(text: str, max_len: int = 3600) -> list[str]:
    """按段落/行边界分段，尽量不把表格行或加粗语法从中间腰斩。"""
    clean = _sanitize_feishu_markdown(text)
    if not clean:
        return []
    if len(clean) <= max_len:
        return [clean]
    chunks: list[str] = []
    cur: list[str] = []
    cur_len = 0
    for line in clean.split("\n"):
        add_len = len(line) + (1 if cur else 0)
        if cur and cur_len + add_len > max_len:
            chunks.append("\n".join(cur))
            cur = []
            cur_len = 0
        if len(line) > max_len:
            for i in range(0, len(line), max_len):
                chunks.append(line[i:i + max_len])
        else:
            cur.append(line)
            cur_len += add_len
    if cur:
        chunks.append("\n".join(cur))
    return chunks


def _build_feishu_card_v2(
    markdown_text: str,
    title: str = "",
    template: str = "indigo",
) -> dict[str, Any]:
    """构造飞书卡片 JSON 2.0（原生支持 Markdown 标题、加粗、代码块、列表与表格）。"""
    card: dict[str, Any] = {
        "schema": "2.0",
        "config": {
            "width_mode": "fill",
            "wide_screen_mode": True,
            "update_multi": True,
        },
        "body": {
            "elements": [
                {
                    "tag": "markdown",
                    "content": _sanitize_feishu_markdown(markdown_text) or " ",
                }
            ]
        },
    }
    if title:
        card["header"] = {
            "title": {"tag": "plain_text", "content": str(title)[:100]},
            "template": template or "indigo",
        }
    return card


def _patch_feishu_card(
    client,
    message_id: str,
    markdown_text: str,
    title: str = "",
    template: str = "indigo",
) -> bool:
    """原地更新已发送的飞书交互卡片（用于思考中进度刷新与最终结果替换）。"""
    if not message_id:
        return False
    try:
        from lark_oapi.api.im.v1 import PatchMessageRequest, PatchMessageRequestBody
        card_obj = _build_feishu_card_v2(markdown_text, title=title, template=template)
        req = (
            PatchMessageRequest.builder()
            .message_id(message_id)
            .request_body(
                PatchMessageRequestBody.builder()
                .content(json.dumps(card_obj, ensure_ascii=False))
                .build()
            )
            .build()
        )
        resp = client.im.v1.message.patch(req)
        return bool(resp.success())
    except Exception:
        return False


def _add_typing_reaction(client, message_id: str) -> str:
    """给用户消息贴上飞书 Typing（正在输入）表情回应；无权限时静默忽略。"""
    if not message_id:
        return ""
    try:
        from lark_oapi.api.im.v1 import (
            CreateMessageReactionRequest,
            CreateMessageReactionRequestBody,
            Emoji,
        )
        req = (
            CreateMessageReactionRequest.builder()
            .message_id(message_id)
            .request_body(
                CreateMessageReactionRequestBody.builder()
                .reaction_type(Emoji.builder().emoji_type("Typing").build())
                .build()
            )
            .build()
        )
        resp = client.im.v1.message_reaction.create(req)
        if resp.success() and resp.data and getattr(resp.data, "reaction_id", None):
            return str(resp.data.reaction_id)
    except Exception:
        pass
    return ""


def _remove_typing_reaction(client, message_id: str, reaction_id: str) -> None:
    """回复完成后移除 Typing 表情回应。"""
    if not message_id or not reaction_id:
        return
    try:
        from lark_oapi.api.im.v1 import DeleteMessageReactionRequest
        req = (
            DeleteMessageReactionRequest.builder()
            .message_id(message_id)
            .reaction_id(reaction_id)
            .build()
        )
        client.im.v1.message_reaction.delete(req)
    except Exception:
        pass


def send_feishu_proactive_message(
    text: str,
    title: str = "",
    receive_id: str = "",
    receive_id_type: str = "",
    template: str = "indigo",
    as_card: bool = True,
) -> dict[str, Any]:
    """向飞书主动发送格式化卡片（卡片 2.0 Markdown）或纯文本消息（支持随时主动推送，无 24h 窗口限制）。"""
    clean_text = (text or "").strip()
    if not clean_text:
        return {"success": False, "message": "消息内容不能为空"}

    cfg = load_feishu_config()
    target_id = (receive_id or "").strip()
    target_type = (receive_id_type or "").strip()
    if not target_id:
        if cfg.get("default_open_id"):
            target_id = cfg["default_open_id"]
            target_type = "open_id"
        elif cfg.get("allowed_open_ids"):
            target_id = cfg["allowed_open_ids"][0]
            target_type = "open_id"
        elif cfg.get("default_chat_id"):
            target_id = cfg["default_chat_id"]
            target_type = "chat_id"
        else:
            with _LOCK:
                if _STATE["last_seen_open_id"]:
                    target_id = _STATE["last_seen_open_id"]
                    target_type = "open_id"
                elif _STATE["last_seen_chat_id"]:
                    target_id = _STATE["last_seen_chat_id"]
                    target_type = "chat_id"

    if not target_id:
        return {
            "success": False,
            "message": "尚未绑定接收目标（请先在飞书给机器人发一条消息，或手动填入您的 open_id）",
        }
    if not target_type:
        target_type = "chat_id" if target_id.startswith("oc_") else "open_id"

    try:
        from lark_oapi.api.im.v1 import CreateMessageRequest, CreateMessageRequestBody
        client = _build_api_client(cfg)

        chunks = _split_markdown_chunks(clean_text, max_len=3600)
        sent_ids: list[str] = []
        for idx, chunk in enumerate(chunks):
            if as_card:
                card_title = (title if idx == 0 else f"{title}（续 {idx + 1}）") if title else ""
                card_obj = _build_feishu_card_v2(chunk, title=card_title, template=template)
                msg_type = "interactive"
                content_str = json.dumps(card_obj, ensure_ascii=False)
            else:
                msg_type = "text"
                content_str = json.dumps({"text": chunk}, ensure_ascii=False)

            req = (
                CreateMessageRequest.builder()
                .receive_id_type(target_type)
                .request_body(
                    CreateMessageRequestBody.builder()
                    .receive_id(target_id)
                    .msg_type(msg_type)
                    .content(content_str)
                    .build()
                )
                .build()
            )
            resp = client.im.v1.message.create(req)
            if not resp.success():
                err_msg = f"飞书发送失败 (code={resp.code}): {resp.msg}"
                with _LOCK:
                    _STATE["last_error"] = err_msg
                return {"success": False, "message": err_msg, "code": resp.code}
            if resp.data and getattr(resp.data, "message_id", None):
                sent_ids.append(str(resp.data.message_id))

        with _LOCK:
            _STATE["msg_sent_count"] += len(chunks)
            _STATE["last_error"] = ""
        return {
            "success": True,
            "message": "已发送至飞书",
            "message_ids": sent_ids,
            "receive_id": target_id,
            "receive_id_type": target_type,
        }
    except Exception as exc:
        err_msg = f"飞书发送异常: {exc}"
        with _LOCK:
            _STATE["last_error"] = err_msg
        return {"success": False, "message": err_msg}


def _download_feishu_resource(
    client,
    message_id: str,
    file_key: str,
    res_type: str,
    filename_hint: str = "",
) -> Optional[dict[str, Any]]:
    """从飞书下载图片或文件资源并保存到 ceo_image_store。"""
    try:
        from lark_oapi.api.im.v1 import GetMessageResourceRequest
        from Sills.ceo_image_store import save_ceo_attachment

        req = (
            GetMessageResourceRequest.builder()
            .message_id(message_id)
            .file_key(file_key)
            .type(res_type)
            .build()
        )
        resp = client.im.v1.message_resource.get(req)
        if not resp.success() or not resp.file:
            return None
        raw_bytes = resp.file.read()
        fname = filename_hint or getattr(resp, "file_name", "") or (
            f"feishu_{file_key[:8]}.png" if res_type == "image" else f"feishu_{file_key[:8]}.bin"
        )
        ctype = "image/png" if res_type == "image" else ""
        return save_ceo_attachment(raw_bytes, filename=fname, content_type=ctype)
    except Exception as exc:
        print(f"[Feishu] 下载附件失败({res_type}/{file_key}): {exc}")
        return None


def _resolve_engine_key(cfg: dict[str, Any]) -> str:
    """选取 AI CEO 执行引擎：优先配置值，否则与网页端一致自动选可用首选引擎。"""
    ek = (cfg.get("engine_key") or "").strip()
    if ek:
        return ek
    try:
        from Sills.ai_operator import list_operator_engines
        engines = list_operator_engines() or []
        for e in engines:
            if e.get("available") and e.get("key") == "agy_cli":
                return "agy_cli"
        for e in engines:
            if e.get("available") and e.get("key"):
                return str(e["key"])
    except Exception:
        pass
    return "agy_cli"


def _ensure_feishu_session_id(cfg: dict[str, Any], engine_key: str) -> str:
    """确保飞书对话绑定到一个持久化的 AI CEO 会话（电脑网页端可直接查看与续聊）。"""
    from Sills.ai_operator import get_operator_session, create_operator_session

    sid = (cfg.get("session_id") or "").strip()
    if sid and get_operator_session(sid):
        return sid
    sess = create_operator_session(engine_key=engine_key, mode="safe")
    new_sid = sess["id"]
    try:
        save_feishu_config({"session_id": new_sid})
    except Exception:
        pass
    return new_sid


def _process_incoming_feishu_message(event_data: Any) -> None:
    """后台线程：解析飞书消息 -> 白名单校验 -> 调用 AI CEO 小顾 -> 回复飞书。"""
    try:
        ev = getattr(event_data, "event", None)
        if not ev:
            return
        msg = getattr(ev, "message", None)
        sender = getattr(ev, "sender", None)
        if not msg or not sender:
            return

        message_id = str(getattr(msg, "message_id", "") or "").strip()
        chat_id = str(getattr(msg, "chat_id", "") or "").strip()
        msg_type = str(getattr(msg, "message_type", "") or "").strip()
        content_raw = str(getattr(msg, "content", "") or "").strip()

        sender_id_obj = getattr(sender, "sender_id", None)
        open_id = str(getattr(sender_id_obj, "open_id", "") or "").strip()

        # 消息去重（防飞书重推）
        if message_id:
            with _LOCK:
                if message_id in _SEEN_MSG_SET:
                    return
                if len(_SEEN_MSG_IDS) == _SEEN_MSG_IDS.maxlen:
                    oldest = _SEEN_MSG_IDS.popleft()
                    _SEEN_MSG_SET.discard(oldest)
                _SEEN_MSG_IDS.append(message_id)
                _SEEN_MSG_SET.add(message_id)

        with _LOCK:
            _STATE["last_event_at"] = _now_str()
            _STATE["msg_received_count"] += 1
            if open_id:
                _STATE["last_seen_open_id"] = open_id
            if chat_id:
                _STATE["last_seen_chat_id"] = chat_id

        cfg = load_feishu_config()
        allowed = cfg.get("allowed_open_ids") or []

        # 自动补录默认推送目标（仅在已在白名单内时）
        if allowed and open_id in allowed:
            patch_auto: dict[str, Any] = {}
            if not cfg.get("default_open_id"):
                patch_auto["default_open_id"] = open_id
            if chat_id and not cfg.get("default_chat_id"):
                patch_auto["default_chat_id"] = chat_id
            if patch_auto:
                save_feishu_config(patch_auto)

        # 白名单拦截
        if not allowed:
            send_feishu_proactive_message(
                text=(
                    f"您好！AI CEO 小顾已收到消息，但尚未绑定董事长白名单。\n"
                    f"您的飞书 OpenID：`{open_id}`\n"
                    f"请在 ERP「跟单中心 → ⚙ AI CEO 设置 → 飞书机器人」点击【一键绑定当前用户】并保存即可开始使用。"
                ),
                title="AI CEO 小顾 · 首次绑定提醒",
                receive_id=chat_id or open_id,
                receive_id_type="chat_id" if chat_id else "open_id",
            )
            return

        if open_id not in allowed:
            print(f"[Feishu] 忽略非白名单用户消息: open_id={open_id}")
            return

        # 解析文本与附件
        user_text = ""
        attachments: list[dict[str, Any]] = []
        client = _build_api_client(cfg)

        try:
            body = json.loads(content_raw) if content_raw else {}
        except Exception:
            body = {}

        if msg_type == "text":
            user_text = str(body.get("text") or "").strip()
            user_text = re.sub(r"@_user_\d+\s*", "", user_text).strip()
        elif msg_type == "image":
            img_key = str(body.get("image_key") or "").strip()
            if img_key:
                att = _download_feishu_resource(client, message_id, img_key, "image")
                if att:
                    attachments.append(att)
            user_text = "请查看并分析这张从飞书发来的图片。"
        elif msg_type == "file":
            f_key = str(body.get("file_key") or "").strip()
            f_name = str(body.get("file_name") or "").strip()
            if f_key:
                att = _download_feishu_resource(client, message_id, f_key, "file", filename_hint=f_name)
                if att:
                    attachments.append(att)
            user_text = f"请查看并分析这个从飞书发来的文件：{f_name or '附件'}"
        elif msg_type == "post":
            lines: list[str] = []
            title_txt = str(body.get("title") or "").strip()
            if title_txt:
                lines.append(title_txt)
            for para in body.get("content") or []:
                if not isinstance(para, list):
                    continue
                p_parts: list[str] = []
                for node in para:
                    if not isinstance(node, dict):
                        continue
                    tag = node.get("tag")
                    if tag == "text":
                        p_parts.append(str(node.get("text") or ""))
                    elif tag == "img" and node.get("image_key"):
                        att = _download_feishu_resource(client, message_id, str(node["image_key"]), "image")
                        if att:
                            attachments.append(att)
                line_s = "".join(p_parts).strip()
                if line_s:
                    lines.append(line_s)
            user_text = "\n".join(lines).strip()
        else:
            send_feishu_proactive_message(
                text=f"暂不支持的消息类型（{msg_type}），目前支持发送文字、图片与 Excel/PDF/Word 文件。",
                receive_id=chat_id or open_id,
                receive_id_type="chat_id" if chat_id else "open_id",
            )
            return

        if not user_text and not attachments:
            return

        # 快捷指令：/new 开启新会话
        if user_text.lower() in ("/new", "/reset", "新对话", "开启新对话"):
            engine_key = _resolve_engine_key(cfg)
            from Sills.ai_operator import create_operator_session
            sess = create_operator_session(engine_key=engine_key, mode="safe")
            save_feishu_config({"session_id": sess["id"]})
            send_feishu_proactive_message(
                text="已为您开启全新的 AI CEO 对话上下文，请下达指令。",
                receive_id=chat_id or open_id,
                receive_id_type="chat_id" if chat_id else "open_id",
            )
            return

        # 立刻给出「正在输入」反馈：贴 Typing 表情回应 + 发送思考中占位卡片（后续原地更新）
        reply_target_id = chat_id or open_id
        reply_target_type = "chat_id" if chat_id else "open_id"
        typing_reaction_id = _add_typing_reaction(client, message_id)
        placeholder_msg_id = ""
        try:
            ph_res = send_feishu_proactive_message(
                text="正在理解您的指令并连接 ERP 数据，请稍候…",
                title="AI CEO 小顾 · 思考中…",
                receive_id=reply_target_id,
                receive_id_type=reply_target_type,
                template="wathet",
                as_card=True,
            )
            if ph_res.get("success") and ph_res.get("message_ids"):
                placeholder_msg_id = str(ph_res["message_ids"][0])
        except Exception:
            placeholder_msg_id = ""

        try:
            # 调用现有 AI CEO 后台任务引擎
            from Sills.ai_operator import start_operator_job, subscribe_operator_job

            engine_key = _resolve_engine_key(cfg)
            sid = _ensure_feishu_session_id(cfg, engine_key)
            started_sid, err = start_operator_job(
                session_id=sid,
                user_text=user_text,
                engine_key=engine_key,
                mode="safe",
                images=attachments,
            )
            if err or not started_sid:
                fail_txt = f"小顾启动失败：{err or '未知错误'}"
                if not (placeholder_msg_id and _patch_feishu_card(client, placeholder_msg_id, fail_txt, title="AI CEO 小顾 · 执行失败", template="red")):
                    send_feishu_proactive_message(
                        text=fail_txt,
                        receive_id=reply_target_id,
                        receive_id_type=reply_target_type,
                    )
                return

            # 订阅后台任务直到完成，节流原地刷新思考进度与流式预览
            delta_parts: list[str] = []
            final_answer = ""
            err_msg = ""
            t_start = time.time()
            last_patch_at = t_start
            current_tool = ""

            for ev_item in subscribe_operator_job(started_sid, after=0):
                if not isinstance(ev_item, dict):
                    continue
                etype = ev_item.get("type")
                if etype == "delta":
                    delta_parts.append(str(ev_item.get("content") or ev_item.get("text") or ""))
                elif etype == "answer":
                    final_answer = str(ev_item.get("content") or ev_item.get("text") or "")
                elif etype in ("tool_call", "tool"):
                    tname = str(ev_item.get("name") or ev_item.get("tool") or "").strip()
                    if tname:
                        current_tool = tname
                elif etype == "error":
                    err_msg = str(ev_item.get("message") or "执行异常")

                now_ts = time.time()
                if placeholder_msg_id and (now_ts - last_patch_at) >= 1.5 and not final_answer:
                    elapsed = int(now_ts - t_start)
                    preview = "".join(delta_parts).strip()
                    if preview:
                        progress_md = (
                            (preview[-2400:] if len(preview) > 2400 else preview)
                            + f"\n\n---\n*正在继续生成…（已耗时 {elapsed}s）*"
                        )
                    elif current_tool:
                        progress_md = f"正在调用 ERP 工具 `{current_tool}` 查询/处理数据…（已耗时 {elapsed}s）"
                    else:
                        progress_md = f"正在思考并分析业务数据…（已耗时 {elapsed}s）"
                    _patch_feishu_card(
                        client,
                        placeholder_msg_id,
                        progress_md,
                        title="AI CEO 小顾 · 正在输入…",
                        template="wathet",
                    )
                    last_patch_at = now_ts

            reply_text = (final_answer or "".join(delta_parts)).strip()
            if not reply_text and not err_msg:
                try:
                    from Sills.ai_operator import get_operator_session
                    sess_now = get_operator_session(started_sid) or {}
                    for m in reversed(sess_now.get("messages") or []):
                        if isinstance(m, dict) and m.get("role") == "assistant" and (m.get("content") or "").strip():
                            reply_text = str(m.get("content") or "").strip()
                            break
                except Exception:
                    pass
            if not reply_text and err_msg:
                reply_text = f"执行出错：{err_msg}"
            if not reply_text:
                reply_text = "任务已处理完成（无文本输出）。"

            # 用最终格式化卡片 2.0 原地替换占位卡片；超长内容自动分段续发
            chunks = _split_markdown_chunks(reply_text, max_len=3600) or [reply_text]
            first_patched = False
            if placeholder_msg_id:
                first_patched = _patch_feishu_card(
                    client,
                    placeholder_msg_id,
                    chunks[0],
                    title="",
                )
            if first_patched:
                for extra_chunk in chunks[1:]:
                    send_feishu_proactive_message(
                        text=extra_chunk,
                        receive_id=reply_target_id,
                        receive_id_type=reply_target_type,
                        as_card=True,
                    )
            else:
                send_feishu_proactive_message(
                    text=reply_text,
                    receive_id=reply_target_id,
                    receive_id_type=reply_target_type,
                    as_card=True,
                )
        finally:
            _remove_typing_reaction(client, message_id, typing_reaction_id)
    except Exception as exc:
        print(f"[Feishu] 处理飞书消息异常: {exc}")
        with _LOCK:
            _STATE["last_error"] = str(exc)


def _ws_worker_loop(app_id: str, app_secret: str, gen: int) -> None:
    """后台守护线程：维护飞书官方 WebSocket 长连接。"""
    try:
        import lark_oapi as lark
        import lark_oapi.ws.client as ws_client_mod
    except Exception as exc:
        with _LOCK:
            if _STATE["generation"] == gen:
                _STATE["status"] = "error"
                _STATE["message"] = f"未安装 lark-oapi: {exc}"
                _STATE["last_error"] = str(exc)
        return

    # 为独立守护线程创建专属 asyncio 事件循环，避免与 uvicorn 主循环冲突
    new_loop = asyncio.new_event_loop()
    asyncio.set_event_loop(new_loop)
    try:
        ws_client_mod.loop = new_loop
    except Exception:
        pass

    def _on_p2_message(data: Any) -> None:
        # 必须立刻返回，业务放子线程执行，避免阻塞飞书心跳与 3s/5s 回调确认
        threading.Thread(
            target=_process_incoming_feishu_message,
            args=(data,),
            daemon=True,
            name="feishu_msg_worker",
        ).start()

    event_handler = (
        lark.EventDispatcherHandler.builder("", "")
        .register_p2_im_message_receive_v1(_on_p2_message)
        .build()
    )

    try:
        cli = lark.ws.Client(
            app_id,
            app_secret,
            event_handler=event_handler,
            log_level=lark.LogLevel.WARNING,
        )
        with _LOCK:
            if _STATE["generation"] != gen:
                return
            _STATE["status"] = "running"
            _STATE["message"] = "长连接已启动，等待/监听飞书消息"
            _STATE["connected_at"] = _now_str()
            _STATE["last_error"] = ""

        cli.start()
    except Exception as exc:
        with _LOCK:
            if _STATE["generation"] == gen:
                _STATE["status"] = "error"
                _STATE["message"] = f"长连接异常：{exc}"
                _STATE["last_error"] = str(exc)
    finally:
        try:
            new_loop.close()
        except Exception:
            pass
        with _LOCK:
            if _STATE["generation"] == gen and _STATE["status"] != "error":
                _STATE["status"] = "stopped"
                _STATE["message"] = "已停止"


def start_feishu_bridge(force_restart: bool = False) -> dict[str, Any]:
    """启动（或重启）飞书长连接守护线程。"""
    cfg = load_feishu_config()
    if not cfg.get("enabled"):
        return {"success": False, "message": "飞书机器人未启用"}
    app_id = (cfg.get("app_id") or "").strip()
    app_secret = (cfg.get("app_secret") or "").strip()
    if not app_id or not app_secret:
        return {"success": False, "message": "请先填写飞书 App ID 和 App Secret"}

    with _LOCK:
        if not force_restart and _STATE["status"] in ("connecting", "running"):
            th = _STATE.get("thread")
            if th is not None and th.is_alive():
                return {"success": True, "message": "飞书长连接已在运行中"}
        _STATE["generation"] += 1
        gen = _STATE["generation"]
        _STATE["status"] = "connecting"
        _STATE["message"] = "正在建立飞书长连接..."
        _STATE["last_error"] = ""
        th = threading.Thread(
            target=_ws_worker_loop,
            args=(app_id, app_secret, gen),
            daemon=True,
            name=f"feishu_ws_{gen}",
        )
        _STATE["thread"] = th
        th.start()

    return {"success": True, "message": "正在启动飞书长连接"}


def stop_feishu_bridge() -> dict[str, Any]:
    """标记停止当前飞书桥接（旧线程将在下次重连或进程退出时自然结束）。"""
    with _LOCK:
        _STATE["generation"] += 1
        _STATE["status"] = "stopped"
        _STATE["message"] = "已停用"
    return {"success": True, "message": "已停用飞书机器人"}


def auto_start_feishu_bridge_if_enabled() -> None:
    """应用启动时调用：若已配置且启用，则自动拉起飞书长连接。"""
    try:
        cfg = load_feishu_config()
        if cfg.get("enabled") and cfg.get("app_id") and cfg.get("app_secret"):
            start_feishu_bridge(force_restart=False)
    except Exception as exc:
        print(f"[Feishu] 自动启动失败: {exc}")
