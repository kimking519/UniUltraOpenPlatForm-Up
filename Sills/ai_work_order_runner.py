"""AI 工单后台自动调度器（路线 1：AGY CLI + uniultra-erp MCP 真正自主执行）。

职责：
1. 董事长在审批台派发新工单（working）或打回返工（rejected）后，异步唤醒本机 AGY CLI；
2. AGY 以 901~907 对应岗位身份，通过已挂载的 uniultra-erp MCP 自主查询 ERP 数据、拆分子工单，
   并调用 work_order_submit / work_order_resubmit 呈批回董事长审批台；
3. 若 AGY 正常返回了文本报告但未调用提交工具，自动兜底落库呈批，避免结果丢失；
4. 全程维护内存防重锁与最近执行状态，供审批台前端实时轮询展示。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import threading
import time
from datetime import datetime
from typing import Any, Optional

from Sills.db_ai_governance import (
    AI_VIRTUAL_EMPLOYEES,
    get_work_order_detail,
    resubmit_work_order,
    submit_work_order,
)

AI_EMP_IDS = {row[0] for row in AI_VIRTUAL_EMPLOYEES}
AI_ROLE_MAP = {
    row[0]: {
        "emp_id": row[0],
        "department": row[1],
        "position": row[2],
        "emp_name": row[3],
        "remark": row[5],
    }
    for row in AI_VIRTUAL_EMPLOYEES
}

ROLE_DUTY_GUIDES: dict[str, str] = {
    "901": (
        "你是 901 AI CEO（总调度官）。收到董事长派发的工单后，先用 uniultra-erp MCP 工具查询相关客户、邮件、询价、报价、订单或流水；"
        "给出清晰的总控结论与执行方案；如涉及需要 902~907 下游专业岗位协作的事项，可用 work_order_create 拆分子工单并在主工单中汇总清单；"
        "切勿越权代替董事长批准，整理完毕后必须调用 work_order_submit（首次）或 work_order_resubmit（打回返工）呈批。"
    ),
    "902": (
        "你是 902 AI 需求风控专员。负责核查询价型号、封装、品牌、数量、交期与历史坑点，排查风险与重复询价；"
        "请通过 uniultra-erp MCP 查询相关询价/报价/客户历史后，出具风控结论并呈批。"
    ),
    "903": (
        "你是 903 AI 寻源采购专员。负责核查历史报价与采购成本、供应商渠道与现货价量对比，列出需董事长 QQ 实盘询价的型号清单；"
        "请通过 uniultra-erp MCP 查询历史报价/采购/供应商后，出具寻源报告并呈批。"
    ),
    "904": (
        "你是 904 AI 商务单证专员。负责报价单、PI、CI、客户邮件草稿与单证核对；"
        "请通过 uniultra-erp MCP 查询客户、订单、报价和邮件往来后，出具单证方案并呈批。"
    ),
    "905": (
        "你是 905 AI 财务核销专员。负责核对订单金额、银行水单流水、汇率与收付款差异；"
        "请通过 uniultra-erp MCP 查询订单与银行流水后，出具财务核销报告并呈批。"
    ),
    "906": (
        "你是 906 AI 履约售后专员。负责跟进采购到货、发货物流、客户签收反馈与异常 RMA 退换货处理；"
        "请通过 uniultra-erp MCP 查询订单、采购与客户邮件后，出具履约/售后方案并呈批。"
    ),
    "907": (
        "你是 907 AI 销售营销专员。负责客户开发、沉默客户唤醒、开发信策略与商机跟进；"
        "请通过 uniultra-erp MCP 查询客户库、邮件与历史成交记录后，出具营销方案并呈批。"
    ),
}

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_DEFAULT_AGENT_WORKSPACE = os.path.join(os.path.dirname(_PROJECT_ROOT), "Agents", "xiaogu")

# 901~907 岗位与业务端工作区 Skill 目录映射（Agents/xiaogu/.agents/skills/role-*/SKILL.md）
ROLE_SKILL_MAP: dict[str, str] = {
    "901": "role-ceo",
    "902": "role-demand-risk",
    "903": "role-sourcing-buyer",
    "904": "role-sales-doc",
    "905": "role-finance",
    "906": "role-fulfillment-rma",
    "907": "role-marketing",
}

_LOCK = threading.Lock()
_RUNNING_JOBS: dict[str, dict[str, Any]] = {}
_LAST_RESULTS: dict[str, dict[str, Any]] = {}


def _resolve_agent_workspace() -> str:
    """解析 AI 虚拟公司业务端工作区目录（优先环境变量 AI_AGENT_WORKSPACE，其次同级 Agents/xiaogu，兜底 ERP 根目录）。"""
    env_dir = (os.environ.get("AI_AGENT_WORKSPACE") or "").strip()
    if env_dir and os.path.isdir(env_dir):
        return env_dir
    if os.path.isdir(_DEFAULT_AGENT_WORKSPACE):
        return _DEFAULT_AGENT_WORKSPACE
    return _PROJECT_ROOT


def _resolve_role_skill_path(owner_id: str, workspace_dir: str) -> tuple[str, str]:
    """返回 (skill_name, skill_md_path)；若未找到文件则路径为空字符串。"""
    skill_name = ROLE_SKILL_MAP.get(str(owner_id or "").strip(), "")
    if not skill_name:
        return "", ""
    candidate = os.path.join(workspace_dir, ".agents", "skills", skill_name, "SKILL.md")
    if os.path.isfile(candidate):
        return skill_name, candidate
    return skill_name, ""


def is_ai_employee(emp_id: str) -> bool:
    return str(emp_id or "").strip() in AI_EMP_IDS


def get_running_status() -> dict[str, Any]:
    """返回当前正在由 AGY+MCP 办理的工单及最近执行结果摘要。"""
    with _LOCK:
        running = {wid: dict(info) for wid, info in _RUNNING_JOBS.items()}
        recent = {wid: dict(info) for wid, info in _LAST_RESULTS.items()}
    ws = _resolve_agent_workspace()
    return {
        "running": running,
        "recent": recent,
        "agy_available": bool(shutil.which("agy")),
        "agent_workspace": ws,
    }


def _build_mcp_prompt(detail: dict[str, Any], trigger: str, workspace_dir: str) -> str:
    work_id = detail.get("work_id", "")
    owner_id = str(detail.get("owner_emp_id") or "901").strip()
    role = AI_ROLE_MAP.get(owner_id, {"position": "AI专员", "emp_name": f"AI-{owner_id}"})
    duty = ROLE_DUTY_GUIDES.get(owner_id, ROLE_DUTY_GUIDES["901"])
    status = detail.get("status", "working")
    version = detail.get("version", 1)
    skill_name, skill_md_path = _resolve_role_skill_path(owner_id, workspace_dir)

    is_reject = (trigger == "reject" or status == "rejected")
    submit_tool = "work_order_resubmit" if is_reject else "work_order_submit"
    reject_hint = ""
    if is_reject:
        reject_hint = (
            f"\n【重要：本工单已被董事长打回（第 {detail.get('reject_count', 1)} 次）】\n"
            f"董事长最新打回批示：{detail.get('last_decision_note') or '请查看 work_order_detail 中的审计日志'}\n"
            "你必须严格逐条回应打回批示，修订方案后调用 work_order_resubmit（必填 change_note 说明改了什么）。\n"
        )

    skill_step = ""
    if skill_md_path:
        skill_step = (
            f"0. 【必须先加载岗位 Skill SOP】先读取你所在岗位的 Skill 规范文件：`{skill_md_path}`"
            f"（Skill 名称：`{skill_name}`），严格按照其中的岗位职责、排坑红线、结构化输出模板与汇报要求执行。\n"
        )

    return (
        f"你现在是 UniUltraOpenPlatForm 公司的虚拟员工「{owner_id} {role['emp_name']}（{role['position']}）」。\n"
        f"{duty}\n\n"
        f"【收到董事长审批台派发工单】\n"
        f"- 工单号 (work_id): {work_id}\n"
        f"- 当前状态: {status} (v{version})\n"
        f"- 业务阶段: {detail.get('biz_stage')} ({detail.get('biz_stage_label', '')})\n"
        f"- 标题: {detail.get('title', '')}\n"
        f"- 关联客户ID: {detail.get('cli_id') or '未指定'}\n"
        f"- 关联单据: {detail.get('ref_type') or ''} {detail.get('ref_id') or '未指定'}\n"
        f"- 初始任务要求: {detail.get('summary') or '无'}\n"
        f"{reject_hint}\n"
        f"【必须严格按以下 Skill + MCP 闭环步骤执行】\n"
        f"{skill_step}"
        f"1. 立即调用 `uniultra-erp` MCP 的 `work_order_detail(work_id=\"{work_id}\")` 读取完整工单上下文与历史审计日志。\n"
        f"2. 根据岗位 Skill 与任务需求，自主调用 `uniultra-erp` MCP 的真实业务工具（如 `customer_list`、`mail_list`、`mail_detail`、`offer_list`、`offer_create`/`offer_update`、`customer_order_list`/`customer_order_detail`、`buy_list`、`bank_transaction_list`、`todo_create`/`todo_update`、`mail_draft_create`/`mail_draft_update` 等），严禁编造数据。\n"
        f"3. 如你是 901 AI CEO 且需要下游岗位协作，可用 `work_order_create` 创建子工单指派给对应岗位（902~907），并在主工单报告中列出子工单号。\n"
        f"4. 整理清晰、可直接供董事长拍板的中文办理报告（包含：核心结论 summary、数据依据与风险提示 basis_text、结构化明细 payload）。\n"
        f"5. 最后务必调用 `uniultra-erp` MCP 的 `{submit_tool}`（参数 `actor_emp_id=\"{owner_id}\"`）将工单提交到「待董事长审批」状态。\n"
        f"6. 严禁代替董事长审批，严禁直接对外发送真实邮件或删除业务数据。\n"
    )


def _run_work_order_worker(work_id: str, trigger: str) -> None:
    t0 = time.time()
    detail = get_work_order_detail(work_id)
    if not detail:
        with _LOCK:
            _RUNNING_JOBS.pop(work_id, None)
            _LAST_RESULTS[work_id] = {
                "success": False,
                "message": f"未找到工单 {work_id}",
                "finished_at": datetime.now().strftime("%H:%M:%S"),
            }
        return

    owner_id = str(detail.get("owner_emp_id") or "901").strip()
    orig_status = detail.get("status", "working")
    agy_bin = shutil.which("agy")
    if not agy_bin:
        with _LOCK:
            _RUNNING_JOBS.pop(work_id, None)
            _LAST_RESULTS[work_id] = {
                "success": False,
                "message": "本机未找到 agy CLI 命令，请先安装并登录 Antigravity CLI。",
                "finished_at": datetime.now().strftime("%H:%M:%S"),
            }
        return

    agent_cwd = _resolve_agent_workspace()
    prompt = _build_mcp_prompt(detail, trigger, agent_cwd)
    # Windows 下 --mode auto 依赖 Win11 24H2+ 沙箱接口，非交互 MCP 办理改用 --dangerously-skip-permissions
    cmd = [agy_bin, "--dangerously-skip-permissions", "--print-timeout", "240s", "-p", prompt]

    try:
        proc = subprocess.run(
            cmd,
            cwd=agent_cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=260,
        )
        elapsed_s = round(time.time() - t0, 1)
        out_text = (proc.stdout or "").strip()
        err_text = (proc.stderr or "").strip()

        # 重新检查工单状态：看 AGY 是否已通过 MCP 自主调用 submit/resubmit
        after = get_work_order_detail(work_id) or {}
        after_status = after.get("status", "")

        if after_status == "pending_review":
            msg = f"AGY+MCP 已自主办理并呈批（耗时 {elapsed_s}s）"
            ok = True
        elif proc.returncode == 0 and out_text:
            # AGY 正常返回了报告但忘记调提交工具：自动兜底落库呈批，不丢结果
            summary_text = out_text[:1500]
            basis_text = f"由 AGY CLI + uniultra-erp MCP 办理（耗时 {elapsed_s}s），系统自动兜底呈批。"
            if orig_status == "rejected" or after_status == "rejected":
                ok, sub_msg, _ = resubmit_work_order(
                    work_id=work_id,
                    actor_emp_id=owner_id,
                    change_note=f"已按董事长打回批示重新通过 AGY+MCP 办理修订（耗时 {elapsed_s}s）",
                    summary=summary_text,
                    basis_text=basis_text,
                    payload={"agy_mcp_report": out_text},
                )
            else:
                ok, sub_msg, _ = submit_work_order(
                    work_id=work_id,
                    actor_emp_id=owner_id,
                    summary=summary_text,
                    basis_text=basis_text,
                    payload={"agy_mcp_report": out_text},
                    comment=f"AGY+MCP 办理完成（耗时 {elapsed_s}s）",
                )
            msg = sub_msg if ok else f"AGY 已返回结果但呈批失败: {sub_msg}"
        else:
            ok = False
            detail_err = (err_text or out_text or f"返回码 {proc.returncode}")[:260]
            msg = f"AGY CLI 执行失败（{elapsed_s}s）：{detail_err}"

        with _LOCK:
            _RUNNING_JOBS.pop(work_id, None)
            _LAST_RESULTS[work_id] = {
                "success": ok,
                "message": msg,
                "elapsed_s": elapsed_s,
                "finished_at": datetime.now().strftime("%H:%M:%S"),
            }
    except subprocess.TimeoutExpired:
        with _LOCK:
            _RUNNING_JOBS.pop(work_id, None)
            _LAST_RESULTS[work_id] = {
                "success": False,
                "message": "AGY+MCP 办理超时（超过 260 秒），可点击「唤醒 AI 办理」重试。",
                "finished_at": datetime.now().strftime("%H:%M:%S"),
            }
    except Exception as e:
        with _LOCK:
            _RUNNING_JOBS.pop(work_id, None)
            _LAST_RESULTS[work_id] = {
                "success": False,
                "message": f"调度异常：{str(e)}",
                "finished_at": datetime.now().strftime("%H:%M:%S"),
            }


def dispatch_work_order_async(work_id: str, trigger: str = "create") -> tuple[bool, str]:
    """异步唤醒本机 AGY CLI + uniultra-erp MCP 领取并办理指定工单。"""
    wid = str(work_id or "").strip()
    if not wid:
        return False, "work_id 不能为空"

    detail = get_work_order_detail(wid)
    if not detail:
        return False, f"未找到工单: {wid}"

    owner_id = str(detail.get("owner_emp_id") or "").strip()
    if not is_ai_employee(owner_id):
        return False, f"责任人 {owner_id} 不是 AI 虚拟岗位（901~907），不自动唤醒"

    status = detail.get("status", "")
    if status not in ("working", "rejected"):
        return False, f"当前状态为 {status}，仅办理中(working)或已打回(rejected)工单可唤醒 AI"

    if not shutil.which("agy"):
        return False, "本机未找到 agy CLI，无法通过 AGY+MCP 自主办理"

    with _LOCK:
        if wid in _RUNNING_JOBS:
            return True, f"工单 {wid} 正在由 AGY+MCP 办理中"
        _RUNNING_JOBS[wid] = {
            "work_id": wid,
            "owner_emp_id": owner_id,
            "trigger": trigger,
            "started_at": datetime.now().strftime("%H:%M:%S"),
        }
        _LAST_RESULTS.pop(wid, None)

    th = threading.Thread(target=_run_work_order_worker, args=(wid, trigger), daemon=True)
    th.start()
    return True, f"已通过 AGY+MCP 唤醒 {owner_id} 领取并办理工单 {wid}"
