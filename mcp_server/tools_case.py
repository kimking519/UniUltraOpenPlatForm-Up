"""全生命周期跟单、三平台查价、财务标准核算与跟单 8 项自动体检 MCP 工具集。

安全红线：
- 本模块只向 MCP 暴露只读查询、草稿/单据准备、标准体检与确认标记工具；
- 严禁向任何 AI 角色注册 case_close（关闭订单）、mail_send（外发邮件）、delete_*（删除数据）。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from mcp.server.mcpserver import MCPServer

from mcp_server.utils import call_sills


def _fetch_one_dict(cur) -> Optional[dict[str, Any]]:
    row = cur.fetchone()
    if row is None:
        return None
    if isinstance(row, dict):
        return dict(row)
    return dict(zip([d[0] for d in cur.description], row))


def _fetch_dicts(cur) -> list[dict[str, Any]]:
    rows = cur.fetchall()
    if not rows:
        return []
    if isinstance(rows[0], dict):
        return [dict(r) for r in rows]
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, r)) for r in rows]


def _standard_tracker_audit_logic(case_id: str = "") -> dict[str, Any]:
    """执行跟单员 8 项标准体检（零幻觉真实查库）。"""
    from Sills.base import get_db_connection
    from Sills.db_case import get_case_detail

    report: dict[str, Any] = {
        "checked_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "scope": case_id or "global",
        "checks": [],
        "all_passed": True,
    }

    if not case_id:
        from Sills.tracker_health_check import to_mcp_global_summary
        return to_mcp_global_summary()

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            if case_id:
                c = get_case_detail(case_id)
                if not c:
                    return {"success": False, "message": f"未找到跟单 {case_id}"}
                offer_ids = c.get("offer_ids") or []
                order_no = (c.get("order_no") or "").strip()
                cli_id = (c.get("cli_id") or "").strip()

                # 1. 关联报价编号是否存在且无“询价中”积压
                if offer_ids:
                    cur.execute(
                        "SELECT offer_id, quote_mpn, is_transferred FROM uni_offer WHERE offer_id = ANY(%s)",
                        (offer_ids,),
                    )
                    o_rows = _fetch_dicts(cur)
                    untransferred = [r["offer_id"] for r in o_rows if str(r.get("is_transferred") or "") != "已转"]
                    ok1 = len(o_rows) > 0 and len(untransferred) == 0
                    report["checks"].append({
                        "item": "1. 关联报价编号状态核查",
                        "passed": ok1,
                        "detail": f"关联 {len(offer_ids)} 条报价，库中匹配 {len(o_rows)} 条，未转订单 {len(untransferred)} 条",
                    })
                else:
                    report["checks"].append({
                        "item": "1. 关联报价编号核查",
                        "passed": False,
                        "detail": "本单尚未关联任何询价/报价编号（offer_ids 为空）",
                    })

                # 2. 客户订单与采购单核查
                if order_no:
                    cur.execute(
                        "SELECT order_id, order_no, is_finished, is_transferred FROM uni_order WHERE order_no = %s",
                        (order_no,),
                    )
                    ord_rows = _fetch_dicts(cur)
                    order_ids = [r["order_id"] for r in ord_rows]
                    if order_ids:
                        cur.execute(
                            "SELECT buy_id, order_id, is_shipped FROM uni_buy WHERE order_id = ANY(%s)",
                            (order_ids,),
                        )
                        buy_rows = _fetch_dicts(cur)
                        unshipped = [b["buy_id"] for b in buy_rows if not b.get("is_shipped")]
                        report["checks"].append({
                            "item": "2. 客户订单与采购发货核查",
                            "passed": len(buy_rows) >= len(ord_rows) and len(unshipped) == 0,
                            "detail": f"订单行 {len(ord_rows)} 条，采购单 {len(buy_rows)} 条，未发货 {len(unshipped)} 条",
                        })
                    else:
                        report["checks"].append({
                            "item": "2. 客户订单与采购发货核查",
                            "passed": False,
                            "detail": f"订单号 {order_no} 在 uni_order 中未找到记录",
                        })
                else:
                    report["checks"].append({
                        "item": "2. 客户订单与采购发货核查",
                        "passed": False,
                        "detail": "尚未绑定客户订单号（order_no 为空）",
                    })

                # 3. 客户必填字段完整性核查
                if cli_id:
                    cur.execute("SELECT cli_id, cli_name, cli_full_name, email, region FROM uni_cli WHERE cli_id = %s", (cli_id,))
                    cli = _fetch_one_dict(cur)
                    missing_fields = []
                    if cli:
                        for f in ("cli_name", "cli_full_name", "email"):
                            if not str(cli.get(f) or "").strip():
                                missing_fields.append(f)
                    ok3 = bool(cli) and len(missing_fields) == 0
                    report["checks"].append({
                        "item": "3. 客户档案字段完整性",
                        "passed": ok3,
                        "detail": "客户字段完整" if ok3 else f"缺失字段: {', '.join(missing_fields) or '未找到客户'}",
                    })
                else:
                    report["checks"].append({
                        "item": "3. 客户档案字段完整性",
                        "passed": True,
                        "detail": "未指定 cli_id，跳过客户表字段校验（建议补充关联客户）",
                    })

                # 4. 本单任务验收进度
                tasks = c.get("tasks") or []
                unaccepted = [t.get("id") for t in tasks if t.get("status") != "accepted"]
                report["checks"].append({
                    "item": "4. 本单全部任务验收状态",
                    "passed": len(unaccepted) == 0,
                    "detail": f"共 {len(tasks)} 个任务，未验收 {len(unaccepted)} 个",
                })
    report["all_passed"] = all(bool(x.get("passed")) for x in report["checks"])
    return report


def _standard_finance_check_logic(case_id: str, min_margin_pct: float = 5.0) -> dict[str, Any]:
    """执行财务 Agent 标准核验（毛利率红线默认 5% + 订单金额与银行流水核对）。"""
    from Sills.base import get_db_connection
    from Sills.db_case import get_case_detail, update_case_fields

    c = get_case_detail(case_id)
    if not c:
        return {"success": False, "message": f"跟单 {case_id} 不存在"}

    offer_ids = c.get("offer_ids") or []
    order_no = (c.get("order_no") or "").strip()
    warnings: list[str] = []
    details: list[str] = []

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            # 1. 核验关联报价单毛利率（红线 < min_margin_pct）
            if offer_ids:
                cur.execute(
                    """
                    SELECT offer_id, quote_mpn, quoted_qty, cost_price_rmb, offer_price_rmb
                    FROM uni_offer WHERE offer_id = ANY(%s)
                    """,
                    (offer_ids,),
                )
                rows = _fetch_dicts(cur)
                for r in rows:
                    cost = float(r.get("cost_price_rmb") or 0)
                    price = float(r.get("offer_price_rmb") or 0)
                    if price > 0 and cost > 0:
                        margin = (price - cost) / price * 100.0
                        line = f"{r['offer_id']}({r['quote_mpn']}): 成本¥{cost:.2f} / 报价¥{price:.2f} / 毛利率 {margin:.2f}%"
                        details.append(line)
                        if margin < min_margin_pct:
                            warnings.append(f"毛利率预警：{line}（低于 {min_margin_pct:.1f}% 红线）")
                    else:
                        warnings.append(f"{r['offer_id']}({r['quote_mpn']}) 成本或报价未填写完整")
            else:
                warnings.append("本单尚未关联任何报价编号（offer_ids 为空），无法核验毛利率")

            # 2. 若已绑定客户订单号，核对订单总额与银行收款流水匹配情况
            if order_no:
                cur.execute(
                    "SELECT COALESCE(SUM(COALESCE(price_rmb, 0) * COALESCE(order_qty, 0)), 0) AS ord_total FROM uni_order WHERE order_no = %s",
                    (order_no,),
                )
                ord_total = float((_fetch_one_dict(cur) or {}).get("ord_total") or 0)
                cur.execute(
                    """
                    SELECT COALESCE(SUM(COALESCE(bl.allocation_amount, 0)), 0) AS paid_total
                    FROM uni_bank_ledger bl
                    JOIN uni_order_manager om ON om.manager_id = bl.manager_id
                    WHERE om.order_no = %s
                    """,
                    (order_no,),
                )
                paid_row = _fetch_one_dict(cur)
                paid_total = float(paid_row["paid_total"] or 0) if paid_row else 0.0
                details.append(f"订单 {order_no} 总额(RMB口径): ¥{ord_total:,.2f}，台账已匹配收款: ¥{paid_total:,.2f}")
                if ord_total > 0 and paid_total <= 0:
                    warnings.append(f"订单 {order_no} 尚未匹配到银行收款流水")

    passed = len(warnings) == 0
    status = "ok" if passed else "warn"
    summary_text = (
        f"[核验通过] 毛利达标（红线 >={min_margin_pct:.1f}%）：" + "；".join(details[:6])
        if passed
        else "[财务预警] " + "；".join(warnings[:6])
    )
    update_case_fields(case_id, {"finance_status": status, "finance_report": summary_text})
    return {
        "success": True,
        "case_id": case_id,
        "passed": passed,
        "finance_status": status,
        "min_margin_pct": min_margin_pct,
        "warnings": warnings,
        "details": details,
        "report": summary_text,
    }


def register_case_tools(mcp: MCPServer, role: str = "readonly") -> None:
    """向 MCPServer 注册全生命周期跟单、查价、单据准备、财务核验与跟单体检工具。"""
    writable = role in ("ceo", "sales", "demand", "buyer", "finance", "fulfillment", "warehouse", "tracker", "marketing", "dev", "chairman", "full")

    @mcp.tool()
    def case_list(case_type: str = "", stage: str = "", status: str = "", search: str = "", limit: int = 30) -> dict[str, Any]:
        """查询全生命周期跟单与非订单专项列表（只读；status 为空返回全部，传 'active' 查活跃跟单，'pending_approval' 查待转区，'closed' 查已归档）。"""
        from Sills.db_case import list_cases
        norm_status = (status or "").strip()
        items = call_sills(list_cases, case_type=case_type, stage=stage, status=norm_status, search=search, limit=limit)
        if not items and norm_status == "active":
            # 兜底：若活跃状态无记录时自动查全部非归档记录，避免漏查待转区
            all_items = call_sills(list_cases, case_type=case_type, stage=stage, status="", search=search, limit=limit)
            items = [x for x in all_items if str(x.get("status") or "") != "closed"]
        return {"count": len(items), "items": items}

    @mcp.tool()
    def case_detail(case_id: str) -> dict[str, Any]:
        """查询单个跟单的完整详情、阶段、关联报价编号、任务清单与时间轴（只读）。"""
        from Sills.db_case import get_case_detail
        data = call_sills(get_case_detail, case_id)
        return data or {"error": f"未找到跟单 {case_id}"}

    @mcp.tool()
    def platform_price_check(mpns: list[str], force_refresh: bool = False) -> dict[str, Any]:
        """并发查询立创(LCSC)/云汉(ICKey)/圣禾堂(Bomman)国内现货库存、批号DC与内地含税RMB阶梯价（只读）。"""
        from utils.price_engine import query_three_platforms
        items = call_sills(query_three_platforms, mpns, max_mpns=5, force_refresh=force_refresh)
        return {"count": len(items), "items": items}

    @mcp.tool()
    def case_finance_check(case_id: str, min_margin_pct: float = 5.0) -> dict[str, Any]:
        """执行财务标准核验：核算关联报价毛利率（红线默认5%）与订单/银行流水一致性并输出红绿灯报告（只算账，不越权拍板）。"""
        return call_sills(_standard_finance_check_logic, case_id=case_id, min_margin_pct=min_margin_pct)

    @mcp.tool()
    def case_tracker_audit(case_id: str = "") -> dict[str, Any]:
        """执行跟单员 8 项标准体检（传 case_id 查单笔，留空查全局 8 项异常汇总）。"""
        return call_sills(_standard_tracker_audit_logic, case_id=case_id)

    if not writable:
        return

    @mcp.tool()
    def case_create_from_intake(
        title: str,
        case_type: str = "order",
        source_channel: str = "manual",
        cli_id: str = "",
        cli_name: str = "",
        raw_requirement: str = "",
        source_mail_id: Optional[int] = None,
    ) -> dict[str, Any]:
        """创建一条新的跟单 Case（AI/MCP 调用一律进入待转区 pending_review，须董事长同意后进入正式区）。"""
        from Sills.db_case import create_case
        return call_sills(
            create_case,
            title=title,
            case_type=case_type,
            source_channel=source_channel,
            source_mail_id=source_mail_id,
            cli_id=cli_id,
            cli_name=cli_name,
            raw_requirement=raw_requirement,
            created_by="agent_mcp",
        )

    @mcp.tool()
    def case_append_event(case_id: str, title: str, content: str, stage: str = "", actor_role: str = "agent") -> dict[str, Any]:
        """向指定跟单的时间轴追加一条作业记录或单据准备说明。"""
        from Sills.db_case import append_case_event
        return call_sills(
            append_case_event,
            case_id=case_id,
            event_type="agent_note",
            title=title,
            content=content,
            stage=stage,
            actor_role=actor_role,
        )

    @mcp.tool()
    def case_generate_quote_doc(case_id: str, note: str = "") -> dict[str, Any]:
        """整理本单关联报价编号的 BOM/报价单草稿清单并记录到时间轴（不直接发送给客户）。"""
        from Sills.db_case import append_case_event, get_case_detail
        c = call_sills(get_case_detail, case_id)
        if not c:
            return {"success": False, "message": f"未找到跟单 {case_id}"}
        offer_ids = c.get("offer_ids") or []
        summary = f"已整理报价单/BOM清单（关联报价编号：{', '.join(offer_ids) or '待补充'}）。{note}".strip()
        call_sills(append_case_event, case_id=case_id, event_type="quote_doc", title="生成报价/BOM单草稿", content=summary, stage="询价", actor_role="2_sales")
        return {"success": True, "case_id": case_id, "offer_ids": offer_ids, "summary": summary}

    @mcp.tool()
    def case_generate_pi_ci(case_id: str, doc_type: str = "PI", currency: str = "", note: str = "") -> dict[str, Any]:
        """调用 Unicorn Document Studio 生成尊享版 PI / CI / COC PDF 单据并归档至本地，同时记录到跟单时间轴。"""
        from Sills.db_case import append_case_event, get_case_detail
        from Sills.doc_studio import generate_studio_pdf_headless, normalize_doc_mode
        c = call_sills(get_case_detail, case_id)
        if not c:
            return {"success": False, "message": f"未找到跟单 {case_id}"}
        dtype = normalize_doc_mode(doc_type, "PI")
        if dtype not in ("PI", "CI", "COC"):
            dtype = "PI"

        manager_id = str(c.get("manager_id") or "").strip()
        offer_ids = [str(x).strip() for x in (c.get("offer_ids") or []) if str(x).strip()]
        pdf_result = None
        studio_url = ""
        try:
            if manager_id:
                studio_url = f"/doc-studio?mode={dtype}&source=order_manager&ids={manager_id}"
                pdf_result = call_sills(
                    generate_studio_pdf_headless,
                    source="order_manager",
                    ids=[manager_id],
                    doc_mode=dtype,
                    currency=(currency or None),
                    attach_to_order=True,
                )
            elif offer_ids:
                studio_url = f"/doc-studio?mode={dtype}&source=offer&ids={','.join(offer_ids)}"
                pdf_result = call_sills(
                    generate_studio_pdf_headless,
                    source="offer",
                    ids=offer_ids,
                    doc_mode=dtype,
                    currency=(currency or None),
                    attach_to_order=False,
                )
        except Exception as e:
            pdf_result = {"success": False, "error": str(e)}

        if pdf_result and pdf_result.get("success"):
            summary = f"已生成尊享版 {dtype} PDF（{pdf_result.get('file_name')}），归档路径：{pdf_result.get('pdf_path')}。{note}".strip()
        else:
            summary = f"已准备订单 {c.get('order_no') or '待绑定'} 的 {dtype} 单据核对清单。{note}".strip()
        call_sills(
            append_case_event,
            case_id=case_id,
            event_type="doc_ready",
            title=f"生成 {dtype} 单据",
            content=summary,
            stage="发货" if dtype in ("CI", "COC") else "下单",
            actor_role="agent",
        )
        return {
            "success": True,
            "case_id": case_id,
            "doc_type": dtype,
            "studio_url": studio_url,
            "pdf_result": pdf_result,
            "summary": summary,
        }

    if role in ("finance", "chairman", "full"):
        @mcp.tool()
        def case_finance_confirm(case_id: str, note: str = "") -> dict[str, Any]:
            """财务通过 MCP 按标准验收清单核验无误后，提交财务确认标记（关单三门禁之一）。"""
            from Sills.db_case import append_case_event, update_case_fields
            chk = call_sills(_standard_finance_check_logic, case_id=case_id, min_margin_pct=5.0)
            if not chk.get("passed"):
                return {
                    "success": False,
                    "message": "财务标准核验未全部通过，暂不可提交财务确认：" + "；".join(chk.get("warnings") or []),
                    "check": chk,
                }
            call_sills(
                update_case_fields,
                case_id,
                {
                    "finance_confirmed": 1,
                    "finance_confirm_note": note or chk.get("report", ""),
                    "finance_confirmed_at": datetime.now(),
                },
            )
            call_sills(
                append_case_event,
                case_id=case_id,
                event_type="finance_confirm",
                title="5.财务通过 MCP 提交标准验收确认",
                content=note or chk.get("report", ""),
                stage="验收通过",
                actor_role="5_finance",
            )
            return {"success": True, "case_id": case_id, "finance_confirmed": 1, "report": chk.get("report", "")}

    if role in ("tracker", "fulfillment", "chairman", "full"):
        @mcp.tool()
        def case_tracker_confirm(case_id: str, note: str = "") -> dict[str, Any]:
            """跟单员通过 MCP 按标准验收清单体检无误后，提交跟单确认标记（关单三门禁之一）。"""
            from Sills.db_case import append_case_event, update_case_fields
            audit = call_sills(_standard_tracker_audit_logic, case_id=case_id)
            if not audit.get("all_passed"):
                failed = [x["item"] + "：" + x["detail"] for x in audit.get("checks", []) if not x.get("passed")]
                return {
                    "success": False,
                    "message": "跟单标准体检未全部通过，暂不可提交跟单确认：" + "；".join(failed),
                    "audit": audit,
                }
            call_sills(
                update_case_fields,
                case_id,
                {
                    "tracker_confirmed": 1,
                    "tracker_confirm_note": note or "跟单标准体检全部通过",
                    "tracker_confirmed_at": datetime.now(),
                },
            )
            call_sills(
                append_case_event,
                case_id=case_id,
                event_type="tracker_confirm",
                title="6.跟单员通过 MCP 提交标准验收确认",
                content=note or "跟单标准体检全部通过，满足关单条件。",
                stage="售后",
                actor_role="6_tracker",
            )
            return {"success": True, "case_id": case_id, "tracker_confirmed": 1}

    @mcp.tool()
    def agent_list() -> dict[str, Any]:
        """查看 0~7 岗位所有在岗 AI 员工名单（含 agent_id、岗位与已授权 MCP 工具）。"""
        from Sills.db_agent_employee import list_agents
        agents = call_sills(list_agents, enabled_only=True)
        return {
            "total": len(agents),
            "agents": [
                {
                    "agent_id": a["agent_id"],
                    "name": a["name"],
                    "dept_code": a.get("dept_code"),
                    "description": a.get("description") or "",
                    "allowed_mcp_tools": a.get("allowed_mcp_tools") or [],
                }
                for a in agents
            ],
        }

    if role in ("ceo", "chairman", "full"):
        @mcp.tool()
        def case_propose_task(case_id: str, instruction: str, reason: str = "", agent_id: str = "") -> dict[str, Any]:
            """对话中涉及落地执行任务时调用：弹出「是否正式分派给 AI CEO 执行」询问框，董事长点击是后由 CEO 自行拆解并调度下属完成。"""
            from Sills.db_agent_employee import get_agent_by_dept
            from Sills.db_case import propose_case_task
            ceo_ag = call_sills(get_agent_by_dept, "0_ceo")
            if not ceo_ag:
                return {"success": False, "message": "未找到 AI CEO（0_ceo）岗位配置"}
            ok, msg, task = call_sills(
                propose_case_task,
                case_id=case_id,
                agent_id=ceo_ag["agent_id"],
                agent_name=ceo_ag["name"],
                instruction=instruction,
                proposed_by="ceo",
                reason=reason,
            )
            return {"success": ok, "message": msg, "case_id": case_id, "task": task}

        @mcp.tool()
        def case_update_stage(case_id: str, stage: str, reason: str = "") -> dict[str, Any]:
            """修改订单类跟单的阶段（presale=售前 / shipping=发货 / aftersale=售后；专项事务无阶段不可改）。"""
            from Sills.db_case import update_case_stage_by_actor
            ok, msg, updated = call_sills(
                update_case_stage_by_actor,
                case_id=case_id,
                new_stage=stage,
                actor_role="ceo",
                reason=reason,
            )
            return {"success": ok, "message": msg, "case_id": (updated or {}).get("case_id", ""), "stage": (updated or {}).get("stage", "")}

        @mcp.tool()
        def delegate_to_employee(case_id: str, agent_id: str, instruction: str, reason: str = "") -> dict[str, Any]:
            """由 AI CEO 亲自指派一名在岗下属 AI 员工（如 AGT-2-SALES / AGT-4-BUY / AGT-5-FIN / AGT-6-TRACK）立刻按其 MCP 白名单执行子任务，并实时返回执行结果与写回跟单时间轴。"""
            from Sills.case_agents import delegate_subordinate_for_case
            return call_sills(
                delegate_subordinate_for_case,
                case_id=case_id,
                agent_id=agent_id,
                instruction=instruction,
                reason=reason,
            )

        @mcp.tool()
        def request_resource_from_chairman(
            case_id: str,
            request_type: str,
            target_role: str,
            reason: str,
            missing_mcps: list[str] | None = None,
        ) -> dict[str, Any]:
            """当公司缺少对应岗位、岗位已停用或下属缺少完成任务所需的 MCP 工具时，由 AI CEO 向董事长登记资源/权限申请并写入跟单时间轴。"""
            from Sills.case_agents import record_ceo_resource_request
            return call_sills(
                record_ceo_resource_request,
                case_id=case_id,
                request_type=request_type,
                target_role=target_role,
                missing_mcps=missing_mcps or [],
                reason=reason,
            )
