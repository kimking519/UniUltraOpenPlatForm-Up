"""邮件中心与总控制台任务管理只读 MCP 工具。"""

from typing import Any, Optional

from mcp.server.mcpserver import MCPServer

from mcp_server.utils import (
    READ_ONLY_ANNOTATIONS,
    call_sills,
    clamp_page,
    clamp_page_size,
    strip_html_tags,
    to_json_safe,
    truncate_text,
)

# 邮件列表与详情的正文长度限制，避免超长邮件撑爆模型上下文
MAIL_LIST_SNIPPET_LEN = 200
MAIL_DETAIL_BODY_LEN = 8000


def _format_mail_summary(mail: dict[str, Any]) -> dict[str, Any]:
    """裁剪邮件列表条目，移除冗长 HTML，仅保留关键元数据与正文摘要。"""
    clean = to_json_safe(mail)
    raw_content = clean.pop("content", "") or ""
    raw_html = clean.pop("html_content", "") or ""
    snippet_source = raw_content.strip() or strip_html_tags(raw_html)
    clean["snippet"] = truncate_text(snippet_source, MAIL_LIST_SNIPPET_LEN)
    return clean


def register_mail_todo_tools(mcp: MCPServer) -> None:
    """向 MCPServer 实例注册邮件中心与任务管理相关的只读查询工具。"""

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    def mail_list(
        page: int = 1,
        page_size: int = 20,
        is_sent: int = 0,
        search: str = "",
        account_id: Optional[int] = None,
        cli_id: str = "",
    ) -> dict[str, Any]:
        """查询邮件列表（只读，返回元数据、关联客户信息与正文摘要，不含原始 HTML）。

        Args:
            page: 页码，从 1 开始。
            page_size: 每页条数，默认 20，最大 100。
            is_sent: 0=收件箱，1=发件箱。
            search: 搜索关键字（主题、发件人、收件人、正文等）。
            account_id: 指定邮箱账户 ID（可选；不传时自动使用当前启用账户）。
            cli_id: 按关联客户编号筛选（可选，如 C071）。
        """
        from Sills.db_mail_account import get_mail_config
        from Sills.db_mail_core import get_mail_list

        p = clamp_page(page)
        ps = clamp_page_size(page_size)
        resolved_account_id = account_id
        if resolved_account_id is None:
            cfg = call_sills(get_mail_config)
            if cfg:
                resolved_account_id = cfg.get("account_id")
        raw = call_sills(
            get_mail_list,
            page=p,
            limit=ps,
            is_sent=1 if int(is_sent) == 1 else 0,
            search=(search or "").strip() or None,
            account_id=resolved_account_id,
            cli_id=(cli_id or "").strip() or None,
        )
        raw_items = (raw or {}).get("items", [])
        total = int((raw or {}).get("total_count", 0) or 0)
        total_pages = int((raw or {}).get("total_pages", 0) or 0)
        return {
            "items": [_format_mail_summary(item) for item in raw_items],
            "total": total,
            "page": p,
            "page_size": ps,
            "total_pages": total_pages,
        }

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    def mail_detail(mail_id: int) -> dict[str, Any]:
        """查询单封邮件完整详情（只读，优先返回纯文本正文并限制长度）。

        Args:
            mail_id: 邮件主键 ID。
        """
        from Sills.db_mail_core import get_mail_by_id

        mail = call_sills(get_mail_by_id, int(mail_id))
        if not mail:
            return {"found": False, "error": f"未找到邮件: {mail_id}"}

        clean = to_json_safe(mail)
        raw_content = clean.get("content") or ""
        raw_html = clean.pop("html_content", "") or ""
        text_body = raw_content.strip() or strip_html_tags(raw_html)
        clean["content"] = truncate_text(text_body, MAIL_DETAIL_BODY_LEN)
        clean["has_html"] = bool(raw_html)
        return {"found": True, "mail": clean}

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    def todo_list(
        view: str = "active",
        keyword: str = "",
    ) -> dict[str, Any]:
        """查询总控制台任务管理树（只读，含主任务、子任务及状态统计）。

        Args:
            view: 视图类型，'active'（活跃任务）或 'archive'（归档库，含已完成与已废弃）。
            keyword: 任务标题/内容搜索关键字（可选）。
        """
        from Sills.db_todo import get_todo_tree

        safe_view = view if view in ("active", "archive") else "active"
        data = call_sills(get_todo_tree, view=safe_view, keyword=(keyword or "").strip())
        return to_json_safe({
            "view": safe_view,
            "items": (data or {}).get("items", []),
            "counts": (data or {}).get("counts", {}),
        })

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    def todo_detail(task_id: str) -> dict[str, Any]:
        """查询单个任务详情（只读）。

        Args:
            task_id: 任务 ID。
        """
        from Sills.db_todo import get_todo_by_id

        tid = (task_id or "").strip()
        if not tid:
            return {"found": False, "error": "task_id 不能为空"}

        task = call_sills(get_todo_by_id, tid)
        if not task:
            return {"found": False, "error": f"未找到任务: {tid}"}
        return {"found": True, "task": to_json_safe(task)}
