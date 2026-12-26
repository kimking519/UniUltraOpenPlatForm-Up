"""AI Agent / 大模型多账号配置管理模块（独立 JSON 文件存储，不修改数据库表结构）。

支持 6 类 Agent 提供商：
- agy        : Antigravity (AGY / Gemini Pro)
- gemini_api : Google Gemini API
- kimi       : Kimi (Moonshot 开放平台)
- kimi_code  : Kimi Code (会员专属额度)
- deepseek   : DeepSeek
- qwen       : 通义千问 (DashScope OpenAI 兼容接口)

敏感密钥存放于 config/ai_agents.json（已加入 .gitignore，禁止提交至仓库）。
"""

from datetime import datetime
import json
import os
from pathlib import Path
from typing import Any, Optional
import uuid

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = PROJECT_ROOT / "config"
CONFIG_FILE = CONFIG_DIR / "ai_agents.json"

PROVIDER_CATALOG: dict[str, dict[str, Any]] = {
    "agy": {
        "key": "agy",
        "label": "Antigravity (AGY)",
        "auth_type": "agy_cli_or_key",
        "default_base_url": "",
        "default_model": "Gemini 4 Neon (Medium)",
        "models": [
            "Gemini 4 Neon (Low)",
            "Gemini 4 Neon (Medium)",
            "Gemini 4 Neon (High)",
            "Gemini 4 Neon (XHigh)",
            "Gemini 4 Carbon (Low)",
            "Gemini 4 Carbon (Medium)",
            "Gemini 4 Carbon (High)",
            "Gemini 4 Helium (Low)",
            "Gemini 4 Helium (Medium)",
            "Gemini 4 Helium (High)",
            "Gemini 4 Helium (XHigh)",
            "Gemini 4 Hydrogen (Low)",
            "Gemini 4 Hydrogen (Medium)",
            "Gemini 4 Hydrogen (High)",
            "Orchestrator (Neon)",
            "Orchestrator (Carbon)",
            "gemini-2.5-pro",
            "gemini-2.5-flash",
        ],
        "hint": "可记录多个 Gemini Pro 会员账号标识（不保存 Google 密码），或填入 SDK 调用所需的 API Key。",
    },
    "gemini_api": {
        "key": "gemini_api",
        "label": "Gemini API",
        "auth_type": "api_key",
        "default_base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "default_model": "gemini-2.5-pro",
        "models": ["gemini-2.5-pro", "gemini-2.5-flash", "gemini-2.0-flash"],
        "hint": "使用 Google AI Studio 签发的 API Key。",
    },
    "kimi": {
        "key": "kimi",
        "label": "Kimi (Moonshot)",
        "auth_type": "api_key",
        "default_base_url": "https://api.moonshot.cn/v1",
        "default_model": "kimi-k2-0711-preview",
        "models": ["kimi-k2-0711-preview", "moonshot-v1-8k", "moonshot-v1-32k", "moonshot-v1-128k"],
        "hint": "使用 Moonshot 开放平台 API Key（OpenAI 兼容接口）。",
    },
    "kimi_code": {
        "key": "kimi_code",
        "label": "Kimi Code (会员)",
        "short_label": "Kimi Code",
        "auth_type": "api_key",
        "default_base_url": "https://api.kimi.com/coding/v1",
        "default_model": "k3.2-flash",
        "models": [
            "k3.2-flash",
            "k3.1-pro",
            "kimi-for-coding",
            "k3.1-pro-highspeed",
            "kimi-for-coding-highspeed",
        ],
        "hint": "使用 Kimi Code 会员额度（非开放平台按量 Key）。Key 在 https://www.kimi.com/code/console 创建；Plus 推荐 k3.2-flash / k3.1-pro / kimi-for-coding，高速版需更高档位会员。",
    },
    "deepseek": {
        "key": "deepseek",
        "label": "DeepSeek",
        "auth_type": "api_key",
        "default_base_url": "https://api.deepseek.com",
        "default_model": "deepseek-chat",
        "models": ["deepseek-chat", "deepseek-reasoner"],
        "hint": "使用 DeepSeek 开放平台 API Key（OpenAI 兼容接口）。",
    },
    "qwen": {
        "key": "qwen",
        "label": "通义千问 (Qwen)",
        "auth_type": "api_key",
        "default_base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "default_model": "qwen-plus",
        "models": ["qwen-plus", "qwen-max", "qwen-turbo", "qwen-long"],
        "hint": "使用阿里云百炼 DashScope API Key（OpenAI 兼容接口）。",
    },
}

ROLE_SCOPES: list[dict[str, str]] = [
    {"value": "global", "label": "全局默认"},
    {"value": "901", "label": "901 AI CEO"},
    {"value": "902", "label": "902 需求与风控"},
    {"value": "903", "label": "903 寻源核价采购"},
    {"value": "904", "label": "904 商务报价与单证"},
    {"value": "905", "label": "905 财务核销"},
    {"value": "906", "label": "906 履约物流与售后"},
    {"value": "907", "label": "907 销售营销"},
]


def _now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def mask_api_key(key: str) -> str:
    """脱敏显示 API Key。"""
    s = (key or "").strip()
    if not s:
        return ""
    if len(s) <= 8:
        return "****" + s[-2:]
    return f"{s[:4]}****{s[-4:]}"


def _default_store() -> dict[str, Any]:
    return {"default_id": "", "accounts": []}


def _load_raw_store() -> dict[str, Any]:
    if not CONFIG_FILE.exists():
        return _default_store()
    try:
        with CONFIG_FILE.open("r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and isinstance(data.get("accounts"), list):
            return {"default_id": str(data.get("default_id") or ""), "accounts": data["accounts"]}
    except Exception:
        pass
    return _default_store()


def _save_raw_store(store: dict[str, Any]) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    tmp_path = CONFIG_FILE.with_suffix(".tmp")
    with tmp_path.open("w", encoding="utf-8") as f:
        json.dump(store, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, CONFIG_FILE)


def _sanitize_account(acc: dict[str, Any], default_id: str) -> dict[str, Any]:
    provider = acc.get("provider") or "agy"
    meta = PROVIDER_CATALOG.get(provider, {})
    raw_key = str(acc.get("api_key") or "")
    role_scope = str(acc.get("role_scope") or "global")
    role_label = next((r["label"] for r in ROLE_SCOPES if r["value"] == role_scope), role_scope)
    return {
        "id": acc.get("id") or "",
        "provider": provider,
        "provider_label": meta.get("label", provider),
        "name": acc.get("name") or "",
        "account_label": acc.get("account_label") or "",
        "has_api_key": bool(raw_key.strip()),
        "api_key_masked": mask_api_key(raw_key),
        "base_url": acc.get("base_url") or meta.get("default_base_url", ""),
        "model": acc.get("model") or meta.get("default_model", ""),
        "role_scope": role_scope,
        "role_scope_label": role_label,
        "priority": int(acc.get("priority") or 10),
        "enabled": bool(acc.get("enabled", True)),
        "is_default": acc.get("id") == default_id,
        "remark": acc.get("remark") or "",
        "updated_at": acc.get("updated_at") or "",
    }


def list_ai_agents(provider: str = "") -> dict[str, Any]:
    """返回脱敏后的 AI Agent 账号列表、默认 ID 以及提供商/岗位元数据。"""
    store = _load_raw_store()
    default_id = store.get("default_id") or ""
    accounts = store.get("accounts") or []
    if provider and provider in PROVIDER_CATALOG:
        accounts = [a for a in accounts if a.get("provider") == provider]
    sanitized = [_sanitize_account(a, default_id) for a in accounts]
    sanitized.sort(key=lambda x: (0 if x["is_default"] else 1, x["priority"], x["provider"], x["name"]))
    return {
        "default_id": default_id,
        "accounts": sanitized,
        "providers": list(PROVIDER_CATALOG.values()),
        "role_scopes": ROLE_SCOPES,
    }


def save_ai_agent(data: dict[str, Any]) -> tuple[bool, str, Optional[dict[str, Any]]]:
    """新增或编辑一个 AI Agent 账号配置。编辑时 api_key 留空则保留原值；支持多账号同时启用。"""
    provider = str(data.get("provider") or "agy").strip().lower()
    if provider not in PROVIDER_CATALOG:
        return False, f"不支持的提供商: {provider}", None

    name = str(data.get("name") or "").strip()
    if not name:
        return False, "请填写账号备注名称", None

    meta = PROVIDER_CATALOG[provider]
    store = _load_raw_store()
    accounts = store["accounts"]
    acc_id = str(data.get("id") or "").strip()
    now_str = _now_str()
    want_enabled = bool(data.get("enabled", True))
    want_default = bool(data.get("set_default", False))
    if want_default:
        want_enabled = True

    existing = next((a for a in accounts if a.get("id") == acc_id), None) if acc_id else None
    new_key = str(data.get("api_key") or "").strip()
    clear_key = bool(data.get("clear_api_key", False))

    if existing:
        existing["provider"] = provider
        existing["name"] = name
        existing["account_label"] = str(data.get("account_label") or "").strip()
        if clear_key:
            existing["api_key"] = ""
        elif new_key:
            existing["api_key"] = new_key
        existing["base_url"] = str(data.get("base_url") or meta["default_base_url"]).strip()
        existing["model"] = str(data.get("model") or meta["default_model"]).strip()
        existing["role_scope"] = str(data.get("role_scope") or "global").strip()
        existing["priority"] = max(1, min(999, int(data.get("priority") or 10)))
        existing["enabled"] = want_enabled
        existing["remark"] = str(data.get("remark") or "").strip()
        existing["updated_at"] = now_str
        target = existing
        msg = f"已更新账号配置「{name}」"
    else:
        target = {
            "id": f"ag_{uuid.uuid4().hex[:10]}",
            "provider": provider,
            "name": name,
            "account_label": str(data.get("account_label") or "").strip(),
            "api_key": "" if clear_key else new_key,
            "base_url": str(data.get("base_url") or meta["default_base_url"]).strip(),
            "model": str(data.get("model") or meta["default_model"]).strip(),
            "role_scope": str(data.get("role_scope") or "global").strip(),
            "priority": max(1, min(999, int(data.get("priority") or 10))),
            "enabled": want_enabled,
            "remark": str(data.get("remark") or "").strip(),
            "created_at": now_str,
            "updated_at": now_str,
        }
        accounts.append(target)
        msg = f"已新增账号配置「{name}」"

    if want_default or (want_enabled and not store.get("default_id")):
        store["default_id"] = target["id"]
    elif store.get("default_id") == target["id"] and not want_enabled:
        next_enabled = next((a for a in accounts if a.get("enabled", True)), None)
        store["default_id"] = next_enabled["id"] if next_enabled else ""

    _save_raw_store(store)
    return True, msg, _sanitize_account(target, store.get("default_id") or "")


def activate_ai_agent(account_id: str) -> tuple[bool, str]:
    """将指定账号设为默认账号（自动启用该账号，不影响其他已启用账号）。"""
    aid = (account_id or "").strip()
    store = _load_raw_store()
    target = next((a for a in store["accounts"] if a.get("id") == aid), None)
    if not target:
        return False, "未找到该账号配置"
    target["enabled"] = True
    target["updated_at"] = _now_str()
    store["default_id"] = aid
    _save_raw_store(store)
    return True, f"已将「{target.get('name')}」设为默认账号"


def toggle_ai_agent(account_id: str, enabled: bool) -> tuple[bool, str]:
    """启用或停用指定账号配置（支持同时启用多个账号）。"""
    aid = (account_id or "").strip()
    store = _load_raw_store()
    target = next((a for a in store["accounts"] if a.get("id") == aid), None)
    if not target:
        return False, "未找到该账号配置"
    target["enabled"] = bool(enabled)
    target["updated_at"] = _now_str()
    if enabled:
        if not store.get("default_id"):
            store["default_id"] = aid
        _save_raw_store(store)
        return True, f"已启用「{target.get('name')}」"
    else:
        if store.get("default_id") == aid:
            next_enabled = next((a for a in store["accounts"] if a.get("enabled", True)), None)
            store["default_id"] = next_enabled["id"] if next_enabled else ""
        _save_raw_store(store)
        return True, f"已停用「{target.get('name')}」"


def delete_ai_agent(account_id: str) -> tuple[bool, str]:
    """删除指定账号配置。"""
    aid = (account_id or "").strip()
    store = _load_raw_store()
    before = len(store["accounts"])
    store["accounts"] = [a for a in store["accounts"] if a.get("id") != aid]
    if len(store["accounts"]) == before:
        return False, "未找到该账号配置"
    if store.get("default_id") == aid:
        next_enabled = next((a for a in store["accounts"] if a.get("enabled", True)), None)
        store["default_id"] = next_enabled["id"] if next_enabled else ""
    _save_raw_store(store)
    return True, "账号配置已删除"


def list_enabled_ai_models() -> list[dict[str, Any]]:
    """返回所有已启用的 AI 账号摘要（供邮件等业务页下拉选择，不含任何密钥）。"""
    store = _load_raw_store()
    default_id = store.get("default_id") or ""
    items = []
    for a in store.get("accounts") or []:
        if not a.get("enabled", True):
            continue
        provider = str(a.get("provider") or "agy").strip().lower()
        meta = PROVIDER_CATALOG.get(provider, {})
        items.append({
            "id": a.get("id", ""),
            "name": a.get("name", ""),
            "provider": provider,
            "provider_label": meta.get("label", provider),
            "model": a.get("model") or meta.get("default_model", ""),
            "is_default": (a.get("id") == default_id),
            "priority": int(a.get("priority") or 10),
        })
    items.sort(key=lambda x: (0 if x["provider"] == "agy" else 1, 0 if x["is_default"] else 1, x["priority"], x["name"]))
    return items


def get_active_ai_agent(
    role_scope: str = "global",
    provider: str = "",
    prefer_provider: str = "",
    account_id: str = "",
) -> Optional[dict[str, Any]]:
    """供内部后端调用：支持按 account_id 精确指定、优先指定 provider（如邮件优先 AGY），否则按岗位绑定、默认账号、优先级返回完整配置（含明文 Key）。"""
    store = _load_raw_store()
    enabled = [a for a in store["accounts"] if a.get("enabled", True)]
    aid = (account_id or "").strip()
    if aid:
        return next((a for a in enabled if a.get("id") == aid), None)
    if provider:
        enabled = [a for a in enabled if str(a.get("provider") or "").lower() == provider.lower()]
    if not enabled:
        return None

    default_id = store.get("default_id") or ""

    def _pick(pool: list[dict[str, Any]]) -> dict[str, Any]:
        if role_scope and role_scope != "global":
            scoped = [a for a in pool if a.get("role_scope") == role_scope]
            if scoped:
                scoped.sort(key=lambda a: int(a.get("priority") or 10))
                return scoped[0]
        default_acc = next((a for a in pool if a.get("id") == default_id), None)
        if default_acc:
            return default_acc
        ordered = sorted(pool, key=lambda a: int(a.get("priority") or 10))
        return ordered[0]

    if prefer_provider and not provider:
        preferred = [a for a in enabled if str(a.get("provider") or "").lower() == prefer_provider.lower()]
        if preferred:
            return _pick(preferred)

    return _pick(enabled)


def test_ai_agent(account_id: str) -> tuple[bool, str, dict[str, Any]]:
    """测试指定 AI Agent 账号配置是否有效（返回 success, message, meta）。"""
    import shutil
    import subprocess
    import time
    import urllib.error
    import urllib.request

    aid = (account_id or "").strip()
    store = _load_raw_store()
    acc = next((a for a in store["accounts"] if a.get("id") == aid), None)
    if not acc:
        return False, "未找到该账号配置", {}

    provider = str(acc.get("provider") or "agy").strip().lower()
    meta = PROVIDER_CATALOG.get(provider, {})
    api_key = str(acc.get("api_key") or "").strip()
    base_url = str(acc.get("base_url") or meta.get("default_base_url") or "").strip().rstrip("/")
    model = str(acc.get("model") or meta.get("default_model") or "").strip()

    t0 = time.time()

    # 1. AGY CLI 模式（未填 API Key）
    if provider == "agy" and not api_key:
        agy_bin = shutil.which("agy")
        if not agy_bin:
            return False, "本机未找到 agy 命令，请先安装并登录 agy CLI，或在该账号中填入 API Key", {}
        try:
            proc = subprocess.run(
                [agy_bin, "--version"],
                capture_output=True,
                text=True,
                timeout=8,
            )
            latency_ms = int((time.time() - t0) * 1000)
            out = (proc.stdout or proc.stderr or "").strip().splitlines()
            ver = out[0] if out else "已检测到"
            if proc.returncode == 0:
                return True, f"agy CLI 可用（{ver}，耗时 {latency_ms}ms）", {"latency_ms": latency_ms, "version": ver}
            return False, f"agy CLI 执行异常（返回码 {proc.returncode}）：{ver}", {"latency_ms": latency_ms}
        except Exception as e:
            return False, f"检测 agy CLI 失败: {e}", {}

    # 2. API Key 模式（OpenAI 兼容 chat/completions 最小请求）
    if not api_key:
        return False, "未填写 API Key，请先编辑该账号填入 Key 后再测试", {}
    if not base_url:
        base_url = "https://generativelanguage.googleapis.com/v1beta/openai"

    endpoint = base_url if base_url.endswith("/chat/completions") else f"{base_url}/chat/completions"
    payload = json.dumps({
        "model": model,
        "messages": [{"role": "user", "content": "hi"}],
        "max_tokens": 256 if provider == "kimi_code" else 5,
    }).encode("utf-8")

    req = urllib.request.Request(
        endpoint,
        data=payload,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
            "User-Agent": "UniUltraERP/1.0",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            latency_ms = int((time.time() - t0) * 1000)
            body_text = resp.read().decode("utf-8", errors="replace")
            try:
                body = json.loads(body_text)
                reply = (body.get("choices") or [{}])[0].get("message", {}).get("content", "")
            except Exception:
                reply = ""
            extra = f"，回复: {reply.strip()[:20]}" if reply and reply.strip() else ""
            return True, f"连接成功（HTTP {resp.status}，模型 {model}，耗时 {latency_ms}ms{extra}）", {"latency_ms": latency_ms, "status": resp.status}
    except urllib.error.HTTPError as e:
        latency_ms = int((time.time() - t0) * 1000)
        err_body = ""
        try:
            err_body = e.read().decode("utf-8", errors="replace")[:200]
        except Exception:
            pass
        return False, f"请求失败（HTTP {e.code}，耗时 {latency_ms}ms）：{err_body or e.reason}", {"latency_ms": latency_ms, "status": e.code}
    except Exception as e:
        latency_ms = int((time.time() - t0) * 1000)
        return False, f"连接失败（耗时 {latency_ms}ms）：{e}", {"latency_ms": latency_ms}


def fetch_provider_models(
    provider: str,
    base_url: str = "",
    api_key: str = "",
    account_id: str = "",
) -> tuple[bool, str, list[str], str]:
    """动态获取指定提供商的全部可用模型列表。

    返回: (success, message, models, source)
    source: 'api' | 'preset'
    """
    import urllib.error
    import urllib.request

    prov = (provider or "agy").strip().lower()
    if prov not in PROVIDER_CATALOG:
        return False, f"不支持的提供商: {prov}", [], "preset"

    meta = PROVIDER_CATALOG[prov]
    preset_models = list(meta.get("models") or [])

    resolved_key = (api_key or "").strip()
    resolved_url = (base_url or meta.get("default_base_url") or "").strip().rstrip("/")

    # 编辑态留空 API Key 时复用已保存的 Key
    if not resolved_key and account_id:
        store = _load_raw_store()
        existing = next((a for a in store["accounts"] if a.get("id") == account_id.strip()), None)
        if existing:
            resolved_key = str(existing.get("api_key") or "").strip()
            if not base_url:
                resolved_url = str(existing.get("base_url") or meta.get("default_base_url") or "").strip().rstrip("/")

    # AGY CLI 模式（无 API Key）直接返回全量内置预设
    if prov == "agy" and not resolved_key:
        return True, f"AGY CLI 模式：已加载 {len(preset_models)} 个预设模型", preset_models, "preset"

    if not resolved_key:
        return False, "请先填写 API Key 再点击获取模型（当前显示预设模型）", preset_models, "preset"

    if not resolved_url:
        resolved_url = "https://generativelanguage.googleapis.com/v1beta/openai"

    # 若用户误填了 /chat/completions 后缀，自动修正为根路径再拼 /models
    if resolved_url.endswith("/chat/completions"):
        resolved_url = resolved_url[: -len("/chat/completions")]
    endpoint = resolved_url if resolved_url.endswith("/models") else f"{resolved_url}/models"

    req = urllib.request.Request(
        endpoint,
        method="GET",
        headers={
            "Authorization": f"Bearer {resolved_key}",
            "User-Agent": "UniUltraERP/1.0",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            body = json.loads(raw)
            items = body.get("data") if isinstance(body, dict) else None
            if items is None and isinstance(body, dict):
                items = body.get("models")
            models: list[str] = []
            seen = set()
            for item in (items or []):
                mid = ""
                if isinstance(item, dict):
                    mid = str(item.get("id") or item.get("name") or "").strip()
                elif isinstance(item, str):
                    mid = item.strip()
                if mid.startswith("models/"):
                    mid = mid[len("models/"):]
                if mid and mid not in seen:
                    seen.add(mid)
                    models.append(mid)
            models.sort(key=lambda s: s.lower())
            if not models:
                return False, "接口返回空模型列表，已保留预设模型", preset_models, "preset"
            if prov == "kimi_code":
                merged = models + [m for m in preset_models if m not in models]
                return True, f"已获取 {len(models)} 个接口模型，并合并官方模型 ID 供按套餐选择", merged, "api"
            return True, f"已动态获取 {len(models)} 个可用模型", models, "api"
    except urllib.error.HTTPError as e:
        err_body = ""
        try:
            err_body = e.read().decode("utf-8", errors="replace")[:160]
        except Exception:
            pass
        if prov == "kimi_code":
            return True, "已加载 Kimi Code 官方模型列表（接口未提供 /models，请按会员档位选择）", preset_models, "preset"
        return False, f"获取失败（HTTP {e.code}）：{err_body or e.reason}", preset_models, "preset"
    except Exception as e:
        if prov == "kimi_code":
            return True, "已加载 Kimi Code 官方模型列表（请按会员档位选择）", preset_models, "preset"
        return False, f"获取失败：{e}", preset_models, "preset"


def is_reasoning_model(provider: str, model: str) -> bool:
    """判断是否为默认开启思考链(reasoning_content)的模型，思考 token 会计入 max_tokens。"""
    p = (provider or "").strip().lower()
    m = (model or "").strip().lower()
    if p == "kimi_code":
        return True
    if any(tag in m for tag in ("thinking", "reasoner", "deepseek-flash", "k2.5", "k2.6", "qwq", "-r1")):
        return True
    if m.startswith(("o1", "o3", "o4")):
        return True
    if p == "kimi" and any(tag in m for tag in ("k2.5", "k2.6")):
        return True
    return False


def resolve_model_temperature(provider: str, model: str, requested: float = 0.2) -> Optional[float]:
    """按提供商与模型规则规范化 temperature（如 Kimi k2.5/k2.6/thinking 仅允许 temperature=1）。"""
    p = (provider or "").strip().lower()
    m = (model or "").strip().lower()
    if p == "kimi_code":
        # Kimi Code 推理模型默认开启思考且对 temperature 有限制，省略该字段由服务端使用默认值
        return None
    if p == "kimi" or m.startswith("kimi-"):
        # Moonshot Kimi k2.5 / k2.6 / thinking 等推理系模型仅允许 temperature=1
        if any(tag in m for tag in ("k2.5", "k2.6", "thinking")):
            return 1
    if "reasoner" in m or m.startswith(("o1", "o3", "o4")):
        return None
    return requested


def _format_agy_cli_error(err: str, returncode: int) -> tuple[str, bool]:
    """根据 agy CLI stderr 分类返回友好提示，并标记是否为网络/代理导致的连接失败。"""
    detail = (err or "").strip()
    low = detail.lower()
    net_markers = (
        "eof",
        "eligibility check failed",
        "googleapis.com",
        "connection refused",
        "connection reset",
        "timed out",
        "timeout",
        "no such host",
        "dial tcp",
        "tls",
        "proxy",
        "network is unreachable",
    )
    is_net = any(k in low for k in net_markers)
    short_detail = detail[:180] if detail else f"返回码 {returncode}"
    if is_net:
        return (
            f"AGY CLI 无法连接 Google 服务（{short_detail}）。"
            "请检查本机代理/VPN（开启 TUN 或系统代理），或在下拉框中切换为 Kimi / DeepSeek 等国内模型。",
            True,
        )
    if "not logged in" in low or "login" in low or "unauthenticated" in low or "unauthorized" in low:
        return (
            f"AGY CLI 登录状态已失效（{short_detail}）。请先在终端重新登录 agy，或切换为其他已启用模型。",
            False,
        )
    return (
        f"AGY CLI 调用失败（{short_detail}）。请检查 agy 状态，或切换为 Kimi / DeepSeek / 通义千问 / Gemini API。",
        False,
    )


def _pick_fallback_agent(exclude_provider: str) -> Optional[dict[str, Any]]:
    """当优先通道（如 AGY）因网络/代理不可用时，挑选一个其他已启用账号作为自动兜底。"""
    store = _load_raw_store()
    ex = (exclude_provider or "").strip().lower()
    candidates = [
        a for a in store.get("accounts") or []
        if a.get("enabled", True) and str(a.get("provider") or "").strip().lower() != ex
    ]
    if not candidates:
        return None
    default_id = store.get("default_id") or ""
    default_acc = next((a for a in candidates if a.get("id") == default_id), None)
    if default_acc:
        return default_acc
    candidates.sort(key=lambda a: int(a.get("priority") or 10))
    return candidates[0]


def call_active_ai_agent(
    system_prompt: str,
    user_prompt: str,
    max_tokens: int = 2400,
    temperature: float = 0.2,
    timeout: int = 60,
    prefer_provider: str = "",
    account_id: str = "",
    allow_tools: bool = False,
) -> tuple[bool, str, dict[str, Any]]:
    """调用 /settings 中启用的 AI Agent 生成文本回复（支持按 account_id 指定或通过 prefer_provider 优先指定通道）。

    返回: (success, content_or_error, meta)
    """
    import shutil
    import subprocess
    import time
    import urllib.error
    import urllib.request

    explicit_account_id = (account_id or "").strip()
    acc = get_active_ai_agent(prefer_provider=prefer_provider, account_id=explicit_account_id)
    if not acc:
        if explicit_account_id:
            return False, "所选 AI 模型账号已停用或不存在，请重新选择模型或在「系统设置」中启用。", {}
        return False, "当前没有启用的 AI Agent，请先到「系统设置 → AI Agent / 模型多账号设置」启用一个账号。", {}

    provider = str(acc.get("provider") or "agy").strip().lower()
    meta_def = PROVIDER_CATALOG.get(provider, {})
    acc_name = acc.get("name") or provider
    api_key = str(acc.get("api_key") or "").strip()
    base_url = str(acc.get("base_url") or meta_def.get("default_base_url") or "").strip().rstrip("/")
    model = str(acc.get("model") or meta_def.get("default_model") or "").strip()
    call_meta: dict[str, Any] = {
        "account_name": acc_name,
        "provider": provider,
        "provider_label": meta_def.get("label", provider),
        "model": model,
    }
    t0 = time.time()

    def _try_fallback(reason_msg: str) -> Optional[tuple[bool, str, dict[str, Any]]]:
        """仅在未显式锁定账号（默认优先模式）时自动回退到其他已启用模型。"""
        if explicit_account_id or not prefer_provider:
            return None
        fb = _pick_fallback_agent(exclude_provider=provider)
        if not fb or not fb.get("id"):
            return None
        ok_fb, text_fb, meta_fb = call_active_ai_agent(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            max_tokens=max_tokens,
            temperature=temperature,
            timeout=timeout,
            prefer_provider="",
            account_id=str(fb["id"]),
            allow_tools=allow_tools,
        )
        if ok_fb:
            meta_fb["fallback_from"] = acc_name
            meta_fb["fallback_reason"] = reason_msg
            return True, text_fb, meta_fb
        return None

    # 1. AGY CLI 模式（未填 API Key）
    if provider == "agy" and not api_key:
        agy_bin = shutil.which("agy")
        if not agy_bin:
            msg = "当前启用的是 AGY CLI 模式，但本机未找到 agy 命令。请先安装登录或切换为 API Key 账号。"
            fb_res = _try_fallback(msg)
            if fb_res is not None:
                return fb_res
            return False, msg, call_meta
        if allow_tools:
            prompt_text = f"{system_prompt}\n\n{user_prompt}"
        else:
            prompt_text = (
                "【执行约束】请仅根据下方提供的邮件/文本上下文直接输出最终结果，"
                "不要调用任何 MCP 工具、文件读写或终端命令。\n\n"
                f"{system_prompt}\n\n{user_prompt}"
            )
        # AGY CLI 每次冷启动语言服务与插件约需 35~45 秒，超时下限提升至 150 秒；
        # 附加 --dangerously-skip-permissions 防止无头模式下触发 mcp 权限自动拒绝导致无输出
        cli_timeout = max(int(timeout or 45), 150)
        try:
            proc = subprocess.run(
                [
                    agy_bin,
                    "-p",
                    prompt_text,
                    "--effort",
                    "low",
                    "--disable-slash-commands",
                    "--dangerously-skip-permissions",
                ],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=cli_timeout,
            )
            call_meta["latency_ms"] = int((time.time() - t0) * 1000)
            out = (proc.stdout or "").strip()
            err = (proc.stderr or "").strip()
            if proc.returncode == 0 and out:
                return True, out, call_meta
            err_msg, is_net = _format_agy_cli_error(err, proc.returncode)
            if is_net:
                fb_res = _try_fallback(err_msg)
                if fb_res is not None:
                    return fb_res
            return False, err_msg, call_meta
        except Exception as e:
            call_meta["latency_ms"] = int((time.time() - t0) * 1000)
            err_msg = f"调用 AGY CLI 失败：{e}"
            fb_res = _try_fallback(err_msg)
            if fb_res is not None:
                return fb_res
            return False, err_msg, call_meta

    # 2. API Key 模式（OpenAI 兼容 chat/completions）
    if not api_key:
        return False, f"当前启用的账号「{acc_name}」未填写 API Key，请先到「系统设置」中补充。", call_meta
    if not base_url:
        base_url = "https://generativelanguage.googleapis.com/v1beta/openai"

    # 推理/思考模型（如 Kimi k2.6、DeepSeek flash/reasoner）的思考链计入 max_tokens，需确保足够预算与超时
    reasoning_flag = is_reasoning_model(provider, model)
    eff_max_tokens = max(int(max_tokens or 2400), 4096) if reasoning_flag else max(int(max_tokens or 2400), 1200)
    eff_timeout = max(int(timeout or 60), 90) if reasoning_flag else int(timeout or 60)

    endpoint = base_url if base_url.endswith("/chat/completions") else f"{base_url}/chat/completions"
    req_obj: dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "max_tokens": eff_max_tokens,
    }
    eff_temp = resolve_model_temperature(provider, model, temperature)
    if eff_temp is not None:
        req_obj["temperature"] = eff_temp

    def _post_chat(body_obj: dict[str, Any], req_timeout: int = eff_timeout) -> str:
        req = urllib.request.Request(
            endpoint,
            data=json.dumps(body_obj).encode("utf-8"),
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {api_key}",
                "User-Agent": "UniUltraERP/1.0",
            },
        )
        with urllib.request.urlopen(req, timeout=req_timeout) as resp:
            return resp.read().decode("utf-8", errors="replace")

    try:
        try:
            body_text = _post_chat(req_obj)
        except urllib.error.HTTPError as first_err:
            first_body = ""
            try:
                first_body = first_err.read().decode("utf-8", errors="replace")[:300]
            except Exception:
                pass
            if first_err.code == 400 and "temperature" in first_body.lower():
                retry_obj = dict(req_obj)
                if "only 1 is allowed" in first_body.lower():
                    retry_obj["temperature"] = 1
                else:
                    retry_obj.pop("temperature", None)
                body_text = _post_chat(retry_obj)
                req_obj = retry_obj
            else:
                call_meta["latency_ms"] = int((time.time() - t0) * 1000)
                return False, f"AI 请求失败（HTTP {first_err.code}）：{first_body or first_err.reason}", call_meta

        body = json.loads(body_text)
        choice0 = (body.get("choices") or [{}])[0]
        msg0 = choice0.get("message") or {}
        content = (msg0.get("content") or "").strip()
        reasoning = (msg0.get("reasoning_content") or "").strip()
        finish_reason = str(choice0.get("finish_reason") or "").lower()

        # 若未知推理模型思考链耗尽了 max_tokens 导致正文为空或被截断，自动加倍预算重试一次
        if finish_reason == "length" and reasoning and not content:
            retry_obj = dict(req_obj)
            retry_obj["max_tokens"] = max(eff_max_tokens * 2, 8192)
            body_text = _post_chat(retry_obj, req_timeout=max(eff_timeout, 120))
            body = json.loads(body_text)
            choice0 = (body.get("choices") or [{}])[0]
            msg0 = choice0.get("message") or {}
            content = (msg0.get("content") or "").strip()
            reasoning = (msg0.get("reasoning_content") or "").strip()

        call_meta["latency_ms"] = int((time.time() - t0) * 1000)
        if not content:
            if reasoning:
                return False, "模型思考过程耗尽了输出长度上限，未生成最终正文，请重试或在设置中更换更快模型。", call_meta
            return False, "AI 接口返回空内容，请检查模型设置。", call_meta
        return True, content, call_meta
    except urllib.error.HTTPError as e:
        call_meta["latency_ms"] = int((time.time() - t0) * 1000)
        err_body = ""
        try:
            err_body = e.read().decode("utf-8", errors="replace")[:220]
        except Exception:
            pass
        return False, f"AI 请求失败（HTTP {e.code}）：{err_body or e.reason}", call_meta
    except Exception as e:
        call_meta["latency_ms"] = int((time.time() - t0) * 1000)
        return False, f"AI 连接失败：{e}", call_meta


# ============ 邮件 AI 分析结果本地持久化缓存（不改数据库表结构） ============

ANALYSIS_CACHE_FILE = CONFIG_DIR / "mail_ai_analysis_cache.json"


def _load_analysis_cache() -> dict[str, Any]:
    if not ANALYSIS_CACHE_FILE.exists():
        return {}
    try:
        with ANALYSIS_CACHE_FILE.open("r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def get_mail_analysis_cache(mail_id: int) -> Optional[dict[str, Any]]:
    """读取指定邮件最近一次的 AI 分析结果。"""
    cache = _load_analysis_cache()
    item = cache.get(str(mail_id))
    return item if isinstance(item, dict) else None


def save_mail_analysis_cache(mail_id: int, analysis: dict[str, Any], meta: dict[str, Any]) -> dict[str, Any]:
    """保存指定邮件最近一次的 AI 分析结果，并记录分析时间戳。"""
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    cache = _load_analysis_cache()
    record = {
        "success": True,
        "analysis": analysis,
        "meta": meta or {},
        "analyzed_at": _now_str(),
    }
    cache[str(mail_id)] = record
    tmp_path = ANALYSIS_CACHE_FILE.with_suffix(".tmp")
    with tmp_path.open("w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, ANALYSIS_CACHE_FILE)
    return record
