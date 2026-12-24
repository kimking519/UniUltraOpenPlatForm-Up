"""AI 员工后台 Timer 定时调度器（随 FastAPI lifespan 自动启动）。

特性：
1. 单守护线程每 15 秒扫描一次 uni_agent_employee 中到点任务；
2. 校验上班时段 work_hours（如 08:30-21:00），非上班时段不消耗 Token；
3. 维护每员工防并发重入锁（同一员工上一次未跑完不重复触发）；
4. 支持全局暂停/恢复调度、随时手动触发任意员工执行一次。
"""

from __future__ import annotations

import threading
import time
from datetime import datetime
from typing import Any

from Sills.db_agent_employee import calc_next_run_at, list_due_agents, update_agent

_SCHEDULER_LOCK = threading.Lock()
_SCHEDULER_STARTED = False
_SCHEDULER_PAUSED = False
_RUNNING_AGENTS: set[str] = set()


def _in_work_hours(work_hours: str, now: datetime) -> bool:
    """判断当前时间是否处于员工配置的上班时段（空字符串表示 24 小时可跑）。"""
    wh = (work_hours or "").strip()
    if not wh or "-" not in wh:
        return True
    try:
        start_s, end_s = [x.strip() for x in wh.split("-", 1)]
        sh, sm = [int(x) for x in start_s.split(":", 1)]
        eh, em = [int(x) for x in end_s.split(":", 1)]
        cur_min = now.hour * 60 + now.minute
        s_min = sh * 60 + sm
        e_min = eh * 60 + em
        if s_min <= e_min:
            return s_min <= cur_min <= e_min
        return cur_min >= s_min or cur_min <= e_min
    except Exception:
        return True


def is_scheduler_paused() -> bool:
    return _SCHEDULER_PAUSED


def set_scheduler_paused(paused: bool) -> bool:
    global _SCHEDULER_PAUSED
    _SCHEDULER_PAUSED = bool(paused)
    return _SCHEDULER_PAUSED


def get_running_agent_ids() -> list[str]:
    with _SCHEDULER_LOCK:
        return sorted(_RUNNING_AGENTS)


def trigger_agent_async(agent_id: str, trigger_type: str = "manual") -> tuple[bool, str]:
    """在后台线程中安全触发单个 AI 员工执行（带防重入锁）。"""
    with _SCHEDULER_LOCK:
        if agent_id in _RUNNING_AGENTS:
            return False, "该员工正在执行任务中，请稍候完成后再试"
        _RUNNING_AGENTS.add(agent_id)

    def _worker():
        try:
            from Sills.case_agents import run_agent_scheduled_job
            run_agent_scheduled_job(agent_id, trigger_type=trigger_type)
        except Exception as e:
            print(f"[AgentScheduler] 员工 {agent_id} 执行异常: {e}")
        finally:
            with _SCHEDULER_LOCK:
                _RUNNING_AGENTS.discard(agent_id)

    t = threading.Thread(target=_worker, daemon=True, name=f"agent-{agent_id}")
    t.start()
    return True, "已在后台触发执行"


def _scheduler_loop() -> None:
    while True:
        try:
            if not _SCHEDULER_PAUSED:
                now = datetime.now()
                due_list = list_due_agents(now)
                for ag in due_list:
                    aid = ag["agent_id"]
                    if not _in_work_hours(ag.get("work_hours") or "", now):
                        # 非上班时段跳过，并将 next_run_at 往后顺延避免反复命中
                        next_dt = calc_next_run_at(ag, now)
                        if next_dt:
                            update_agent(aid, {"timer_enabled": 1})
                        continue
                    trigger_agent_async(aid, trigger_type="timer")
        except Exception as e:
            print(f"[AgentScheduler] 轮询异常: {e}")
        time.sleep(15)


def start_agent_scheduler() -> None:
    """启动 AI 员工后台 Timer 守护线程（幂等，重复调用仅启动一次）。"""
    global _SCHEDULER_STARTED
    with _SCHEDULER_LOCK:
        if _SCHEDULER_STARTED:
            return
        _SCHEDULER_STARTED = True
    t = threading.Thread(target=_scheduler_loop, daemon=True, name="uni-agent-timer-scheduler")
    t.start()
    print("[系统] AI 员工 Timer 定时调度器已启动（每 15 秒扫描到点任务）")
