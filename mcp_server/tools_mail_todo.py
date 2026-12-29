"""邮件中心与总控制台任务管理 MCP 工具（只读查询 + 受控任务/邮件草稿写入，严禁直发与删除）。"""

from typing import Any, Optional

from mcp.server.mcpserver import MCPServer

from mcp_server.utils import (
    GOVERNANCE_WRITE_ANNOTATIONS,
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

# 任务写入授权角色（所有非 readonly 岗位）
TODO_WRITE_ROLES = frozenset({"ceo", "demand", "buyer", "sales", "finance", "fulfillment", "marketing", "chairman", "full"})
# 邮件草稿写入授权角色（901 CEO / 904 商务单证 / 906 履约售后 / 907 销售营销 + 董事长）
MAIL_DRAFT_WRITE_ROLES = frozenset({"ceo", "sales", "fulfillment", "marketing", "chairman", "full"})

ROLE_DEFAULT_EMP_ID = {
    "ceo": "901",
    "demand": "902",
    "buyer": "903",
    "sales": "904",
    "finance": "905",
    "fulfillment": "906",
    "marketing": "907",
    "chairman": "000",
    "full": "000",
}

TODO_STATUS_ALIASES = {
    "normal": "not_started",
    "not_started": "not_started",
    "in_progress": "in_progress",
    "urgent": "in_progress",
    "long_term": "long_term",
}


def _normalize_addr_list(val: Any) -> str:
    """将字符串或邮箱列表规范为逗号分隔字符串。"""
    if val is None:
        return ""
    if isinstance(val, (list, tuple)):
        return ", ".join(str(x).strip() for x in val if str(x).strip())
    return str(val).strip()


def _format_mail_summary(mail: dict[str, Any]) -> dict[str, Any]:
    """裁剪邮件列表条目，移除冗长 HTML，仅保留关键元数据与正文摘要。"""
    clean = to_json_safe(mail)
    raw_content = clean.pop("content", "") or ""
    raw_html = clean.pop("html_content", "") or ""
    snippet_source = raw_content.strip() or strip_html_tags(raw_html)
    clean["snippet"] = truncate_text(snippet_source, MAIL_LIST_SNIPPET_LEN)
    return clean


def register_mail_todo_tools(mcp: MCPServer, role: str = "readonly") -> None:
    """向 MCPServer 实例注册邮件中心与任务管理相关的只读与受控写入工具。"""
    normalized_role = (role or "readonly").strip().lower()
    default_emp_id = ROLE_DEFAULT_EMP_ID.get(normalized_role, "901")

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    def mail_list(
        page: int = 1,
        page_size: int = 20,
        is_sent: int = 0,
        search: str = "",
        account_id: Any = None,
        cli_id: str = "",
    ) -> dict[str, Any]:
        """查询邮件列表（只读，返回元数据、关联客户信息、已发送邮件逐收件人读取状态摘要与正文摘要，不含原始 HTML）。

        Args:
            page: 页码，从 1 开始。
            page_size: 每页条数，默认 20，最大 100。
            is_sent: 0=收件箱，1=发件箱（发件箱自动附带 recipient_read_summary 含主送+抄送总人数与已读/未读/未知统计）。
            search: 搜索关键字（主题、发件人、收件人、正文等）。
            account_id: 指定邮箱账户 ID（字符串或整数，可选；不传时自动使用当前启用账户）。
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
    def mail_unread_count(account_id: Any = None) -> dict[str, Any]:
        """查询收件箱未读邮件总数（只读，用于快速掌握新邮件待办）。

        Args:
            account_id: 指定邮箱账户 ID（可选；不传时自动使用当前启用账户）。
        """
        from Sills.db_mail_account import get_mail_config
        from Sills.db_mail_core import get_unread_inbox_count

        resolved_account_id = account_id
        if resolved_account_id is None:
            cfg = call_sills(get_mail_config)
            if cfg:
                resolved_account_id = cfg.get("account_id")
        cnt = int(call_sills(get_unread_inbox_count, account_id=resolved_account_id) or 0)
        return {"unread_count": cnt, "account_id": resolved_account_id}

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

    # ===== 总控制台任务受控写入（无删除接口，全量审计留痕） =====
    if normalized_role in TODO_WRITE_ROLES:

        @mcp.tool(annotations=GOVERNANCE_WRITE_ANNOTATIONS)
        def todo_create(
            title: str,
            parent_id: str = "",
            steps: Optional[list[str]] = None,
            status: str = "normal",
            is_urgent: int = 0,
            cursor_index: int = -1,
            created_by: str = "",
        ) -> dict[str, Any]:
            """在总控制台任务栏创建主任务或子任务及执行步骤 steps（受控写入，自动写审计日志，不提供删除接口）。

            Args:
                title: 任务标题（必填）。
                parent_id: 父任务 task_id（可选，传入时创建为子任务）。
                steps: 执行步骤字符串数组（可选，如 ["需求排坑", "现货核价", "客户报价", "跟进下单"]）。
                status: 状态（默认 'normal'，支持 normal / not_started / in_progress / urgent / long_term）。
                is_urgent: 是否加急（0 或 1；若 status='urgent' 会自动置 1）。
                cursor_index: 当前步骤游标索引（默认 -1）。
                created_by: 创建人工号（默认当前 AI 岗位工号，如 901）。
            """
            from Sills.db_ai_governance import record_mcp_audit_log
            from Sills.db_todo import add_todo

            clean_title = (title or "").strip()
            if not clean_title:
                return {"success": False, "error": "title 不能为空"}

            raw_st = (status or "normal").strip().lower()
            mapped_status = TODO_STATUS_ALIASES.get(raw_st, "not_started")
            urgent_flag = 1 if (int(is_urgent or 0) == 1 or raw_st == "urgent") else 0
            actor = (created_by or default_emp_id).strip() or default_emp_id
            pid = (parent_id or "").strip() or None
            step_list = [str(s).strip() for s in (steps or []) if str(s).strip()] if isinstance(steps, list) else []

            ok, msg, task_obj = call_sills(
                add_todo,
                title=clean_title,
                status=mapped_status,
                is_urgent=urgent_flag,
                parent_id=pid,
                created_by=actor,
                steps=step_list,
                cursor_index=int(cursor_index if cursor_index is not None else -1),
            )
            tid = task_obj.get("task_id", "") if isinstance(task_obj, dict) else ""

            call_sills(
                record_mcp_audit_log,
                actor_emp_id=actor,
                tool_name="todo_create",
                target_id=tid,
                payload={"title": clean_title, "parent_id": pid, "status": mapped_status, "is_urgent": urgent_flag, "steps": step_list},
                comment=f"创建任务 {tid}: {clean_title}" if ok else f"创建任务失败: {msg}",
            )

            if not ok:
                return {"success": False, "error": str(msg)}
            return to_json_safe({
                "success": True,
                "task_id": tid,
                "task": task_obj,
            })

        @mcp.tool(annotations=GOVERNANCE_WRITE_ANNOTATIONS)
        def todo_update(
            task_id: str,
            cursor_index: Optional[int] = None,
            steps: Optional[list[str]] = None,
            append_steps: Optional[list[str]] = None,
            actor_emp_id: str = "",
        ) -> dict[str, Any]:
            """受控更新任务步骤进度：仅允许推进 cursor_index 或更新/追加 steps（不开放删除权限）。

            Args:
                task_id: 任务 ID（必填）。
                cursor_index: 新的步骤游标索引（可选）。
                steps: 替换后的完整步骤数组（可选）。
                append_steps: 追加到现有 steps 末尾的步骤数组（可选）。
                actor_emp_id: 操作员工号（默认当前 AI 岗位工号）。
            """
            from Sills.db_ai_governance import record_mcp_audit_log
            from Sills.db_todo import get_todo_by_id, update_todo_cursor, update_todo_steps

            tid = (task_id or "").strip()
            if not tid:
                return {"success": False, "error": "task_id 不能为空"}
            existing = call_sills(get_todo_by_id, tid)
            if not existing:
                return {"success": False, "error": f"未找到任务: {tid}"}

            actor = (actor_emp_id or default_emp_id).strip() or default_emp_id
            if steps is not None or append_steps is not None:
                if steps is not None:
                    new_steps = [str(s).strip() for s in steps if str(s).strip()]
                else:
                    cur_steps = list(existing.get("steps") or [])
                    new_steps = cur_steps + [str(s).strip() for s in (append_steps or []) if str(s).strip()]
                ok, msg, updated_obj = call_sills(update_todo_steps, tid, new_steps, cursor_index)
            elif cursor_index is not None:
                ok, msg, updated_obj = call_sills(update_todo_cursor, tid, int(cursor_index))
            else:
                return {"success": False, "error": "必须至少提供 cursor_index、steps 或 append_steps 之一"}

            call_sills(
                record_mcp_audit_log,
                actor_emp_id=actor,
                tool_name="todo_update",
                target_id=tid,
                payload={"task_id": tid, "cursor_index": cursor_index, "steps": steps, "append_steps": append_steps, "success": ok},
                comment=f"更新任务进度 {tid}: {msg}",
            )

            if not ok:
                return {"success": False, "error": str(msg)}
            return to_json_safe({
                "success": True,
                "task_id": tid,
                "task": updated_obj if isinstance(updated_obj, dict) else call_sills(get_todo_by_id, tid),
            })

    # ===== 邮件草稿箱受控写入（硬性红线：仅落草稿箱，绝不提供 mail_send 直发接口） =====
    if normalized_role in MAIL_DRAFT_WRITE_ROLES:

        @mcp.tool(annotations=GOVERNANCE_WRITE_ANNOTATIONS)
        def mail_draft_create(
            to: Any,
            subject: str,
            body_text: str = "",
            body_html: str = "",
            cc: Any = "",
            account_id: str = "",
            reply_to_mail_id: Optional[int] = None,
            cli_id: str = "",
            attachments: Optional[list[str]] = None,
            include_signature: bool = True,
            actor_emp_id: str = "",
        ) -> dict[str, Any]:
            """撰写邮件并仅保存到 ERP 邮件草稿箱（默认自动带入系统邮件签名与品牌卡片；严禁直发，需由董事长在 ERP 网页端审核发送）。

            Args:
                to: 收件人邮箱（字符串或邮箱数组，必填）。
                subject: 邮件主题（必填）。
                body_text: 纯文本正文（与 body_html 至少填一项）。
                body_html: HTML 正文（与 body_text 至少填一项）。
                cc: 抄送邮箱（字符串或邮箱数组，可选）。
                account_id: 发件邮箱账户 ID（可选，不传则使用当前默认发件账户）。
                reply_to_mail_id: 回复的原邮件 mail_id（可选，传入时自动附带原邮件引用上下文，签名插在正文后、引用前）。
                cli_id: 关联客户编号（可选，写入审计快照便于追踪）。
                attachments: 本地已存在的附件文件绝对路径列表（可选，如 PI/报价单文件路径）。
                include_signature: 是否自动追加系统邮件签名（默认 True，防重复追加）。
                actor_emp_id: 操作员工号（默认当前 AI 岗位工号）。
            """
            import html as html_lib
            import json
            import mimetypes
            import os
            import shutil

            from Sills.db_ai_governance import record_mcp_audit_log
            from Sills.db_mail_account import get_mail_config
            from Sills.db_mail_core import get_mail_by_id, save_draft
            from Sills.db_mail_sync import append_signature_to_draft

            to_str = _normalize_addr_list(to)
            cc_str = _normalize_addr_list(cc)
            subj = (subject or "").strip()
            txt = (body_text or "").strip()
            htm = (body_html or "").strip()

            if not to_str:
                return {"success": False, "error": "to（收件人）不能为空"}
            if not subj:
                return {"success": False, "error": "subject（邮件主题）不能为空"}
            if not txt and not htm:
                return {"success": False, "error": "body_text 与 body_html 至少需要填写一项"}

            if not txt and htm:
                txt = strip_html_tags(htm)
            if not htm and txt:
                htm = (
                    '<div style="font-family: arial; font-size: 13px; color: rgb(0, 0, 0); line-height: 1.5;">'
                    + html_lib.escape(txt).replace("\r\n", "\n").replace("\n", "<br>")
                    + "</div>"
                )

            # 自动追加系统邮件签名（位于正文之后、原邮件引用之前）
            if include_signature:
                txt, htm = call_sills(append_signature_to_draft, txt, htm, True)

            # 若指定 reply_to_mail_id，自动挂接原邮件上下文引用
            if reply_to_mail_id:
                orig = call_sills(get_mail_by_id, int(reply_to_mail_id))
                if orig:
                    orig_from = orig.get("from_addr") or ""
                    orig_to = orig.get("to_addr") or ""
                    orig_date = str(orig.get("received_at") or orig.get("sent_at") or "")
                    orig_subj = orig.get("subject") or ""
                    orig_txt = (orig.get("content") or strip_html_tags(orig.get("html_content") or ""))[:3000]
                    quote_txt = (
                        f"\n\n━━━━━━━━━━━━━━━━━━━━━━\n"
                        f"发件人: {orig_from}\n发送时间: {orig_date}\n收件人: {orig_to}\n主题: {orig_subj}\n"
                        f"━━━━━━━━━━━━━━━━━━━━━━\n\n{orig_txt}"
                    )
                    quote_html = (
                        '<br><br><div style="border-left: 2px solid #ccc; padding-left: 10px; color: #666; font-size: 12px;">'
                        f'<p style="margin: 4px 0;"><strong>发件人:</strong> {html_lib.escape(orig_from)}</p>'
                        f'<p style="margin: 4px 0;"><strong>发送时间:</strong> {html_lib.escape(orig_date)}</p>'
                        f'<p style="margin: 4px 0;"><strong>收件人:</strong> {html_lib.escape(orig_to)}</p>'
                        f'<p style="margin: 4px 0;"><strong>主题:</strong> {html_lib.escape(orig_subj)}</p>'
                        '</div><br>'
                        + (orig.get("html_content") or f"<div>{html_lib.escape(orig_txt).replace(chr(10), '<br>')}</div>")
                    )
                    txt = txt + quote_txt
                    htm = htm + quote_html

            resolved_acct = (account_id or "").strip() or None
            from_addr = ""
            cfg = call_sills(get_mail_config)
            if cfg:
                if not resolved_acct:
                    resolved_acct = cfg.get("account_id")
                from_addr = cfg.get("username") or ""

            draft_id = call_sills(
                save_draft,
                {
                    "subject": subj,
                    "from_addr": from_addr,
                    "to_addr": to_str,
                    "cc_addr": cc_str,
                    "content": txt,
                    "html_content": htm,
                    "account_id": resolved_acct,
                },
            )

            # 若传入本地附件文件路径，同步挂接到草稿附件目录（与 ERP 草稿箱无缝打通）
            saved_attachments = []
            if draft_id and isinstance(attachments, list) and attachments:
                project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
                draft_dir = os.path.join(project_root, "data", "draft_attachments", str(int(draft_id)))
                os.makedirs(draft_dir, exist_ok=True)
                for idx, raw_path in enumerate(attachments):
                    fpath = str(raw_path or "").strip()
                    if not fpath or not os.path.isfile(fpath):
                        continue
                    fname = os.path.basename(fpath)
                    safe_name = f"{idx}_{fname}"
                    dst = os.path.join(draft_dir, safe_name)
                    shutil.copy2(fpath, dst)
                    ctype, _ = mimetypes.guess_type(fname)
                    saved_attachments.append({
                        "stored_name": safe_name,
                        "filename": fname,
                        "content_type": ctype or "application/octet-stream",
                        "size": os.path.getsize(dst),
                        "url": f"/api/mail/draft/{int(draft_id)}/attachment/{safe_name}",
                    })
                if saved_attachments:
                    with open(os.path.join(draft_dir, "manifest.json"), "w", encoding="utf-8") as mf:
                        json.dump(saved_attachments, mf, ensure_ascii=False, indent=2)

            actor = (actor_emp_id or default_emp_id).strip() or default_emp_id
            call_sills(
                record_mcp_audit_log,
                actor_emp_id=actor,
                tool_name="mail_draft_create",
                target_id=str(draft_id or ""),
                payload={
                    "draft_id": draft_id,
                    "to": to_str,
                    "cc": cc_str,
                    "subject": subj,
                    "reply_to_mail_id": reply_to_mail_id,
                    "cli_id": cli_id,
                    "attachment_count": len(saved_attachments),
                },
                comment=f"创建邮件草稿 #{draft_id}: {subj} -> {to_str}（仅存草稿箱，待人工审核发送）",
            )

            return to_json_safe({
                "success": bool(draft_id),
                "draft_id": draft_id,
                "mail_id": draft_id,
                "erp_draft_url": f"/mail?folder=draft&draft_id={draft_id}",
                "attachments": saved_attachments,
                "notice": "已写入 ERP 邮件草稿箱，未发送，请由董事长在 ERP 界面审核后点击发送。",
            })

        @mcp.tool(annotations=GOVERNANCE_WRITE_ANNOTATIONS)
        def mail_draft_update(
            draft_id: int,
            to: Any = None,
            cc: Any = None,
            subject: Optional[str] = None,
            body_text: Optional[str] = None,
            body_html: Optional[str] = None,
            include_signature: bool = True,
            actor_emp_id: str = "",
        ) -> dict[str, Any]:
            """更新 ERP 邮件草稿箱中的既有草稿（重写正文时默认保留/补齐系统邮件签名，仅修改草稿，不发送、不删除）。

            Args:
                draft_id: 草稿 ID（必填）。
                to: 新的收件人（可选）。
                cc: 新的抄送人（可选）。
                subject: 新的邮件主题（可选）。
                body_text: 新的纯文本正文（可选）。
                body_html: 新的 HTML 正文（可选）。
                include_signature: 更新正文时是否自动补齐系统邮件签名（默认 True，防重复追加）。
                actor_emp_id: 操作员工号（默认当前 AI 岗位工号）。
            """
            import html as html_lib

            from Sills.db_ai_governance import record_mcp_audit_log
            from Sills.db_mail_core import get_draft_by_id, update_draft
            from Sills.db_mail_sync import append_signature_to_draft

            did = int(draft_id)
            existing = call_sills(get_draft_by_id, did)
            if not existing:
                return {"success": False, "error": f"未找到草稿: {did}"}

            new_to = _normalize_addr_list(to) if to is not None else (existing.get("to_addr") or "")
            new_cc = _normalize_addr_list(cc) if cc is not None else (existing.get("cc_addr") or "")
            new_subj = subject.strip() if subject is not None else (existing.get("subject") or "")
            new_txt = body_text if body_text is not None else (existing.get("content") or "")
            new_html = body_html if body_html is not None else (existing.get("html_content") or "")
            if body_text is not None and body_html is None:
                new_html = (
                    '<div style="font-family: arial; font-size: 13px; color: rgb(0, 0, 0); line-height: 1.5;">'
                    + html_lib.escape(new_txt).replace("\r\n", "\n").replace("\n", "<br>")
                    + "</div>"
                )
            elif body_html is not None and body_text is None:
                new_txt = strip_html_tags(new_html)
            if include_signature and (body_text is not None or body_html is not None):
                new_txt, new_html = call_sills(append_signature_to_draft, new_txt, new_html, True)

            ok = call_sills(
                update_draft,
                did,
                {
                    "subject": new_subj,
                    "to_addr": new_to,
                    "cc_addr": new_cc,
                    "content": new_txt,
                    "html_content": new_html,
                },
            )

            actor = (actor_emp_id or default_emp_id).strip() or default_emp_id
            call_sills(
                record_mcp_audit_log,
                actor_emp_id=actor,
                tool_name="mail_draft_update",
                target_id=str(did),
                payload={"draft_id": did, "to": new_to, "cc": new_cc, "subject": new_subj, "success": ok},
                comment=f"更新邮件草稿 #{did}: {new_subj}",
            )

            return to_json_safe({
                "success": bool(ok),
                "draft_id": did,
                "mail_id": did,
                "erp_draft_url": f"/mail?folder=draft&draft_id={did}",
            })
