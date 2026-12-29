"""AI 系统操作员 ERP 工具集（供 Kimi / DeepSeek / 通义 / Gemini API 通过 Function Calling 调用）。

严格复用 Sills/ 数据操作层，不写裸 SQL；遵循 --role ceo 权限边界：
- 允许全部只读查询（客户、供应商、邮件、报价、订单、采购、银行流水、待办、审批工单）；
- 允许安全写入（建邮件草稿、建待办、建/呈批审批工单）；
- 严禁直接发送真实邮件、删除业务数据或越权代替董事长批准工单。
"""

from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal
from typing import Any


def _json_safe(obj: Any) -> Any:
    if isinstance(obj, (datetime, date)):
        return obj.isoformat()
    if isinstance(obj, Decimal):
        return float(obj)
    if isinstance(obj, dict):
        return {str(k): _json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_json_safe(x) for x in obj]
    return obj


READONLY_TOOL_NAMES = {
    "customer_list",
    "vendor_list",
    "mail_list",
    "mail_detail",
    "offer_list",
    "customer_order_list",
    "buy_list",
    "bank_transaction_list",
    "todo_list",
    "case_list",
    "case_detail",
    "case_stats",
    "agent_list",
}

WRITE_TOOL_NAMES = {
    "mail_draft_create",
    "todo_create",
    "case_propose_create",
    "case_propose_task",
    "case_update_stage",
}


def get_openai_tools_schema(mode: str = "safe") -> list[dict[str, Any]]:
    """返回符合 OpenAI Chat Completions tools 规范的 ERP 工具定义。"""
    tools: list[dict[str, Any]] = [
        {
            "type": "function",
            "function": {
                "name": "customer_list",
                "description": "查询客户列表（支持按客户名、公司全名、邮箱关键字搜索）",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "search_kw": {"type": "string", "description": "搜索关键字（可选）"},
                        "page_size": {"type": "integer", "description": "返回条数，默认15，最大30"},
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "vendor_list",
                "description": "查询供应商列表",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "search_kw": {"type": "string", "description": "搜索关键字（可选）"},
                        "page_size": {"type": "integer", "description": "返回条数，默认15"},
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "mail_list",
                "description": "查询邮箱邮件列表（默认收件箱 inbox，可查 sent/draft，支持关键词和客户ID筛选）",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "folder": {"type": "string", "enum": ["inbox", "sent", "draft"], "description": "邮件箱"},
                        "search": {"type": "string", "description": "发件人或主题关键字"},
                        "cli_id": {"type": "string", "description": "客户编号筛选，如 C001"},
                        "limit": {"type": "integer", "description": "返回条数，默认15，最大30"},
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "mail_detail",
                "description": "查看单封邮件的完整正文内容（含发件人、抄送、主题、正文）",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "mail_id": {"type": "integer", "description": "邮件ID"},
                    },
                    "required": ["mail_id"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "offer_list",
                "description": "查询历史报价记录（支持型号/客户关键词搜索）",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "search_kw": {"type": "string", "description": "型号/报价号/客户关键字"},
                        "cli_id": {"type": "string", "description": "客户编号"},
                        "page_size": {"type": "integer", "description": "返回条数，默认15"},
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "customer_order_list",
                "description": "查询客户销售订单列表（支持按订单号/型号/客户关键字搜索）",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "search_kw": {"type": "string", "description": "订单号/型号/客户关键字"},
                        "cli_id": {"type": "string", "description": "客户编号"},
                        "page_size": {"type": "integer", "description": "返回条数，默认15"},
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "buy_list",
                "description": "查询采购记录列表（支持型号/供应商关键字）",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "search_kw": {"type": "string", "description": "型号/采购单号关键字"},
                        "page_size": {"type": "integer", "description": "返回条数，默认15"},
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "bank_transaction_list",
                "description": "查询银行水单流水记录（支持关键词或仅看未核销）",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "search_kw": {"type": "string", "description": "付款方/摘要关键字"},
                        "only_unmatched": {"type": "boolean", "description": "是否仅查询未完全核销的流水"},
                        "page_size": {"type": "integer", "description": "返回条数，默认15"},
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "todo_list",
                "description": "查询董事长「我的待办」任务列表",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "view": {"type": "string", "enum": ["active", "archive"], "description": "active=活跃待办, archive=已归档"},
                        "keyword": {"type": "string", "description": "搜索关键字"},
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "agent_list",
                "description": "查看 0~7 岗位所有在岗 AI 员工名单（含 agent_id、岗位、职责与已授权 MCP 工具），分配任务前可先查此表",
                "parameters": {"type": "object", "properties": {}},
            },
        },
        {
            "type": "function",
            "function": {
                "name": "case_stats",
                "description": "获取全生命周期跟单中心各阶段与状态统计数量",
                "parameters": {"type": "object", "properties": {}},
            },
        },
        {
            "type": "function",
            "function": {
                "name": "case_list",
                "description": "查询全生命周期跟单中心列表（订单跟单 / 专项事务 / 已归档）",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "case_type": {"type": "string", "description": "order / rma / ops / 空表示全部"},
                        "status": {"type": "string", "description": "active / closed / all"},
                        "search_kw": {"type": "string", "description": "关键词"},
                        "page_size": {"type": "integer", "description": "返回条数，默认15"},
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "case_detail",
                "description": "查询单个全生命周期跟单详情、任务记录与时间轴",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "case_id": {"type": "string", "description": "跟单编号 CASE-..."},
                    },
                    "required": ["case_id"],
                },
            },
        },
    ]

    if mode != "readonly":
        tools.extend([
            {
                "type": "function",
                "function": {
                    "name": "mail_draft_create",
                    "description": "创建一封邮件草稿保存到草稿箱（不会直接发送给客户）",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "to_addr": {"type": "string", "description": "收件人纯邮箱"},
                            "cc_addr": {"type": "string", "description": "抄送邮箱（可选）"},
                            "subject": {"type": "string", "description": "邮件主题"},
                            "content": {"type": "string", "description": "纯文本正文"},
                        },
                        "required": ["to_addr", "subject", "content"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "todo_create",
                    "description": "在董事长的「我的待办」中新建一条待办事项",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "title": {"type": "string", "description": "待办标题"},
                            "is_urgent": {"type": "boolean", "description": "是否紧急"},
                            "steps": {
                                "type": "array",
                                "items": {"type": "string"},
                                "description": "子步骤列表（可选）",
                            },
                        },
                        "required": ["title"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "case_propose_create",
                    "description": "由 AI CEO 创建一条新订单跟单（order，含售前/发货/售后3阶段）或专项事务（ops，无阶段）；强制进入待转区，须董事长批准立项后才进入正式流程",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "title": {"type": "string", "description": "跟单/专项标题"},
                            "case_type": {"type": "string", "description": "order（订单跟单）或 ops（专项事务）"},
                            "cli_name": {"type": "string", "description": "客户名称（可选）"},
                            "cli_id": {"type": "string", "description": "客户编号（可选）"},
                            "order_no": {"type": "string", "description": "客户订单号（可选）"},
                            "source_channel": {"type": "string", "description": "来源渠道，如 微信/邮件/CEO对话"},
                            "raw_requirement": {"type": "string", "description": "需求原文或专项说明"},
                            "offer_ids": {
                                "type": "array",
                                "items": {"type": "string"},
                                "description": "关联报价编号列表（可选）",
                            },
                        },
                        "required": ["title"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "case_propose_task",
                    "description": "当对话涉及需要落地执行的业务任务时调用：在界面弹出「是否正式分派给 AI CEO 执行？」询问框。董事长点击「是」后，由 AI CEO 自行拆解并调度下属角色完成，最后给出处理记录与验收方法。",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "case_id": {"type": "string", "description": "关联跟单编号 CASE-... 或 OPS-..."},
                            "instruction": {"type": "string", "description": "清晰的任务目标与要求"},
                            "reason": {"type": "string", "description": "预计拆解思路或将调度的岗位说明（可选）"},
                            "agent_id": {"type": "string", "description": "可选，默认由 AI CEO（0_ceo）统一统筹调度下属完成"},
                        },
                        "required": ["case_id", "instruction"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "case_update_stage",
                    "description": "修改订单类跟单的阶段（仅支持 presale=售前 / shipping=发货 / aftersale=售后；专项事务无阶段不可改）",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "case_id": {"type": "string", "description": "订单跟单编号 CASE-..."},
                            "stage": {"type": "string", "description": "目标阶段：presale（售前）、shipping（发货）或 aftersale（售后）"},
                            "reason": {"type": "string", "description": "变更原因说明（可选）"},
                        },
                        "required": ["case_id", "stage"],
                    },
                },
            },
        ])

    tools.extend([
        {
            "type": "function",
            "function": {
                "name": "memory_search",
                "description": "搜索 OP 自己的长期记忆库（MEMORY.md），查找老板偏好、历史决定、业务规则与经验；不查业务表",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "记忆检索关键词或问题"},
                        "top_k": {"type": "integer", "description": "最多返回条数，默认8，最大15"},
                    },
                    "required": ["query"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "memory_save",
                "description": "把值得跨会话记住的老板偏好、重要经营决定、业务规则变更或关键功能更新写入长期记忆 MEMORY.md（自动去重合并，不改动业务数据）",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "content": {"type": "string", "description": "一句话精炼记忆内容"},
                        "category": {"type": "string", "description": "记忆分类，如 老板偏好/业务规则/经营决策/平台风控经验"},
                        "importance": {"type": "string", "enum": ["核心", "高", "普通"], "description": "重要度，默认普通"},
                    },
                    "required": ["content"],
                },
            },
        },
    ])
    return tools


def execute_erp_tool(name: str, arguments: dict[str, Any], mode: str = "safe") -> str:
    """执行指定 ERP 工具并返回 JSON 字符串结果（带安全边界检查）。

    memory_search / memory_save 只操作 OP 自身的 MEMORY.md 记忆文件，不读写业务表，故只读模式下也允许使用。
    """
    args = arguments or {}
    if name == "memory_search":
        from Sills.ai_memory import search_memory
        tk = min(15, max(1, int(args.get("top_k") or 8)))
        res = search_memory(str(args.get("query") or ""), top_k=tk)
        return json.dumps(_json_safe({"success": True, "total_memories": res["total"], "mode": res["mode"], "matched": res["items"]}), ensure_ascii=False)

    if name == "memory_save":
        from Sills.ai_memory import add_memory
        res = add_memory(
            str(args.get("content") or ""),
            category=str(args.get("category") or "通用"),
            importance=str(args.get("importance") or "普通"),
            source="tool_call",
        )
        return json.dumps(_json_safe(res), ensure_ascii=False)

    if mode == "readonly" and name in WRITE_TOOL_NAMES:
        return json.dumps({"success": False, "error": "当前处于只读模式，已拦截写操作。请切换到标准/安全模式后重试。"}, ensure_ascii=False)

    try:
        if name == "customer_list":
            from Sills.db_cli import get_cli_list
            items, total = get_cli_list(page=1, page_size=min(30, int(args.get("page_size") or 15)), search_kw=args.get("search_kw") or "")
            return json.dumps(_json_safe({"total": total, "items": items}), ensure_ascii=False)

        if name == "vendor_list":
            from Sills.db_vendor import get_vendor_list
            items, total = get_vendor_list(page=1, page_size=min(30, int(args.get("page_size") or 15)), search_kw=args.get("search_kw") or "")
            return json.dumps(_json_safe({"total": total, "items": items}), ensure_ascii=False)

        if name == "mail_list":
            from Sills.db_mail import get_mail_config
            from Sills.db_mail_core import get_draft_list, get_mail_list
            cfg = get_mail_config() or {}
            aid = cfg.get("account_id")
            folder = str(args.get("folder") or "inbox").lower()
            limit = min(30, int(args.get("limit") or 15))
            if folder == "draft":
                res = get_draft_list(page=1, limit=limit, search=args.get("search"), account_id=aid)
            else:
                res = get_mail_list(
                    page=1,
                    limit=limit,
                    is_sent=(1 if folder == "sent" else 0),
                    search=args.get("search"),
                    account_id=aid,
                    cli_id=args.get("cli_id"),
                )
            return json.dumps(_json_safe(res), ensure_ascii=False)

        if name == "mail_detail":
            from Sills.db_mail_core import get_mail_by_id, load_mail_attachments
            mid = int(args["mail_id"])
            em = get_mail_by_id(mid)
            if not em:
                return json.dumps({"error": f"未找到邮件 {mid}"}, ensure_ascii=False)
            content = (em.get("content") or "")[:4000]
            return json.dumps(_json_safe({
                "id": em.get("id"),
                "subject": em.get("subject"),
                "from_addr": em.get("from_addr"),
                "to_addr": em.get("to_addr"),
                "cc_addr": em.get("cc_addr"),
                "received_at": em.get("received_at"),
                "cli_id": em.get("cli_id"),
                "cli_name": em.get("cli_name"),
                "attachments": [a.get("filename") for a in load_mail_attachments(mid)],
                "content": content,
            }), ensure_ascii=False)

        if name == "offer_list":
            from Sills.db_offer import get_offer_list
            items, total = get_offer_list(
                page=1,
                page_size=min(30, int(args.get("page_size") or 15)),
                search_kw=args.get("search_kw") or "",
                cli_id=args.get("cli_id") or "",
            )
            return json.dumps(_json_safe({"total": total, "items": items}), ensure_ascii=False)

        if name == "customer_order_list":
            from Sills.db_order import get_order_list
            items, total = get_order_list(
                page=1,
                page_size=min(30, int(args.get("page_size") or 15)),
                search_kw=args.get("search_kw") or "",
                cli_id=args.get("cli_id") or "",
            )
            return json.dumps(_json_safe({"total": total, "items": items}), ensure_ascii=False)

        if name == "buy_list":
            from Sills.db_buy import get_buy_list
            items, total = get_buy_list(
                page=1,
                page_size=min(30, int(args.get("page_size") or 15)),
                search_kw=args.get("search_kw") or "",
            )
            return json.dumps(_json_safe({"total": total, "items": items}), ensure_ascii=False)

        if name == "bank_transaction_list":
            from Sills.db_bank import get_bank_transaction_list
            items, total = get_bank_transaction_list(
                page=1,
                page_size=min(30, int(args.get("page_size") or 15)),
                search_kw=args.get("search_kw") or "",
                unmatched_only=bool(args.get("only_unmatched", False)),
            )
            return json.dumps(_json_safe({"total": total, "items": items}), ensure_ascii=False)

        if name == "todo_list":
            from Sills.db_todo import get_todo_tree
            res = get_todo_tree(view=str(args.get("view") or "active"), keyword=str(args.get("keyword") or ""))
            return json.dumps(_json_safe(res), ensure_ascii=False)

        if name == "agent_list":
            from Sills.db_agent_employee import list_agents
            agents = list_agents(enabled_only=True)
            brief = [
                {
                    "agent_id": a["agent_id"],
                    "name": a["name"],
                    "dept_code": a.get("dept_code"),
                    "role_type": a.get("role_type"),
                    "description": a.get("description") or "",
                    "allowed_mcp_tools": a.get("allowed_mcp_tools") or [],
                }
                for a in agents
            ]
            return json.dumps(_json_safe({"total": len(brief), "agents": brief}), ensure_ascii=False)

        if name == "case_stats":
            from Sills.db_case import get_case_stats
            return json.dumps(_json_safe(get_case_stats()), ensure_ascii=False)

        if name == "case_list":
            from Sills.db_case import list_cases
            items = list_cases(
                case_type=str(args.get("case_type") or ""),
                status=str(args.get("status") or ""),
                search=str(args.get("search_kw") or ""),
                limit=min(30, int(args.get("page_size") or 15)),
            )
            return json.dumps(_json_safe({"total": len(items), "items": items}), ensure_ascii=False)

        if name == "case_detail":
            from Sills.db_case import get_case_detail
            detail = get_case_detail(str(args.get("case_id") or ""))
            return json.dumps(_json_safe(detail or {"error": "未找到跟单"}), ensure_ascii=False)

        if name == "mail_draft_create":
            from Sills.db_mail import get_mail_config
            from Sills.db_mail_core import save_draft
            from Sills.db_mail_sync import append_signature_to_draft
            cfg = get_mail_config() or {}
            raw_txt = str(args.get("content") or "")
            raw_htm = str(args.get("html_content") or "")
            include_sig = bool(args.get("include_signature", True))
            final_txt, final_htm = append_signature_to_draft(raw_txt, raw_htm, include_signature=include_sig)
            did = save_draft({
                "to_addr": str(args.get("to_addr") or "").strip(),
                "cc_addr": str(args.get("cc_addr") or "").strip(),
                "subject": str(args.get("subject") or "").strip(),
                "content": final_txt,
                "html_content": final_htm,
                "account_id": cfg.get("account_id"),
            })
            return json.dumps({"success": True, "draft_id": did, "message": f"草稿已保存到草稿箱（ID: {did}，已自动带入签名），未直接发送"}, ensure_ascii=False)

        if name == "todo_create":
            from Sills.db_todo import add_todo
            ok, msg, task = add_todo(
                title=str(args.get("title") or "").strip(),
                status="not_started",
                is_urgent=bool(args.get("is_urgent", False)),
                steps=args.get("steps") if isinstance(args.get("steps"), list) else [],
            )
            return json.dumps(_json_safe({"success": ok, "message": msg, "task": task}), ensure_ascii=False)

        if name == "case_propose_create":
            from Sills.db_case import create_case, sanitize_offer_ids
            ctype = str(args.get("case_type") or "order").strip().lower()
            if ctype not in ("order", "rma", "ops"):
                ctype = "order"
            valid_offers, _ = sanitize_offer_ids(args.get("offer_ids") or [])
            c = create_case(
                title=str(args.get("title") or "").strip() or "CEO 新建跟单",
                case_type=ctype,
                source_channel=str(args.get("source_channel") or "CEO对话").strip(),
                cli_id=str(args.get("cli_id") or "").strip(),
                cli_name=str(args.get("cli_name") or "").strip(),
                order_no=str(args.get("order_no") or "").strip(),
                raw_requirement=str(args.get("raw_requirement") or "").strip(),
                offer_ids=valid_offers,
                created_by="ceo",
                manual_create=False,
            )
            return json.dumps(_json_safe({
                "success": True,
                "message": f"已创建到待转区（{c['case_id']}），须董事长批准立项后进入正式流程",
                "approval_card": {
                    "kind": "pending_case",
                    "case_id": c["case_id"],
                    "case_type": c["case_type"],
                    "title": c["title"],
                    "cli_name": c.get("cli_name") or "",
                },
                "case": {"case_id": c["case_id"], "status": c["status"], "stage": c["stage"], "title": c["title"]},
            }), ensure_ascii=False)

        if name == "case_propose_task":
            from Sills.db_agent_employee import get_agent_by_dept
            from Sills.db_case import propose_case_task
            case_id = str(args.get("case_id") or "").strip()
            instruction = str(args.get("instruction") or "").strip()
            reason = str(args.get("reason") or "").strip()
            # 董事长只分派给 AI CEO，由 CEO 自行拆解并调度下属角色完成
            ceo_ag = get_agent_by_dept("0_ceo")
            if not ceo_ag:
                return json.dumps({"success": False, "error": "未找到 AI CEO（0_ceo）岗位配置"}, ensure_ascii=False)
            ok, msg, task = propose_case_task(
                case_id=case_id,
                agent_id=ceo_ag["agent_id"],
                agent_name=ceo_ag["name"],
                instruction=instruction,
                proposed_by="ceo",
                reason=reason,
            )
            return json.dumps(_json_safe({
                "success": ok,
                "message": "已弹出正式分派询问框，等待董事长点击「是，正式分派」后由 AI CEO 自行拆解并调度下属完成。" if ok else msg,
                "approval_card": {
                    "kind": "pending_task",
                    "case_id": case_id,
                    "task_id": (task or {}).get("id", ""),
                    "agent_id": ceo_ag["agent_id"],
                    "agent_name": ceo_ag["name"],
                    "instruction": instruction,
                    "reason": reason,
                } if ok else None,
                "task": task,
            }), ensure_ascii=False)

        if name == "case_update_stage":
            from Sills.db_case import update_case_stage_by_actor
            ok, msg, updated = update_case_stage_by_actor(
                case_id=str(args.get("case_id") or "").strip(),
                new_stage=str(args.get("stage") or "").strip(),
                actor_role="ceo",
                reason=str(args.get("reason") or "").strip(),
            )
            return json.dumps(_json_safe({
                "success": ok,
                "message": msg,
                "case_id": (updated or {}).get("case_id", ""),
                "stage": (updated or {}).get("stage", ""),
            }), ensure_ascii=False)

        return json.dumps({"error": f"未知工具: {name}"}, ensure_ascii=False)
    except Exception as e:
        return json.dumps({"error": f"工具 {name} 执行异常: {str(e)}"}, ensure_ascii=False)
