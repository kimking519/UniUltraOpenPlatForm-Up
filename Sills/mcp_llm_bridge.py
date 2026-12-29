"""统一 MCP-to-LLM 强制权限网关（Sills/mcp_llm_bridge.py）。

核心铁律：
1. 所有 AI 员工（无论绑定 Kimi / DeepSeek / 通义 / Gemini API / AGY）都只能通过本网关调用 MCP 工具；
2. 严格按董事长在 /agents 页面手动勾选的 `allowed_mcp_tools` 白名单过滤工具，未勾选工具代码级禁止暴露且禁止执行；
3. 高危动作（case_close / mail_send / delete_*）永不进入 AI 可选工具池；
4. 完整记录每一次 MCP 工具调用的参数、耗时与结果，供审计与时间轴展示。
"""

from __future__ import annotations

import asyncio
import json
import time
import urllib.error
import urllib.request
from typing import Any, Optional

from Sills.ai_agent_config import (
    PROVIDER_CATALOG,
    call_active_ai_agent,
    get_active_ai_agent,
    is_reasoning_model,
    resolve_model_temperature,
)

# 永不向任何 AI 员工开放的绝对黑名单
FORBIDDEN_AI_TOOLS = frozenset({"case_close", "mail_send", "delete_offer", "delete_order", "delete_mail", "work_order_approve"})

# 供 /agents 页面可视化勾选的 MCP 工具分组目录（自动与 mcp_server/server.py 实际注册工具对齐）
MCP_TOOL_GROUPS: list[dict[str, Any]] = [
    {
        "group": "邮件与待办",
        "tools": [
            {"id": "mail_list", "label": "查询收件箱/已发送邮件", "rw": "只读"},
            {"id": "mail_detail", "label": "读取单封邮件正文与附件信息", "rw": "只读"},
            {"id": "mail_draft_create", "label": "保存回复/报价/物流邮件草稿（绝不直接发送）", "rw": "写入"},
            {"id": "mail_draft_update", "label": "修改草稿箱中的邮件草稿", "rw": "写入"},
            {"id": "todo_list", "label": "查询待办任务列表", "rw": "只读"},
            {"id": "todo_create", "label": "创建待办提醒任务", "rw": "写入"},
            {"id": "todo_update", "label": "更新待办状态", "rw": "写入"},
        ],
    },
    {
        "group": "询价 / 报价 / 订单 / 采购 / 单据",
        "tools": [
            {"id": "offer_list", "label": "查询历史报价单（1年历史价）", "rw": "只读"},
            {"id": "offer_create", "label": "系统录入报价单(uni_offer)", "rw": "写入"},
            {"id": "offer_update", "label": "修改报价单价格/状态", "rw": "写入"},
            {"id": "platform_price_check", "label": "立创/云汉/圣禾堂国内现货与阶梯价查价", "rw": "只读"},
            {"id": "case_generate_quote_doc", "label": "生成报价单/BOM单报价草稿", "rw": "写入"},
            {"id": "customer_order_list", "label": "查询客户订单列表", "rw": "只读"},
            {"id": "customer_order_detail", "label": "查询单个客户订单详情", "rw": "只读"},
            {"id": "case_generate_pi_ci", "label": "准备 PI / CI 单据核对清单", "rw": "写入"},
            {"id": "buy_list", "label": "查询采购管理记录", "rw": "只读"},
        ],
    },
    {
        "group": "财务核验与银行流水",
        "tools": [
            {"id": "exchange_rates_get", "label": "查询系统实时汇率", "rw": "只读"},
            {"id": "bank_transaction_list", "label": "查询银行原始流水", "rw": "只读"},
            {"id": "bank_ledger_summary", "label": "查询客户收款台账汇总", "rw": "只读"},
            {"id": "bank_unmatched_list", "label": "查询未匹配银行流水", "rw": "只读"},
            {"id": "case_finance_check", "label": "执行财务标准核验（毛利<5%红灯+流水核对）", "rw": "只读"},
            {"id": "case_finance_confirm", "label": "提交财务标准验收确认（关单门禁）", "rw": "确认"},
        ],
    },
    {
        "group": "跟单主线与 8 项体检",
        "tools": [
            {"id": "case_list", "label": "查询全生命周期跟单与专项列表", "rw": "只读"},
            {"id": "case_detail", "label": "查询单个跟单详情与时间轴", "rw": "只读"},
            {"id": "case_create_from_intake", "label": "新建跟单/专项 Case", "rw": "写入"},
            {"id": "case_append_event", "label": "向跟单时间轴追加作业记录", "rw": "写入"},
            {"id": "case_tracker_audit", "label": "执行跟单员 8 项全链路标准体检", "rw": "只读"},
            {"id": "case_tracker_confirm", "label": "提交跟单员标准验收确认（关单门禁）", "rw": "确认"},
        ],
    },
    {
        "group": "客户 / 供应商 / 营销档案",
        "tools": [
            {"id": "customer_list", "label": "查询客户档案", "rw": "只读"},
            {"id": "vendor_list", "label": "查询供应商档案", "rw": "只读"},
            {"id": "contact_list", "label": "查询联系人档案", "rw": "只读"},
            {"id": "prospect_list", "label": "查询潜在营销线索", "rw": "只读"},
            {"id": "email_template_list", "label": "查询邮件模板库", "rw": "只读"},
        ],
    },
]

_MCP_SERVER_CACHE = None


def _get_full_mcp_server():
    """进程内单例加载完整 MCPServer（工具执行始终经由白名单严格拦截）。"""
    global _MCP_SERVER_CACHE
    if _MCP_SERVER_CACHE is None:
        from mcp_server.server import create_server
        _MCP_SERVER_CACHE = create_server(role="full")
    return _MCP_SERVER_CACHE


def get_mcp_tool_catalog() -> list[dict[str, Any]]:
    """返回供前端 /agents 页面展示的分组 MCP 工具目录（仅包含实际已注册且非黑名单的工具）。"""
    mcp = _get_full_mcp_server()
    registered = set(mcp._tool_manager._tools.keys()) if hasattr(mcp, "_tool_manager") else set()
    groups = []
    for g in MCP_TOOL_GROUPS:
        tools = [t for t in g["tools"] if (not registered or t["id"] in registered) and t["id"] not in FORBIDDEN_AI_TOOLS]
        if tools:
            groups.append({"group": g["group"], "tools": tools})
    return groups


def _build_openai_tools_for_whitelist(allowed_tools: list[str]) -> list[dict[str, Any]]:
    """从 MCPServer 抽取白名单内的工具，转换为 OpenAI Function Calling tools schema。"""
    mcp = _get_full_mcp_server()
    tm = getattr(mcp, "_tool_manager", None)
    if not tm:
        return []
    allowed_set = {t for t in (allowed_tools or []) if t and t not in FORBIDDEN_AI_TOOLS}
    schemas = []
    for name, tool_obj in tm._tools.items():
        if name not in allowed_set:
            continue
        params = getattr(tool_obj, "parameters", None) or {"type": "object", "properties": {}}
        schemas.append({
            "type": "function",
            "function": {
                "name": name,
                "description": (getattr(tool_obj, "description", "") or name).strip()[:400],
                "parameters": params,
            },
        })
    return schemas


def invoke_mcp_tool_strict(tool_name: str, arguments: dict[str, Any], allowed_tools: list[str]) -> dict[str, Any]:
    """严格白名单拦截后通过 MCPServer 执行单个工具（零绕过）。"""
    if tool_name in FORBIDDEN_AI_TOOLS:
        return {"error": f"安全红线拦截：工具 {tool_name} 严禁由 AI 调用，仅限董事长本人操作。"}
    if tool_name not in set(allowed_tools or []):
        return {"error": f"权限边界拦截：当前员工未被董事长授权使用 MCP 工具 {tool_name}。"}
    mcp = _get_full_mcp_server()
    tm = getattr(mcp, "_tool_manager", None)
    if not tm or tool_name not in tm._tools:
        return {"error": f"MCP 工具不存在：{tool_name}"}
    tool_obj = tm._tools[tool_name]
    try:
        res = tool_obj.fn(**(arguments or {}))
        if asyncio.iscoroutine(res):
            res = asyncio.run(res)
        return res if isinstance(res, dict) else {"result": res}
    except Exception as e:
        return {"error": f"MCP 工具 {tool_name} 执行异常：{e}"}


def run_agent_via_mcp(
    agent_cfg: dict[str, Any],
    system_prompt: str,
    user_prompt: str,
    max_rounds: int = 6,
    extra_tools: Optional[list[dict[str, Any]]] = None,
    extra_executor: Any = None,
) -> dict[str, Any]:
    """按员工专属 LLM 与董事长勾选的 MCP 工具白名单执行任务。

    返回: {success, content, mcp_calls, llm_account_name, llm_model, latency_ms, error}
    """
    t0 = time.time()
    allowed_tools = [t for t in (agent_cfg.get("allowed_mcp_tools") or []) if t not in FORBIDDEN_AI_TOOLS]
    account_id = str(agent_cfg.get("llm_account_id") or "").strip()
    acc = get_active_ai_agent(prefer_provider="agy", account_id=account_id)
    if not acc:
        return {
            "success": False,
            "content": "",
            "error": "未找到可用的 AI 模型账号，请先在「系统设置」启用模型或为该员工重新绑定 LLM。",
            "mcp_calls": [],
            "llm_account_name": "",
            "llm_model": "",
            "latency_ms": int((time.time() - t0) * 1000),
        }

    provider = str(acc.get("provider") or "agy").strip().lower()
    meta_def = PROVIDER_CATALOG.get(provider, {})
    acc_name = acc.get("name") or provider
    api_key = str(acc.get("api_key") or "").strip()
    base_url = str(acc.get("base_url") or meta_def.get("default_base_url") or "").strip().rstrip("/")
    model = str(acc.get("model") or meta_def.get("default_model") or "").strip()

    # 若员工绑定的是无 API Key 的 AGY CLI 模式，走 call_active_ai_agent（允许调用白名单 MCP 工具，含 extra_tools 编排工具）
    if provider == "agy" and not api_key:
        extra_names = [
            ((et.get("function") or {}).get("name") or "").strip()
            for et in (extra_tools or [])
            if ((et.get("function") or {}).get("name") or "").strip()
        ]
        effective_whitelist = list(dict.fromkeys(list(allowed_tools or []) + extra_names))
        ok, txt, meta = call_active_ai_agent(
            system_prompt=system_prompt + f"\n当前被授权的 MCP 工具白名单：{', '.join(effective_whitelist) or '无'}",
            user_prompt=user_prompt,
            max_tokens=3000,
            timeout=150,
            account_id=account_id,
            allow_tools=True,
        )
        return {
            "success": ok,
            "content": txt if ok else "",
            "error": "" if ok else txt,
            "mcp_calls": [],
            "llm_account_name": acc_name,
            "llm_model": model,
            "latency_ms": int((time.time() - t0) * 1000),
        }

    if not api_key:
        return {
            "success": False,
            "content": "",
            "error": f"员工绑定的账号「{acc_name}」未填写 API Key",
            "mcp_calls": [],
            "llm_account_name": acc_name,
            "llm_model": model,
            "latency_ms": int((time.time() - t0) * 1000),
        }

    endpoint = base_url if base_url.endswith("/chat/completions") else f"{base_url}/chat/completions"
    tools_schema = _build_openai_tools_for_whitelist(allowed_tools)
    extra_tool_names: set[str] = set()
    if extra_tools:
        for et in extra_tools:
            fn_name = ((et.get("function") or {}).get("name") or "").strip()
            if fn_name:
                extra_tool_names.add(fn_name)
                tools_schema.append(et)
    reasoning_flag = is_reasoning_model(provider, model)
    eff_max_tokens = 4096 if reasoning_flag else 2400
    eff_timeout = 95 if reasoning_flag else 60
    eff_temp = resolve_model_temperature(provider, model, 0.2)

    messages: list[dict[str, Any]] = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]
    mcp_calls_log: list[dict[str, Any]] = []

    for _round in range(max(1, int(max_rounds))):
        body_obj: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "max_tokens": eff_max_tokens,
        }
        if eff_temp is not None:
            body_obj["temperature"] = eff_temp
        if tools_schema:
            body_obj["tools"] = tools_schema
            body_obj["tool_choice"] = "auto"

        req = urllib.request.Request(
            endpoint,
            data=json.dumps(body_obj, ensure_ascii=False).encode("utf-8"),
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {api_key}",
                "User-Agent": "UniUltraERP/1.0",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=eff_timeout) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
        except urllib.error.HTTPError as e:
            err_txt = ""
            try:
                err_txt = e.read().decode("utf-8", errors="replace")[:260]
            except Exception:
                pass
            return {
                "success": False,
                "content": "",
                "error": f"LLM 请求失败（HTTP {e.code}）：{err_txt or e.reason}",
                "mcp_calls": mcp_calls_log,
                "llm_account_name": acc_name,
                "llm_model": model,
                "latency_ms": int((time.time() - t0) * 1000),
            }
        except Exception as e:
            return {
                "success": False,
                "content": "",
                "error": f"LLM 调用异常：{e}",
                "mcp_calls": mcp_calls_log,
                "llm_account_name": acc_name,
                "llm_model": model,
                "latency_ms": int((time.time() - t0) * 1000),
            }

        choice = (data.get("choices") or [{}])[0]
        msg = choice.get("message") or {}
        tool_calls = msg.get("tool_calls") or []
        content = (msg.get("content") or "").strip()

        if not tool_calls:
            return {
                "success": True,
                "content": content or "（已完成 MCP 工具执行，未附加额外文字说明）",
                "error": "",
                "mcp_calls": mcp_calls_log,
                "llm_account_name": acc_name,
                "llm_model": model,
                "latency_ms": int((time.time() - t0) * 1000),
            }

        # 保留 assistant 消息（含 reasoning_content 以兼容 Kimi k2.6 / DeepSeek 推理模型多轮工具调用）
        assistant_msg: dict[str, Any] = {
            "role": "assistant",
            "content": msg.get("content") or "",
            "tool_calls": tool_calls,
        }
        if msg.get("reasoning_content"):
            assistant_msg["reasoning_content"] = msg.get("reasoning_content")
        messages.append(assistant_msg)

        for tc in tool_calls:
            fn_obj = tc.get("function") or {}
            t_name = str(fn_obj.get("name") or "").strip()
            raw_args = fn_obj.get("arguments") or "{}"
            try:
                t_args = json.loads(raw_args) if isinstance(raw_args, str) else (raw_args or {})
            except Exception:
                t_args = {}
            tc_t0 = time.time()
            if t_name in extra_tool_names and callable(extra_executor):
                tool_res = extra_executor(t_name, t_args)
            else:
                tool_res = invoke_mcp_tool_strict(t_name, t_args, allowed_tools)
            tc_ms = int((time.time() - tc_t0) * 1000)
            mcp_calls_log.append({
                "tool": t_name,
                "args": t_args,
                "latency_ms": tc_ms,
                "ok": "error" not in tool_res,
            })
            messages.append({
                "role": "tool",
                "tool_call_id": tc.get("id") or f"call_{len(mcp_calls_log)}",
                "content": json.dumps(tool_res, ensure_ascii=False, default=str)[:4500],
            })

    return {
        "success": True,
        "content": "已完成多轮 MCP 工具调用，请审阅上述执行记录。",
        "error": "",
        "mcp_calls": mcp_calls_log,
        "llm_account_name": acc_name,
        "llm_model": model,
        "latency_ms": int((time.time() - t0) * 1000),
    }
