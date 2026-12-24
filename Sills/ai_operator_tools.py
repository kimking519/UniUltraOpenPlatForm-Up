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
    "work_order_list",
    "work_order_detail",
    "work_order_stats",
}

WRITE_TOOL_NAMES = {
    "mail_draft_create",
    "todo_create",
    "work_order_create",
    "work_order_submit",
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
                "name": "work_order_stats",
                "description": "获取董事长审批台各状态工单统计数量",
                "parameters": {"type": "object", "properties": {}},
            },
        },
        {
            "type": "function",
            "function": {
                "name": "work_order_list",
                "description": "查询董事长审批台 AI 工单列表",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "status": {"type": "string", "description": "状态：working/pending_review/approved/rejected/executed/closed"},
                        "owner_emp_id": {"type": "string", "description": "责任岗位工号 901~907"},
                        "search_kw": {"type": "string", "description": "关键词"},
                        "page_size": {"type": "integer", "description": "返回条数，默认15"},
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "work_order_detail",
                "description": "查询单个审批工单详情与审计日志",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "work_id": {"type": "string", "description": "工单号 WO..."},
                    },
                    "required": ["work_id"],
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
                    "name": "work_order_create",
                    "description": "在董事长审批台创建一个新工单（指派给 901~907 岗位，可选直接呈批）",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "title": {"type": "string", "description": "工单标题"},
                            "biz_stage": {"type": "string", "description": "inquiry/sourcing/quoting/pi_ci/finance/fulfillment/marketing"},
                            "owner_emp_id": {"type": "string", "description": "责任岗位工号，默认 901"},
                            "cli_id": {"type": "string", "description": "客户编号（可选）"},
                            "summary": {"type": "string", "description": "任务说明或结论摘要"},
                            "basis_text": {"type": "string", "description": "数据依据（可选）"},
                            "submit_immediately": {"type": "boolean", "description": "是否直接提交待董事长审批"},
                        },
                        "required": ["title"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "work_order_submit",
                    "description": "将作业中的审批工单提交呈批（working -> pending_review）",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "work_id": {"type": "string", "description": "工单号"},
                            "summary": {"type": "string", "description": "呈批摘要"},
                            "basis_text": {"type": "string", "description": "数据依据"},
                        },
                        "required": ["work_id", "summary"],
                    },
                },
            },
        ])

    return tools


def execute_erp_tool(name: str, arguments: dict[str, Any], mode: str = "safe") -> str:
    """执行指定 ERP 工具并返回 JSON 字符串结果（带安全边界检查）。"""
    args = arguments or {}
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

        if name == "work_order_stats":
            from Sills.db_ai_governance import get_work_order_stats
            return json.dumps(_json_safe(get_work_order_stats()), ensure_ascii=False)

        if name == "work_order_list":
            from Sills.db_ai_governance import get_work_order_list
            items, total = get_work_order_list(
                page=1,
                page_size=min(30, int(args.get("page_size") or 15)),
                status=args.get("status") or "",
                owner_emp_id=args.get("owner_emp_id") or "",
                search_kw=args.get("search_kw") or "",
            )
            return json.dumps(_json_safe({"total": total, "items": items}), ensure_ascii=False)

        if name == "work_order_detail":
            from Sills.db_ai_governance import get_work_order_detail
            detail = get_work_order_detail(str(args.get("work_id") or ""))
            return json.dumps(_json_safe(detail or {"error": "未找到工单"}), ensure_ascii=False)

        if name == "mail_draft_create":
            from Sills.db_mail import get_mail_config
            from Sills.db_mail_core import save_draft
            cfg = get_mail_config() or {}
            did = save_draft({
                "to_addr": str(args.get("to_addr") or "").strip(),
                "cc_addr": str(args.get("cc_addr") or "").strip(),
                "subject": str(args.get("subject") or "").strip(),
                "content": str(args.get("content") or ""),
                "html_content": "",
                "account_id": cfg.get("account_id"),
            })
            return json.dumps({"success": True, "draft_id": did, "message": f"草稿已保存到草稿箱（ID: {did}），未直接发送"}, ensure_ascii=False)

        if name == "todo_create":
            from Sills.db_todo import add_todo
            ok, msg, task = add_todo(
                title=str(args.get("title") or "").strip(),
                status="not_started",
                is_urgent=bool(args.get("is_urgent", False)),
                steps=args.get("steps") if isinstance(args.get("steps"), list) else [],
            )
            return json.dumps(_json_safe({"success": ok, "message": msg, "task": task}), ensure_ascii=False)

        if name == "work_order_create":
            from Sills.db_ai_governance import create_work_order
            ok, msg, detail = create_work_order(
                title=str(args.get("title") or "").strip(),
                biz_stage=str(args.get("biz_stage") or "inquiry"),
                owner_emp_id=str(args.get("owner_emp_id") or "901"),
                created_by="901",
                cli_id=str(args.get("cli_id") or ""),
                summary=str(args.get("summary") or ""),
                basis_text=str(args.get("basis_text") or ""),
                submit_immediately=bool(args.get("submit_immediately", False)),
            )
            return json.dumps(_json_safe({"success": ok, "message": msg, "work_id": (detail or {}).get("work_id")}), ensure_ascii=False)

        if name == "work_order_submit":
            from Sills.db_ai_governance import submit_work_order
            ok, msg, detail = submit_work_order(
                work_id=str(args.get("work_id") or ""),
                actor_emp_id="901",
                summary=str(args.get("summary") or ""),
                basis_text=str(args.get("basis_text") or ""),
            )
            return json.dumps(_json_safe({"success": ok, "message": msg, "status": (detail or {}).get("status")}), ensure_ascii=False)

        return json.dumps({"error": f"未知工具: {name}"}, ensure_ascii=False)
    except Exception as e:
        return json.dumps({"error": f"工具 {name} 执行异常: {str(e)}"}, ensure_ascii=False)
