from fastapi import FastAPI, Request, Form, Depends, HTTPException, Response, Cookie, File, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware
from starlette.middleware.gzip import GZipMiddleware
from contextlib import asynccontextmanager
import asyncio
import threading
from Sills.base import init_db, get_db_connection, get_exchange_rates, get_default_rate, get_all_default_rates, set_default_rates, clear_cache
from Sills.db_daily import get_daily_list, add_daily, update_daily
from Sills.db_emp import get_emp_list, add_employee, batch_import_text, verify_login, change_password, update_employee, delete_employee
from Sills.db_vendor import add_vendor, batch_import_vendor_text, update_vendor, delete_vendor
from Sills.db_cli import get_cli_list, add_cli, batch_import_cli_text, update_cli, delete_cli
from Sills.db_quote import get_quote_list, add_quote, batch_import_quote_text, batch_import_quote_from_rows, delete_quote, update_quote, batch_delete_quote, batch_copy_quote, batch_add_quotes
from Sills.db_offer import get_offer_list, get_all_offers, get_recent_offer_clients, get_frequent_trading_clients, add_offer, batch_import_offer_text, update_offer, delete_offer, batch_delete_offer, batch_convert_from_quote, count_empty_customer_offers
from Sills.db_order import get_order_list, add_order, update_order_status, update_order, delete_order, batch_import_order, batch_delete_order, batch_convert_from_offer, get_order_by_id
from Sills.db_buy import get_buy_list, add_buy, update_buy_node, update_buy, delete_buy, batch_import_buy, batch_delete_buy, batch_convert_from_order, batch_mark_shipped
from Sills.db_order_manager import (
    get_manager_list, get_manager_by_id, add_manager, update_manager, delete_manager,
    add_offer_to_manager, remove_offer_from_manager, get_manager_offers,
    get_available_offers_for_manager, batch_import_manager, batch_import_manager_from_rows, batch_delete_managers,
    add_attachment, get_attachments, delete_attachment, get_all_managers_for_export
)
from Sills.db_mail import (
    get_mail_list, get_mail_by_id, save_email, delete_email,
    create_mail_relation, get_mail_relations, remove_mail_relation,
    get_mail_config, is_sync_locked, get_sync_progress,
    # 多账户管理
    get_all_mail_accounts, get_mail_account_by_id, add_mail_account,
    update_mail_account, switch_current_account, delete_mail_account,
    # 同步间隔设置
    get_sync_interval, set_sync_interval,
    # 文件夹管理
    get_folders, get_folder_by_id, add_folder, update_folder, delete_folder,
    get_mail_count_by_folder, get_mails_by_folder,
    # 过滤规则管理
    get_filter_rules, add_filter_rule, update_filter_rule, delete_filter_rule,
    # 自动分类
    auto_classify_emails, classify_mails
)
from Sills.mail_service import sync_inbox, sync_inbox_async, send_email_now
from Sills.ai_service import intent_recognizer, smart_replier
from Sills.db_config import is_postgresql, is_sqlite, get_pg_config, get_sqlite_path
from Sills.db_bank_transaction import (
    get_transaction_list, get_all_transactions, get_transaction_by_id, add_transaction,
    batch_import_transactions, update_transaction, delete_transaction,
    batch_delete_by_batch, batch_delete_selected, get_batch_list, update_matched_status
)
from Sills.db_bank_ledger import (
    get_ledger_by_transaction, get_ledger_by_manager, create_ledger,
    delete_ledger, update_ledger, set_primary_ledger, get_ledger_summary,
    validate_allocation_amount
)
from Sills.db_task_board import get_all_tasks, get_task_counts, update_task_status, add_alert, delete_alert, get_all_task_rules, set_task_rule
from Sills.db_todo import init_todo_table
from Sills.db_ai_governance import init_ai_governance_tables
from routes.todo import create_todo_router
from routes.operator import create_operator_router
from routes.case_center import create_case_center_router
from routes.agent_manager import create_agent_manager_router
from routes.health_check import create_health_check_router
from utils.price_engine import PriceEngine

from typing import Optional
import uvicorn
import shutil
import os
import platform
import io
import json
import base64
import urllib.request
import urllib.error
from datetime import datetime
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.mime.base import MIMEBase
from email import encoders
import openpyxl


def get_backup_root():
    """获取备份根目录"""
    is_windows = platform.system() == "Windows"
    return r"E:\WorkPlace\1_AIemployee\备份目录" if is_windows else "/home/kim/workspace/DbBackup"


def start_auto_backup():
    """启动自动备份定时任务"""
    import threading
    import time

    def backup_loop():
        while True:
            try:
                # 每24小时备份一次
                time.sleep(24 * 60 * 60)
                # 备份逻辑可以在这里添加
            except Exception as e:
                print(f"[Backup] Error: {e}")

    backup_thread = threading.Thread(target=backup_loop, daemon=True)
    backup_thread.start()


def resume_interrupted_tasks():
    """恢复服务器重启时中断的邮件任务

    将状态为 running 但实际没有活跃发送线程的任务改为 paused，
    并自动恢复发送。
    """
    from Sills.db_email_task import get_interrupted_tasks, start_task
    from Sills.email_sender import start_email_worker

    try:
        # 获取所有状态为 running 的任务（这些任务在重启时中断）
        interrupted_tasks = get_interrupted_tasks()

        if not interrupted_tasks:
            print("[Startup] 没有中断的邮件任务")
            return

        print(f"[Startup] 发现 {len(interrupted_tasks)} 个中断的邮件任务，正在恢复...")

        for task in interrupted_tasks:
            task_id = task.get('task_id')
            task_name = task.get('task_name', '未知任务')

            # 检查是否有已完成的发送记录（说明任务之前正在执行）
            sent_count = task.get('sent_count', 0)
            total_count = task.get('total_count', 0)

            if sent_count < total_count:
                # 任务未完成，恢复执行
                print(f"[Startup] 恢复任务: {task_name} ({task_id}), 进度: {sent_count}/{total_count}")
                start_task(task_id)
                start_email_worker(task_id)
            else:
                # 任务已完成但状态未更新，修正为 completed
                from Sills.db_email_task import complete_task
                complete_task(task_id)
                print(f"[Startup] 任务已完成: {task_name} ({task_id})")

    except Exception as e:
        print(f"[Startup] 恢复邮件任务失败: {e}")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """应用生命周期管理"""
    # Startup
    init_db()
    init_todo_table()
    init_ai_governance_tables()
    from Sills.db_supplier_quote import init_supplier_quote_table
    init_supplier_quote_table()
    try:
        from Sills.db_biz_capability import seed_default_capabilities
        from Sills.db_agent_employee import seed_default_agents
        from Sills.db_case import ensure_case_tables
        from Sills.agent_scheduler import start_agent_scheduler
        ensure_case_tables()
        seed_default_capabilities()
        seed_default_agents()
        start_agent_scheduler()
    except Exception as _e:
        print(f"[Startup] 初始化跟单中心与AI员工调度失败: {_e}")
    start_auto_backup()

    # 检查并恢复中断的邮件任务
    resume_interrupted_tasks()

    # 启动后端全局定时增量收信守护线程（切到其他功能区也能自动拉新邮件）
    try:
        from Sills.mail_service import start_background_mail_refresh
        start_background_mail_refresh()
    except Exception as _me:
        print(f"[Startup] 启动后台自动收信线程失败: {_me}")

    # 启动低频系统性能健康度监控守护线程（15s 低开销采样）
    try:
        from Sills.perf_monitor import start_perf_monitor
        start_perf_monitor()
    except Exception as _pe:
        print(f"[Startup] 启动性能健康度监控失败: {_pe}")

    # 若已配置并启用飞书机器人，则自动拉起官方 WebSocket 长连接
    try:
        from Sills.feishu_bridge import auto_start_feishu_bridge_if_enabled
        auto_start_feishu_bridge_if_enabled()
    except Exception as _fe:
        print(f"[Startup] 自动启动飞书机器人失败: {_fe}")

    yield
    # Shutdown
    try:
        from Sills.mail_service import stop_background_mail_refresh
        stop_background_mail_refresh()
    except Exception:
        pass


app = FastAPI(lifespan=lifespan, title="天聚ERP平台")
# 开启 GZip 压缩，降低报价/订单等大 HTML 页面传输体积
app.add_middleware(GZipMiddleware, minimum_size=2048)

# 超轻量请求耗时中间件：仅对 >=500ms 慢接口写入内存环形缓冲（跳过静态资源与 SSE 流）
import time as _perf_time
@app.middleware("http")
async def perf_timing_middleware(request: Request, call_next):
    path = request.url.path
    if path.startswith("/static/") or path in ("/api/operator/chat", "/api/perf/jank"):
        return await call_next(request)
    t0 = _perf_time.perf_counter()
    response = await call_next(request)
    dur_ms = (_perf_time.perf_counter() - t0) * 1000.0
    try:
        from Sills.perf_monitor import record_request_timing
        record_request_timing(request.method, path, response.status_code, dur_ms)
    except Exception:
        pass
    return response

# 静态资源缓存：1 小时强缓存 + 后台重验证，避免切页时重复阻塞确认 CSS/JS
@app.middleware("http")
async def static_cache_headers_middleware(request: Request, call_next):
    path = request.url.path
    response = await call_next(request)
    if path.startswith("/static/") and response.status_code == 200:
        response.headers["Cache-Control"] = "public, max-age=3600, stale-while-revalidate=86400"
    elif (request.method == "GET" and path != "/logout" and not path.startswith("/api/")
          and response.status_code == 200 and "text/html" in response.headers.get("content-type", "")):
        # 短时私有缓存：支撑顶栏悬停预取秒开，30 秒后自动过期不影响数据新鲜度
        response.headers["Cache-Control"] = "private, max-age=30"
    return response

# 内部服务API密钥（用于skill调用绕过认证）
INTERNAL_API_KEY = os.environ.get("INTERNAL_API_KEY", "dev-local-key")

# 开发模式：跳过认证校验（生产环境设为False）
SKIP_AUTH = os.environ.get("SKIP_AUTH", "true").lower() == "true"

# 自定义401异常处理器 - API请求返回JSON格式
@app.exception_handler(HTTPException)
async def custom_http_exception_handler(request: Request, exc: HTTPException):
    # API请求返回JSON格式错误
    if request.url.path.startswith('/api/') and exc.status_code == 401:
        from fastapi.responses import JSONResponse
        return JSONResponse(
            {"success": False, "message": exc.detail},
            status_code=401
        )
    # 重定向类型的异常（301, 302, 303, 307, 308）需要返回RedirectResponse
    if exc.status_code in (301, 302, 303, 307, 308) and exc.headers and "Location" in exc.headers:
        from fastapi.responses import RedirectResponse
        return RedirectResponse(url=exc.headers["Location"], status_code=exc.status_code)
    # 其他异常按默认处理
    raise exc

# Add session middleware
app.add_middleware(SessionMiddleware, secret_key="uni_platform_secret_key_2026")

# Mount static files and templates
app.mount("/static", StaticFiles(directory="static"), name="static")


class CompatJinja2Templates(Jinja2Templates):
    """兼容 Starlette 1.x 与旧版 TemplateResponse(name, {'request': request, ...}) 调用方式"""

    def TemplateResponse(self, *args, **kwargs):
        if args and isinstance(args[0], str):
            name = args[0]
            context = args[1] if len(args) > 1 else kwargs.pop("context", {})
            req = context.get("request") if isinstance(context, dict) else kwargs.pop("request", None)
            if req is not None:
                return super().TemplateResponse(request=req, name=name, context=context, **kwargs)
        return super().TemplateResponse(*args, **kwargs)


templates = CompatJinja2Templates(directory="templates")

def get_server_env():
    """检测服务器环境（包括WSL）"""
    system = platform.system()

    if system == "Linux":
        # 检测是否是WSL
        try:
            with open("/proc/version", "r") as f:
                version = f.read().lower()
                if "microsoft" in version or "wsl" in version:
                    return "WSL"
        except:
            pass
        return "Linux"
    elif system == "Windows":
        return "Windows"
    elif system == "Darwin":
        return "macOS"
    else:
        return system

def do_backup():
    """执行备份操作（内部函数，无权限检查）- 支持 SQLite 和 PostgreSQL"""
    import subprocess

    backup_root = get_backup_root()
    date_str = datetime.now().strftime("%Y%m%d")  # 只精确到天，每天覆盖
    backup_dir = os.path.join(backup_root, f"backup_{date_str}")

    # 确保备份根目录存在
    if not os.path.exists(backup_root):
        os.makedirs(backup_root, exist_ok=True)

    # If exists, delete and recreate
    if os.path.exists(backup_dir):
        shutil.rmtree(backup_dir)
    os.makedirs(backup_dir, exist_ok=True)

    project_root = os.path.dirname(os.path.abspath(__file__))
    backup_count = 0

    # 根据数据库类型选择备份方式
    if is_postgresql():
        # PostgreSQL 备份：使用 pg_dump
        pg_config = get_pg_config()
        dump_file = os.path.join(backup_dir, "uni_platform.sql")

        # 构建 pg_dump 命令
        cmd = [
            "pg_dump",
            "-h", pg_config['host'],
            "-p", str(pg_config['port']),
            "-U", pg_config['user'],
            "-d", pg_config['database'],
            "-F", "p",  # plain SQL format
            "-f", dump_file
        ]

        # 设置环境变量传递密码
        env = os.environ.copy()
        env["PGPASSWORD"] = pg_config['password']

        try:
            result = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=300)
            if result.returncode == 0:
                backup_count = 1
                print(f"[备份] PostgreSQL 备份成功: {dump_file}")
            else:
                raise Exception(f"pg_dump 失败: {result.stderr}")
        except FileNotFoundError:
            raise Exception("pg_dump 命令未找到，请确保 PostgreSQL 客户端已安装并添加到 PATH")
    else:
        # SQLite 备份：复制文件
        db_files = [f for f in os.listdir(project_root) if f.endswith(".db")]
        for db_file in db_files:
            src = os.path.join(project_root, db_file)
            dst = os.path.join(backup_dir, db_file)
            shutil.copy2(src, dst)
        backup_count = len(db_files)

    # Copy static directory
    static_src = os.path.join(project_root, "static")
    if os.path.exists(static_src):
        static_dst = os.path.join(backup_dir, "static")
        shutil.copytree(static_src, static_dst, dirs_exist_ok=True)

    return backup_count, backup_dir

def cleanup_old_backups(backup_root, days=3):
    """清理超过指定天数的备份目录"""
    if not os.path.exists(backup_root):
        return 0

    deleted_count = 0
    cutoff_time = datetime.now().timestamp() - (days * 24 * 60 * 60)

    for item in os.listdir(backup_root):
        if item.startswith("backup_"):
            item_path = os.path.join(backup_root, item)
            if os.path.isdir(item_path):
                try:
                    # 获取目录修改时间
                    mtime = os.path.getmtime(item_path)
                    if mtime < cutoff_time:
                        shutil.rmtree(item_path)
                        deleted_count += 1
                        print(f"[备份清理] 已删除过期备份: {item}")
                except Exception as e:
                    print(f"[备份清理] 删除 {item} 失败: {str(e)}")

    return deleted_count

def auto_backup_task():
    """自动备份定时任务"""
    while True:
        try:
            count, backup_dir = do_backup()
            print(f"[自动备份] 成功备份 {count} 个数据库文件到 {backup_dir}")

            # 清理超过3天的备份
            backup_root = get_backup_root()
            deleted = cleanup_old_backups(backup_root, days=3)
            if deleted > 0:
                print(f"[自动备份] 已清理 {deleted} 个过期备份")
        except Exception as e:
            print(f"[自动备份] 失败: {str(e)}")
        # 每30分钟执行一次
        threading.Event().wait(1800)

def start_auto_backup():
    """启动自动备份线程"""
    backup_thread = threading.Thread(target=auto_backup_task, daemon=True)
    backup_thread.start()
    print("[系统] 自动备份服务已启动，每30分钟执行一次")
    # 注意：自动备份线程会立即执行第一次备份，不需要在这里重复执行

async def get_current_user(request: Request, emp_id: str = Cookie(None), rule: str = Cookie(None), account: str = Cookie(None)):
    # 0. 开发模式：跳过认证
    if SKIP_AUTH:
        return {"emp_id": "000", "rule": "3", "account": "Dev-Mode"}

    # 1. 检查内部服务API密钥（优先）- 用于skill调用
    internal_key = request.headers.get("X-Internal-API-Key")
    if internal_key == INTERNAL_API_KEY:
        return {"emp_id": "000", "rule": "3", "account": "Internal-Service"}

    # 2. 正常Cookie认证流程
    if not emp_id or not rule:
        return None
    return {"emp_id": emp_id, "rule": rule, "account": account}

async def login_required(request: Request, current_user: dict = Depends(get_current_user)):
    if not current_user:
        # 判断是否是API请求（路径以/api/开头）
        if request.url.path.startswith('/api/'):
            # API请求抛出401异常，由异常处理器返回JSON
            raise HTTPException(
                status_code=401,
                detail="登录已过期，请重新登录"
            )
        # 页面请求返回HTML重定向
        raise HTTPException(status_code=303, headers={"Location": "/login"})
    return current_user

# 注册任务管理 API 路由（嵌入总控制台空白区）
app.include_router(create_todo_router(login_required))
app.include_router(create_operator_router(templates, login_required))
app.include_router(create_case_center_router(templates, login_required))
app.include_router(create_agent_manager_router(templates, login_required))
app.include_router(create_health_check_router(login_required))
from routes.vendor_ext import create_vendor_ext_router
app.include_router(create_vendor_ext_router(login_required))
from routes.requirement_ai import create_requirement_ai_router
app.include_router(create_requirement_ai_router(login_required))
from routes.customer_profile import create_customer_profile_router
app.include_router(create_customer_profile_router(login_required))

from routes.marketing_mail import create_marketing_mail_router
app.include_router(create_marketing_mail_router(login_required))
from routes.perf_health import create_perf_health_router
app.include_router(create_perf_health_router(login_required))
from routes.feishu import create_feishu_router
app.include_router(create_feishu_router(login_required))
from routes.doc_studio import create_doc_studio_router
app.include_router(create_doc_studio_router(templates, login_required))
from routes.cli_contact import create_cli_contact_router
app.include_router(create_cli_contact_router(templates, login_required))
from routes.qq_collect import create_qq_collect_router
app.include_router(create_qq_collect_router(login_required))
from routes.supplier_quote import create_supplier_quote_router
app.include_router(create_supplier_quote_router(templates, login_required))

@app.get("/", response_class=HTMLResponse)
async def index(request: Request, current_user: dict = Depends(get_current_user)):
    if not current_user:
        return RedirectResponse(url="/login", status_code=303)

    with get_db_connection() as conn:
        cli_count = conn.execute("SELECT COUNT(*) FROM uni_cli").fetchone()[0]
        emp_count = conn.execute("SELECT COUNT(*) FROM uni_emp").fetchone()[0]
        order_sum = conn.execute("SELECT COALESCE(SUM(paid_amount), 0) FROM uni_order").fetchone()[0]

    return templates.TemplateResponse("dashboard.html", {
        "request": request,
        "active_page": "dashboard",
        "current_user": current_user,
        "stats": {
            "cli_count": cli_count,
            "emp_count": emp_count,
            "order_sum": order_sum
        }
    })

# ============ Task Board API (任务看板) ============

@app.get("/api/task_board/list")
async def api_task_board_list(
    request: Request,
    status: str = None,
    page: int = 1,
    page_size: int = 20,
    current_user: dict = Depends(login_required)
):
    """获取任务列表"""
    try:
        tasks, total = get_all_tasks(status_filter=status, page=page, page_size=page_size)
        return {
            "success": True,
            "tasks": tasks,
            "total": total,
            "page": page,
            "page_size": page_size,
            "has_more": total > page * page_size
        }
    except Exception as e:
        return {"success": False, "message": f"查询失败: {str(e)}"}

@app.get("/api/task_board/counts")
async def api_task_board_counts(request: Request, current_user: dict = Depends(login_required)):
    """获取任务计数"""
    try:
        counts = get_task_counts()
        return {
            "success": True,
            "counts": counts,
            "total": sum(counts.values())
        }
    except Exception as e:
        return {"success": False, "message": f"计数查询失败: {str(e)}"}

@app.post("/api/task_board/update_status")
async def api_task_board_update_status(request: Request, current_user: dict = Depends(login_required)):
    """更新任务状态"""
    try:
        data = await request.json()
        valid_ref_types = ['contact', 'quote', 'order', 'buy', 'alert']
        if data.get('ref_type') not in valid_ref_types:
            return {"success": False, "message": f"无效的 ref_type: {data.get('ref_type')}"}
        valid_statuses = ['pending', 'in_progress', 'inspection', 'completed']
        if data.get('new_status') not in valid_statuses:
            return {"success": False, "message": f"无效的 new_status: {data.get('new_status')}"}
        success, msg = update_task_status(data['ref_type'], data['ref_id'], data['new_status'])
        if success:
            return {"success": True, "message": msg}
        else:
            return {"success": False, "message": msg}
    except Exception as e:
        return {"success": False, "message": f"更新失败: {str(e)}"}

@app.post("/api/task_board/alert/add")
async def api_task_board_add_alert(request: Request, current_user: dict = Depends(login_required)):
    """添加综合预警"""
    try:
        data = await request.json()
        if not data.get('alert_title'):
            return {"success": False, "message": "alert_title 必填"}
        data['created_by'] = current_user.get('emp_id')
        success, msg = add_alert(data)
        if success:
            return {"success": True, "message": msg}
        else:
            return {"success": False, "message": msg}
    except Exception as e:
        return {"success": False, "message": f"添加失败: {str(e)}"}

@app.delete("/api/task_board/alert/{alert_id}")
async def api_task_board_delete_alert(alert_id: str, request: Request, current_user: dict = Depends(login_required)):
    """删除综合预警"""
    try:
        success, msg = delete_alert(alert_id)
        if success:
            return {"success": True, "message": msg}
        else:
            return {"success": False, "message": msg}
    except Exception as e:
        return {"success": False, "message": f"删除失败: {str(e)}"}


@app.get("/api/task_board/rules")
async def api_task_board_rules(request: Request, current_user: dict = Depends(login_required)):
    """获取任务规则配置"""
    try:
        rules = get_all_task_rules()
        return {"success": True, "rules": rules}
    except Exception as e:
        return {"success": False, "message": f"获取规则失败: {str(e)}"}


@app.post("/api/task_board/rules")
async def api_task_board_set_rules(request: Request, current_user: dict = Depends(login_required)):
    """更新任务规则配置（仅管理员）"""
    # 权限检查：rule 字段为字符串，管理员为 '3'，超级管理员为 '0'
    if current_user.get('rule') not in ['3', '0']:
        return JSONResponse(status_code=403, content={"success": False, "message": "无权限修改规则配置"})

    try:
        data = await request.json()
        for key, value in data.items():
            # 规则键名映射：前端传 quote_timeout_hours，后端存 task_rule_quote_timeout_hours
            full_key = f'task_rule_{key}'
            set_task_rule(full_key, int(value))
        return {"success": True, "message": "规则已更新，立即生效"}
    except ValueError as e:
        return JSONResponse(status_code=400, content={"success": False, "message": str(e)})
    except Exception as e:
        return JSONResponse(status_code=500, content={"success": False, "message": f"更新失败: {str(e)}"})


@app.get("/favicon.ico")
async def favicon():
    """返回空的 favicon 以避免 404 错误"""
    from fastapi.responses import Response
    # 返回空的 1x1 透明 ICO
    empty_ico = bytes([
        0x00, 0x00, 0x01, 0x00, 0x01, 0x00, 0x01, 0x01, 0x00, 0x00, 0x01, 0x00,
        0x18, 0x00, 0x30, 0x00, 0x00, 0x00, 0x16, 0x00, 0x00, 0x00, 0x28, 0x00,
        0x00, 0x00, 0x01, 0x00, 0x00, 0x00, 0x02, 0x00, 0x00, 0x00, 0x01, 0x00,
        0x18, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
        0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
        0x00, 0x00, 0xFF, 0xFF, 0xFF, 0x00, 0x00, 0x00
    ])
    return Response(content=empty_ico, media_type="image/x-icon")

@app.get("/login", response_class=HTMLResponse)
async def login_page(request: Request, error: str = "", account: str = ""):
    return templates.TemplateResponse("login.html", {"request": request, "error": error, "account": account})

@app.post("/login")
async def login(response: Response, account: str = Form(...), password: str = Form(...), remember_me: str = Form("")):
    cookie_kwargs = {"httponly": True, "samesite": "lax"}
    if str(remember_me).lower() in ("1", "true", "on", "yes"):
        cookie_kwargs["max_age"] = 30 * 24 * 3600  # 30天内自动登录

    if account == "Admin" and password == "uni519":
        # System init backdoor, just in case
        response = RedirectResponse(url="/", status_code=303)
        response.set_cookie(key="emp_id", value="000", **cookie_kwargs)
        response.set_cookie(key="account", value="Admin", **cookie_kwargs)
        response.set_cookie(key="rule", value="3", **cookie_kwargs)
        return response

    ok, user, msg = verify_login(account, password)
    if not ok:
        # Redirect back to login with error message and retained account
        return RedirectResponse(url=f"/login?error={msg}&account={account}", status_code=303)

    # Check if first time login (password is default 12345)
    from Sills.db_emp import hash_password
    if user['password'] == hash_password('12345'):
        response = RedirectResponse(url="/change_password", status_code=303)
        response.set_cookie(key="emp_id", value=user['emp_id'], **cookie_kwargs)
        response.set_cookie(key="account", value=user['account'], **cookie_kwargs)
        response.set_cookie(key="rule", value=user['rule'], **cookie_kwargs)
        return response

    response = RedirectResponse(url="/", status_code=303)
    response.set_cookie(key="emp_id", value=str(user['emp_id']), **cookie_kwargs)
    response.set_cookie(key="account", value=str(user['account']), **cookie_kwargs)
    response.set_cookie(key="rule", value=str(user['rule']), **cookie_kwargs)
    return response

@app.get("/logout")
async def logout():
    response = RedirectResponse(url="/login", status_code=303)
    response.delete_cookie("emp_id")
    response.delete_cookie("rule")
    response.delete_cookie("account")
    return response

@app.get("/change_password", response_class=HTMLResponse)
async def change_pwd_page(request: Request, current_user: dict = Depends(get_current_user), error: str = ""):
    if not current_user:
        return RedirectResponse(url="/login", status_code=303)
    return templates.TemplateResponse("change_pwd.html", {"request": request, "current_user": current_user, "error": error})

@app.post("/change_password")
async def change_pwd_post(new_password: str = Form(...), confirm_password: str = Form(...), current_user: dict = Depends(get_current_user)):
    if not current_user:
        return RedirectResponse(url="/login", status_code=303)
    
    if new_password == '12345':
        return RedirectResponse(url="/change_password?error=新密码不能为12345", status_code=303)
    if new_password != confirm_password:
        return RedirectResponse(url="/change_password?error=两次输入的密码不一致", status_code=303)
        
    change_password(current_user['emp_id'], new_password)
    return RedirectResponse(url="/", status_code=303)

# Placeholder routes for modules 1-8
@app.get("/daily", response_class=HTMLResponse)
async def daily_page(request: Request, page: int = 1, current_user: dict = Depends(login_required)):
    items, total = get_daily_list(page=page)
    return templates.TemplateResponse("daily.html", {
        "request": request, 
        "active_page": "daily",
        "current_user": current_user,
        "items": items,
        "total": total,
        "page": page
    })

@app.post("/daily/add")
async def daily_add(currency_code: int = Form(...), exchange_rate: float = Form(...), current_user: dict = Depends(login_required)):
    from datetime import datetime
    record_date = datetime.now().strftime('%Y-%m-%d')
    success, msg = add_daily(record_date, currency_code, exchange_rate)
    return RedirectResponse(url="/daily", status_code=303)

@app.post("/api/daily/update")
async def daily_update_api(id: int = Form(...), exchange_rate: float = Form(...), current_user: dict = Depends(login_required)):
    success, msg = update_daily(id, exchange_rate)
    return {"success": success, "message": msg}

@app.get("/emp", response_class=HTMLResponse)
async def emp_page(request: Request, page: int = 1, page_size: int = 20, search: str = "", current_user: dict = Depends(login_required)):
    items, total = get_emp_list(page=page, page_size=page_size, search=search)
    return templates.TemplateResponse("emp.html", {
        "request": request, 
        "active_page": "emp",
        "current_user": current_user,
        "items": items,
        "total": total,
        "page": page,
        "search": search
    })

@app.post("/emp/add")
async def emp_add(
    emp_name: str = Form(...), department: str = Form(""), position: str = Form(""),
    contact: str = Form(""), account: str = Form(...), hire_date: str = Form(...),
    rule: str = Form("1"), remark: str = Form(""),
    current_user: dict = Depends(login_required)
):
    if current_user['rule'] not in ['3', '0']:
        return RedirectResponse(url="/emp", status_code=303)
        
    data = {
        "emp_name": emp_name, "department": department, "position": position,
        "contact": contact, "account": account, "password": "12345",
        "hire_date": hire_date,
        "rule": rule, "remark": remark
    }
    success, msg = add_employee(data)
    return RedirectResponse(url="/emp", status_code=303)

@app.post("/emp/import")
async def emp_import(import_text: str = Form(...), current_user: dict = Depends(login_required)):
    if current_user['rule'] not in ['3', '0']:
        return RedirectResponse(url="/emp", status_code=303)
    success_count, errors = batch_import_text(import_text)
    return RedirectResponse(url=f"/emp?import_success={success_count}&errors={len(errors)}", status_code=303)

@app.post("/emp/import/csv")
async def emp_import_csv(csv_file: UploadFile = File(...), current_user: dict = Depends(login_required)):
    if current_user['rule'] not in ['3', '0']:
        return RedirectResponse(url="/emp", status_code=303)
    content = await csv_file.read()
    try:
        text = content.decode('utf-8-sig').strip()
    except UnicodeDecodeError:
        text = content.decode('gbk', errors='replace').strip()
        
    if '\n' in text:
        text = text.split('\n', 1)[1] # skip header
    success_count, errors = batch_import_text(text)
    return RedirectResponse(url=f"/emp?import_success={success_count}&errors={len(errors)}", status_code=303)

@app.post("/api/emp/update")
async def emp_update_api(emp_id: str = Form(...), field: str = Form(...), value: str = Form(...), current_user: dict = Depends(login_required)):
    if current_user['rule'] not in ['3', '0']:
        return {"success": False, "message": "无权限"}
    # Only allow certain fields
    allowed_fields = ['emp_name', 'account', 'password', 'department', 'position', 'rule', 'contact', 'hire_date', 'remark']
    if field not in allowed_fields:
        return {"success": False, "message": "非法字段"}
    
    success, msg = update_employee(emp_id, {field: value})
    return {"success": success, "message": msg}

@app.post("/api/emp/delete")
async def emp_delete_api(emp_id: str = Form(...), current_user: dict = Depends(login_required)):
    if current_user['rule'] not in ['3', '0']:
        return {"success": False, "message": "无权限"}
    success, msg = delete_employee(emp_id)
    return {"success": success, "message": msg}

from Sills.base import get_paginated_list

@app.get("/vendor", response_class=HTMLResponse)
async def vendor_page(request: Request, page: int = 1, page_size: int = 20, search: str = "",
                     vendor_type: str = "", vendor_level: str = "", blacklist: str = "", current_user: dict = Depends(login_required)):
    from Sills.db_vendor import get_vendor_list, get_all_vendors, get_vendor_filter_options, VENDOR_EXCEL_FIELDS, FIELD_GUIDE, VENDOR_WRITABLE_FIELDS
    page_size = min(200, max(10, int(page_size or 20)))
    items, total = get_vendor_list(page=page, page_size=page_size, search_kw=search, vendor_type=vendor_type, vendor_level=vendor_level, blacklist=blacklist)
    total_pages = max(1, (total + page_size - 1) // page_size)
    opts = get_vendor_filter_options()
    all_vendors = [{"vendor_id": v["vendor_id"], "vendor_name": v["vendor_name"]} for v in get_all_vendors()]
    try:
        from Sills.vendor_ocr import list_vision_accounts
        vision_accounts = list_vision_accounts()
    except Exception:
        vision_accounts = []
    fields_meta = [
        {"key": k, "label": label, "req": FIELD_GUIDE[k][0], "example": FIELD_GUIDE[k][1], "options": FIELD_GUIDE[k][3]}
        for k, label in VENDOR_EXCEL_FIELDS
    ]
    row_items = [{k: ("" if v is None else str(v)) for k, v in it.items()} for it in items]
    col_widths = {
        "vendor_id": 100, "vendor_name": 230, "short_name": 130, "credit_code": 185,
        "vendor_type": 105, "contact_name": 100, "phone": 155, "address": 280,
        "website": 185, "qq": 125, "wechat": 125, "email": 210, "brand_line": 240,
        "main_category": 150, "tax_rate": 85, "invoice_type": 120, "payment_terms": 115,
        "currency": 95, "bank_account_name": 185, "bank_name": 210, "bank_account": 190,
        "vendor_level": 95, "lead_time": 125, "moq": 100, "source": 170, "remark": 320,
        "blacklist_flag": 105, "blacklist_reason": 240,
    }
    mono_keys = {"vendor_id", "credit_code", "phone", "qq", "bank_account", "tax_rate", "moq"}
    vendor_table_cols = [
        {"key": k, "label": label, "width": col_widths.get(k, 140), "mono": k in mono_keys, "editable": k != "vendor_id"}
        for k, label in VENDOR_EXCEL_FIELDS
    ]
    table_total_width = sum(c["width"] for c in vendor_table_cols) + 465
    return templates.TemplateResponse("vendor.html", {
        "request": request, "active_page": "vendor", "current_user": current_user,
        "items": items, "row_items": row_items, "total": total, "total_pages": total_pages, "page_size": page_size,
        "page": min(max(1, page), total_pages), "search": search,
        "vendor_type": vendor_type, "vendor_level": vendor_level, "blacklist": blacklist,
        "filter_types": opts["types"], "filter_levels": opts["levels"],
        "fields_meta": fields_meta, "writable_fields": sorted(list(VENDOR_WRITABLE_FIELDS)),
        "vendor_table_cols": vendor_table_cols, "table_total_width": table_total_width,
        "all_vendors": all_vendors, "vision_accounts": vision_accounts,
    })

@app.post("/vendor/add")
async def vendor_add(request: Request, current_user: dict = Depends(login_required)):
    if current_user['rule'] not in ['3', '0']:
        return RedirectResponse(url="/vendor", status_code=303)
    from Sills.db_vendor import VENDOR_WRITABLE_FIELDS
    form = await request.form()
    data = {k: form.get(k) for k in VENDOR_WRITABLE_FIELDS if k in form}
    ok, msg = add_vendor(data)
    import urllib.parse
    return RedirectResponse(url=f"/vendor?msg={urllib.parse.quote(msg)}&success={1 if ok else 0}", status_code=303)

@app.post("/vendor/import")
async def vendor_import(import_text: str = Form(...), current_user: dict = Depends(login_required)):
    if current_user['rule'] not in ['3', '0']:
        return RedirectResponse(url="/vendor", status_code=303)
    success_count, errors = batch_import_vendor_text(import_text)
    return RedirectResponse(url=f"/vendor?import_success={success_count}&errors={len(errors)}", status_code=303)

@app.post("/vendor/import/csv")
async def vendor_import_csv(csv_file: UploadFile = File(...), current_user: dict = Depends(login_required)):
    if current_user['rule'] not in ['3', '0']:
        return RedirectResponse(url="/vendor", status_code=303)
    from Sills.db_vendor import import_vendor_file_bytes
    content = await csv_file.read()
    res = import_vendor_file_bytes(content, csv_file.filename or "import.csv")
    cnt = int(res.get("created", 0)) + int(res.get("updated", 0)) if res.get("success") else 0
    err_cnt = len(res.get("errors") or []) + (0 if res.get("success") else 1)
    return RedirectResponse(url=f"/vendor?import_success={cnt}&errors={err_cnt}", status_code=303)

@app.post("/api/vendor/update")
async def vendor_update_api(vendor_id: str = Form(...), field: str = Form(...), value: str = Form(...), current_user: dict = Depends(login_required)):
    if current_user['rule'] not in ['3', '0']:
        return {"success": False, "message": "无权限"}
    from Sills.db_vendor import VENDOR_WRITABLE_FIELDS
    allowed_fields = list(VENDOR_WRITABLE_FIELDS)
    if field not in allowed_fields:
        return {"success": False, "message": "非法字段"}
    success, msg = update_vendor(vendor_id, {field: value})
    return {"success": success, "message": msg}

@app.post("/api/vendor/delete")
async def vendor_delete_api(vendor_id: str = Form(...), current_user: dict = Depends(login_required)):
    if current_user['rule'] not in ['3', '0']:
        return {"success": False, "message": "无权限"}
    success, msg = delete_vendor(vendor_id)
    return {"success": success, "message": msg}

@app.get("/cli", response_class=HTMLResponse)
async def cli_page(request: Request, page: int = 1, page_size: int = 20, search: str = "", credit_level: str = "", region: str = "", profile_status: str = "", sort_by: str = "hot", current_user: dict = Depends(login_required)):
    from Sills.db_cli import get_cli_regions
    # 限制每页最多1000条
    page_size = min(max(1, page_size), 1000)
    items, total_count = get_cli_list(page=page, page_size=page_size, search_kw=search, credit_level=credit_level, region=region, profile_status=profile_status, sort_by=sort_by)
    regions = get_cli_regions()
    total_pages = (total_count + page_size - 1) // page_size if total_count > 0 else 1

    # Needs employees for dropdown
    employees, _ = get_emp_list(page=1, page_size=1000)
    from Sills.db_cli_contact import get_cli_contact_summary_map
    contact_summary_map = get_cli_contact_summary_map()

    return templates.TemplateResponse("cli.html", {
        "request": request, "active_page": "cli", "current_user": current_user,
        "items": items, "total_pages": total_pages, "total_count": total_count,
        "page": page, "page_size": page_size, "search": search, "credit_level": credit_level,
        "region": region, "profile_status": profile_status, "sort_by": sort_by, "regions": regions, "employees": employees,
        "contact_summary_map": contact_summary_map
    })

@app.post("/cli/add")
async def cli_add(
    cli_name: str = Form(...), cli_full_name: str = Form(""), cli_name_en: str = Form(""),
    contact_name: str = Form(""), address: str = Form(""),
    region: str = Form("韩国"), credit_level: str = Form("A"),
    margin_rate: float = Form(10.0), emp_id: str = Form(...), website: str = Form(""),
    payment_terms: str = Form(""), email: str = Form(""), phone: str = Form(""),
    remark: str = Form(""), current_user: dict = Depends(login_required)
):
    if current_user['rule'] not in ['3', '0']:
        return RedirectResponse(url="/cli", status_code=303)
    data = {
        "cli_name": cli_name, "cli_full_name": cli_full_name, "cli_name_en": cli_name_en,
        "contact_name": contact_name, "address": address,
        "region": region, "credit_level": credit_level,
        "margin_rate": margin_rate, "emp_id": emp_id, "website": website,
        "payment_terms": payment_terms, "email": email, "phone": phone, "remark": remark
    }
    add_cli(data)
    return RedirectResponse(url="/cli", status_code=303)

@app.post("/cli/import")
async def cli_import(import_text: str = Form(...), current_user: dict = Depends(login_required)):
    if current_user['rule'] not in ['3', '0']:
        return RedirectResponse(url="/cli", status_code=303)
    success_count, errors = batch_import_cli_text(import_text)
    return RedirectResponse(url=f"/cli?import_success={success_count}&errors={len(errors)}", status_code=303)

@app.post("/cli/import/csv")
async def cli_import_csv(csv_file: UploadFile = File(...), current_user: dict = Depends(login_required)):
    if current_user['rule'] not in ['3', '0']:
        return RedirectResponse(url="/cli", status_code=303)
    content = await csv_file.read()
    try:
        text = content.decode('utf-8-sig').strip()
    except UnicodeDecodeError:
        text = content.decode('gbk', errors='replace').strip()
        
    if '\n' in text:
        text = text.split('\n', 1)[1] # skip header
    success_count, errors = batch_import_cli_text(text)
    return RedirectResponse(url=f"/cli?import_success={success_count}&errors={len(errors)}", status_code=303)

@app.post("/api/order/update")
async def order_update_api(order_id: str = Form(...), field: str = Form(...), value: str = Form(...), current_user: dict = Depends(login_required)):
    if current_user['rule'] not in ['3', '0']:
        return {"success": False, "message": "无修改权限"}

    allowed_fields = ['order_no', 'order_date', 'inquiry_mpn', 'inquiry_brand', 'price_rmb', 'price_kwr', 'price_usd', 'cost_price_rmb', 'paid_amount', 'return_status', 'remark', 'is_transferred']
    if field not in allowed_fields:
        return {"success": False, "message": f"非法字段: {field}"}

    if field in ['price_rmb', 'price_kwr', 'price_usd', 'cost_price_rmb', 'paid_amount']:
        try:
            val = float(value)

            # 当修改price_rmb时，自动计算price_kwr和price_usd
            if field == 'price_rmb':
                from Sills.base import get_exchange_rates
                krw_rate, usd_rate, _ = get_exchange_rates()

                # 汇率含义: 1 RMB = X 外币(KRW/JPY), 1 USD = X RMB(USD)
                # price_kwr = price_rmb * krw_rate (韩元)
                # price_usd = price_rmb / usd_rate (美元)
                price_kwr = round(val * krw_rate, 1) if krw_rate else 0
                price_usd = round(val / usd_rate, 3) if usd_rate else 0

                # 同时更新三个价格字段
                success, msg = update_order(order_id, {
                    'price_rmb': val,
                    'price_kwr': price_kwr,
                    'price_usd': price_usd
                })

                # 获取成本价计算利润
                order_info = get_order_by_id(order_id)
                cost_price = float(order_info.get('cost_price_rmb') or 0) if order_info else 0
                profit = round(val - cost_price, 3)

                return {"success": success, "message": msg, "price_kwr": price_kwr, "price_usd": price_usd, "profit": profit}

            # 当修改cost_price_rmb时，计算利润
            if field == 'cost_price_rmb':
                success, msg = update_order(order_id, {field: val})

                # 获取销售价计算利润
                order_info = get_order_by_id(order_id)
                price_rmb = float(order_info.get('price_rmb') or 0) if order_info else 0
                profit = round(price_rmb - val, 3)

                return {"success": success, "message": msg, "profit": profit}

            success, msg = update_order(order_id, {field: val})
            return {"success": success, "message": msg}
        except:
            return {"success": False, "message": "必须是数字"}

    success, msg = update_order(order_id, {field: value})
    return {"success": success, "message": msg}

@app.post("/api/order/update_status")
async def order_update_status_api(order_id: str = Form(...), field: str = Form(...), value: str = Form(...), current_user: dict = Depends(login_required)):
    from Sills.db_order import update_order_status
    success, msg = update_order_status(order_id, field, value)
    return {"success": success, "message": msg}

@app.post("/api/cli/update")
async def cli_update_api(cli_id: str = Form(...), field: str = Form(...), value: str = Form(...), current_user: dict = Depends(login_required)):
    if current_user['rule'] not in ['3', '0']:
        return {"success": False, "message": "无权限"}
    allowed_fields = ['cli_name', 'cli_full_name', 'cli_name_en', 'contact_name', 'address', 'region', 'credit_level', 'margin_rate', 'emp_id', 'website', 'payment_terms', 'email', 'send_mail', 'phone', 'remark']
    if field not in allowed_fields:
        return {"success": False, "message": "非法字段"}
    
    if field == 'margin_rate':
        try: 
            val = float(value)
            success, msg = update_cli(cli_id, {field: val})
            return {"success": success, "message": msg}
        except: 
            return {"success": False, "message": "利润率必须是数字"}
        
    success, msg = update_cli(cli_id, {field: value})
    return {"success": success, "message": msg}

@app.post("/api/cli/delete")
async def cli_delete_api(cli_id: str = Form(...), current_user: dict = Depends(login_required)):
    if current_user['rule'] != '3':
        return {"success": False, "message": "仅管理员可删除"}
    success, msg = delete_cli(cli_id)
    return {"success": success, "message": msg}

@app.post("/api/cli/batch_delete")
async def cli_batch_delete_api(request: Request, current_user: dict = Depends(login_required)):
    """批量删除客户"""
    if current_user['rule'] != '3':
        return {"success": False, "message": "仅管理员可删除"}

    from Sills.db_cli import batch_delete_cli
    data = await request.json()
    cli_ids = data.get('ids', [])

    if not cli_ids:
        return {"success": False, "message": "未选择记录"}

    deleted_count, failed_count, msg = batch_delete_cli(cli_ids)
    return {
        "success": True,
        "deleted_count": deleted_count,
        "failed_count": failed_count,
        "message": msg
    }

@app.get("/api/cli/list")
async def cli_list_api(current_user: dict = Depends(get_current_user)):
    """获取客户列表API（用于邮件关联选择器）"""
    if not current_user:
        return {"success": False, "message": "未登录", "items": []}
    items, total = get_cli_list(page=1, page_size=1000)
    return {"success": True, "items": items, "total": total}


@app.get("/api/cli/export")
async def cli_export_api(current_user: dict = Depends(login_required)):
    """导出客户数据到Excel"""
    from Sills.db_cli import export_cli_to_excel
    from urllib.parse import quote
    import io

    timestamp = datetime.now().strftime('%Y%m%d%H%M%S')
    filename = f"cli_export_{timestamp}.xlsx"

    output = io.BytesIO()
    success, result = export_cli_to_excel(output)

    if not success:
        return {"success": False, "message": result}

    output.seek(0)
    encoded_filename = quote(filename)

    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{encoded_filename}"}
    )


@app.get("/api/order/list")
async def order_list_api(current_user: dict = Depends(get_current_user)):
    """获取订单列表API（用于邮件关联选择器）"""
    if not current_user:
        return {"success": False, "message": "未登录", "items": []}
    items, total = get_order_list(page=1, page_size=1000)
    return {"success": True, "items": items, "total": total}

# ---------------- Quote Module ----------------
@app.get("/api/price/query")
async def api_price_query(
    mpn: str,
    current_user: dict = Depends(login_required)
):
    """全球比价查询"""
    if not mpn:
        return {"success": False, "message": "型号不能为空"}
    
    try:
        engine = PriceEngine()
        # 使用 run_in_executor 避免阻塞异步循环
        loop = asyncio.get_event_loop()
        results = await loop.run_in_executor(None, engine.check_all, mpn)
        
        return {
            "success": True,
            "mpn": mpn,
            "results": results
        }
    except Exception as e:
        return {"success": False, "message": f"查询失败: {str(e)}"}


@app.get("/quote", response_class=HTMLResponse)
async def quote_page(request: Request, current_user: dict = Depends(login_required), page: int = 1, page_size: int = 20, search: str = "", start_date: str = "", end_date: str = "", cli_id: str = "", status: str = "", is_transferred: str = ""):
    # 从 session 获取筛选条件
    session = request.session
    # 检查 URL 中是否有筛选参数（包括空值）
    has_params = any(k in request.query_params for k in ['search', 'start_date', 'end_date', 'cli_id', 'status', 'is_transferred'])

    if not has_params:
        # 首次访问或无参数，从 session 读取
        search = session.get("quote_search", "")
        start_date = session.get("quote_start_date", "")
        end_date = session.get("quote_end_date", "")
        cli_id = session.get("quote_cli_id", "")
        status = session.get("quote_status", "")
        is_transferred = session.get("quote_is_transferred", "")
    else:
        # 有参数时（包括空值），保存到 session
        session["quote_search"] = search
        session["quote_start_date"] = start_date
        session["quote_end_date"] = end_date
        session["quote_cli_id"] = cli_id
        session["quote_status"] = status
        session["quote_is_transferred"] = is_transferred

    results, total = get_quote_list(page=page, page_size=page_size, search_kw=search, start_date=start_date, end_date=end_date, cli_id=cli_id, status=status, is_transferred=is_transferred)
    total_pages = (total + page_size - 1) // page_size
    cli_list, _ = get_cli_list(page=1, page_size=1000)
    cli_list = sorted(cli_list, key=lambda x: x.get('cli_name', '').upper())
    return templates.TemplateResponse("quote.html", {
        "request": request,
        "active_page": "quote",
        "current_user": current_user,
        "items": results,
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": total_pages,
        "search": search,
        "start_date": start_date,
        "end_date": end_date,
        "cli_id": cli_id,
        "status": status,
        "is_transferred": is_transferred,
        "cli_list": cli_list
    })

@app.post("/quote/add")
async def quote_add(request: Request, current_user: dict = Depends(login_required)):
    if current_user['rule'] not in ['3', '0']:
        return RedirectResponse(url="/quote", status_code=303)
    form = await request.form()
    data = dict(form)
    ok, msg = add_quote(data)
    import urllib.parse
    msg_param = urllib.parse.quote(msg)
    success = 1 if ok else 0
    return RedirectResponse(url=f"/quote?msg={msg_param}&success={success}", status_code=303)

@app.post("/quote/import")
async def quote_import_text(batch_text: str = Form(...), current_user: dict = Depends(login_required)):
    if current_user['rule'] not in ['3', '0']:
        return RedirectResponse(url="/quote", status_code=303)
    success_count, errors = batch_import_quote_text(batch_text)
    err_msg = ""
    if errors:
        import urllib.parse
        err_msg = "&msg=" + urllib.parse.quote(errors[0])
    return RedirectResponse(url=f"/quote?import_success={success_count}&errors={len(errors)}{err_msg}", status_code=303)

@app.get("/api/quote/template")
async def api_quote_template(current_user: dict = Depends(get_current_user)):
    """下载需求导入模板 (Excel格式)"""
    import io
    from fastapi.responses import StreamingResponse
    import openpyxl
    from openpyxl.styles import Font, Alignment

    # 创建 Excel 工作簿
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "需求导入模板"

    # 设置表头
    headers = ["日期", "客户名", "询价型号", "报价型号", "询价品牌", "询价数量", "目标价", "成本价", "批号", "交期", "状态", "备注"]
    for col, header in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col, value=header)
        cell.font = Font(bold=True)
        cell.alignment = Alignment(horizontal='center')

    # 设置示例数据（日期格式为文本，避免Excel自动转换）
    ws.cell(row=2, column=1, value="2026-01-01")
    ws.cell(row=2, column=2, value="示例客户")
    ws.cell(row=2, column=3, value="STM32F103C8T6")
    ws.cell(row=2, column=4, value="STM32F103C8T6")
    ws.cell(row=2, column=5, value="ST")
    ws.cell(row=2, column=6, value=500)
    ws.cell(row=2, column=7, value=8.5)
    ws.cell(row=2, column=8, value=7.0)
    ws.cell(row=2, column=9, value="2912+")
    ws.cell(row=2, column=10, value="1~3days")
    ws.cell(row=2, column=11, value="询价中")
    ws.cell(row=2, column=12, value="示例数据")

    ws.cell(row=3, column=1, value="2026-01-01")
    ws.cell(row=3, column=2, value="示例客户")
    ws.cell(row=3, column=3, value="CC0603KRX7R9BB104")
    ws.cell(row=3, column=4, value="CC0603KRX7R9BB104")
    ws.cell(row=3, column=5, value="YAGEO")
    ws.cell(row=3, column=6, value=2500)
    ws.cell(row=3, column=7, value=0.02)
    ws.cell(row=3, column=8, value=0.015)
    ws.cell(row=3, column=9, value="2912+")
    ws.cell(row=3, column=10, value="1~3days")
    ws.cell(row=3, column=11, value="询价中")
    ws.cell(row=3, column=12, value="示例数据")

    # 设置日期列格式为文本，防止Excel自动转换
    for row in range(2, 4):
        ws.cell(row=row, column=1).number_format = '@'

    # 设置列宽
    ws.column_dimensions['A'].width = 12
    ws.column_dimensions['B'].width = 15
    ws.column_dimensions['C'].width = 20
    ws.column_dimensions['D'].width = 20
    ws.column_dimensions['E'].width = 12
    ws.column_dimensions['F'].width = 10
    ws.column_dimensions['G'].width = 10
    ws.column_dimensions['H'].width = 10
    ws.column_dimensions['I'].width = 10
    ws.column_dimensions['J'].width = 10
    ws.column_dimensions['K'].width = 10
    ws.column_dimensions['L'].width = 15

    # 输出
    output = io.BytesIO()
    wb.save(output)
    output.seek(0)

    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=quote_template.xlsx"}
    )

@app.post("/quote/import/csv")
async def quote_import_csv(csv_file: UploadFile = File(...), current_user: dict = Depends(login_required)):
    if current_user['rule'] not in ['3', '0']:
        return RedirectResponse(url="/quote", status_code=303)

    import openpyxl
    import io as io_module

    content = await csv_file.read()
    filename = csv_file.filename or ""
    rows_data = []

    # 判断是否为Excel文件
    if filename.lower().endswith('.xlsx'):
        try:
            wb = openpyxl.load_workbook(io_module.BytesIO(content))
            ws = wb.active
            # 将Excel行转换为列表
            for row in ws.iter_rows(values_only=True):
                row_values = [str(cell) if cell is not None else "" for cell in row]
                rows_data.append(row_values)
        except Exception as e:
            return RedirectResponse(url=f"/quote?msg=Excel解析失败: {str(e)}&success=0", status_code=303)
    else:
        # CSV文件解析
        try:
            text = content.decode('utf-8-sig').strip()
        except UnicodeDecodeError:
            text = content.decode('gbk', errors='replace').strip()
        import csv
        f = io_module.StringIO(text)
        reader = csv.reader(f)
        rows_data = list(reader)

    # 调用导入函数
    success_count, errors = batch_import_quote_from_rows(rows_data)
    err_msg = ""
    if errors:
        import urllib.parse
        err_msg = "&msg=" + urllib.parse.quote(errors[0])
    return RedirectResponse(url=f"/quote?import_success={success_count}&errors={len(errors)}{err_msg}", status_code=303)

@app.post("/api/quote/update")
async def quote_update_api(quote_id: str = Form(...), field: str = Form(...), value: str = Form(default=""), current_user: dict = Depends(login_required)):
    if current_user['rule'] not in ['3', '0']:
        return {"success": False, "message": "无修改权限"}
        
    allowed_fields = ['cli_id', 'inquiry_mpn', 'quoted_mpn', 'inquiry_brand', 'inquiry_qty', 'actual_qty', 'target_price_rmb', 'cost_price_rmb', 'date_code', 'delivery_date', 'status', 'is_transferred', 'remark']
    if field not in allowed_fields:
        return {"success": False, "message": f"非法字段: {field}"}

    if field in ['inquiry_qty', 'actual_qty', 'target_price_rmb', 'cost_price_rmb']:
        try:
            val = float(value) if 'price' in field else int(value)
            success, msg = update_quote(quote_id, {field: val})
            return {"success": success, "message": msg}
        except:
            return {"success": False, "message": "必须是数字"}
            
    success, msg = update_quote(quote_id, {field: value})
    return {"success": success, "message": msg}

@app.post("/api/quote/delete")
async def quote_delete_api(quote_id: str = Form(...), current_user: dict = Depends(login_required)):
    if current_user['rule'] != '3':
        return {"success": False, "message": "仅管理员可删除"}
    success, msg = delete_quote(quote_id)
    return {"success": success, "message": msg}

@app.post("/api/quote/batch_delete")
async def quote_batch_delete_api(request: Request, current_user: dict = Depends(login_required)):
    if current_user['rule'] != '3':
        return {"success": False, "message": "仅管理员可删除"}
    data = await request.json()
    ids = data.get("ids", [])
    success, msg = batch_delete_quote(ids)
    return {"success": success, "message": msg}

@app.post("/api/quote/batch_copy")
async def quote_batch_copy_api(request: Request, current_user: dict = Depends(login_required)):
    if current_user['rule'] not in ['3', '0']:
        return {"success": False, "message": "无权限复制需求"}
    data = await request.json()
    ids = data.get("ids", [])
    success, msg = batch_copy_quote(ids)
    return {"success": success, "message": msg}

@app.post("/api/quote/batch_add")
async def quote_batch_add_api(request: Request):
    """批量添加询价记录 - 供 skill 调用，使用内部 API Key 认证"""
    # 检查内部 API Key
    internal_key = request.headers.get("X-Internal-API-Key")
    if internal_key != INTERNAL_API_KEY:
        return {"success": False, "message": "无权限访问"}

    try:
        data = await request.json()
        items = data.get("items", [])

        if not items:
            return {"success": False, "message": "缺少 items 参数"}

        success_count, errors, created_ids = batch_add_quotes(items)

        return {
            "success": True,
            "message": f"成功添加 {success_count} 条记录",
            "success_count": success_count,
            "error_count": len(errors),
            "errors": errors,
            "created_ids": created_ids
        }
    except Exception as e:
        return {"success": False, "message": f"批量添加失败: {str(e)}"}

@app.get("/api/quote/info")
async def get_quote_info_api(id: str, current_user: dict = Depends(login_required)):
    from Sills.base import get_db_connection
    with get_db_connection() as conn:
        row = conn.execute("SELECT q.*, c.cli_name FROM uni_quote q LEFT JOIN uni_cli c ON q.cli_id = c.cli_id WHERE q.quote_id = ?", (id,)).fetchone()
        if row:
            return {"success": True, "data": dict(row)}
        return {"success": False, "message": "未找到"}

@app.post("/api/quote/export_offer_csv")
async def quote_export_offer_csv(request: Request, current_user: dict = Depends(login_required)):
    data = await request.json()
    ids = data.get("ids", [])
    if not ids:
        return {"success": False, "message": "未选择任何记录进行导出"}

    from Sills.base import get_db_connection
    placeholders = ','.join(['?'] * len(ids))
    with get_db_connection() as conn:
        quotes = conn.execute(f"""
            SELECT q.*, c.cli_name
            FROM uni_quote q
            LEFT JOIN uni_cli c ON q.cli_id = c.cli_id
            WHERE q.quote_id IN ({placeholders})
        """, ids).fetchall()

    import io, csv
    output = io.StringIO()
    output.write('\ufeff')
    writer = csv.writer(output)
    # 字段顺序与页面显示一致
    writer.writerow(['需求日期','需求编号','客户名称','询价型号','报价型号','询价品牌','需求数量','目标价','成本价','批号','交期','状态','已转','备注'])

    for q in quotes:
        q_dict = dict(q)
        writer.writerow([
            q_dict.get('quote_date', ''),
            q_dict.get('quote_id', ''),
            q_dict.get('cli_name', ''),
            q_dict.get('inquiry_mpn', ''),
            q_dict.get('quoted_mpn', ''),
            q_dict.get('inquiry_brand', ''),
            q_dict.get('inquiry_qty', 0),
            q_dict.get('target_price_rmb', 0.0),
            q_dict.get('cost_price_rmb', 0.0),
            q_dict.get('date_code', ''),
            q_dict.get('delivery_date', ''),
            q_dict.get('status', ''),
            q_dict.get('is_transferred', ''),
            q_dict.get('remark', '')
        ])

    return {"success": True, "csv_content": output.getvalue()}

# ---------------- Offer Module ----------------
@app.get("/offer", response_class=HTMLResponse)
async def offer_page(request: Request, current_user: dict = Depends(login_required), page: int = 1, page_size: int = 20, search: str = "", start_date: str = "", end_date: str = "", cli_id: str = "", is_transferred: str = "", status: str = "", price_filter: str = "", has_customer_order: str = ""):
    # 搜索关键字自动去除前后空格
    search = (search or "").strip()
    # 从 session 获取筛选条件
    session = request.session
    # 检查 URL 中是否有筛选参数（包括空值）
    has_params = any(k in request.query_params for k in ['search', 'start_date', 'end_date', 'cli_id', 'is_transferred', 'status', 'price_filter', 'has_customer_order'])

    if not has_params:
        # 首次访问或无参数，从 session 读取
        search = session.get("offer_search", "")
        start_date = session.get("offer_start_date", "")
        end_date = session.get("offer_end_date", "")
        cli_id = session.get("offer_cli_id", "")
        is_transferred = session.get("offer_is_transferred", "未转")
        status = session.get("offer_status", "")
        price_filter = session.get("offer_price_filter", "")
        page_size = session.get("offer_page_size", 20)
        has_customer_order = session.get("offer_has_customer_order", "")
    else:
        # 有参数（包括空值），保存到 session
        session["offer_search"] = search
        session["offer_start_date"] = start_date
        session["offer_end_date"] = end_date
        session["offer_cli_id"] = cli_id
        session["offer_is_transferred"] = is_transferred
        session["offer_status"] = status or ""
        session["offer_price_filter"] = price_filter or ""
        session["offer_page_size"] = page_size
        session["offer_has_customer_order"] = has_customer_order or ""

    # is_transferred 空字符串表示"全部"，直接传递给查询层处理
    query_is_transferred = is_transferred
    results, total = get_offer_list(page=page, page_size=page_size, search_kw=search, start_date=start_date, end_date=end_date, cli_id=cli_id, is_transferred=query_is_transferred, status=status or "", price_filter=price_filter or "", has_customer_order=has_customer_order or "")
    total_pages = (total + page_size - 1) // page_size
    offer_mgr_map = {}
    if results:
        oids = [str(r['offer_id']) for r in results if r.get('offer_id')]
        if oids:
            ph = ','.join(['?'] * len(oids))
            with get_db_connection() as conn:
                mrows = conn.execute(f"""
                    SELECT DISTINCT o.offer_id, m.customer_order_no, m.manager_id
                    FROM uni_order o
                    JOIN uni_order_manager_rel rel ON rel.order_id = o.order_id
                    JOIN uni_order_manager m ON m.manager_id = rel.manager_id
                    WHERE o.offer_id IN ({ph})
                """, oids).fetchall()
                for mr in mrows:
                    md = dict(mr)
                    uno = md.get('customer_order_no') or md.get('manager_id') or ''
                    mid = md.get('manager_id') or ''
                    if uno and mid:
                        lst = offer_mgr_map.setdefault(md['offer_id'], [])
                        if not any(x['manager_id'] == mid for x in lst):
                            lst.append({'uno': uno, 'manager_id': mid})
    from Sills.db_cli import get_cli_list
    from Sills.db_vendor import get_vendors_for_offer_dropdown
    vendor_list = get_vendors_for_offer_dropdown()
    cli_list, _ = get_cli_list(page=1, page_size=1000)
    recent_client_list = get_recent_offer_clients(limit=10)
    frequent_client_list = get_frequent_trading_clients(limit=10)
    empty_customer_count = count_empty_customer_offers()
    # 服务端预计算批次分组类与今日标记，避免首帧白底等 DOMContentLoaded JS 补类后再渐变变深
    from datetime import datetime as _dt_offer
    def _parse_offer_ts(val):
        if val is None:
            return None
        if isinstance(val, _dt_offer):
            try:
                return val.timestamp()
            except Exception:
                return None
        s = str(val).strip()
        if not s:
            return None
        try:
            return _dt_offer.fromisoformat(s.replace(' ', 'T')).timestamp()
        except Exception:
            return None
    offer_row_cls_map = {}
    offer_today_str = _dt_offer.now().strftime('%Y-%m-%d')
    _batch_idx = 0
    _prev_cli = None
    _prev_date = None
    _prev_ts = None
    for _i, _r in enumerate(results):
        _cli = str(_r.get('cli_id') or '').strip()
        _dt_str = str(_r.get('offer_date') or '').strip()[:10]
        _ts = _parse_offer_ts(_r.get('created_at'))
        _cls = []
        if _i > 0:
            _same_cli = bool(_cli and _prev_cli and _cli == _prev_cli)
            _same_date = bool(_dt_str and _prev_date and _dt_str == _prev_date)
            _within = (_ts is not None and _prev_ts is not None and abs(_ts - _prev_ts) <= 5.0)
            if not (_same_cli and _same_date and _within):
                _batch_idx += 1
                _cls.append('offer-batch-start')
        _cls.append('offer-batch-even' if _batch_idx % 2 == 0 else 'offer-batch-odd')
        if _dt_str == offer_today_str:
            _cls.append('offer-row-today')
        offer_row_cls_map[str(_r.get('offer_id'))] = ' '.join(_cls)
        _prev_cli, _prev_date, _prev_ts = _cli, _dt_str, _ts

    return templates.TemplateResponse("offer.html", {
        "request": request,
        "active_page": "offer",
        "current_user": current_user,
        "items": results,
        "offer_row_cls_map": offer_row_cls_map,
        "offer_today_str": offer_today_str,
        "offer_mgr_map": offer_mgr_map,
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": total_pages,
        "search": search,
        "start_date": start_date,
        "end_date": end_date,
        "cli_id": cli_id,
        "is_transferred": is_transferred,
        "status": status or "",
        "price_filter": price_filter or "",
        "has_customer_order": has_customer_order or "",
        "vendor_list": vendor_list,
        "cli_list": cli_list,
        "recent_client_list": recent_client_list,
        "frequent_client_list": frequent_client_list,
        "empty_customer_count": empty_customer_count
    })

@app.post("/offer/add")
async def offer_add_route(request: Request, current_user: dict = Depends(login_required)):
    if current_user['rule'] not in ['3', '0']:
        return RedirectResponse(url="/offer", status_code=303)
    form = await request.form()
    data = dict(form)
    emp_id = current_user['emp_id']

    # 自动报价逻辑：如果报价为 0 且指定了需求，则联动客户利润率
    if (not data.get('offer_price_rmb') or float(data.get('offer_price_rmb') or 0) == 0) and data.get('quote_id'):
        from Sills.base import get_db_connection
        with get_db_connection() as conn:
            clip = conn.execute("""
                SELECT c.margin_rate, q.cost_price_rmb
                FROM uni_quote q
                JOIN uni_cli c ON q.cli_id = c.cli_id
                WHERE q.quote_id = ?
            """, (data['quote_id'],)).fetchone()
            if clip and clip['cost_price_rmb']:
                margin = float(clip['margin_rate'] or 10.0)
                cost = float(clip['cost_price_rmb'])
                data['offer_price_rmb'] = round(cost * (1 + margin / 100.0), 4)
                if not data.get('cost_price_rmb') or float(data.get('cost_price_rmb') or 0) == 0:
                    data['cost_price_rmb'] = cost

    ok, msg = add_offer(data, emp_id)
    import urllib.parse
    msg_param = urllib.parse.quote(msg)
    success = 1 if ok else 0
    return RedirectResponse(url=f"/offer?msg={msg_param}&success={success}", status_code=303)

@app.post("/offer/import")
async def offer_import_text(batch_text: str = Form(...), current_user: dict = Depends(login_required)):
    if current_user['rule'] not in ['3', '0']:
        return RedirectResponse(url="/offer", status_code=303)
    success_count, errors = batch_import_offer_text(batch_text, current_user['emp_id'])
    err_msg = ""
    if errors:
        import urllib.parse
        err_msg = "&msg=" + urllib.parse.quote(errors[0])
    return RedirectResponse(url=f"/offer?import_success={success_count}&errors={len(errors)}{err_msg}", status_code=303)

@app.post("/offer/import/csv")
async def offer_import_csv(csv_file: UploadFile = File(...), current_user: dict = Depends(login_required)):
    if current_user['rule'] not in ['3', '0']:
        return RedirectResponse(url="/offer", status_code=303)
    content = await csv_file.read()
    try:
        text = content.decode('utf-8-sig').strip()
    except UnicodeDecodeError:
        text = content.decode('gbk', errors='replace').strip()
        
    # Pass full text to sill
    success_count, errors = batch_import_offer_text(text, current_user['emp_id'])
    err_msg = ""
    if errors:
        import urllib.parse
        err_msg = "&msg=" + urllib.parse.quote(errors[0])
    return RedirectResponse(url=f"/offer?import_success={success_count}&errors={len(errors)}{err_msg}", status_code=303)

@app.get("/api/exchange/rates")
async def get_exchange_rates_api(current_user: dict = Depends(login_required)):
    """获取最新汇率（KRW、USD 和 JPY）"""
    from Sills.base import get_exchange_rates
    krw, usd, jpy = get_exchange_rates()
    return {"success": True, "krw": krw, "usd": usd, "jpy": jpy}

@app.get("/api/exchange/cached")
async def get_cached_exchange_rates_api(current_user: dict = Depends(get_current_user)):
    """获取数据库缓存的汇率（快速返回，不阻塞页面）

    exchange_rate 字段存储推荐汇率：
    - KRW/JPY: 1 RMB = X 外币（已乘以比例）
    - USD/EUR: 1币种 = X RMB（已乘以比例）
    rate_ratio: 推荐增量比例，默认0.03
    """
    from Sills.base import get_db_connection

    with get_db_connection() as conn:
        # 获取各币种汇率和比例
        krw_row = conn.execute("SELECT exchange_rate, original_rate, rate_ratio, last_refresh_time FROM uni_daily WHERE currency_code=2 ORDER BY record_date DESC LIMIT 1").fetchone()
        jpy_row = conn.execute("SELECT exchange_rate, original_rate, rate_ratio, last_refresh_time FROM uni_daily WHERE currency_code=3 ORDER BY record_date DESC LIMIT 1").fetchone()
        usd_row = conn.execute("SELECT exchange_rate, original_rate, rate_ratio, last_refresh_time FROM uni_daily WHERE currency_code=1 ORDER BY record_date DESC LIMIT 1").fetchone()
        eur_row = conn.execute("SELECT exchange_rate, original_rate, rate_ratio, last_refresh_time FROM uni_daily WHERE currency_code=4 ORDER BY record_date DESC LIMIT 1").fetchone()

        # 找到最新的刷新时间
        refresh_times = []
        if krw_row and krw_row[3]: refresh_times.append(krw_row[3])
        if jpy_row and jpy_row[3]: refresh_times.append(jpy_row[3])
        if usd_row and usd_row[3]: refresh_times.append(usd_row[3])
        if eur_row and eur_row[3]: refresh_times.append(eur_row[3])
        last_refresh = max(refresh_times) if refresh_times else None

        # 推荐汇率和比例
        exchange_rates = {
            "krw": float(krw_row[0]) if krw_row else None,
            "jpy": float(jpy_row[0]) if jpy_row else None,
            "usd_to_rmb": float(usd_row[0]) if usd_row else None,
            "eur_to_rmb": float(eur_row[0]) if eur_row else None,
        }

        # 原始汇率
        original_rates = {
            "krw": float(krw_row[1]) if krw_row and krw_row[1] else None,
            "jpy": float(jpy_row[1]) if jpy_row and jpy_row[1] else None,
            "usd_to_rmb": round(1 / float(usd_row[1]), 4) if usd_row and usd_row[1] else None,
            "eur_to_rmb": round(1 / float(eur_row[1]), 4) if eur_row and eur_row[1] else None,
        }

        # 推荐比例
        rate_ratios = {
            "krw": float(krw_row[2]) if krw_row and krw_row[2] else 0.03,
            "jpy": float(jpy_row[2]) if jpy_row and jpy_row[2] else 0.03,
            "usd": float(usd_row[2]) if usd_row and usd_row[2] else 0.03,
            "eur": float(eur_row[2]) if eur_row and eur_row[2] else 0.03,
        }

    return {
        "success": True,
        "exchange_rates": exchange_rates,
        "original_rates": original_rates,
        "rate_ratios": rate_ratios,
        "last_refresh_time": last_refresh,
        "is_cached": True
    }

@app.get("/api/exchange/fetch_latest")
def fetch_latest_exchange_rates_api(current_user: dict = Depends(login_required)):
    """从网络获取实时汇率并返回（同步 def 由 FastAPI 线程池执行，不阻塞主事件循环）"""
    from Sills.exchange_fetcher import get_realtime_rates_with_suggested
    result = get_realtime_rates_with_suggested()
    return result

@app.post("/api/exchange/save_latest")
def save_latest_exchange_rates_api(current_user: dict = Depends(login_required)):
    """从网络获取实时汇率并保存到数据库（同步 def 由 FastAPI 线程池执行，不阻塞主事件循环）"""
    from Sills.exchange_fetcher import fetch_exchange_rates_from_api, save_exchange_rates_to_db

    success, rates = fetch_exchange_rates_from_api()
    if not success:
        return {"success": False, "message": rates.get("error")}

    save_success, save_msg = save_exchange_rates_to_db(rates)
    if not save_success:
        return {"success": False, "message": save_msg}

    # 原始汇率
    original_rates = {
        "krw": rates["krw"],
        "jpy": rates["jpy"],
        "usd_to_rmb": rates["usd_to_rmb"],
        "eur_to_rmb": rates["eur_to_rmb"],
    }

    # 推荐汇率（保存到数据库的值）
    exchange_rates = {
        "krw": round(rates["krw"] * 1.025, 2) if rates["krw"] else None,
        "jpy": round(rates["jpy"] * 1.025, 2) if rates["jpy"] else None,
        "usd_to_rmb": round(rates["usd_to_rmb"] * 0.975, 4) if rates["usd_to_rmb"] else None,
        "eur_to_rmb": round(rates["eur_to_rmb"] * 0.975, 4) if rates["eur_to_rmb"] else None,
    }

    return {
        "success": True,
        "message": save_msg,
        "exchange_rates": exchange_rates,
        "original_rates": original_rates,
        "update_time": rates.get("update_time")
    }

@app.post("/api/exchange/update_ratio")
async def update_rate_ratio_api(request: Request, current_user: dict = Depends(login_required)):
    """更新币种的推荐增量比例"""
    from Sills.base import get_db_connection

    data = await request.json()
    currency_code = data.get("currency_code")
    rate_ratio = data.get("rate_ratio")

    if not currency_code or rate_ratio is None:
        return {"success": False, "message": "缺少参数"}

    try:
        rate_ratio = float(rate_ratio)
        if rate_ratio < 0 or rate_ratio > 1:
            return {"success": False, "message": "比例必须在0-1之间"}
    except:
        return {"success": False, "message": "比例格式错误"}

    with get_db_connection() as conn:
        # 更新最新记录的比例
        conn.execute(
            "UPDATE uni_daily SET rate_ratio = ? WHERE currency_code = ? AND id = (SELECT id FROM uni_daily WHERE currency_code = ? ORDER BY record_date DESC LIMIT 1)",
            (rate_ratio, currency_code, currency_code)
        )
        conn.commit()

        # 根据新比例重新计算推荐汇率
        row = conn.execute(
            "SELECT original_rate FROM uni_daily WHERE currency_code = ? ORDER BY record_date DESC LIMIT 1",
            (currency_code,)
        ).fetchone()

        if row and row[0]:
            original = float(row[0])
            if currency_code in [2, 3]:  # KRW, JPY: 1 RMB = X 外币
                new_rate = round(original * (1 + rate_ratio), 2)
            else:  # USD, EUR: 1币种 = X RMB
                new_rate = round(1 / original * (1 - rate_ratio), 4)

            # 更新推荐汇率
            conn.execute(
                "UPDATE uni_daily SET exchange_rate = ? WHERE currency_code = ? AND id = (SELECT id FROM uni_daily WHERE currency_code = ? ORDER BY record_date DESC LIMIT 1)",
                (new_rate, currency_code, currency_code)
            )
            conn.commit()

    clear_cache()
    return {"success": True, "message": "比例已更新", "rate_ratio": rate_ratio}

@app.post("/api/exchange/update_ratio_by_id")
async def update_rate_ratio_by_id_api(request: Request, current_user: dict = Depends(login_required)):
    """按ID更新推荐增量比例"""
    from Sills.base import get_db_connection

    data = await request.json()
    id = data.get("id")
    rate_ratio = data.get("rate_ratio")

    if not id or rate_ratio is None:
        return {"success": False, "message": "缺少参数"}

    try:
        rate_ratio = float(rate_ratio)
        if rate_ratio < 0 or rate_ratio > 1:
            return {"success": False, "message": "比例必须在0-1之间"}
    except:
        return {"success": False, "message": "比例格式错误"}

    with get_db_connection() as conn:
        # 获取该记录的currency_code和original_rate
        row = conn.execute("SELECT currency_code, original_rate FROM uni_daily WHERE id = ?", (id,)).fetchone()
        if not row:
            return {"success": False, "message": "记录不存在"}

        currency_code = row[0]
        original_rate = float(row[1]) if row[1] else None

        # 更新比例
        conn.execute("UPDATE uni_daily SET rate_ratio = ? WHERE id = ?", (rate_ratio, id))

        # 根据新比例重新计算推荐汇率
        if original_rate:
            if currency_code in [2, 3]:  # KRW, JPY
                new_rate = round(original_rate * (1 + rate_ratio), 2)
            else:  # USD, EUR
                new_rate = round(1 / original_rate * (1 - rate_ratio), 4)

            conn.execute("UPDATE uni_daily SET exchange_rate = ? WHERE id = ?", (new_rate, id))

        conn.commit()

    clear_cache()
    return {"success": True, "message": "比例已更新", "rate_ratio": rate_ratio}

@app.get("/api/server/env")
async def get_server_env_api():
    """获取服务器环境信息"""
    return {"success": True, "env": get_server_env()}

@app.get("/api/server/memory")
async def get_server_memory_api():
    """获取服务器内存使用情况（支持WSL）"""
    try:
        import psutil

        # 当前进程内存
        process = psutil.Process()
        process_memory_mb = process.memory_info().rss / 1024 / 1024

        # 系统内存
        virtual_mem = psutil.virtual_memory()
        total_mb = virtual_mem.total / 1024 / 1024
        available_mb = virtual_mem.available / 1024 / 1024
        used_mb = virtual_mem.used / 1024 / 1024
        percent = virtual_mem.percent

        # WSL特殊处理：尝试获取WSL内存限制
        wsl_memory_limit = None
        server_env = get_server_env()
        if server_env == "WSL":
            try:
                # 尝试从/proc/meminfo获取MemTotal作为WSL限制
                with open("/proc/meminfo", "r") as f:
                    for line in f:
                        if line.startswith("MemTotal:"):
                            wsl_memory_limit = float(line.split()[1]) / 1024  # KB to MB
                            break
            except:
                pass

        result = {
            "success": True,
            "env": server_env,
            "process": {
                "memory_mb": round(process_memory_mb, 2),
                "name": process.name()
            },
            "system": {
                "total_mb": round(total_mb, 2),
                "available_mb": round(available_mb, 2),
                "used_mb": round(used_mb, 2),
                "percent": percent
            }
        }

        if wsl_memory_limit:
            result["wsl"] = {
                "memory_limit_mb": round(wsl_memory_limit, 2)
            }

        return result
    except ImportError:
        return {"success": False, "message": "psutil未安装，请运行: pip install psutil"}
    except Exception as e:
        return {"success": False, "message": str(e)}

@app.get("/api/offer/recent-clients")
async def api_offer_recent_clients(current_user: dict = Depends(login_required)):
    """获取询价记录最近使用的客户列表（供邮件详情快速录入询价复用）"""
    from Sills.db_offer import get_recent_offer_clients
    return {"success": True, "items": get_recent_offer_clients()}


@app.post("/api/offer/copy-history")
async def offer_copy_history_api(request: Request, current_user: dict = Depends(login_required)):
    """一键拷贝历史报价单的报价信息到当前报价行"""
    if current_user['rule'] not in ['3', '0']:
        return {"success": False, "message": "无修改权限"}
    data = await request.json()
    target_offer_id = (data.get("target_offer_id") or "").strip()
    source_offer_id = (data.get("source_offer_id") or "").strip()
    if not target_offer_id or not source_offer_id:
        return {"success": False, "message": "缺少报价单编号"}
    from Sills.db_offer import copy_offer_from_history
    ok, msg = copy_offer_from_history(target_offer_id, source_offer_id)
    return {"success": ok, "message": msg}


@app.get("/api/offer/cli-contacts")
async def offer_cli_contacts_api(cli_id: str = "", current_user: dict = Depends(login_required)):
    """按当前客户编号获取可选联系人（重要联系人置顶），供询价记录下拉筛选。"""
    from Sills.db_cli_contact import get_cli_contacts_for_offer_dropdown
    items = get_cli_contacts_for_offer_dropdown(cli_id)
    return {"success": True, "items": items}


@app.post("/api/offer/update")
async def offer_update_api(offer_id: str = Form(...), field: str = Form(...), value: str = Form(None), current_user: dict = Depends(login_required)):
    # 空值或空字符串统一处理
    if value is None or value == '':
        value = ''

    if current_user['rule'] not in ['3', '0']:
        return {"success": False, "message": "无修改权限"}
        
    allowed_fields = ['quote_id', 'inquiry_mpn', 'quoted_mpn', 'inquiry_brand', 'quoted_brand',
                      'inquiry_qty', 'actual_qty', 'quoted_qty', 'cost_price_rmb', 'offer_price_rmb',
                      'price_kwr', 'price_usd', 'price_jpy', 'vendor_id', 'cli_id', 'cli_contact_id', 'cli_contact_email',
                      'date_code', 'delivery_date', 'offer_statement', 'is_transferred', 'remark', 'status', 'target_price_rmb']
    if field not in allowed_fields:
        return {"success": False, "message": f"非法字段: {field}"}
        
    if field in ['inquiry_qty', 'actual_qty', 'quoted_qty', 'cost_price_rmb', 'offer_price_rmb', 'price_kwr', 'price_usd', 'price_jpy']:
        # 允许清空字段（空字符串转为 None）
        if value == '' or value is None:
            success, msg = update_offer(offer_id, {field: None}, manual=True)
            return {"success": success, "message": msg}
        try:
            val = float(value) if 'price' in field else int(value)
            success, msg = update_offer(offer_id, {field: val}, manual=True)
            if success and field in ['offer_price_rmb', 'price_kwr', 'price_usd', 'price_jpy']:
                with get_db_connection() as conn:
                    row = conn.execute(
                        "SELECT offer_price_rmb, price_kwr, price_usd, price_jpy FROM uni_offer WHERE offer_id = ?",
                        (offer_id,)
                    ).fetchone()
                    if row:
                        return {
                            "success": True,
                            "message": msg,
                            "prices": {
                                "offer_price_rmb": float(row['offer_price_rmb'] or 0),
                                "price_kwr": float(row['price_kwr'] or 0),
                                "price_usd": float(row['price_usd'] or 0),
                                "price_jpy": float(row['price_jpy'] or 0)
                            }
                        }
            return {"success": success, "message": msg}
        except:
            return {"success": False, "message": "必须是数字"}
            
    if field == 'cli_contact_id':
        if value == '' or value is None:
            success, msg = update_offer(offer_id, {'cli_contact_id': None, 'cli_contact_email': ''})
            return {
                "success": success,
                "message": msg,
                "contact": {"id": "", "display_name": "", "email": "", "is_key": 0, "is_pi_recipient": 0},
            }
        try:
            cid = int(value)
        except Exception:
            return {"success": False, "message": "联系人ID无效"}
        from Sills.db_cli_contact import get_cli_contact_by_id
        contact = get_cli_contact_by_id(cid)
        if not contact:
            return {"success": False, "message": "联系人不存在"}
        with get_db_connection() as conn:
            row = conn.execute(
                """
                SELECT COALESCE(NULLIF(TRIM(o.cli_id), ''), NULLIF(TRIM(q.cli_id), '')) AS resolved_cli_id
                FROM uni_offer o
                LEFT JOIN uni_quote q ON o.quote_id = q.quote_id
                WHERE o.offer_id = ?
                """,
                (offer_id,),
            ).fetchone()
        offer_cli_id = str((row[0] if row else "") or "").strip()
        if offer_cli_id and str(contact.get("cli_id") or "").strip() != offer_cli_id:
            return {"success": False, "message": "所选联系人不属于当前报价的客户公司"}
        email = str(contact.get("email") or "").strip()
        display_name = (
            str(contact.get("salutation_short") or "").strip()
            or str(contact.get("contact_name") or "").strip()
            or str(contact.get("name_en") or "").strip()
            or ""
        )
        success, msg = update_offer(offer_id, {'cli_contact_id': cid, 'cli_contact_email': email})
        return {
            "success": success,
            "message": msg,
            "contact": {
                "id": cid,
                "display_name": display_name,
                "email": email,
                "is_key": int(contact.get("is_key") or 0),
                "is_pi_recipient": int(contact.get("is_pi_recipient") or 0),
            },
        }

    if field == 'cli_contact_email':
        email_val = str(value or "").strip()
        if not email_val:
            success, msg = update_offer(offer_id, {'cli_contact_id': None, 'cli_contact_email': ''})
            return {
                "success": success,
                "message": msg,
                "contact": {"id": "", "display_name": "", "email": "", "is_key": 0, "is_pi_recipient": 0},
            }
        # 若该邮箱匹配当前客户公司联系人，自动关联 cli_contact_id
        matched = None
        with get_db_connection() as conn:
            row = conn.execute(
                """
                SELECT COALESCE(NULLIF(TRIM(o.cli_id), ''), NULLIF(TRIM(q.cli_id), '')) AS resolved_cli_id
                FROM uni_offer o
                LEFT JOIN uni_quote q ON o.quote_id = q.quote_id
                WHERE o.offer_id = ?
                """,
                (offer_id,),
            ).fetchone()
            offer_cli_id = str((row[0] if row else "") or "").strip()
            if offer_cli_id:
                m = conn.execute(
                    """
                    SELECT id, email, contact_name, name_en, salutation_short, is_key, is_pi_recipient
                    FROM uni_cli_contact
                    WHERE cli_id = ? AND LOWER(TRIM(email)) = LOWER(?)
                    LIMIT 1
                    """,
                    (offer_cli_id, email_val),
                ).fetchone()
                matched = dict(m) if m else None
        if matched:
            display_name = (
                str(matched.get("salutation_short") or "").strip()
                or str(matched.get("contact_name") or "").strip()
                or str(matched.get("name_en") or "").strip()
                or ""
            )
            success, msg = update_offer(offer_id, {'cli_contact_id': matched['id'], 'cli_contact_email': matched.get('email') or email_val})
            return {
                "success": success,
                "message": msg,
                "contact": {
                    "id": matched['id'],
                    "display_name": display_name,
                    "email": matched.get('email') or email_val,
                    "is_key": int(matched.get("is_key") or 0),
                    "is_pi_recipient": int(matched.get("is_pi_recipient") or 0),
                },
            }
        success, msg = update_offer(offer_id, {'cli_contact_id': None, 'cli_contact_email': email_val})
        return {
            "success": success,
            "message": msg,
            "contact": {"id": "", "display_name": "", "email": email_val, "is_key": 0, "is_pi_recipient": 0},
        }

    if field in ['cli_id', 'vendor_id', 'quote_id'] and value == '':
        value = None

    if field == 'cli_id':
        # 切换客户公司时，若原联系人不属于新客户则一并清空，避免跨公司误挂
        payload = {'cli_id': value}
        contact_cleared = False
        with get_db_connection() as conn:
            cur_row = conn.execute(
                """
                SELECT o.cli_contact_id, cc.cli_id AS contact_cli_id
                FROM uni_offer o
                LEFT JOIN uni_cli_contact cc ON o.cli_contact_id = cc.id
                WHERE o.offer_id = ?
                """,
                (offer_id,),
            ).fetchone()
            if cur_row and cur_row[0]:
                if not value or str(cur_row[1] or "").strip() != str(value).strip():
                    payload['cli_contact_id'] = None
                    payload['cli_contact_email'] = ''
                    contact_cleared = True
        success, msg = update_offer(offer_id, payload)
        return {"success": success, "message": msg, "contact_cleared": contact_cleared}

    success, msg = update_offer(offer_id, {field: value})
    return {"success": success, "message": msg}

@app.post("/api/offer/delete")
async def offer_delete_api(offer_id: str = Form(...), current_user: dict = Depends(login_required)):
    if current_user['rule'] != '3':
        return {"success": False, "message": "仅管理员可删除"}
    success, msg = delete_offer(offer_id)
    return {"success": success, "message": msg}

@app.post("/api/offer/pin")
async def offer_pin_api(request: Request, current_user: dict = Depends(login_required)):
    """报价一键置顶：报价日期+插入时间改为当前时间，排到列表最前"""
    if current_user['rule'] != '3':
        return {"success": False, "message": "仅管理员可置顶"}
    data = await request.json()
    offer_id = data.get('offer_id', '')
    if not offer_id:
        return {"success": False, "message": "报价ID不能为空"}
    from Sills.db_offer import pin_offer_to_top
    success, msg = pin_offer_to_top(offer_id)
    return {"success": success, "message": msg}

@app.post("/api/offer/unpin")
async def offer_unpin_api(request: Request, current_user: dict = Depends(login_required)):
    """报价取消置顶：恢复置顶前的原始报价日期与录入时间，回到原位置"""
    if current_user['rule'] != '3':
        return {"success": False, "message": "仅管理员可取消置顶"}
    data = await request.json()
    offer_id = data.get('offer_id', '')
    if not offer_id:
        return {"success": False, "message": "报价ID不能为空"}
    from Sills.db_offer import unpin_offer
    success, msg = unpin_offer(offer_id)
    return {"success": success, "message": msg}

@app.get("/api/offer/best-spot-progress")
async def offer_best_spot_progress_api(job_id: str = "", current_user: dict = Depends(login_required)):
    """查询最优现货两轮核验任务的实时进度（供前端进度条平滑更新）。"""
    from Sills.spot_price_service import get_spot_progress
    return {"success": True, "progress": get_spot_progress(job_id)}

@app.post("/api/offer/best-spot-price")
async def offer_best_spot_price_api(request: Request, current_user: dict = Depends(login_required)):
    """单次实时查询立创/云汉/圣禾堂最优现货价并回写供应商/报价数量/成本价/差异型号与备注（单次最多5条，不做第二轮复核）。"""
    import asyncio
    if current_user['rule'] not in ['3', '0']:
        return {"success": False, "message": "无修改权限，仅管理员可操作"}
    try:
        data = await request.json()
    except Exception:
        data = {}
    offer_ids = data.get("offer_ids") or []
    if not isinstance(offer_ids, list) or not offer_ids:
        return {"success": False, "message": "请先选择要处理的报价记录"}
    force_refresh = bool(data.get("force_refresh", False))
    from Sills.spot_price_service import apply_best_spot_to_offers
    try:
        job_id = str(data.get("job_id") or "")
        progress_done_base = int(data.get("progress_done_base") or 0)
        progress_total_all = int(data.get("progress_total_all") or 0)
        res = await asyncio.to_thread(apply_best_spot_to_offers, offer_ids, force_refresh, True, job_id, progress_done_base, progress_total_all)
        if isinstance(res, dict) and "results" not in res:
            res["results"] = [
                {"offer_id": str(x), "ok": False, "applied": False, "pass1_brief": "-", "pass2_brief": "-", "message": res.get("message") or "未获取到结果"}
                for x in offer_ids[:5]
            ]
        return res
    except Exception as e:
        import traceback
        traceback.print_exc()
        return {
            "success": True,
            "applied_count": 0,
            "total": len(offer_ids[:5]),
            "message": f"现货比价服务异常：{e}",
            "results": [
                {"offer_id": str(x), "ok": False, "applied": False, "pass1_brief": "-", "pass2_brief": "-", "message": f"处理异常未写入：{e}"}
                for x in offer_ids[:5]
            ],
        }

@app.post("/api/offer/add_simple")
async def offer_add_simple_api(
    inquiry_mpn: str = Form(...),
    quoted_mpn: str = Form(None),
    inquiry_brand: str = Form(None),
    quoted_brand: str = Form(None),
    inquiry_qty: int = Form(0),
    quoted_qty: int = Form(0),
    actual_qty: int = Form(0),
    cli_id: str = Form(None),
    date_code: str = Form('3년내'),
    delivery_date: str = Form('1~3days'),
    remark: str = Form(''),
    current_user: dict = Depends(login_required)
):
    """简化新增报价 API"""
    if current_user['rule'] not in ['3', '0']:
        return {"success": False, "message": "无添加权限"}

    emp_id = current_user['emp_id']
    data = {
        'inquiry_mpn': inquiry_mpn,
        'quoted_mpn': quoted_mpn or inquiry_mpn,
        'inquiry_brand': inquiry_brand or '',
        'quoted_brand': quoted_brand or inquiry_brand or '',
        'inquiry_qty': inquiry_qty,
        'quoted_qty': quoted_qty or inquiry_qty,
        'actual_qty': actual_qty or quoted_qty or inquiry_qty,
        'cli_id': cli_id or '',
        'date_code': date_code,
        'delivery_date': delivery_date,
        'remark': remark or ''
    }

    success, msg = add_offer(data, emp_id)
    return {"success": success, "message": msg}

@app.post("/api/offer/batch_delete")
async def offer_batch_delete_api(request: Request, current_user: dict = Depends(login_required)):
    if current_user['rule'] != '3':
        return {"success": False, "message": "仅管理员可删除"}
    data = await request.json()
    ids = data.get("ids", [])
    success, msg = batch_delete_offer(ids)
    return {"success": success, "message": msg}


@app.post("/api/offer/duplicate")
async def offer_duplicate_api(request: Request, current_user: dict = Depends(login_required)):
    """批量重插报价（复制已勾选的报价）"""
    from Sills.db_offer import batch_duplicate_offers
    data = await request.json()
    ids = data.get("ids", [])

    if not ids:
        return {"success": False, "message": "请先选择要重插的报价"}

    emp_id = current_user.get('emp_id', '000')
    success_count, failed_count, new_ids = batch_duplicate_offers(ids, emp_id)

    if failed_count == 0:
        return {
            "success": True,
            "message": f"成功重插 {success_count} 条报价",
            "new_ids": new_ids
        }
    else:
        return {
            "success": True,
            "message": f"成功 {success_count} 条，失败 {failed_count} 条",
            "new_ids": new_ids
        }


@app.post("/api/offer/batch_price_increase")
async def offer_batch_price_increase_api(request: Request, current_user: dict = Depends(login_required)):
    """按比例加价：新报价RMB = 成本价 × (1 + 比例%)，同时更新KWR和USD"""
    if current_user['rule'] != '3' and current_user['rule'] != '0':
        return {"success": False, "message": "无权限执行此操作"}

    data = await request.json()
    ids = data.get("ids", [])
    ratio = data.get("ratio", 15)  # 默认15%

    if not ids:
        return {"success": False, "message": "未选择任何记录"}

    from Sills.base import get_db_connection
    from Sills.db_offer import is_offer_transferred

    updated_count = 0
    with get_db_connection() as conn:
        locked_ids = [str(oid) for oid in ids if is_offer_transferred(oid, conn=conn)]
        if locked_ids:
            preview = "、".join(locked_ids[:10]) + (" 等" if len(locked_ids) > 10 else "")
            return {"success": False, "message": f"以下报价已转订单，禁止加价修改：{preview}"}
        # 获取最新汇率
        try:
            krw_row = conn.execute("SELECT exchange_rate FROM uni_daily WHERE currency_code=2 ORDER BY record_date DESC LIMIT 1").fetchone()
            usd_row = conn.execute("SELECT exchange_rate FROM uni_daily WHERE currency_code=1 ORDER BY record_date DESC LIMIT 1").fetchone()
            krw_rate = float(krw_row[0]) if krw_row else get_default_rate(2)
            usd_rate = float(usd_row[0]) if usd_row else get_default_rate(1)
        except:
            krw_rate = get_default_rate(2)
            usd_rate = get_default_rate(1)

        # 批量更新：新报价RMB = 成本价 × (1 + ratio/100)
        for offer_id in ids:
            # 获取当前记录的成本价
            row = conn.execute("SELECT cost_price_rmb FROM uni_offer WHERE offer_id=?", (offer_id,)).fetchone()
            if row and row[0]:
                cost_price = float(row[0])
                new_offer_rmb = cost_price * (1 + ratio / 100)
                new_price_kwr = round(new_offer_rmb * krw_rate, 1)  # KWR保留1位小数
                new_price_usd = round(new_offer_rmb / usd_rate, 3)  # USD汇率表示 1 USD = X RMB，需要除法

                conn.execute("""
                    UPDATE uni_offer
                    SET offer_price_rmb=?, price_kwr=?, price_usd=?
                    WHERE offer_id=?
                """, (new_offer_rmb, new_price_kwr, new_price_usd, offer_id))
                updated_count += 1

        conn.commit()

    return {"success": True, "updated_count": updated_count, "message": f"成功更新 {updated_count} 条报价"}

@app.post("/api/offer/preview_update_cost")
async def offer_preview_update_cost_api(request: Request, current_user: dict = Depends(login_required)):
    """预览更新当天录入报价的成本价/批号/交期。
    输入多行文本，每行：型号 成本价 批号 交期（不足4个按顺序解析，缺的不更新）。
    只匹配当天录入(created_at)且型号匹配的最新一条记录，历史数据不动。
    """
    if current_user['rule'] != '3' and current_user['rule'] != '0':
        return {"success": False, "message": "无权限执行此操作"}

    data = await request.json()
    text = data.get("text", "")

    from Sills.db_offer import preview_update_today_cost
    preview_list, error_lines = preview_update_today_cost(text)

    return {
        "success": True,
        "preview": preview_list,
        "errors": error_lines,
        "message": f"解析完成：{len(preview_list)} 条待更新，{len(error_lines)} 条跳过"
    }

@app.post("/api/offer/execute_update_cost")
async def offer_execute_update_cost_api(request: Request, current_user: dict = Depends(login_required)):
    """确认执行更新当天录入报价的成本价/批号/交期。
    仅更新 cost_price_rmb，不联动 KWR/USD。
    """
    if current_user['rule'] != '3' and current_user['rule'] != '0':
        return {"success": False, "message": "无权限执行此操作"}

    data = await request.json()
    preview_list = data.get("preview", [])

    from Sills.db_offer import execute_update_today_cost
    success_count, errors = execute_update_today_cost(preview_list)

    return {
        "success": True,
        "updated_count": success_count,
        "errors": errors,
        "message": f"成功更新 {success_count} 条报价"
    }

@app.post("/api/offer/batch_send_email")
async def offer_batch_send_email_api(request: Request, current_user: dict = Depends(login_required)):
    data = await request.json()
    ids = data.get("ids", [])
    if not ids:
        return {"success": False, "message": "未选择任何记录"}

    # 1. Fetch Data
    from Sills.base import get_db_connection
    placeholders = ','.join(['?'] * len(ids))
    with get_db_connection() as conn:
        # Get KRW rate for calculation
        try:
            rate_row = conn.execute("SELECT exchange_rate FROM uni_daily WHERE currency_code=2 ORDER BY record_date DESC LIMIT 1").fetchone()
            krw_rate = float(rate_row[0]) if rate_row else get_default_rate(2)
        except: krw_rate = get_default_rate(2)

        query = f"""
            SELECT o.*, v.vendor_name, c.cli_name
            FROM uni_offer o
            LEFT JOIN uni_vendor v ON o.vendor_id = v.vendor_id
            LEFT JOIN uni_quote q ON o.quote_id = q.quote_id
            LEFT JOIN uni_cli c ON q.cli_id = c.cli_id
            WHERE o.offer_id IN ({placeholders})
        """
        rows = conn.execute(query, ids).fetchall()
    
    if not rows:
        return {"success": False, "message": "记录不存在"}

    # 2. Generate Excel and Body
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Batch Offers"
    # Headers exactly as requested: Model, Brand, QTY(pcs), Price(KWR), DC, L/T, Remark
    headers = ['Model', 'Brand', 'QTY(pcs)', 'Price(KWR)', 'DC', 'L/T', 'Remark']
    ws.append(headers)
    
    email_body_sections = []
    
    for row_data in rows:
        r = dict(row_data)
        # Handle KRW price if missing
        pkwr = r.get('price_kwr')
        if not pkwr:
            try: pkwr = round(float(r['offer_price_rmb'] or 0) * krw_rate, 1)
            except: pkwr = 0.0
            
        # Format for Excel
        ws.append([
            r['quoted_mpn'] or r['inquiry_mpn'], r['quoted_brand'] or r['inquiry_brand'],
            r['quoted_qty'], pkwr, r['date_code'], r['delivery_date'], r['remark']
        ])
        
        # Format for Email Body (Template requested)
        email_body_sections.append(f"""================
Model：{r['quoted_mpn'] or r['inquiry_mpn']}
Brand：{r['quoted_brand'] or r['inquiry_brand']}
Amount(pcs)：{r['quoted_qty']}
Price(KRW)：{pkwr}
DC:{r['date_code']}
LeadTime：{r['delivery_date']}
Remark: {r['remark']}
================ """ )

    full_body_for_email = "您好，这是批量导出的报价信息，请查收附件：\n\n" + "\n\n".join(email_body_sections)
    full_body_for_clipboard = "\n\n".join(email_body_sections)
    
    excel_file = io.BytesIO()
    wb.save(excel_file)
    excel_file.seek(0)
    
    # 3. MIME
    message = MIMEMultipart()
    message['To'] = 'joy@unicornsemi.com'
    message['Subject'] = f"批量报价汇总 - {len(rows)}条记录"
    message.attach(MIMEText(full_body_for_email, 'plain'))
    
    part = MIMEBase('application', 'vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    part.set_payload(excel_file.read())
    encoders.encode_base64(part)
    part.add_header('Content-Disposition', f'attachment; filename="batch_offers_{datetime.now().strftime("%Y%m%d%H%M%S")}.xlsx"')
    message.attach(part)
    
    raw_message = base64.urlsafe_b64encode(message.as_bytes()).decode('utf-8')
    
    # 4. Gmail Skill (Maton Gateway)
    maton_key = "AIzaSyCgZbWmrE266eSmCynikDsoddpt_ERCbvs"
    try:
        url = 'https://gateway.maton.ai/google-mail/gmail/v1/users/me/messages/send'
        payload = json.dumps({'raw': raw_message}).encode('utf-8')
        
        req = urllib.request.Request(
            url,
            data=payload,
            method='POST'
        )
        req.add_header('Authorization', f'Bearer {maton_key}')
        req.add_header('Content-Type', 'application/json')
        
        opener = urllib.request.build_opener()
        try:
            with opener.open(req, timeout=30) as response:
                resp_body = response.read().decode('utf-8')
                # Prepare base64 for frontend download
                excel_b64 = base64.b64encode(excel_file.getvalue()).decode('utf-8')
                return {
                    "success": True, 
                    "message": f"成功发送 {len(rows)} 条报价到 joy@unicornsemi.com",
                    "clipboard": full_body_for_clipboard,
                    "excel_b64": excel_b64,
                    "filename": f"batch_offers_{datetime.now().strftime('%Y%m%d%H%M%S')}.xlsx"
                }
        except urllib.error.HTTPError as e:
            err_body = e.read().decode('utf-8')
            return {"success": False, "message": f"邮件发送失败 (HTTP {e.code}): {err_body}"}
    except Exception as e:
        return {"success": False, "message": f"邮件发送失败: {str(e)}"}

def _style_export_worksheet(ws, col_widths):
    """统一美化导出 Excel 的标题行（#1E3A5F 深蓝底白字加粗）、冻结首行、边框与列宽"""
    from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
    from openpyxl.utils import get_column_letter

    header_fill = PatternFill(start_color="1E3A5F", end_color="1E3A5F", fill_type="solid")
    header_font = Font(bold=True, color="FFFFFF")
    header_align = Alignment(horizontal="center", vertical="center")
    header_border = Border(
        left=Side(style="thin", color="334155"),
        right=Side(style="thin", color="334155"),
        top=Side(style="thin", color="334155"),
        bottom=Side(style="thin", color="334155"),
    )
    data_align = Alignment(vertical="center")
    data_border = Border(
        left=Side(style="thin", color="000000"),
        right=Side(style="thin", color="000000"),
        top=Side(style="thin", color="000000"),
        bottom=Side(style="thin", color="000000"),
    )

    ws.row_dimensions[1].height = 24
    ws.freeze_panes = "A2"

    for col_idx, cell in enumerate(ws[1], 1):
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = header_align
        cell.border = header_border
        if col_idx <= len(col_widths):
            ws.column_dimensions[get_column_letter(col_idx)].width = col_widths[col_idx - 1]

    for row in ws.iter_rows(min_row=2, max_row=ws.max_row, max_col=ws.max_column):
        for cell in row:
            cell.alignment = data_align
            cell.border = data_border


@app.get("/api/offer/export_all")
async def offer_export_all(current_user: dict = Depends(login_required)):
    """全量导出所有询价记录为 Excel (.xlsx)：前15列与导入模板完全一致，后面追加全部其余字段"""
    rows = get_all_offers()

    columns = [
        # 前 15 列：与导入模板完全一致
        '日期', '询价型号', '报价型号', '询价品牌', '报价品牌',
        '询价数量', '报价数量', '目标价(RMB)', '成本价(RMB)', '报价(RMB)',
        '客户名称', '批号', '交期', '备注', '状态',
        # 列表中其余 10 列
        '报价编号', '组合信息', '报价(KWR)', '报价(USD)', '报价(JPY)',
        '利润', '总利润', '供应商', '负责人', '已转',
        # 数据库表其余 9 个底层字段
        '需求编号', '客户编号', '供应商编号', '负责人编号', '实际数量',
        '平台', '报价说明', '客户订单编号', '创建时间'
    ]
    # 文本列（1-based），避免科学计数法或丢前导零
    text_col_indices = {1, 2, 3, 12, 13, 16, 26, 27, 28, 29, 33, 34}

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = '询价记录'
    ws.append(columns)

    for r in rows:
        remark_str = str(r.get('remark') or '').replace('\r\n', ' ').replace('\n', ' ').replace('\r', ' ')
        stmt_str = str(r.get('offer_statement') or '').replace('\r\n', ' ').replace('\n', ' ').replace('\r', ' ')
        target_val = r.get('target_price_rmb')
        created_at = r.get('created_at')
        if isinstance(created_at, datetime):
            created_at_str = created_at.strftime('%Y-%m-%d %H:%M:%S')
        else:
            created_at_str = str(created_at or '').replace('T', ' ')[:19]

        row_values = [
            # 前 15 列（导入模板）
            str(r.get('offer_date') or ''),
            str(r.get('inquiry_mpn') or ''),
            str(r.get('quoted_mpn') or ''),
            str(r.get('inquiry_brand') or ''),
            str(r.get('quoted_brand') or ''),
            int(r.get('inquiry_qty') or 0),
            int(r.get('quoted_qty') or 0),
            round(float(target_val), 4) if target_val is not None and target_val != '' else 0.0,
            round(float(r.get('cost_price_rmb') or 0), 4),
            round(float(r.get('offer_price_rmb') or 0), 4),
            str(r.get('cli_name') or ''),
            str(r.get('date_code') or ''),
            str(r.get('delivery_date') or ''),
            remark_str,
            str(r.get('status') or '询价中'),
            # 列表其余 10 列
            str(r.get('offer_id') or ''),
            str(r.get('combined_info') or ''),
            round(float(r.get('price_kwr') or 0), 1),
            round(float(r.get('price_usd') or 0), 3),
            round(float(r.get('price_jpy') or 0), 2),
            round(float(r.get('profit') or 0), 3),
            int(r.get('total_profit') or 0),
            str(r.get('vendor_name') or ''),
            str(r.get('emp_name') or ''),
            str(r.get('is_transferred') or '未转'),
            # 数据库其余 9 列
            str(r.get('quote_id') or ''),
            str(r.get('cli_id') or ''),
            str(r.get('vendor_id') or ''),
            str(r.get('emp_id') or ''),
            int(r.get('actual_qty') or 0),
            str(r.get('platform') or ''),
            stmt_str,
            str(r.get('manager_id') or ''),
            created_at_str,
        ]
        ws.append(row_values)
        cur_row = ws.max_row
        for col_idx in text_col_indices:
            ws.cell(row=cur_row, column=col_idx).number_format = '@'

    _style_export_worksheet(ws, [
        12, 22, 22, 14, 14, 10, 10, 12, 12, 12, 16, 12, 12, 28, 10,
        12, 34, 12, 12, 12, 10, 12, 16, 12, 8,
        16, 10, 10, 10, 10, 12, 24, 22, 20
    ])

    output = io.BytesIO()
    wb.save(output)
    output.seek(0)

    filename = f"offers_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename={filename}"}
    )


@app.post("/api/offer/export_csv")
async def offer_export_csv(request: Request, current_user: dict = Depends(login_required)):
    data = await request.json()
    ids = data.get("ids", [])
    if not ids:
        return {"success": False, "message": "未选择任何记录进行导出"}

    from Sills.base import get_db_connection, get_exchange_rates
    placeholders = ','.join(['?'] * len(ids))
    with get_db_connection() as conn:
        query = f"""
            SELECT o.*, v.vendor_name, e.emp_name, c.cli_name
            FROM uni_offer o
            LEFT JOIN uni_vendor v ON o.vendor_id = v.vendor_id
            LEFT JOIN uni_emp e ON o.emp_id = e.emp_id
            LEFT JOIN uni_quote q ON o.quote_id = q.quote_id
            LEFT JOIN uni_cli c ON q.cli_id = c.cli_id
            WHERE o.offer_id IN ({placeholders})
            ORDER BY o.offer_date DESC, o.created_at DESC, o.offer_id DESC
        """
        rows = conn.execute(query, ids).fetchall()

    # 获取汇率
    krw_rate, usd_rate, _ = get_exchange_rates()

    # CSV 头部 - 与页面展示一致
    headers = ['日期', '报价编号', '客户名称', '需求编号', '询价型号', '报价型号', '需求品牌', '报价品牌',
               '需求数量(pcs)', '报价数量(pcs)', '成本价', '报价(RMB)', '报价(KWR)', '报价(USD)',
               '利润', '总利润', '供应商', '批号(DC)', '交期(LT)', '负责人', '已转', '备注']

    csv_lines = [','.join(headers)]

    for row_data in rows:
        r = dict(row_data)

        # 计算价格
        offer_price_rmb = float(r.get('offer_price_rmb') or 0)
        cost_price_rmb = float(r.get('cost_price_rmb') or 0)
        quoted_qty = int(r.get('quoted_qty') or 0)

        # KWR 价格
        pkwr = r.get('price_kwr')
        if not pkwr or float(pkwr) == 0:
            if krw_rate > 10:
                pkwr = round(offer_price_rmb * krw_rate, 1)
            else:
                pkwr = round(offer_price_rmb / krw_rate, 1) if krw_rate else 0

        # USD 价格 (USD汇率表示 1 RMB = ? USD，直接乘)
        pusd = r.get('price_usd')
        if not pusd or float(pusd) == 0:
            pusd = round(offer_price_rmb * usd_rate, 2) if usd_rate else 0

        # 利润计算
        profit = round(offer_price_rmb - cost_price_rmb, 3)
        total_profit = int(round(profit * quoted_qty, 0))

        # 构建CSV行
        line = [
            r.get('offer_date', ''),
            r.get('offer_id', ''),
            r.get('cli_name', ''),
            r.get('quote_id', ''),
            r.get('inquiry_mpn', ''),
            r.get('quoted_mpn', ''),
            r.get('inquiry_brand', ''),
            r.get('quoted_brand', ''),
            r.get('inquiry_qty', 0),
            r.get('quoted_qty', 0),
            cost_price_rmb,
            offer_price_rmb,
            pkwr,
            pusd,
            profit,
            total_profit,
            r.get('vendor_name', ''),
            r.get('date_code', ''),
            r.get('delivery_date', ''),
            r.get('emp_name', ''),
            r.get('is_transferred', '未转'),
            (r.get('remark') or '').replace('\n', ' ').replace(',', '，')
        ]
        csv_lines.append(','.join([str(v) for v in line]))

    csv_content = '\n'.join(csv_lines)

    # 生成剪贴板内容（紧凑卡片版，含序号、千分位规范金额与 Remark）
    def _fmt_krw_copy(val):
        try:
            f = float(val or 0)
        except Exception:
            return "0"
        return f"{int(round(f)):,}" if abs(f - round(f)) < 1e-6 else f"{f:,.1f}"

    def _fmt_usd_copy(val):
        try:
            f = float(val or 0)
        except Exception:
            return "0.00"
        s = f"{f:,.4f}".rstrip("0").rstrip(".")
        if "." not in s:
            return f"{f:,.2f}"
        if len(s.split(".")[1]) == 1:
            return s + "0"
        return s

    clipboard_krw_sections = []
    clipboard_usd_sections = []
    for idx, row_data in enumerate(rows, 1):
        r = dict(row_data)
        offer_price_rmb = float(r.get('offer_price_rmb') or 0)
        quoted_qty = int(r.get('quoted_qty') or r.get('inquiry_qty') or 0)

        # KWR 价格
        pkwr = r.get('price_kwr')
        if not pkwr or float(pkwr) == 0:
            if krw_rate > 10:
                pkwr = round(offer_price_rmb * krw_rate, 1)
            else:
                pkwr = round(offer_price_rmb / krw_rate, 1) if krw_rate else 0

        # USD 价格
        pusd = r.get('price_usd')
        if not pusd or float(pusd) == 0:
            pusd = round(offer_price_rmb * usd_rate, 2) if usd_rate else 0

        mpn = (r.get('quoted_mpn') or r.get('inquiry_mpn') or '').strip()
        brand = (r.get('quoted_brand') or r.get('inquiry_brand') or '').strip()
        head_line = f"{idx}. {mpn} | {brand}" if brand else f"{idx}. {mpn}"
        qty_str = f"{quoted_qty:,}"
        dc_str = (r.get('date_code') or '').strip() or '-'
        lt_str = (r.get('delivery_date') or '').strip() or '-'
        remark_str = (r.get('remark') or '').replace('\r', '').replace('\n', ' ').strip() or 'Original & New'

        # 方案 3：精致商务邮件版（韩元 / 美元，备注并入同行末尾）
        clipboard_krw_sections.append(
            f"{head_line}\n"
            f"   Qty: {qty_str} pcs  ·  Price: {_fmt_krw_copy(pkwr)}  ·  D/C: {dc_str}  ·  L/T: {lt_str}  ·  {remark_str}"
        )

        clipboard_usd_sections.append(
            f"{head_line}\n"
            f"   Qty: {qty_str} pcs  ·  Price: {_fmt_usd_copy(pusd)}  ·  D/C: {dc_str}  ·  L/T: {lt_str}  ·  {remark_str}"
        )

    _sep = "────────────────────────────────────"
    _foot = "* Validity: 3 days (Subject to prior sale)"
    clipboard_krw_content = (
        f"Quotation Summary (Currency: KRW)\n{_sep}\n"
        + "\n\n".join(clipboard_krw_sections)
        + f"\n{_sep}\n{_foot}"
    )
    clipboard_usd_content = (
        f"Quotation Summary (Currency: USD)\n{_sep}\n"
        + "\n\n".join(clipboard_usd_sections)
        + f"\n{_sep}\n{_foot}"
    )

    return {
        "success": True,
        "csv_content": csv_content,
        "clipboard": clipboard_krw_content,
        "clipboard_krw": clipboard_krw_content,
        "clipboard_usd": clipboard_usd_content,
        "filename": f"报价卡片_{datetime.now().strftime('%Y%m%d_%H%M')}.csv"
    }

@app.post("/api/offer/generate_koquote")
async def offer_generate_koquote(request: Request, current_user: dict = Depends(login_required)):
    """生成韩文Excel报价单"""
    from Sills.document_generator import generate_koquote

    data = await request.json()
    offer_ids = data.get("offer_ids", [])
    if not offer_ids:
        return {"success": False, "message": "未选择任何报价记录"}

    try:
        success, result = generate_koquote(offer_ids)

        if success:
            return {
                "success": True,
                "file_path": result.get("excel_path", ""),
                "count": result.get("count", 0),
                "cli_name": result.get("cli_name", "")
            }
        else:
            return {"success": False, "message": f"生成失败: {result}"}
    except Exception as e:
        return {"success": False, "message": f"生成异常: {str(e)}"}
    except subprocess.TimeoutExpired:
        return {"success": False, "message": "生成超时，请稍后重试"}
    except Exception as e:
        return {"success": False, "message": f"生成异常: {str(e)}"}

@app.get("/order", response_class=HTMLResponse)
async def order_page(request: Request, current_user: dict = Depends(login_required), page: int = 1, page_size: int = 20, search: str = "", cli_id: str = "", start_date: str = "", end_date: str = "", is_finished: str = "", is_transferred: str = ""):
    # 日期默认不选择，保持为空
    # is_finished 为空表示"全部状态"，不做强制设置
    results, total = get_order_list(page=page, page_size=page_size, search_kw=search, cli_id=cli_id, start_date=start_date, end_date=end_date, is_finished=is_finished, is_transferred=is_transferred)
    total_pages = (total + page_size - 1) // page_size
    from Sills.db_cli import get_cli_list
    from Sills.base import get_paginated_list
    cli_list, _ = get_cli_list(page=1, page_size=1000)
    cli_list = sorted(cli_list, key=lambda x: x.get('cli_name', '').upper())
    vendor_data = get_paginated_list('uni_vendor', page=1, page_size=1000)
    vendor_list = vendor_data['items']
    return templates.TemplateResponse("order.html", {
        "request": request, "active_page": "order", "current_user": current_user,
        "items": results, "total": total, "page": page, "page_size": page_size,
        "total_pages": total_pages, "search": search, "cli_id": cli_id,
        "start_date": start_date, "end_date": end_date, "cli_list": cli_list,
        "vendor_list": vendor_list,
        "is_finished": is_finished,
        "is_transferred": request.query_params.get("is_transferred", "")
    })

@app.post("/order/add")
async def order_add_route(
    cli_id: str = Form(...), offer_id: str = Form(None), 
    order_id: str = Form(None), order_date: str = Form(None),
    inquiry_mpn: str = Form(None), inquiry_brand: str = Form(None),
    is_finished: int = Form(0), is_paid: int = Form(0), 
    paid_amount: float = Form(0.0), remark: str = Form(""),
    current_user: dict = Depends(login_required)
):
    data = {
        "cli_id": cli_id, "offer_id": offer_id, "order_id": order_id, "order_date": order_date,
        "inquiry_mpn": inquiry_mpn, "inquiry_brand": inquiry_brand,
        "is_finished": is_finished, "is_paid": is_paid, 
        "paid_amount": paid_amount, "remark": remark
    }
    ok, msg = add_order(data)
    import urllib.parse
    return RedirectResponse(url=f"/order?msg={urllib.parse.quote(msg)}&success={1 if ok else 0}", status_code=303)

@app.post("/order/import")
async def order_import_text(batch_text: str = Form(None), csv_file: UploadFile = File(None), cli_id: str = Form(...), current_user: dict = Depends(login_required)):
    if batch_text:
        text = batch_text
    elif csv_file:
        content = await csv_file.read()
        try:
            text = content.decode('utf-8-sig').strip()
        except UnicodeDecodeError:
            text = content.decode('gbk', errors='replace').strip()
    else:
        return RedirectResponse(url="/order?msg=未提供导入内容&success=0", status_code=303)
        
    success_count, errors = batch_import_order(text, cli_id)
    import urllib.parse
    err_msg = ""
    if errors: err_msg = "&msg=" + urllib.parse.quote(errors[0])
    return RedirectResponse(url=f"/order?import_success={success_count}&errors={len(errors)}{err_msg}", status_code=303)

@app.post("/api/order/update_status")
async def api_order_update_status(order_id: str = Form(...), field: str = Form(...), value: int = Form(...), current_user: dict = Depends(login_required)):
    ok, msg = update_order_status(order_id, field, value)
    return {"success": ok, "message": msg}

@app.post("/api/order/update")
async def api_order_update(order_id: str = Form(...), field: str = Form(...), value: str = Form(...), current_user: dict = Depends(login_required)):
    if field in ['paid_amount']:
        try: value = float(value)
        except: return {"success": False, "message": "必须是数字"}
    
    allowed_fields = ['order_no', 'order_date', 'cli_id', 'offer_id', 'inquiry_mpn', 'inquiry_brand', 'price_rmb', 'price_kwr', 'price_usd', 'cost_price_rmb', 'is_finished', 'is_paid', 'paid_amount', 'return_status', 'remark', 'is_transferred']
    if field not in allowed_fields:
        return {"success": False, "message": f"非法字段: {field}"}

    ok, msg = update_order(order_id, {field: value})
    return {"success": ok, "message": msg}

@app.post("/api/order/delete")
async def api_order_delete(order_id: str = Form(...), cascade: str = Form(""), current_user: dict = Depends(login_required)):
    if current_user['rule'] != '3': return {"success": False, "message": "无权限"}
    ok, msg = delete_order(order_id, cascade=(cascade == "true" or cascade == "1"))
    return {"success": ok, "message": msg}

@app.post("/api/order/batch_delete")
async def api_order_batch_delete(request: Request, current_user: dict = Depends(login_required)):
    if current_user['rule'] != '3': return {"success": False, "message": "仅管理员可删除"}
    data = await request.json()
    ids = data.get("ids", [])
    cascade = data.get("cascade", False)
    ok, msg = batch_delete_order(ids, cascade=cascade)
    return {"success": ok, "message": msg}

@app.post("/api/order/export_csv")
async def order_export_csv(request: Request, current_user: dict = Depends(login_required)):
    data = await request.json()
    ids = data.get("ids", [])
    if not ids: return {"success": False, "message": "未选择记录"}
    placeholders = ','.join(['?'] * len(ids))
    with get_db_connection() as conn:
        orders = conn.execute(f"""
            SELECT ord.*, c.cli_name,
                   off.inquiry_qty, off.quoted_qty, off.date_code, off.delivery_date,
                   v.vendor_name
            FROM uni_order ord
            LEFT JOIN uni_cli c ON ord.cli_id = c.cli_id
            LEFT JOIN uni_offer off ON ord.offer_id = off.offer_id
            LEFT JOIN uni_vendor v ON off.vendor_id = v.vendor_id
            WHERE ord.order_id IN ({placeholders})
        """, ids).fetchall()

    krw_rate, usd_rate, _ = get_exchange_rates()

    import io, csv
    output = io.StringIO(); output.write('\ufeff')
    writer = csv.writer(output)
    # 与页面显示字段一致
    writer.writerow(['订单日期','订单编号','客户','报价编号','报价型号','品牌','报价(RMB)','报价(KWR)','报价(USD)','成本(RMB)','利润','需求数量(pcs)','报价数量(pcs)','供应商','批号(DC)','货期','退货状态','完结','付款','已付金额','已转','备注'])

    for r in orders:
        d = dict(r)
        price_rmb = float(d.get('price_rmb') or 0)
        cost_rmb = float(d.get('cost_price_rmb') or 0)
        qty = int(d.get('quoted_qty') or 0)
        profit = round(price_rmb - cost_rmb, 3)

        # KWR/USD 计算
        price_kwr = d.get('price_kwr')
        price_usd = d.get('price_usd')
        if not price_kwr:
            if krw_rate > 10: price_kwr = round(price_rmb * krw_rate, 1)
            else: price_kwr = round(price_rmb / krw_rate, 1) if krw_rate else 0
        if not price_usd:
            price_usd = round(price_rmb / usd_rate, 3) if usd_rate else 0

        writer.writerow([
            d.get('order_date', ''),
            d.get('order_no') or d.get('order_id', ''),
            d.get('cli_name', ''),
            d.get('offer_id') or '',
            d.get('inquiry_mpn') or '',
            d.get('inquiry_brand') or '',
            f"{price_rmb:.2f}",
            price_kwr,
            price_usd,
            f"{cost_rmb:.2f}",
            profit,
            d.get('inquiry_qty') or '',
            d.get('quoted_qty') or '',
            d.get('vendor_name') or '',
            d.get('date_code') or '',
            d.get('delivery_date') or '',
            d.get('return_status', '正常'),
            '已完结' if d.get('is_finished') == 1 else '未完结',
            '已付款' if d.get('is_paid') == 1 else '未付款',
            d.get('paid_amount', 0),
            d.get('is_transferred', '未转'),
            d.get('remark') or ''
        ])
    return {"success": True, "csv_content": output.getvalue()}

# ============ 客户订单管理 ============

@app.get("/order_manager", response_class=HTMLResponse)
async def order_manager_page(request: Request, current_user: dict = Depends(login_required), page: int = 1, page_size: int = None, search: str = "", cli_id: str = "", start_date: str = "", end_date: str = "", is_paid: str = "", is_finished: str = "", has_ledger: str = "", ledger_gap: str = ""):
    from Sills.db_order_manager import compute_quote_ledger_gaps
    valid_page_sizes = {20, 50, 100, 200, 500}
    if page_size is None:
        cookie_ps = request.cookies.get("order_manager_page_size", "")
        try:
            cookie_val = int(cookie_ps)
            page_size = cookie_val if cookie_val in valid_page_sizes else 20
        except (ValueError, TypeError):
            page_size = 20
    elif page_size not in valid_page_sizes:
        page_size = 20

    ledger_gap_map = compute_quote_ledger_gaps()
    gap_ids = sorted(mid for mid, info in ledger_gap_map.items() if info.get('is_gap')) if ledger_gap == '1' else None
    results, total = get_manager_list(page=page, page_size=page_size, search_kw=search, cli_id=cli_id, start_date=start_date, end_date=end_date, is_paid=is_paid, is_finished=is_finished, has_ledger=has_ledger, ledger_gap_ids=gap_ids)
    total_pages = (total + page_size - 1) // page_size
    from Sills.db_cli import get_cli_list
    cli_list, _ = get_cli_list(page=1, page_size=1000)
    response = templates.TemplateResponse("order_manager.html", {
        "request": request, "active_page": "order_manager", "current_user": current_user,
        "items": results, "total": total, "page": page, "page_size": page_size,
        "total_pages": total_pages, "search": search, "cli_id": cli_id,
        "start_date": start_date, "end_date": end_date, "cli_list": cli_list,
        "is_paid": is_paid, "is_finished": is_finished, "has_ledger": has_ledger,
        "ledger_gap": ledger_gap, "ledger_gap_map": ledger_gap_map
    })
    response.set_cookie("order_manager_page_size", str(page_size), max_age=31536000, path="/")
    return response

# 历史订单导入页面
@app.get("/order_manager/import", response_class=HTMLResponse)
async def order_manager_import_page(request: Request, current_user: dict = Depends(login_required)):
    return templates.TemplateResponse("order_manager_import.html", {
        "request": request, "active_page": "order_manager", "current_user": current_user
    })


@app.get("/api/order_manager/import_template")
async def api_order_manager_import_template(current_user: dict = Depends(get_current_user)):
    """下载历史订单导入模板"""
    import io
    from openpyxl import Workbook
    from openpyxl.styles import Font, Alignment, PatternFill, Border, Side

    wb = Workbook()
    ws = wb.active
    ws.title = "历史订单导入模板"

    # 表头（20个字段，报价编号位于客户订单号前面）
    headers = [
        "日期", "交易编码", "报价编号", "客户订单号", "客户名称", "询价型号", "报价型号",
        "询价品牌", "报价品牌", "询价数量", "报价数量", "目标价(RMB)", "成本价(RMB)",
        "报价(RMB)", "报价(KRW)", "报价(USD)", "报价(JPY)", "批号", "交期", "备注"
    ]

    # 必填列标识（0-based：客户订单号=3, 客户名称=4, 询价型号=5, 报价数量=10）
    required_cols = [3, 4, 5, 10]

    # 样式
    header_fill = PatternFill(start_color="1E3A5F", end_color="1E3A5F", fill_type="solid")
    header_font = Font(bold=True, color="FFFFFF")
    required_fill = PatternFill(start_color="FEE2E2", end_color="FEE2E2", fill_type="solid")
    thin_border = Border(
        left=Side(style='thin'),
        right=Side(style='thin'),
        top=Side(style='thin'),
        bottom=Side(style='thin')
    )

    for col, header in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col, value=header)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal='center', vertical='center')
        cell.border = thin_border

        # 必填列标红背景
        if col - 1 in required_cols:
            for row in range(2, 6):
                ws.cell(row=row, column=col).fill = required_fill

    # 添加示例数据行
    sample_data = [
        ["2026-01-01", "TX001", "b00001", "CO20260101001", "示例客户A", "STM32F103C8T6", "STM32F103C8T6", "ST", "ST", 100, 100, 12.0, 8.0, 10.5, 2345.0, 1.5, 160.0, "DC202601", "2026-01-15", "示例备注"],
        ["2026-01-01", "TX001", "", "CO20260101001", "示例客户A", "LM358DR", "LM358DR", "TI", "TI", 200, 200, 3.0, 1.8, 2.5, 560.0, 0.35, 38.0, "", "", ""],
        ["2026-01-02", "", "", "CO20260101002", "示例客户B", "NE555D", "NE555D", "TI", "TI", 50, 50, 1.5, 0.8, 1.2, 270.0, 0.17, 18.0, "DC2350", "2026-01-20", ""],
    ]

    for row_idx, row_data in enumerate(sample_data, 2):
        for col_idx, value in enumerate(row_data, 1):
            cell = ws.cell(row=row_idx, column=col_idx, value=value)
            cell.border = thin_border
            cell.alignment = Alignment(horizontal='center', vertical='center')

    # 设置列宽（20列）
    col_widths = [12, 16, 12, 16, 14, 18, 18, 10, 10, 10, 10, 12, 12, 12, 12, 12, 12, 12, 14, 16]
    for i, width in enumerate(col_widths, 1):
        if i <= 26:
            ws.column_dimensions[chr(64 + i)].width = width
        else:
            ws.column_dimensions['A' + chr(64 + i - 26)].width = width

    # 输出到内存
    output = io.BytesIO()
    wb.save(output)
    output.seek(0)

    from fastapi.responses import StreamingResponse
    from urllib.parse import quote
    filename = "历史订单导入模板.xlsx"
    encoded_filename = quote(filename)
    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{encoded_filename}"}
    )


# 历史订单导入模板下载API
@app.get("/api/order_manager/history_template")
async def download_history_template(current_user: dict = Depends(login_required)):
    """下载历史订单导入模板"""
    from io import BytesIO
    from openpyxl import Workbook
    from urllib.parse import quote

    wb = Workbook()
    ws = wb.active
    ws.title = "历史订单导入模板"

    # 新模板字段列表（20个字段，报价编号位于客户订单号前面）
    headers = [
        "日期", "交易编码", "报价编号", "客户订单号", "客户名称", "询价型号", "报价型号",
        "询价品牌", "报价品牌", "询价数量", "报价数量", "目标价(RMB)", "成本价(RMB)",
        "报价(RMB)", "报价(KRW)", "报价(USD)", "报价(JPY)", "批号", "交期", "备注"
    ]

    for col, header in enumerate(headers, 1):
        ws.cell(row=1, column=col, value=header)

    # 添加示例数据
    example_data = [
        "2024-01-15", "TX001", "b00001", "ORD001", "客户A", "MPN-001", "MPN-001-A",
        "BrandA", "BrandB", 100, 100, 0.7, 0.5,
        0.8, 1000.0, 0.08, 120.0, "DC202401", "2024-02-15", "备注信息"
    ]
    for col, value in enumerate(example_data, 1):
        ws.cell(row=2, column=col, value=value)

    output = BytesIO()
    wb.save(output)
    output.seek(0)

    filename = "历史订单导入模板.xlsx"
    encoded_filename = quote(filename)
    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{encoded_filename}"}
    )


# 历史订单预览API（只读解析，不写入数据库）
@app.post("/api/order_manager/preview_history")
async def api_preview_history(
    file: UploadFile = File(...),
    current_user: dict = Depends(login_required)
):
    import tempfile
    import os
    import pandas as pd
    from Sills.db_history_import import parse_excel

    if not file.filename.endswith(('.xlsx', '.xls')):
        return {"success": False, "message": "请上传Excel文件 (.xlsx 或 .xls)"}

    with tempfile.NamedTemporaryFile(delete=False, suffix=os.path.splitext(file.filename)[1]) as tmp:
        content = await file.read()
        tmp.write(content)
        tmp_path = tmp.name

    try:
        df = parse_excel(tmp_path)
        if df.empty:
            return {"success": False, "message": "Excel文件为空"}

        columns = [str(c) for c in df.columns]
        required = ['客户订单号', '客户名称', '询价型号', '报价数量']
        missing_required = [col for col in required if col not in columns]

        def _fmt_cell(v):
            if v is None or (isinstance(v, float) and pd.isna(v)):
                return ""
            if isinstance(v, pd.Timestamp):
                return v.strftime('%Y-%m-%d')
            s = str(v).strip()
            return "" if s.lower() in ('nan', 'none', 'nat') else s

        total_rows = len(df)
        order_count = 0
        if '客户订单号' in df.columns:
            order_nos = {_fmt_cell(v) for v in df['客户订单号'].tolist()}
            order_nos.discard("")
            order_count = len(order_nos)

        max_preview = 200
        preview_df = df.head(max_preview)
        preview_rows = [
            [_fmt_cell(row.get(col)) for col in columns]
            for _, row in preview_df.iterrows()
        ]

        return {
            "success": True,
            "filename": file.filename,
            "columns": columns,
            "total_rows": total_rows,
            "order_count": order_count,
            "missing_required": missing_required,
            "preview_rows": preview_rows,
            "truncated": total_rows > max_preview
        }
    except Exception as e:
        return {"success": False, "message": f"解析失败: {str(e)}"}
    finally:
        try:
            os.unlink(tmp_path)
        except Exception:
            pass


# 历史订单导入API
@app.post("/api/order_manager/import_history")
async def api_import_history(
    file: UploadFile = File(...),
    current_user: dict = Depends(login_required)
):
    import tempfile
    import os
    from Sills.db_history_import import import_history_orders

    # 检查文件类型
    if not file.filename.endswith(('.xlsx', '.xls')):
        return {"success": 0, "skip": 0, "fail": 0, "errors": ["请上传Excel文件 (.xlsx 或 .xls)"]}

    # 保存上传的文件到临时目录
    with tempfile.NamedTemporaryFile(delete=False, suffix=os.path.splitext(file.filename)[1]) as tmp:
        content = await file.read()
        tmp.write(content)
        tmp_path = tmp.name

    try:
        # 调用导入函数
        emp_id = current_user.get('emp_id', '')
        success, skip, fail, errors = import_history_orders(tmp_path, emp_id)
        return {"success": success, "skip": skip, "fail": fail, "errors": errors}
    except Exception as e:
        return {"success": 0, "skip": 0, "fail": 0, "errors": [f"导入失败: {str(e)}"]}
    finally:
        # 删除临时文件
        try:
            os.unlink(tmp_path)
        except:
            pass

@app.get("/api/order_manager/export_all")
async def api_order_manager_export_all(current_user: dict = Depends(login_required)):
    """全量导出所有客户订单为 Excel (.xlsx)，20列字段与历史订单导入模板完全一致"""
    rows = get_all_managers_for_export()

    columns = [
        "日期", "交易编码", "报价编号", "客户订单号", "客户名称", "询价型号", "报价型号",
        "询价品牌", "报价品牌", "询价数量", "报价数量", "目标价(RMB)", "成本价(RMB)",
        "报价(RMB)", "报价(KRW)", "报价(USD)", "报价(JPY)", "批号", "交期", "备注"
    ]
    # 文本列（1-based）：日期(1)、交易编码(2)、报价编号(3)、客户订单号(4)、询价型号(6)、报价型号(7)、批号(18)、交期(19)
    text_col_indices = {1, 2, 3, 4, 6, 7, 18, 19}

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "历史订单导入模板"
    ws.append(columns)

    def _num_or_blank(val, digits=4, as_int=False):
        if val is None or val == "":
            return ""
        try:
            return int(val) if as_int else round(float(val), digits)
        except Exception:
            return ""

    for r in rows:
        remark_str = str(r.get("remark") or "").replace("\r\n", " ").replace("\n", " ").replace("\r", " ")
        row_values = [
            str(r.get("order_date") or ""),
            str(r.get("transaction_code") or ""),
            str(r.get("offer_id") or ""),
            str(r.get("customer_order_no") or ""),
            str(r.get("cli_name") or ""),
            str(r.get("inquiry_mpn") or ""),
            str(r.get("quoted_mpn") or ""),
            str(r.get("inquiry_brand") or ""),
            str(r.get("quoted_brand") or ""),
            _num_or_blank(r.get("inquiry_qty"), as_int=True),
            _num_or_blank(r.get("quoted_qty"), as_int=True),
            _num_or_blank(r.get("target_price_rmb"), digits=4),
            _num_or_blank(r.get("cost_price_rmb"), digits=4),
            _num_or_blank(r.get("offer_price_rmb"), digits=4),
            _num_or_blank(r.get("price_kwr"), digits=3),
            _num_or_blank(r.get("price_usd"), digits=3),
            _num_or_blank(r.get("price_jpy"), digits=3),
            str(r.get("date_code") or ""),
            str(r.get("delivery_date") or ""),
            remark_str,
        ]
        ws.append(row_values)
        cur_row = ws.max_row
        for col_idx in text_col_indices:
            ws.cell(row=cur_row, column=col_idx).number_format = "@"

    _style_export_worksheet(ws, [
        12, 30, 12, 18, 16, 22, 22, 14, 14, 10, 10, 12, 12,
        12, 12, 12, 12, 12, 14, 36
    ])

    output = io.BytesIO()
    wb.save(output)
    output.seek(0)

    filename = f"customer_orders_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename={filename}"}
    )


@app.get("/order_manager/{manager_id}", response_class=HTMLResponse)
async def order_manager_detail_page(request: Request, manager_id: str, current_user: dict = Depends(login_required)):
    manager = get_manager_by_id(manager_id)
    if not manager:
        return RedirectResponse(url="/order_manager?msg=订单不存在&success=0", status_code=303)
    offers = get_manager_offers(manager_id)
    attachments = get_attachments(manager_id)
    available_offers = get_available_offers_for_manager(cli_id=manager['cli_id'], manager_id=manager_id)
    # 获取可转采购的报价（排除已转的）
    from Sills.db_order_manager import get_manager_orders_for_purchase
    unpurchased_orders = get_manager_orders_for_purchase(manager_id)
    from Sills.db_cli import get_cli_list
    from Sills.db_vendor import get_vendor_list
    cli_list, _ = get_cli_list(page=1, page_size=1000)
    vendors, _ = get_vendor_list(page=1, page_size=1000)
    from Sills.db_order_manager import resolve_order_currency, currency_price_field
    order_currency = resolve_order_currency(manager.get("currency") or manager.get("transaction_currency") or "KRW")
    _pf = currency_price_field(order_currency)
    for _o in offers:
        _o["_native_total"] = round(float(_o.get(_pf) or 0) * int(_o.get("quoted_qty") or 1), 2)
    orders_total_native = round(sum(float(_o["_native_total"]) for _o in offers), 2)
    orders_total_rmb = round(sum(float(o.get("total_price") or 0) for o in offers), 2)
    try:
        _ledgers, _ = get_ledger_by_manager(manager_id)
        paid_currency = next((l.get("currency") for l in _ledgers if l.get("is_primary") == 1 and l.get("currency")), None) or (_ledgers[0].get("currency") if _ledgers else order_currency)
        _ct = {str(l.get("currency") or "") for l in _ledgers if l.get("currency")}
        if len(_ct) > 1:
            paid_currency = "多币种"
    except Exception:
        paid_currency = order_currency
    from Sills.base import get_exchange_rates as _get_fx
    from Sills.db_bank_ledger import convert_currency_to_rmb as _c2r
    _kv, _uv, _jv = _get_fx()
    _refund_to_rmb_rate = float(_c2r(1.0, order_currency, _kv, _uv, _jv) or 1.0)
    from Sills.db_order_manager import compute_quote_ledger_gaps, build_ledger_gap_tooltip
    ledger_gap_info = compute_quote_ledger_gaps(manager_ids=[manager_id]).get(manager_id)
    ledger_gap_tip = build_ledger_gap_tooltip(ledger_gap_info) if ledger_gap_info else ''
    return templates.TemplateResponse("order_manager_detail.html", {
        "request": request, "active_page": "order_manager", "current_user": current_user,
        "manager": manager, "orders": offers, "attachments": attachments,
        "available_orders": available_offers, "cli_list": cli_list, "vendors": vendors,
        "unpurchased_orders": unpurchased_orders, "orders_total_rmb": orders_total_rmb, "paid_currency": paid_currency,
        "order_currency": order_currency, "orders_total_native": orders_total_native,
        "refund_to_rmb_rate": _refund_to_rmb_rate, "ledger_gap_info": ledger_gap_info, "ledger_gap_tip": ledger_gap_tip
    })

@app.post("/api/order_manager/recalculate")
async def api_order_manager_recalculate(request: Request, current_user: dict = Depends(login_required)):
    """手动/编辑后重算客户订单汇总缓存并返回最新汇总数据。"""
    if current_user.get("rule") not in ("2", "3", "0"):
        return {"success": False, "message": "无修改权限"}
    try:
        data = await request.json()
    except Exception:
        data = {}
    manager_id = str(data.get("manager_id") or "").strip()
    if not manager_id:
        return {"success": False, "message": "缺少 manager_id"}
    from Sills.db_order_manager import (
        recalculate_manager_totals, resolve_order_currency, currency_price_field, compute_order_native_total,
    )
    recalculate_manager_totals(manager_id)
    mgr = get_manager_by_id(manager_id)
    offers = get_manager_offers(manager_id)
    if not mgr:
        return {"success": False, "message": "客户订单不存在"}
    cur = resolve_order_currency(mgr.get("transaction_currency") or "RMB")
    orders_total_native = compute_order_native_total(offers, cur)
    orders_total_rmb = round(sum(float(o.get("total_price") or 0) for o in offers), 2)
    return {
        "success": True,
        "message": "已按当前明细重新核算汇总",
        "order_currency": cur,
        "summary": {
            "orders_total_native": orders_total_native,
            "orders_total_rmb": orders_total_rmb,
            "total_cost_rmb": mgr.get("total_cost_rmb"),
            "profit_rmb": mgr.get("profit_rmb"),
            "total_price_kwr": mgr.get("total_price_kwr"),
            "total_price_usd": mgr.get("total_price_usd"),
            "total_qty": mgr.get("total_qty"),
        },
    }


@app.post("/api/order_manager/update_total_price")
async def api_order_manager_update_total_price(request: Request, current_user: dict = Depends(login_required)):
    """修改客户订单总报价（整单按比例分摊 或 单条明细总报价修改），支持 RMB/USD/KRW/JPY 原币口径。"""
    if current_user.get("rule") not in ("3", "0"):
        return {"success": False, "message": "无修改权限"}
    try:
        data = await request.json()
    except Exception:
        return {"success": False, "message": "请求参数格式错误"}
    from Sills.db_order_manager import update_order_native_total, update_single_offer_native_total
    new_total = data.get("new_total")
    currency = str(data.get("currency") or "").strip()
    offer_id = str(data.get("offer_id") or "").strip()
    manager_id = str(data.get("manager_id") or "").strip()
    if offer_id:
        ok, msg = update_single_offer_native_total(offer_id, new_total, currency or "RMB")
    elif manager_id:
        ok, msg = update_order_native_total(manager_id, new_total, currency)
    else:
        return {"success": False, "message": "缺少 manager_id 或 offer_id"}
    return {"success": ok, "message": msg}


@app.post("/api/order_manager/add")
async def api_order_manager_add(
    customer_order_no: str = Form(None), cli_id: str = Form(...), order_date: str = Form(None),
    currency: str = Form("KRW"),
    shipping_fee: float = Form(0), tracking_no: str = Form(""), query_link: str = Form(""),
    mail_id: str = Form(""), mail_notes: str = Form(""), remark: str = Form(""),
    current_user: dict = Depends(login_required)
):
    data = {
        "customer_order_no": customer_order_no, "cli_id": cli_id, "order_date": order_date,
        "currency": currency or "KRW",
        "shipping_fee": shipping_fee, "tracking_no": tracking_no, "query_link": query_link,
        "mail_id": mail_id, "mail_notes": mail_notes, "remark": remark
    }
    ok, msg = add_manager(data)
    import urllib.parse
    if ok and isinstance(msg, dict):
        return RedirectResponse(url=f"/order_manager/{msg['manager_id']}?msg=创建成功&success=1", status_code=303)
    return RedirectResponse(url=f"/order_manager?msg={urllib.parse.quote(str(msg))}&success={1 if ok else 0}", status_code=303)


@app.post("/api/order_manager/quick_create")
async def api_order_manager_quick_create(request: Request, current_user: dict = Depends(login_required)):
    """JSON 快捷创建客户订单（供报价转客户订单弹窗内直接新建使用）"""
    data = await request.json() if await request.body() else {}
    cli_id = str(data.get("cli_id") or "").strip()
    if not cli_id:
        return {"success": False, "message": "请选择客户"}
    ok, res = add_manager({
        "customer_order_no": str(data.get("customer_order_no") or "").strip(),
        "cli_id": cli_id,
        "order_date": str(data.get("order_date") or "").strip() or None,
        "currency": str(data.get("currency") or "KRW").strip(),
        "remark": str(data.get("remark") or "").strip(),
    })
    if ok and isinstance(res, dict):
        return {"success": True, "manager_id": res["manager_id"], "customer_order_no": res["customer_order_no"]}
    return {"success": False, "message": str(res)}


@app.post("/api/order_manager/pi_batch_parse")
async def api_order_manager_pi_batch_parse(
    files: list[UploadFile] = File(...),
    current_user: dict = Depends(login_required),
):
    """批量上传 PI (Excel / PDF) 解析预览"""
    from Sills.db_cli import get_cli_list
    from Sills.pi_batch_importer import parse_pi_file_bytes

    cli_list, _ = get_cli_list(page=1, page_size=1000)
    results = []
    for f in (files or [])[:30]:
        raw = await f.read()
        if not raw:
            continue
        results.append(parse_pi_file_bytes(raw, f.filename or "pi.xlsx", cli_list))
    return {
        "success": True,
        "results": results,
        "cli_list": [{"cli_id": c["cli_id"], "cli_name": c["cli_name"]} for c in cli_list],
    }


@app.get("/api/order_manager/check_order_no")
async def api_order_manager_check_order_no(
    order_no: str = "",
    current_user: dict = Depends(login_required),
):
    """实时检查客户订单号是否已存在"""
    from Sills.pi_batch_importer import check_order_no_exists
    clean = str(order_no or "").strip()
    return {"success": True, "order_no": clean, "exists": check_order_no_exists(clean)}


@app.post("/api/order_manager/pi_batch_commit")
async def api_order_manager_pi_batch_commit(
    request: Request,
    current_user: dict = Depends(login_required),
):
    """确认批量将解析好的 PI 创建为客户订单"""
    from Sills.pi_batch_importer import commit_pi_batch_orders

    data = await request.json() if await request.body() else {}
    entries = data.get("entries") or []
    emp_id = str(current_user.get("emp_id") or "000")
    return commit_pi_batch_orders(entries, emp_id=emp_id)

@app.post("/api/order_manager/update")
async def api_order_manager_update(manager_id: str = Form(...), field: str = Form(...), value: str = Form(...), current_user: dict = Depends(login_required)):
    if field in ['shipping_fee', 'customer_shipping_fee', 'paid_amount']:
        try: value = float(value)
        except: return {"success": False, "message": "必须是数字"}
    if field in ['is_paid', 'is_finished']:
        value = int(value)
    ok, msg = update_manager(manager_id, {field: value})
    return {"success": ok, "message": msg}

@app.post("/api/order_manager/delete")
async def api_order_manager_delete(manager_id: str = Form(...), cascade: str = Form(""), current_user: dict = Depends(login_required)):
    if current_user['rule'] != '3': return {"success": False, "message": "无权限"}
    ok, msg = delete_manager(manager_id, cascade=(cascade == "true" or cascade == "1"))
    return {"success": ok, "message": msg}

@app.post("/api/order_manager/batch_delete")
async def api_order_manager_batch_delete(request: Request, current_user: dict = Depends(login_required)):
    if current_user['rule'] != '3': return {"success": False, "message": "仅管理员可删除"}
    data = await request.json()
    ids = data.get("ids", [])
    cascade = data.get("cascade", False)
    ok, msg = batch_delete_managers(ids, cascade=cascade)
    return {"success": ok, "message": msg}

@app.post("/api/order_manager/batch_link_transactions")
async def api_order_manager_batch_link_transactions(request: Request, current_user: dict = Depends(login_required)):
    """批量补关联银行流水（根据交易编码）"""
    if current_user['rule'] not in ('2', '3'):
        return {"success": False, "message": "无权限执行此操作"}

    data = await request.json()
    manager_ids = data.get("manager_ids", [])

    if not manager_ids:
        return {"success": False, "message": "请先选择要补关联的订单"}

    from Sills.db_order_manager import batch_link_transactions
    result = batch_link_transactions(manager_ids, current_user.get('emp_id'))

    # 构建返回消息
    msg = f"成功关联 {result['linked_count']} 条"
    if result['skipped_count'] > 0:
        msg += f"，跳过 {result['skipped_count']} 条（无交易编码或已关联）"
    if result['failed_count'] > 0:
        msg += f"，失败 {result['failed_count']} 条"

    return {
        "success": result['linked_count'] > 0 or result['skipped_count'] > 0,
        "message": msg,
        "details": result['details'],
        "linked_count": result['linked_count'],
        "skipped_count": result['skipped_count'],
        "failed_count": result['failed_count']
    }

@app.get("/api/order_manager/template")
async def api_order_manager_template(current_user: dict = Depends(get_current_user)):
    """下载客户订单导入模板"""
    import io
    from fastapi.responses import StreamingResponse
    import openpyxl
    from openpyxl.styles import Font, Alignment

    # 创建 Excel 工作簿
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "客户订单导入模板"

    # 设置表头
    headers = ["日期", "客户名", "订单号", "备注"]
    for col, header in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col, value=header)
        cell.font = Font(bold=True)
        cell.alignment = Alignment(horizontal='center')

    # 设置示例数据（日期格式为文本，避免Excel自动转换）
    ws.cell(row=2, column=1, value="2026-01-01")
    ws.cell(row=2, column=2, value="示例客户")
    ws.cell(row=2, column=3, value="CO20260101001")
    ws.cell(row=2, column=4, value="示例备注")

    ws.cell(row=3, column=1, value="2026-01-01")
    ws.cell(row=3, column=2, value="示例客户")
    ws.cell(row=3, column=3, value="CO20260101002")
    ws.cell(row=3, column=4, value="示例备注")

    # 设置列宽
    ws.column_dimensions['A'].width = 15
    ws.column_dimensions['B'].width = 15
    ws.column_dimensions['C'].width = 20
    ws.column_dimensions['D'].width = 20

    # 保存到内存
    buffer = io.BytesIO()
    wb.save(buffer)
    buffer.seek(0)

    return StreamingResponse(
        buffer,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=customer_order_template.xlsx"}
    )

@app.post("/api/order_manager/batch_import")
async def api_order_manager_batch_import(batch_text: str = Form(None), csv_file: UploadFile = File(None), cli_id: str = Form(None), current_user: dict = Depends(login_required)):
    import openpyxl
    import io

    rows_data = []

    if batch_text:
        # 手动输入的文本，按CSV解析
        text = batch_text.strip()
        import csv
        f = io.StringIO(text)
        reader = csv.reader(f)
        rows_data = list(reader)
    elif csv_file:
        content = await csv_file.read()
        filename = csv_file.filename or ""

        # 判断是否为Excel文件
        if filename.lower().endswith('.xlsx'):
            try:
                wb = openpyxl.load_workbook(io.BytesIO(content))
                ws = wb.active
                # 将Excel行转换为列表
                for row in ws.iter_rows(values_only=True):
                    # 将None转换为空字符串，其他值转换为字符串
                    row_values = [str(cell) if cell is not None else "" for cell in row]
                    rows_data.append(row_values)
            except Exception as e:
                return RedirectResponse(url=f"/order_manager?msg=Excel解析失败: {str(e)}&success=0", status_code=303)
        else:
            # CSV文件解析
            try:
                text = content.decode('utf-8-sig').strip()
            except UnicodeDecodeError:
                text = content.decode('gbk', errors='replace').strip()
            import csv
            f = io.StringIO(text)
            reader = csv.reader(f)
            rows_data = list(reader)
    else:
        return RedirectResponse(url="/order_manager?msg=未提供导入内容&success=0", status_code=303)

    # 调用导入函数
    success_count, errors = batch_import_manager_from_rows(rows_data, cli_id)
    import urllib.parse
    err_msg = ""
    if errors: err_msg = "&msg=" + urllib.parse.quote(errors[0])
    return RedirectResponse(url=f"/order_manager?import_success={success_count}&errors={len(errors)}{err_msg}", status_code=303)

@app.post("/api/order_manager/add_order")
async def api_order_manager_add_order(manager_id: str = Form(...), offer_id: str = Form(...), current_user: dict = Depends(login_required)):
    ok, msg = add_offer_to_manager(manager_id, offer_id)
    return {"success": ok, "message": msg}

@app.post("/api/order_manager/remove_order")
async def api_order_manager_remove_order(manager_id: str = Form(...), offer_id: str = Form(...), current_user: dict = Depends(login_required)):
    ok, msg = remove_offer_from_manager(manager_id, offer_id)
    return {"success": ok, "message": msg}

@app.get("/api/order_manager/list")
async def api_order_manager_list_api(page: int = 1, page_size: int = 20, search: str = "", cli_id: str = "", current_user: dict = Depends(login_required)):
    results, total = get_manager_list(page=page, page_size=page_size, search_kw=search, cli_id=cli_id)
    return {"items": results, "total": total, "page": page, "page_size": page_size}

@app.get("/api/order_manager/{manager_id}/orders")
async def api_order_manager_get_orders(manager_id: str, current_user: dict = Depends(login_required)):
    offers = get_manager_offers(manager_id)
    return {"orders": offers}

@app.post("/api/order_manager/{manager_id}/attachment")
async def api_order_manager_upload_attachment(manager_id: str, file: UploadFile = File(...), file_type: str = Form("其他"), current_user: dict = Depends(login_required)):
    import os
    from werkzeug.utils import secure_filename

    manager = get_manager_by_id(manager_id)
    if not manager:
        return {"success": False, "message": "客户订单不存在"}

    # 创建存储目录
    base_path = os.environ.get('ATTACHMENT_PATH', 'E:/1_Business/Attachments')
    customer_order_no = manager['customer_order_no']
    dir_path = os.path.join(base_path, customer_order_no)
    os.makedirs(dir_path, exist_ok=True)

    # 保存文件
    filename = secure_filename(file.filename)
    file_path = os.path.join(dir_path, filename)
    content = await file.read()
    with open(file_path, 'wb') as f:
        f.write(content)

    # 记录到数据库
    ok, msg = add_attachment(manager_id, file_path, file_type, filename)
    return {"success": ok, "message": msg, "file_path": file_path}

@app.get("/api/order_manager/{manager_id}/attachments")
async def api_order_manager_get_attachments(manager_id: str, current_user: dict = Depends(login_required)):
    attachments = get_attachments(manager_id)
    return {"attachments": attachments}

@app.delete("/api/order_manager/attachment/{attachment_id}")
async def api_order_manager_delete_attachment(attachment_id: int, current_user: dict = Depends(login_required)):
    ok, msg = delete_attachment(attachment_id)
    return {"success": ok, "message": msg}

@app.get("/api/order_manager/by_cli/{cli_id}")
async def api_order_manager_by_cli(cli_id: str, current_user: dict = Depends(login_required)):
    """获取指定客户的客户订单列表（用于报价转订单）"""
    from Sills.db_order_manager import get_manager_list_by_cli
    managers = get_manager_list_by_cli(cli_id)
    return managers

@app.post("/api/order_manager/batch_convert_offers")
async def api_order_manager_batch_convert_offers(request: Request, current_user: dict = Depends(login_required)):
    """批量将报价转入客户订单"""
    from Sills.db_order_manager import batch_convert_offers_to_manager
    data = await request.json()
    offer_ids = data.get('offer_ids', [])
    manager_id = data.get('manager_id')

    if not manager_id:
        return {"success": False, "message": "请选择目标客户订单"}

    ok, msg = batch_convert_offers_to_manager(offer_ids, manager_id)
    return {"success": ok, "message": msg}

@app.post("/api/order_manager/batch_to_purchase")
async def api_order_manager_batch_to_purchase(request: Request, current_user: dict = Depends(login_required)):
    """将客户订单中选中的询价记录转采购（先创建销售订单，再创建采购单）"""
    from Sills.db_order_manager import get_all_manager_orders_for_purchase
    from Sills.db_buy import add_buy
    from Sills.db_order import add_order
    from Sills.base import get_db_connection

    data = await request.json()
    manager_ids = data.get('manager_ids', [])
    selected_offer_ids = data.get('offer_ids', [])  # 选中的报价ID列表

    if not manager_ids:
        return {"success": False, "message": "请选择客户订单"}

    offers = get_all_manager_orders_for_purchase(manager_ids)
    if not offers:
        return {"success": False, "message": "客户订单中没有可转采购的询价记录"}

    # 如果有选中的报价ID，只处理选中的
    if selected_offer_ids:
        offers = [o for o in offers if o['offer_id'] in selected_offer_ids]

    if not offers:
        return {"success": False, "message": "请选择要转采购的询价记录"}

    success_count = 0
    errors = []

    for offer in offers:
        try:
            offer_id = offer['offer_id']

            # 1. 检查是否已有销售订单
            with get_db_connection() as conn:
                existing_order = conn.execute(
                    "SELECT order_id FROM uni_order WHERE offer_id = ?",
                    (offer_id,)
                ).fetchone()

                if existing_order:
                    order_id = existing_order['order_id']
                else:
                    # 2. 创建销售订单
                    order_date = datetime.now().strftime("%Y-%m-%d")

                    # 生成递增的5位数销售订单编号
                    last_order = conn.execute("SELECT order_id FROM uni_order WHERE order_id LIKE 'd%' ORDER BY order_id DESC LIMIT 1").fetchone()
                    if last_order:
                        try:
                            last_num = int(last_order['order_id'][1:])
                            new_num = last_num + 1
                        except:
                            new_num = 1
                    else:
                        new_num = 1
                    order_id = f"d{new_num:05d}"

                    conn.execute("""
                        INSERT INTO uni_order (
                            order_id, order_no, order_date, cli_id, offer_id,
                            inquiry_mpn, inquiry_brand, price_rmb, price_kwr, price_usd,
                            cost_price_rmb, is_finished, is_paid, paid_amount, return_status,
                            remark, is_transferred
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """, (
                        order_id, order_id, order_date, offer['cli_id'], offer_id,
                        offer.get('inquiry_mpn'), '', offer.get('price_rmb', 0), 0, offer.get('price_usd', 0),
                        offer.get('cost_price_rmb', 0), 0, 0, 0.0, '正常',
                        '', '未转'
                    ))
                    conn.commit()

            # 3. 创建采购单（采购型号固定取询价型号 inquiry_mpn，不用报价型号）
            buy_data = {
                'order_id': order_id,
                'buy_mpn': str(offer.get('inquiry_mpn') or '').strip(),
                'buy_brand': offer.get('buy_brand', ''),
                'vendor_id': offer.get('vendor_id'),
                'buy_price_rmb': offer.get('cost_price_rmb', 0),
                'buy_qty': offer.get('quoted_qty', 1),
                'sales_price_rmb': offer.get('price_rmb', 0),
            }
            ok, msg = add_buy(buy_data)
            if ok:
                success_count += 1
            else:
                errors.append(f"{offer_id}: {msg}")
        except Exception as e:
            errors.append(f"{offer.get('offer_id', 'unknown')}: {str(e)}")

    if success_count == 0 and errors:
        return {"success": False, "message": errors[0]}

    return {"success": True, "message": f"成功转采购 {success_count} 条" + (f" (失败 {len(errors)} 条)" if errors else "")}


@app.post("/api/order_manager/generate_pi_ci_kr")
async def api_order_manager_generate_pi_ci_kr(request: Request, current_user: dict = Depends(login_required)):
    """批量生成PI-CI-KR文件"""
    from Sills.db_order_manager import get_manager_by_id, get_manager_offers
    from Sills.document_generator import generate_pi_from_offers
    from Sills.ci_generator import generate_ci_kr_from_offers

    data = await request.json()
    manager_ids = data.get('manager_ids', [])

    if not manager_ids:
        return {"success": False, "message": "请选择客户订单"}

    # 创建输出目录
    from datetime import datetime
    import os
    timestamp = datetime.now().strftime("%Y%m%d%H%M%S")
    output_dir = os.path.join(r"E:\1_Business\1_unicorn\3_合规\审计资料2026\3_data\客户订单", f"PI-CI-KR-{timestamp}")
    os.makedirs(output_dir, exist_ok=True)

    success_count = 0
    errors = []
    generated_files = []

    for manager_id in manager_ids:
        try:
            # 获取客户订单信息
            manager = get_manager_by_id(manager_id)
            if not manager:
                errors.append(f"{manager_id}: 客户订单不存在")
                continue

            customer_order_no = manager.get('customer_order_no', 'UNKNOWN')
            cli_name = manager.get('cli_name', 'Unknown')

            # 获取关联的询价记录
            offers = get_manager_offers(manager_id)
            if not offers:
                errors.append(f"{customer_order_no}: 没有关联的询价记录")
                continue

            offer_ids = [o['offer_id'] for o in offers]

            # 生成 PI（传入customer_order_no作为invoice_no，order_date作为invoice_date）
            order_date = manager.get('order_date', '')
            pi_success, pi_result = generate_pi_from_offers(offer_ids, output_base=output_dir, invoice_no=customer_order_no, invoice_date=order_date)
            if pi_success:
                # 重命名文件使用客户订单号
                old_path = pi_result.get('excel_path', '')
                if old_path and os.path.exists(old_path):
                    new_name = f"Proforma Invoice_{cli_name}_{customer_order_no}.xlsx"
                    new_path = os.path.join(output_dir, new_name)
                    os.rename(old_path, new_path)
                    generated_files.append(new_name)

                    # 重命名 PDF
                    old_pdf = pi_result.get('pdf_path', '')
                    if old_pdf and os.path.exists(old_pdf):
                        new_pdf_name = f"Proforma Invoice_{cli_name}_{customer_order_no}.pdf"
                        new_pdf_path = os.path.join(output_dir, new_pdf_name)
                        os.rename(old_pdf, new_pdf_path)
                        generated_files.append(new_pdf_name)
            else:
                errors.append(f"{customer_order_no} PI生成失败: {pi_result}")

            # 生成 CI（传入customer_order_no作为invoice_no，order_date作为invoice_date）
            order_date = manager.get('order_date', '')
            ci_success, ci_result = generate_ci_kr_from_offers(offer_ids, output_base=output_dir, invoice_no=customer_order_no, invoice_date=order_date)
            if ci_success:
                # 重命名文件使用客户订单号
                old_path = ci_result.get('excel_path', '')
                if old_path and os.path.exists(old_path):
                    new_name = f"COMMERCIAL INVOICE_{cli_name}_{customer_order_no}.xlsx"
                    new_path = os.path.join(output_dir, new_name)
                    os.rename(old_path, new_path)
                    generated_files.append(new_name)

                    # 重命名 PDF
                    old_pdf = ci_result.get('pdf_path', '')
                    if old_pdf and os.path.exists(old_pdf):
                        new_pdf_name = f"COMMERCIAL INVOICE_{cli_name}_{customer_order_no}.pdf"
                        new_pdf_path = os.path.join(output_dir, new_pdf_name)
                        os.rename(old_pdf, new_pdf_path)
                        generated_files.append(new_pdf_name)
            else:
                errors.append(f"{customer_order_no} CI生成失败: {ci_result}")

            success_count += 1

        except Exception as e:
            errors.append(f"{manager_id}: {str(e)}")

    return {
        "success": success_count > 0,
        "message": f"成功生成 {success_count} 个客户订单的PI-CI文件" + (f" (失败 {len(errors)} 条)" if errors else ""),
        "output_dir": output_dir,
        "generated_files": generated_files,
        "errors": errors
    }


@app.post("/api/order_manager/generate_pi_ci_us")
async def api_order_manager_generate_pi_ci_us(request: Request, current_user: dict = Depends(login_required)):
    """批量生成PI-CI-US文件"""
    from Sills.db_order_manager import get_manager_by_id, get_manager_offers
    from Sills.document_generator import generate_pi_us_from_offers, generate_ci_us_from_offers

    data = await request.json()
    manager_ids = data.get('manager_ids', [])

    if not manager_ids:
        return {"success": False, "message": "请选择客户订单"}

    # 创建输出目录
    from datetime import datetime
    import os
    timestamp = datetime.now().strftime("%Y%m%d%H%M%S")
    output_dir = os.path.join(r"E:\1_Business\1_unicorn\3_合规\审计资料2026\3_data\客户订单", f"PI-CI-US-{timestamp}")
    os.makedirs(output_dir, exist_ok=True)

    success_count = 0
    errors = []
    generated_files = []

    for manager_id in manager_ids:
        try:
            # 获取客户订单信息
            manager = get_manager_by_id(manager_id)
            if not manager:
                errors.append(f"{manager_id}: 客户订单不存在")
                continue

            customer_order_no = manager.get('customer_order_no', 'UNKNOWN')
            cli_name = manager.get('cli_name', 'Unknown')

            # 获取关联的询价记录
            offers = get_manager_offers(manager_id)
            if not offers:
                errors.append(f"{customer_order_no}: 没有关联的询价记录")
                continue

            offer_ids = [o['offer_id'] for o in offers]

            # 生成 PI-US（传入customer_order_no作为invoice_no）
            pi_success, pi_result = generate_pi_us_from_offers(offer_ids, output_base=output_dir, invoice_no=customer_order_no)
            if pi_success:
                # 重命名文件使用客户订单号
                old_path = pi_result.get('excel_path', '')
                if old_path and os.path.exists(old_path):
                    new_name = f"Proforma Invoice_{cli_name}_{customer_order_no}.xlsx"
                    new_path = os.path.join(output_dir, new_name)
                    os.rename(old_path, new_path)
                    generated_files.append(new_name)

                    # 重命名 PDF
                    old_pdf = pi_result.get('pdf_path', '')
                    if old_pdf and os.path.exists(old_pdf):
                        new_pdf_name = f"Proforma Invoice_{cli_name}_{customer_order_no}.pdf"
                        new_pdf_path = os.path.join(output_dir, new_pdf_name)
                        os.rename(old_pdf, new_pdf_path)
                        generated_files.append(new_pdf_name)
            else:
                errors.append(f"{customer_order_no} PI生成失败: {pi_result}")

            # 生成 CI-US（传入customer_order_no作为invoice_no）
            ci_success, ci_result = generate_ci_us_from_offers(offer_ids, output_base=output_dir, invoice_no=customer_order_no)
            if ci_success:
                # 重命名文件使用客户订单号
                old_path = ci_result.get('excel_path', '')
                if old_path and os.path.exists(old_path):
                    new_name = f"COMMERCIAL INVOICE_{cli_name}_{customer_order_no}.xlsx"
                    new_path = os.path.join(output_dir, new_name)
                    os.rename(old_path, new_path)
                    generated_files.append(new_name)

                    # 重命名 PDF
                    old_pdf = ci_result.get('pdf_path', '')
                    if old_pdf and os.path.exists(old_pdf):
                        new_pdf_name = f"COMMERCIAL INVOICE_{cli_name}_{customer_order_no}.pdf"
                        new_pdf_path = os.path.join(output_dir, new_pdf_name)
                        os.rename(old_pdf, new_pdf_path)
                        generated_files.append(new_pdf_name)
            else:
                errors.append(f"{customer_order_no} CI生成失败: {ci_result}")

            success_count += 1

        except Exception as e:
            errors.append(f"{manager_id}: {str(e)}")

    return {
        "success": success_count > 0,
        "message": f"成功生成 {success_count} 个客户订单的PI-CI文件" + (f" (失败 {len(errors)} 条)" if errors else ""),
        "output_dir": output_dir,
        "generated_files": generated_files,
        "errors": errors
    }


@app.post("/api/order_manager/generate_pi")
async def api_order_manager_generate_pi(request: Request, current_user: dict = Depends(login_required)):
    """批量生成PI文件：严格按客户订单交易币种（transaction_currency，与列表「币种」列一致）选择 KRW / USD / JPY 模板。"""
    from Sills.db_order_manager import get_manager_by_id, get_manager_offers
    from Sills.document_generator import generate_pi_from_offers, generate_pi_us_from_offers, generate_pi_jp_from_offers

    data = await request.json()
    manager_ids = data.get('manager_ids', [])

    if not manager_ids:
        return {"success": False, "message": "请选择客户订单"}

    # 创建输出目录
    from datetime import datetime
    import os
    timestamp = datetime.now().strftime("%Y%m%d%H%M%S")
    output_dir = os.path.join(r"E:\1_Business\1_unicorn\3_合规\审计资料2026\3_data\客户订单", f"PI-{timestamp}")
    os.makedirs(output_dir, exist_ok=True)

    success_count = 0
    errors = []
    generated_files = []

    for manager_id in manager_ids:
        try:
            manager = get_manager_by_id(manager_id)
            if not manager:
                errors.append(f"{manager_id}: 客户订单不存在")
                continue

            customer_order_no = manager.get('customer_order_no', 'UNKNOWN')
            cli_name = manager.get('cli_name', 'Unknown')

            offers = get_manager_offers(manager_id)
            if not offers:
                errors.append(f"{customer_order_no}: 没有关联的询价记录")
                continue

            offer_ids = [o['offer_id'] for o in offers]

            # 按订单交易币种（银行/流水币种）选模板，不能用 price_kwr>0 优先判断（因报价单普遍会换算出 KRW 价）
            from Sills.db_order_manager import resolve_doc_currency
            currency_type = resolve_doc_currency(manager)

            # 根据币种生成 PI（传入customer_order_no作为invoice_no，order_date作为invoice_date）
            order_date = manager.get('order_date', '')
            if currency_type == "KRW":
                pi_success, pi_result = generate_pi_from_offers(offer_ids, output_base=output_dir, invoice_no=customer_order_no, invoice_date=order_date)
            elif currency_type == "USD":
                pi_success, pi_result = generate_pi_us_from_offers(offer_ids, output_base=output_dir, invoice_no=customer_order_no, invoice_date=order_date)
            elif currency_type == "JPY":
                pi_success, pi_result = generate_pi_jp_from_offers(offer_ids, output_base=output_dir, invoice_no=customer_order_no, invoice_date=order_date)

            if pi_success:
                old_path = pi_result.get('excel_path', '')
                if old_path and os.path.exists(old_path):
                    # 文件名包含币种标识
                    new_name = f"Proforma Invoice_{cli_name}_{customer_order_no}_{currency_type}.xlsx"
                    new_path = os.path.join(output_dir, new_name)
                    os.rename(old_path, new_path)
                    generated_files.append(new_name)
                success_count += 1
            else:
                errors.append(f"{customer_order_no} PI生成失败: {pi_result}")

        except Exception as e:
            errors.append(f"{manager_id}: {str(e)}")

    cur_list = [f.rsplit('_', 1)[-1].replace('.xlsx', '') for f in generated_files]
    from collections import Counter
    cur_dist = dict(Counter(cur_list))
    cur_txt = "、".join(f"{k}:{v}" for k, v in cur_dist.items()) if cur_dist else ""
    return {
        "success": success_count > 0,
        "message": f"成功生成 {success_count} 个PI文件" + (f"（币种：{cur_txt}）" if cur_txt else "") + (f" (失败 {len(errors)} 条)" if errors else ""),
        "output_dir": output_dir,
        "generated_files": generated_files,
        "errors": errors
    }


@app.post("/api/order_manager/generate_ci")
async def api_order_manager_generate_ci(request: Request, current_user: dict = Depends(login_required)):
    """批量生成CI文件：严格按客户订单交易币种（transaction_currency，与列表「币种」列一致）选择 KRW / USD / JPY 模板。"""
    from Sills.db_order_manager import get_manager_by_id, get_manager_offers
    from Sills.ci_generator import generate_ci_kr_from_offers, generate_ci_jp_from_offers
    from Sills.document_generator import generate_ci_us_from_offers

    data = await request.json()
    manager_ids = data.get('manager_ids', [])

    if not manager_ids:
        return {"success": False, "message": "请选择客户订单"}

    # 创建输出目录
    from datetime import datetime
    import os
    timestamp = datetime.now().strftime("%Y%m%d%H%M%S")
    output_dir = os.path.join(r"E:\1_Business\1_unicorn\3_合规\审计资料2026\3_data\客户订单", f"CI-{timestamp}")
    os.makedirs(output_dir, exist_ok=True)

    success_count = 0
    errors = []
    generated_files = []

    for manager_id in manager_ids:
        try:
            manager = get_manager_by_id(manager_id)
            if not manager:
                errors.append(f"{manager_id}: 客户订单不存在")
                continue

            customer_order_no = manager.get('customer_order_no', 'UNKNOWN')
            cli_name = manager.get('cli_name', 'Unknown')

            offers = get_manager_offers(manager_id)
            if not offers:
                errors.append(f"{customer_order_no}: 没有关联的询价记录")
                continue

            offer_ids = [o['offer_id'] for o in offers]

            # 按订单交易币种（银行/流水币种）选模板，不能用 price_kwr>0 优先判断（因报价单普遍会换算出 KRW 价）
            from Sills.db_order_manager import resolve_doc_currency
            currency_type = resolve_doc_currency(manager)

            # 根据币种生成 CI（传入customer_order_no作为invoice_no，order_date作为invoice_date）
            order_date = manager.get('order_date', '')
            if currency_type == "KRW":
                ci_success, ci_result = generate_ci_kr_from_offers(offer_ids, output_base=output_dir, invoice_no=customer_order_no, invoice_date=order_date)
            elif currency_type == "USD":
                ci_success, ci_result = generate_ci_us_from_offers(offer_ids, output_base=output_dir, invoice_no=customer_order_no, invoice_date=order_date)
            elif currency_type == "JPY":
                ci_success, ci_result = generate_ci_jp_from_offers(offer_ids, output_base=output_dir, invoice_no=customer_order_no, invoice_date=order_date)

            if ci_success:
                old_path = ci_result.get('excel_path', '')
                if old_path and os.path.exists(old_path):
                    # 文件名包含币种标识
                    new_name = f"COMMERCIAL INVOICE_{cli_name}_{customer_order_no}_{currency_type}.xlsx"
                    new_path = os.path.join(output_dir, new_name)
                    os.rename(old_path, new_path)
                    generated_files.append(new_name)
                success_count += 1
            else:
                errors.append(f"{customer_order_no} CI生成失败: {ci_result}")

        except Exception as e:
            errors.append(f"{manager_id}: {str(e)}")

    cur_list = [f.rsplit('_', 1)[-1].replace('.xlsx', '') for f in generated_files]
    from collections import Counter
    cur_dist = dict(Counter(cur_list))
    cur_txt = "、".join(f"{k}:{v}" for k, v in cur_dist.items()) if cur_dist else ""
    return {
        "success": success_count > 0,
        "message": f"成功生成 {success_count} 个CI文件" + (f"（币种：{cur_txt}）" if cur_txt else "") + (f" (失败 {len(errors)} 条)" if errors else ""),
        "output_dir": output_dir,
        "generated_files": generated_files,
        "errors": errors
    }


@app.post("/api/order_manager/generate_contract")
async def api_order_manager_generate_contract(request: Request, current_user: dict = Depends(login_required)):
    """批量生成采购合同"""
    from Sills.contract_generator import generate_contract_batch

    data = await request.json()
    manager_ids = data.get('manager_ids', [])

    if not manager_ids:
        return {"success": False, "message": "请选择客户订单"}

    success_count, errors, generated_files, output_dir = generate_contract_batch(manager_ids)

    return {
        "success": success_count > 0,
        "message": f"成功生成 {success_count} 个合同文件" + (f" (失败 {len(errors)} 条)" if errors else ""),
        "output_dir": output_dir,
        "generated_files": generated_files,
        "errors": errors
    }


# ============ 采购管理 ============

@app.get("/buy", response_class=HTMLResponse)
async def buy_page(request: Request, current_user: dict = Depends(login_required), page: int = 1, page_size: int = 20, search: str = "", order_id: str = "", start_date: str = "", end_date: str = "", cli_id: str = "", is_shipped: str = "", vendor_id: str = ""):
    # 日期默认不选择，保持为空
    # is_shipped 为空表示"全部状态"，不做强制设置
    results, total = get_buy_list(page=page, page_size=page_size, search_kw=search, order_id=order_id, start_date=start_date, end_date=end_date, cli_id=cli_id, is_shipped=is_shipped, vendor_id=vendor_id)
    total_pages = (total + page_size - 1) // page_size
    with get_db_connection() as conn:
        vendors = conn.execute("SELECT vendor_id, vendor_name, address FROM uni_vendor ORDER BY vendor_name, vendor_id").fetchall()
        orders = conn.execute("SELECT order_id, order_no FROM uni_order").fetchall()
        clis = conn.execute("SELECT cli_id, cli_name FROM uni_cli ORDER BY cli_name").fetchall()
        vendor_addresses = {str(v['vendor_id']): (v['address'] or "") for v in vendors}
        v_counts = {str(dict(r)['vendor_id']): int(dict(r)['c']) for r in conn.execute("SELECT vendor_id, COUNT(*) AS c FROM uni_buy WHERE vendor_id IS NOT NULL GROUP BY vendor_id").fetchall()}
    v_linked = sorted([v for v in vendors if v_counts.get(str(v['vendor_id']), 0) > 0], key=lambda x: -v_counts.get(str(x['vendor_id']), 0))
    v_unlinked = [v for v in vendors if v_counts.get(str(v['vendor_id']), 0) == 0]
    filter_vendor_groups = [
        (f"已关联采购的供应商（{len(v_linked)}家）", [(v['vendor_id'], v['vendor_name'], v_counts.get(str(v['vendor_id']), 0)) for v in v_linked]),
        (f"当前0笔采购的供应商（{len(v_unlinked)}家，候选可能仍挂在「金」下）", [(v['vendor_id'], v['vendor_name'], 0) for v in v_unlinked]),
    ]
    from Sills.vendor_pinyin_data import get_name_pinyin
    vendor_select_options = []
    _py_all, _ini_all = get_name_pinyin('全部供应商')
    vendor_select_options.append({'vid': '', 'label': '全部供应商', 'vcnt': None, 'py': _py_all, 'initials': _ini_all})
    _py_none, _ini_none = get_name_pinyin('空白未填供应商')
    vendor_select_options.append({'vid': '__NONE__', 'label': '（空白/未填供应商编号）', 'vcnt': None, 'py': _py_none, 'initials': _ini_none})
    _sorted_vendors = sorted(vendors, key=lambda v: (len(v['vendor_name'] or ''), v['vendor_name'] or ''))
    for v in _sorted_vendors:
        vname = v['vendor_name'] or v['vendor_id']
        vid = str(v['vendor_id'])
        py, initials = get_name_pinyin(vname)
        vendor_select_options.append({'vid': vid, 'label': vname, 'vcnt': v_counts.get(vid, 0), 'py': py, 'initials': initials})
    return templates.TemplateResponse("buy.html", {
        "request": request, "active_page": "buy", "current_user": current_user,
        "items": results, "total": total, "page": page, "page_size": page_size,
        "total_pages": total_pages, "search": search, "order_id": order_id,
        "start_date": start_date, "end_date": end_date, "cli_id": cli_id,
        "vendor_list": vendors, "order_list": orders, "cli_list": clis,
        "is_shipped": is_shipped, "vendor_addresses": vendor_addresses,
        "filter_vendor_id": vendor_id, "filter_vendor_groups": filter_vendor_groups,
        "vendor_select_options": vendor_select_options
    })

@app.post("/buy/import")
async def buy_import_text(batch_text: str = Form(None), csv_file: UploadFile = File(None), current_user: dict = Depends(login_required)):
    if batch_text:
        text = batch_text
    elif csv_file:
        content = await csv_file.read()
        try:
            text = content.decode('utf-8-sig').strip()
        except UnicodeDecodeError:
            text = content.decode('gbk', errors='replace').strip()
    else:
        return RedirectResponse(url="/buy?import_success=0&errors=1&msg=未提供导入内容", status_code=303)
        
    success_count, errors = batch_import_buy(text)
    import urllib.parse
    err_msg = ""
    if errors: err_msg = "&msg=" + urllib.parse.quote(errors[0])
    return RedirectResponse(url=f"/buy?import_success={success_count}&errors={len(errors)}{err_msg}", status_code=303)

@app.post("/buy/add")
async def buy_add_route(
    order_id: str = Form(...), vendor_id: str = Form(...),
    buy_mpn: str = Form(...), buy_brand: str = Form(""),
    buy_price_rmb: float = Form(...), buy_qty: int = Form(...),
    sales_price_rmb: float = Form(0.0), remark: str = Form(""),
    current_user: dict = Depends(login_required)
):
    data = {
        "order_id": order_id, "vendor_id": vendor_id,
        "buy_mpn": buy_mpn, "buy_brand": buy_brand,
        "buy_price_rmb": buy_price_rmb, "buy_qty": buy_qty,
        "sales_price_rmb": sales_price_rmb, "remark": remark
    }
    ok, msg = add_buy(data)
    import urllib.parse
    msg_param = urllib.parse.quote(msg)
    success = 1 if ok else 0
    return RedirectResponse(url=f"/buy?msg={msg_param}&success={success}", status_code=303)

@app.post("/api/buy/update_node")
async def api_buy_update_node(buy_id: str = Form(...), field: str = Form(...), value: int = Form(...), current_user: dict = Depends(login_required)):
    from Sills.db_buy import update_buy_node
    ok, msg = update_buy_node(buy_id, field, value)
    return {"success": ok, "message": msg}

@app.post("/api/buy/update")
async def api_buy_update(buy_id: str = Form(...), field: str = Form(...), value: str = Form(...), current_user: dict = Depends(login_required)):
    if current_user['rule'] not in ['3', '0']:
        return {"success": False, "message": "无权限"}
    allowed_fields = ['order_id', 'vendor_id', 'buy_mpn', 'buy_brand', 'buy_price_rmb', 'buy_qty', 'sales_price_rmb', 'remark', 'price_kwr', 'price_usd']
    if field not in allowed_fields:
        return {"success": False, "message": f"非法字段: {field}"}
    from Sills.db_buy import update_buy
    success, msg = update_buy(buy_id, {field: value})
    return {"success": success, "message": msg}

@app.post("/api/buy/delete")
async def api_buy_delete(buy_id: str = Form(...), current_user: dict = Depends(login_required)):
    if current_user['rule'] != '3': return {"success": False, "message": "仅管理员可删除"}
    from Sills.db_buy import delete_buy
    ok, msg = delete_buy(buy_id)
    return {"success": ok, "message": msg}

@app.post("/api/buy/batch_mark_shipped")
async def api_buy_batch_mark_shipped(request: Request, current_user: dict = Depends(login_required)):
    if current_user['rule'] not in ('2', '3'):
        return {"success": False, "message": "无编辑权限"}
    data = await request.json()
    ids = data.get("ids", [])
    ok, msg = batch_mark_shipped(ids)
    return {"success": ok, "message": msg}


@app.post("/api/buy/batch_delete")
async def api_buy_batch_delete(request: Request, current_user: dict = Depends(login_required)):
    if current_user['rule'] != '3': return {"success": False, "message": "仅管理员可删除"}
    data = await request.json()
    ids = data.get("ids", [])
    ok, msg = batch_delete_buy(ids)
    return {"success": ok, "message": msg}

@app.post("/api/buy/export_csv")
async def buy_export_csv(request: Request, current_user: dict = Depends(login_required)):
    data = await request.json()
    ids = data.get("ids", [])
    if not ids: return {"success": False, "message": "未选择记录"}
    placeholders = ','.join(['?'] * len(ids))
    with get_db_connection() as conn:
        buys = conn.execute(f"""
            SELECT b.*, v.vendor_name, v.address as vendor_address, ord.order_no,
                   c.cli_id, c.cli_name, off.date_code, off.delivery_date
            FROM uni_buy b
            LEFT JOIN uni_vendor v ON b.vendor_id = v.vendor_id
            LEFT JOIN uni_order ord ON b.order_id = ord.order_id
            LEFT JOIN uni_cli c ON ord.cli_id = c.cli_id
            LEFT JOIN uni_offer off ON ord.offer_id = off.offer_id
            WHERE b.buy_id IN ({placeholders})
        """, ids).fetchall()

    krw_rate, usd_rate, _ = get_exchange_rates()

    import io, csv
    output = io.StringIO(); output.write('\ufeff')
    writer = csv.writer(output)
    # 与页面显示字段一致
    writer.writerow(['日期','采购编号','对应销售单','客户ID','客户名称','供应商','供应商地址','型号','品牌','批号(DC)','货期','采购单价(RMB)','销售报价(RMB)','采购单价(KWR)','采购单价(USD)','数量','总额(RMB)','货源确认','下单确认','入库确认','发货确认','备注'])

    for r in buys:
        d = dict(r)
        buy_price = float(d.get('buy_price_rmb') or 0)

        # KWR/USD 计算
        price_kwr = d.get('price_kwr')
        price_usd = d.get('price_usd')
        if not price_kwr or float(price_kwr or 0) == 0:
            if krw_rate > 10: price_kwr = round(buy_price * krw_rate, 1)
            else: price_kwr = round(buy_price / krw_rate, 1) if krw_rate else 0
        if not price_usd or float(price_usd or 0) == 0:
            price_usd = round(buy_price / usd_rate, 3) if usd_rate else 0

        writer.writerow([
            d.get('buy_date', ''),
            d.get('buy_id', ''),
            d.get('order_no') or '',
            d.get('cli_id') or '',
            d.get('cli_name') or '',
            d.get('vendor_name') or '',
            d.get('vendor_address') or '',
            d.get('buy_mpn') or '',
            d.get('buy_brand') or '',
            d.get('date_code') or '',
            d.get('delivery_date') or '',
            f"{buy_price:.2f}",
            f"{float(d.get('sales_price_rmb') or 0):.2f}",
            price_kwr,
            price_usd,
            d.get('buy_qty') or 0,
            d.get('total_amount') or 0,
            '是' if d.get('is_source_confirmed') == 1 else '否',
            '是' if d.get('is_ordered') == 1 else '否',
            '是' if d.get('is_instock') == 1 else '否',
            '是' if d.get('is_shipped') == 1 else '否',
            d.get('remark') or ''
        ])
    return {"success": True, "csv_content": output.getvalue()}


@app.post("/api/buy/export_excel")
async def buy_export_excel(request: Request, current_user: dict = Depends(login_required)):
    """导出选中采购记录为 Excel (.xlsx)"""
    import io
    import urllib.parse
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill
    from fastapi.responses import StreamingResponse

    data = await request.json()
    ids = data.get("ids", [])
    if not ids:
        return JSONResponse({"success": False, "message": "未选择记录"}, status_code=400)

    placeholders = ','.join(['?'] * len(ids))
    with get_db_connection() as conn:
        buys = conn.execute(f"""
            SELECT b.*, v.vendor_name, v.address as vendor_address, ord.order_no,
                   c.cli_id, c.cli_name, off.date_code, off.delivery_date
            FROM uni_buy b
            LEFT JOIN uni_vendor v ON b.vendor_id = v.vendor_id
            LEFT JOIN uni_order ord ON b.order_id = ord.order_id
            LEFT JOIN uni_cli c ON ord.cli_id = c.cli_id
            LEFT JOIN uni_offer off ON ord.offer_id = off.offer_id
            WHERE b.buy_id IN ({placeholders})
            ORDER BY b.buy_date DESC, b.buy_id DESC
        """, ids).fetchall()

    krw_rate, usd_rate, _ = get_exchange_rates()
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "采购记录"
    headers = ['日期','采购编号','对应销售单','客户ID','客户名称','供应商','供应商地址','型号','品牌','批号(DC)','货期','采购单价(RMB)','销售报价(RMB)','采购单价(KRW)','采购单价(USD)','数量','总额(RMB)','货源确认','下单确认','入库确认','发货确认','备注']
    ws.append(headers)
    head_fill = PatternFill(start_color="EEF2FF", end_color="EEF2FF", fill_type="solid")
    head_font = Font(bold=True, color="1E293B")
    for c_idx in range(1, len(headers) + 1):
        cell = ws.cell(1, c_idx)
        cell.fill = head_fill
        cell.font = head_font
        cell.alignment = Alignment(horizontal="center", vertical="center")

    for r in buys:
        d = dict(r)
        buy_price = float(d.get('buy_price_rmb') or 0)
        price_kwr = d.get('price_kwr')
        price_usd = d.get('price_usd')
        if not price_kwr or float(price_kwr or 0) == 0:
            price_kwr = round(buy_price * krw_rate, 1) if krw_rate > 10 else (round(buy_price / krw_rate, 1) if krw_rate else 0)
        if not price_usd or float(price_usd or 0) == 0:
            price_usd = round(buy_price / usd_rate, 3) if usd_rate else 0
        ws.append([
            d.get('buy_date', ''),
            d.get('buy_id', ''),
            d.get('order_no') or '',
            d.get('cli_id') or '',
            d.get('cli_name') or '',
            d.get('vendor_name') or '',
            d.get('vendor_address') or '',
            d.get('buy_mpn') or '',
            d.get('buy_brand') or '',
            d.get('date_code') or '',
            d.get('delivery_date') or '',
            round(buy_price, 4),
            round(float(d.get('sales_price_rmb') or 0), 4),
            float(price_kwr or 0),
            float(price_usd or 0),
            int(d.get('buy_qty') or 0),
            round(float(d.get('total_amount') or 0), 2),
            '是' if d.get('is_source_confirmed') == 1 else '否',
            '是' if d.get('is_ordered') == 1 else '否',
            '是' if d.get('is_instock') == 1 else '否',
            '是' if d.get('is_shipped') == 1 else '否',
            d.get('remark') or '',
        ])

    for col in ws.columns:
        col_letter = openpyxl.utils.get_column_letter(col[0].column)
        max_len = max((len(str(cell.value or "")) for cell in col), default=8)
        ws.column_dimensions[col_letter].width = min(max(max_len + 4, 10), 34)

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    fname = f"采购记录_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
    enc_fname = urllib.parse.quote(fname)
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{enc_fname}"},
    )
# --- New Workflow API endpoints ---

@app.post("/api/quote/batch_to_offer")
async def api_quote_batch_to_offer(data: dict, current_user: dict = Depends(login_required)):
    ids = data.get('ids', [])
    if not ids: return {"success": False, "message": "未选中记录"}
    try:
        ok, msg = batch_convert_from_quote(ids, current_user['emp_id'])
        return {"success": ok, "message": msg}
    except Exception as e:
        return {"success": False, "message": str(e)}

@app.post("/api/offer/batch_to_order")
async def api_offer_batch_to_order(data: dict, current_user: dict = Depends(login_required)):
    ids = data.get('ids', [])
    cli_id = data.get('cli_id')
    if not ids: return {"success": False, "message": "未选中记录"}
    try:
        ok, msg = batch_convert_from_offer(ids, cli_id)
        return {"success": ok, "message": msg}
    except Exception as e:
        return {"success": False, "message": str(e)}

@app.post("/api/order/batch_to_buy")
async def api_order_batch_to_buy(data: dict, current_user: dict = Depends(login_required)):
    ids = data.get('ids', [])
    if not ids: return {"success": False, "message": "未选中记录"}
    try:
        ok, msg = batch_convert_from_order(ids)
        return {"success": ok, "message": msg}
    except Exception as e:
        return {"success": False, "message": str(e)}

@app.post("/api/order/generate_pi")
async def api_order_generate_pi(request: Request, current_user: dict = Depends(login_required)):
    """生成PI文件"""
    from Sills.document_generator import generate_pi

    data = await request.json()
    order_ids = data.get("order_ids", [])
    if not order_ids:
        return {"success": False, "message": "未选择任何订单"}

    try:
        success, result = generate_pi(order_ids)

        if success:
            return {
                "success": True,
                "excel_path": result.get("excel_path", ""),
                "pdf_path": result.get("pdf_path", ""),
                "count": result.get("count", 0),
                "cli_name": result.get("cli_name", ""),
                "invoice_no": result.get("invoice_no", "")
            }
        else:
            return {"success": False, "message": f"生成失败: {result}"}
    except Exception as e:
        return {"success": False, "message": f"生成异常: {str(e)}"}


@app.post("/api/order/generate_pi_us")
async def api_order_generate_pi_us(request: Request, current_user: dict = Depends(login_required)):
    """生成PI-US文件（美元版）"""
    from Sills.document_generator import generate_pi_us

    data = await request.json()
    order_ids = data.get("order_ids", [])
    if not order_ids:
        return {"success": False, "message": "未选择任何订单"}

    try:
        success, result = generate_pi_us(order_ids)

        if success:
            return {
                "success": True,
                "excel_path": result.get("excel_path", ""),
                "count": result.get("count", 0),
                "cli_name": result.get("cli_name", ""),
                "invoice_no": result.get("invoice_no", "")
            }
        else:
            return {"success": False, "message": f"生成失败: {result}"}
    except Exception as e:
        return {"success": False, "message": f"生成异常: {str(e)}"}


@app.post("/api/order/generate_ci_kr")
async def api_order_generate_ci_kr(request: Request, current_user: dict = Depends(login_required)):
    """生成CI-KR文件"""
    from Sills.ci_generator import generate_ci_kr

    data = await request.json()
    order_ids = data.get("order_ids", [])
    if not order_ids:
        return {"success": False, "message": "未选择任何订单"}

    try:
        success, result = generate_ci_kr(order_ids)

        if success:
            return {
                "success": True,
                "excel_path": result.get("excel_path", ""),
                "pdf_path": result.get("pdf_path", ""),
                "count": result.get("count", 0),
                "cli_name": result.get("cli_name", ""),
                "invoice_no": result.get("invoice_no", "")
            }
        else:
            return {"success": False, "message": f"生成失败: {result}"}
    except Exception as e:
        return {"success": False, "message": f"生成异常: {str(e)}"}


@app.post("/api/order/generate_ci_us")
async def api_order_generate_ci_us(request: Request, current_user: dict = Depends(login_required)):
    """生成CI-US文件（美元版）"""
    from Sills.document_generator import generate_ci_us

    data = await request.json()
    order_ids = data.get("order_ids", [])
    if not order_ids:
        return {"success": False, "message": "未选择任何订单"}

    try:
        success, result = generate_ci_us(order_ids)

        if success:
            return {
                "success": True,
                "excel_path": result.get("excel_path", ""),
                "pdf_path": result.get("pdf_path", ""),
                "count": result.get("count", 0),
                "cli_name": result.get("cli_name", ""),
                "invoice_no": result.get("invoice_no", "")
            }
        else:
            return {"success": False, "message": f"生成失败: {result}"}
    except Exception as e:
        return {"success": False, "message": f"生成异常: {str(e)}"}


# ============================================================
# 基于报价的 PI/CI 生成 API
# ============================================================

@app.post("/api/offer/generate_pi")
async def api_offer_generate_pi(request: Request, current_user: dict = Depends(login_required)):
    """基于报价生成PI-KR文件"""
    from Sills.document_generator import generate_pi_from_offers

    data = await request.json()
    offer_ids = data.get("offer_ids", [])
    if not offer_ids:
        return {"success": False, "message": "未选择任何报价"}

    try:
        success, result = generate_pi_from_offers(offer_ids)

        if success:
            return {
                "success": True,
                "excel_path": result.get("excel_path", ""),
                "count": result.get("count", 0),
                "cli_name": result.get("cli_name", ""),
                "invoice_no": result.get("invoice_no", "")
            }
        else:
            return {"success": False, "message": f"生成失败: {result}"}
    except Exception as e:
        return {"success": False, "message": f"生成异常: {str(e)}"}


@app.post("/api/offer/generate_pi_us")
async def api_offer_generate_pi_us(request: Request, current_user: dict = Depends(login_required)):
    """基于报价生成PI-US文件（美元版）"""
    from Sills.document_generator import generate_pi_us_from_offers

    data = await request.json()
    offer_ids = data.get("offer_ids", [])
    if not offer_ids:
        return {"success": False, "message": "未选择任何报价"}

    try:
        success, result = generate_pi_us_from_offers(offer_ids)

        if success:
            return {
                "success": True,
                "excel_path": result.get("excel_path", ""),
                "count": result.get("count", 0),
                "cli_name": result.get("cli_name", ""),
                "invoice_no": result.get("invoice_no", "")
            }
        else:
            return {"success": False, "message": f"生成失败: {result}"}
    except Exception as e:
        return {"success": False, "message": f"生成异常: {str(e)}"}


@app.post("/api/offer/generate_ci_kr")
async def api_offer_generate_ci_kr(request: Request, current_user: dict = Depends(login_required)):
    """基于报价生成CI-KR文件"""
    from Sills.ci_generator import generate_ci_kr_from_offers

    data = await request.json()
    offer_ids = data.get("offer_ids", [])
    if not offer_ids:
        return {"success": False, "message": "未选择任何报价"}

    try:
        success, result = generate_ci_kr_from_offers(offer_ids)

        if success:
            return {
                "success": True,
                "excel_path": result.get("excel_path", ""),
                "pdf_path": result.get("pdf_path", ""),
                "count": result.get("count", 0),
                "cli_name": result.get("cli_name", ""),
                "invoice_no": result.get("invoice_no", "")
            }
        else:
            return {"success": False, "message": f"生成失败: {result}"}
    except Exception as e:
        return {"success": False, "message": f"生成异常: {str(e)}"}


@app.post("/api/offer/generate_ci_us")
async def api_offer_generate_ci_us(request: Request, current_user: dict = Depends(login_required)):
    """基于报价生成CI-US文件（美元版）"""
    from Sills.document_generator import generate_ci_us_from_offers

    data = await request.json()
    offer_ids = data.get("offer_ids", [])
    if not offer_ids:
        return {"success": False, "message": "未选择任何报价"}

    try:
        success, result = generate_ci_us_from_offers(offer_ids)

        if success:
            return {
                "success": True,
                "excel_path": result.get("excel_path", ""),
                "pdf_path": result.get("pdf_path", ""),
                "count": result.get("count", 0),
                "cli_name": result.get("cli_name", ""),
                "invoice_no": result.get("invoice_no", "")
            }
        else:
            return {"success": False, "message": f"生成失败: {result}"}
    except Exception as e:
        return {"success": False, "message": f"生成异常: {str(e)}"}


@app.get("/settings", response_class=HTMLResponse)
async def settings_page(request: Request, current_user: dict = Depends(login_required)):
    if current_user['rule'] != '3':
        return RedirectResponse(url="/", status_code=303)

    # Get backup path info - 根据系统选择路径
    is_windows = platform.system() == "Windows"
    backup_root = r"E:\WorkPlace\1_AIemployee\备份目录" if is_windows else "/home/kim/workspace/DbBackup"

    # 默认原始汇率（fallback），供设置页面展示
    # currency_code: 1=USD, 2=KRW, 3=JPY, 4=EUR
    default_rates = get_all_default_rates()

    return templates.TemplateResponse("settings.html", {
        "request": request,
        "active_page": "settings",
        "current_user": current_user,
        "backup_path": backup_root,
        "default_rates": default_rates
    })

@app.get("/api/settings/ai-agents/list")
async def api_ai_agents_list(provider: str = "", current_user: dict = Depends(login_required)):
    """获取 AI Agent / 模型多账号配置列表（Key 自动脱敏）"""
    if current_user['rule'] != '3':
        return {"success": False, "message": "仅管理员可查看 AI Agent 配置"}
    from Sills.ai_agent_config import list_ai_agents
    return {"success": True, **list_ai_agents(provider=provider)}


@app.post("/api/settings/ai-agents/save")
async def api_ai_agents_save(request: Request, current_user: dict = Depends(login_required)):
    """新增或编辑 AI Agent 账号配置"""
    if current_user['rule'] != '3':
        return {"success": False, "message": "仅管理员可修改 AI Agent 配置"}
    from Sills.ai_agent_config import save_ai_agent
    data = await request.json()
    ok, msg, acc = save_ai_agent(data)
    return {"success": ok, "message": msg, "account": acc}


@app.post("/api/settings/ai-agents/activate")
async def api_ai_agents_activate(request: Request, current_user: dict = Depends(login_required)):
    """设为当前默认主力账号"""
    if current_user['rule'] != '3':
        return {"success": False, "message": "仅管理员可修改 AI Agent 配置"}
    from Sills.ai_agent_config import activate_ai_agent
    data = await request.json()
    ok, msg = activate_ai_agent(data.get("id", ""))
    return {"success": ok, "message": msg}


@app.post("/api/settings/ai-agents/toggle")
async def api_ai_agents_toggle(request: Request, current_user: dict = Depends(login_required)):
    """启用或停用指定 AI Agent 账号"""
    if current_user['rule'] != '3':
        return {"success": False, "message": "仅管理员可修改 AI Agent 配置"}
    from Sills.ai_agent_config import toggle_ai_agent
    data = await request.json()
    ok, msg = toggle_ai_agent(data.get("id", ""), bool(data.get("enabled", True)))
    return {"success": ok, "message": msg}


@app.post("/api/settings/ai-agents/delete")
async def api_ai_agents_delete(request: Request, current_user: dict = Depends(login_required)):
    """删除指定 AI Agent 账号配置"""
    if current_user['rule'] != '3':
        return {"success": False, "message": "仅管理员可修改 AI Agent 配置"}
    from Sills.ai_agent_config import delete_ai_agent
    data = await request.json()
    ok, msg = delete_ai_agent(data.get("id", ""))
    return {"success": ok, "message": msg}


@app.post("/api/settings/ai-agents/test")
async def api_ai_agents_test(request: Request, current_user: dict = Depends(login_required)):
    """测试指定 AI Agent 账号连通性与可用性"""
    if current_user['rule'] != '3':
        return {"success": False, "message": "仅管理员可测试 AI Agent 配置"}
    from Sills.ai_agent_config import test_ai_agent
    data = await request.json()
    ok, msg, meta = test_ai_agent(data.get("id", ""))
    return {"success": ok, "message": msg, "meta": meta}


@app.post("/api/settings/ai-agents/models")
async def api_ai_agents_models(request: Request, current_user: dict = Depends(login_required)):
    """动态获取指定 AI 提供商的全部可用模型列表"""
    if current_user['rule'] != '3':
        return {"success": False, "message": "仅管理员可获取模型列表", "models": []}
    from Sills.ai_agent_config import fetch_provider_models
    data = await request.json()
    ok, msg, models, source = fetch_provider_models(
        provider=data.get("provider", "agy"),
        base_url=data.get("base_url", ""),
        api_key=data.get("api_key", ""),
        account_id=data.get("id", ""),
    )
    return {"success": ok, "message": msg, "models": models, "source": source}


@app.post("/api/settings/default-rates")
async def api_save_default_rates(request: Request, current_user: dict = Depends(login_required)):
    """保存默认原始汇率（fallback）。仅管理员。
    前端 POST JSON: {rates: {"1": 7.0, "2": 180.0, "3": 20.0, "4": 7.8}}
    currency_code: 1=USD, 2=KRW, 3=JPY, 4=EUR
    """
    if current_user['rule'] != '3':
        return {"success": False, "message": "仅管理员可修改默认汇率"}

    try:
        data = await request.json()
    except Exception:
        return {"success": False, "message": "请求体不是合法 JSON"}

    rates = data.get("rates") if isinstance(data, dict) else None
    if not isinstance(rates, dict) or not rates:
        return {"success": False, "message": "缺少 rates 参数或为空"}

    # 校验每个币种的值
    allowed = {"1", "2", "3", "4"}
    cleaned = {}
    for k, v in rates.items():
        if str(k) not in allowed:
            continue
        try:
            cleaned[str(k)] = float(v)
        except (TypeError, ValueError):
            return {"success": False, "message": f"币种 {k} 的汇率值非法: {v}"}

    if not cleaned:
        return {"success": False, "message": "没有有效的币种汇率"}

    success, msg = set_default_rates(cleaned)
    return {"success": success, "message": msg, "default_rates": get_all_default_rates()}


@app.post("/api/backup")
async def api_backup(current_user: dict = Depends(login_required)):
    if current_user['rule'] != '3':
        return {"success": False, "message": "仅管理员可执行备份"}

    try:
        count, backup_dir = do_backup()
        return {"success": True, "message": f"备份成功！已备份 {count} 个数据库文件和 static 目录到 {backup_dir}"}
    except Exception as e:
        return {"success": False, "message": f"备份失败: {str(e)}"}

@app.get("/api/backup/list")
async def api_backup_list(current_user: dict = Depends(login_required)):
    """获取备份目录列表"""
    if current_user['rule'] != '3':
        return {"success": False, "message": "仅管理员可执行"}

    try:
        backup_root = get_backup_root()
        if not os.path.exists(backup_root):
            return {"success": True, "backups": []}

        backups = []
        for item in os.listdir(backup_root):
            try:
                item_path = os.path.join(backup_root, item)
                if os.path.isdir(item_path) and item.startswith("backup_"):
                    # 获取目录修改时间
                    mtime = os.path.getmtime(item_path)
                    mtime_str = datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M:%S")
                    # 获取目录大小
                    total_size = 0
                    for f in os.listdir(item_path):
                        fpath = os.path.join(item_path, f)
                        if os.path.isfile(fpath):
                            total_size += os.path.getsize(fpath)
                    backups.append({
                        "name": item,
                        "path": item_path,
                        "mtime": mtime_str,
                        "size": f"{total_size / 1024:.1f} KB"
                    })
            except Exception as e:
                print(f"处理备份目录 {item} 时出错: {str(e)}")
                continue

        # 按修改时间降序排序
        backups.sort(key=lambda x: x['mtime'], reverse=True)
        return {"success": True, "backups": backups}
    except Exception as e:
        import traceback
        traceback.print_exc()
        return {"success": False, "message": f"获取备份列表失败: {str(e)}"}

@app.post("/api/backup/restore")
async def api_backup_restore(backup_path: str = Form(...), current_user: dict = Depends(login_required)):
    """从备份目录恢复数据库 - 支持 SQLite 和 PostgreSQL"""
    import subprocess

    if current_user['rule'] != '3':
        return {"success": False, "message": "仅管理员可执行恢复"}

    try:
        if not os.path.exists(backup_path):
            return {"success": False, "message": f"备份目录不存在: {backup_path}"}

        project_root = os.path.dirname(os.path.abspath(__file__))
        restored_count = 0

        # 关闭所有数据库连接
        from Sills.base import clear_cache, close_all_connections
        close_all_connections()
        clear_cache()

        # 根据数据库类型选择恢复方式
        if is_postgresql():
            # PostgreSQL 恢复：使用 psql 执行 SQL 文件
            sql_file = os.path.join(backup_path, "uni_platform.sql")
            if not os.path.exists(sql_file):
                return {"success": False, "message": "备份目录中没有找到 uni_platform.sql 文件"}

            pg_config = get_pg_config()

            # 构建 psql 命令
            cmd = [
                "psql",
                "-h", pg_config['host'],
                "-p", str(pg_config['port']),
                "-U", pg_config['user'],
                "-d", pg_config['database'],
                "-f", sql_file
            ]

            # 设置环境变量传递密码
            env = os.environ.copy()
            env["PGPASSWORD"] = pg_config['password']

            try:
                result = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=600)
                if result.returncode == 0:
                    restored_count = 1
                    print(f"[恢复] PostgreSQL 恢复成功")
                else:
                    # psql 可能返回错误但部分成功，检查是否有输出
                    if "ERROR" in result.stderr:
                        return {"success": False, "message": f"psql 执行出错: {result.stderr[:500]}"}
                    restored_count = 1  # 警告但视为成功
            except FileNotFoundError:
                return {"success": False, "message": "psql 命令未找到，请确保 PostgreSQL 客户端已安装并添加到 PATH"}
        else:
            # SQLite 恢复：复制文件
            for db_file in os.listdir(backup_path):
                if db_file.endswith(".db"):
                    src = os.path.join(backup_path, db_file)
                    dst = os.path.join(project_root, db_file)
                    # 删除目标文件（包括 WAL 和 SHM 文件）
                    if os.path.exists(dst):
                        os.remove(dst)
                    wal_file = dst + "-wal"
                    shm_file = dst + "-shm"
                    if os.path.exists(wal_file):
                        os.remove(wal_file)
                    if os.path.exists(shm_file):
                        os.remove(shm_file)
                    # 复制备份文件
                    shutil.copy2(src, dst)
                    restored_count += 1

        if restored_count == 0:
            return {"success": False, "message": "备份目录中没有找到数据库文件"}

        # 再次清除缓存
        clear_cache()

        db_type = "PostgreSQL" if is_postgresql() else "SQLite"
        return {"success": True, "message": f"恢复成功！已恢复 {db_type} 数据库（请刷新页面）"}
    except Exception as e:
        return {"success": False, "message": f"恢复失败: {str(e)}"}


@app.post("/api/backup/delete")
async def api_backup_delete(backup_path: str = Form(...), current_user: dict = Depends(login_required)):
    """删除备份目录"""
    if current_user['rule'] != '3':
        return {"success": False, "message": "仅管理员可执行删除"}

    try:
        # 安全检查：确保路径在备份目录内
        backup_root = get_backup_root()
        if not os.path.exists(backup_path):
            return {"success": False, "message": "备份目录不存在"}

        # 确保是备份目录
        if not backup_path.startswith(backup_root):
            return {"success": False, "message": "非法路径"}

        if not os.path.basename(backup_path).startswith("backup_"):
            return {"success": False, "message": "不是有效的备份目录"}

        # 删除目录
        shutil.rmtree(backup_path)
        return {"success": True, "message": f"已删除备份: {os.path.basename(backup_path)}"}
    except Exception as e:
        return {"success": False, "message": f"删除失败: {str(e)}"}


# ==================== SmartMail 邮件模块路由 ====================

@app.get("/mail", response_class=HTMLResponse)
async def mail_page(request: Request, current_user: dict = Depends(login_required)):
    """邮件中心页面"""
    from Sills.db_mail import get_mail_config
    mail_config = get_mail_config()
    current_email = mail_config.get('username', '') if mail_config else ''
    return templates.TemplateResponse("mail.html", {
        "request": request,
        "active_page": "mail",
        "current_user": current_user,
        "current_email": current_email
    })


@app.get("/email_task", response_class=HTMLResponse)
async def email_task_page(request: Request, current_user: dict = Depends(login_required)):
    """开发信任务页面"""
    return templates.TemplateResponse("email_task.html", {
        "request": request,
        "active_page": "email_task",
        "current_user": current_user
    })


@app.get("/api/mail/list")
def api_mail_list(
    folder: str = "inbox",
    page: int = 1,
    page_size: int = 20,
    search: str = None,
    cli_id: str = None,
    include_content: bool = False,
    current_user: dict = Depends(login_required)
):
    """获取邮件列表（用户隔离，支持按客户筛选与可选正文搜索；线程池并发执行不阻塞主事件循环）"""
    # 限制每页数量在1-1000之间
    page_size = max(1, min(1000, page_size))
    is_sent = 1 if folder == "sent" else 0
    # 获取当前邮件账户ID
    config = get_mail_config()
    account_id = config.get('account_id') if config else None
    result = get_mail_list(
        page=page,
        limit=page_size,
        is_sent=is_sent,
        search=search,
        account_id=account_id,
        cli_id=(cli_id or "").strip() or None if is_sent == 0 else None,
        include_content=include_content,
    )
    return result


@app.get("/api/mail/folder-counts")
def api_mail_folder_counts(current_user: dict = Depends(login_required)):
    """一次查询返回回收站、草稿箱、黑名单、垃圾邮件数量（取代 4 次分页接口请求）。"""
    from Sills.db_mail_core import get_mail_folder_counts
    account = get_mail_config()
    account_id = account.get('id') if account else None
    counts = get_mail_folder_counts(account_id=account_id)
    return {"success": True, **counts}


@app.get("/api/mail/customers")
def api_mail_customers(current_user: dict = Depends(login_required)):
    """获取收件箱客户筛选下拉选项（配置了 send_mail 的客户名称列表）"""
    from Sills.db_mail import get_mail_filter_customers
    return {"success": True, "items": get_mail_filter_customers()}


@app.get("/api/mail/suggest-addresses")
async def api_mail_suggest_addresses(
    q: str = "",
    limit: int = 8,
    current_user: dict = Depends(login_required),
):
    """收件人/抄送纯邮箱联想（基于 uni_mail 历史往来 + uni_contact 联系人表）"""
    from Sills.db_mail_core import suggest_mail_addresses
    return {"success": True, "items": suggest_mail_addresses(q=q, limit=limit)}


@app.post("/api/mail/send")
async def api_mail_send(
    request: Request,
    current_user: dict = Depends(login_required)
):
    """发送邮件（严格所见即所得：前端编辑框已按需包含签名，后端不再强行二次追加签名）"""
    data = await request.json()
    to = data.get('to', '')
    subject = data.get('subject', '')
    body = data.get('body', '')
    html_body = data.get('html_body', '')
    cc = data.get('cc', '')
    raw_draft_id = data.get('draft_id')

    if not to or not subject:
        return {"success": False, "message": "收件人和主题不能为空"}

    result = send_email_now(to=to, subject=subject, body=body, html_body=html_body, cc=cc)

    if result["success"]:
        return {"success": True, "message": "邮件发送成功", "message_id": result.get("message_id")}
    else:
        # 发送失败：若已有草稿 ID 则更新复用原草稿，否则新建草稿
        from Sills.db_mail import save_draft, update_draft
        account = get_mail_config()
        account_id = account.get('id') if account else None

        draft_data = {
            'subject': subject,
            'to_addr': to,
            'cc_addr': cc,
            'content': body,
            'html_content': html_body,
            'account_id': account_id
        }
        draft_id = None
        if raw_draft_id not in (None, '', 'null', 'undefined'):
            try:
                existing_id = int(raw_draft_id)
                if update_draft(existing_id, draft_data):
                    draft_id = existing_id
            except Exception:
                draft_id = None
        if not draft_id:
            draft_id = save_draft(draft_data)

        return {
            "success": False,
            "message": f"发送失败: {result.get('error', '未知错误')}",
            "draft_saved": True,
            "draft_id": draft_id
        }


@app.post("/api/mail/send-with-attachments")
async def api_mail_send_with_attachments(
    request: Request,
    current_user: dict = Depends(login_required)
):
    """发送带附件的邮件（严格所见即所得：前端编辑框已按需包含签名，后端不再强行二次追加签名）"""
    import tempfile
    import os

    form = await request.form(max_part_size=50 * 1024 * 1024)
    to = form.get('to', '')
    subject = form.get('subject', '')
    body = form.get('body', '')
    html_body = form.get('html_body', '')
    cc = form.get('cc', '')
    raw_draft_id = form.get('draft_id')

    if not to or not subject:
        return {"success": False, "message": "收件人和主题不能为空"}

    # 获取所有附件（使用getlist获取多个同名字段）
    attachments = []
    attachment_files = form.getlist('attachments')
    for value in attachment_files:
        if hasattr(value, 'filename') and value.filename:
            # 保存到临时文件
            content = await value.read()
            if content:
                temp_dir = tempfile.gettempdir()
                temp_path = os.path.join(temp_dir, value.filename)
                with open(temp_path, 'wb') as f:
                    f.write(content)
                attachments.append({
                    'path': temp_path,
                    'filename': value.filename,
                    'content_type': value.content_type or 'application/octet-stream'
                })

    from Sills.mail_service import send_email_with_attachments
    result = send_email_with_attachments(
        to=to, subject=subject, body=body,
        html_body=html_body, cc=cc, attachments=attachments
    )

    if result["success"]:
        # 发送成功后再清理临时文件
        for att in attachments:
            try:
                os.remove(att['path'])
            except Exception:
                pass
        return {"success": True, "message": "邮件发送成功", "message_id": result.get("message_id")}
    else:
        # 发送失败：若已有草稿 ID 则更新复用原草稿并覆盖附件，否则新建草稿
        from Sills.db_mail import save_draft, update_draft
        account = get_mail_config()
        account_id = account.get('id') if account else None

        draft_data = {
            'subject': subject,
            'to_addr': to,
            'cc_addr': cc,
            'content': body,
            'html_content': html_body,
            'account_id': account_id
        }
        draft_id = None
        if raw_draft_id not in (None, '', 'null', 'undefined'):
            try:
                existing_id = int(raw_draft_id)
                if update_draft(existing_id, draft_data):
                    draft_id = existing_id
            except Exception:
                draft_id = None
        if not draft_id:
            draft_id = save_draft(draft_data)

        _delete_draft_attachments(draft_id)
        saved_atts = _save_draft_attachments(draft_id, attachments)

        # 持久化完成后再清理临时文件
        for att in attachments:
            try:
                os.remove(att['path'])
            except Exception:
                pass

        return {
            "success": False,
            "message": f"发送失败: {result.get('error', '未知错误')}",
            "draft_saved": True,
            "draft_id": draft_id,
            "attachments": saved_atts
        }


@app.post("/api/mail/sync")
async def api_mail_sync(current_user: dict = Depends(login_required)):
    """同步邮件（后台异步）"""
    if is_sync_locked():
        return {"success": False, "message": "同步任务正在进行中，请稍后"}

    result = sync_inbox_async()
    return {"success": True, "message": "同步任务已启动"}


@app.post("/api/mail/refresh")
async def api_mail_refresh(current_user: dict = Depends(login_required)):
    """刷新邮件：只同步上次同步之后的新邮件"""
    from Sills.mail_service import refresh_emails_async
    if is_sync_locked():
        return {"success": False, "message": "同步任务正在进行中，请稍后"}

    refresh_emails_async()
    return {"success": True, "message": "刷新任务已启动"}


@app.post("/api/mail/sync-new")
async def api_mail_sync_new(current_user: dict = Depends(login_required)):
    """增量同步：只获取新邮件"""
    from Sills.mail_service import sync_new_emails_async
    if is_sync_locked():
        return {"success": False, "message": "同步任务正在进行中，请稍后"}

    result = sync_new_emails_async()
    return {"success": True, "message": "增量同步任务已启动"}


@app.get("/api/mail/sync/status")
def api_mail_sync_status(current_user: dict = Depends(login_required)):
    """获取同步状态和进度（线程池执行，不阻塞主事件循环）"""
    from Sills.db_mail_sync import get_last_refresh_at
    progress = get_sync_progress()
    account = get_mail_config()
    account_id = account.get('account_id') if account else None
    last_dt = get_last_refresh_at(account_id)
    return {
        "success": True,
        "last_refresh_at": last_dt.isoformat() if last_dt else None,
        **progress
    }


@app.post("/api/mail/sync/cancel")
async def api_mail_sync_cancel(current_user: dict = Depends(login_required)):
    """取消同步：发送取消信号 + 强制释放锁（处理后台线程已死的情况）"""
    from Sills.mail_service import request_cancel_sync
    from Sills.db_mail import release_sync_lock
    request_cancel_sync()
    release_sync_lock()
    return {"success": True, "message": "同步已取消"}


@app.get("/api/mail/config")
async def api_mail_config_get(current_user: dict = Depends(login_required)):
    """获取邮件配置"""
    config = get_mail_config()
    if config:
        # 隐藏密码
        config["password"] = "******" if config.get("password") else ""
    return {
        "success": True,
        "config": config
    }


@app.get("/api/mail/settings")
async def api_mail_settings_get(current_user: dict = Depends(login_required)):
    """获取邮件设置（合并多个设置项）"""
    from Sills.db_mail import get_signature, get_sync_days, get_sync_deleted_setting, get_undo_send_seconds
    sync_interval = get_sync_interval()
    undo_seconds = get_undo_send_seconds()
    sync_range = get_sync_days()
    sync_deleted = get_sync_deleted_setting()
    signature = get_signature()

    return {
        "success": True,
        "settings": {
            "syncInterval": sync_interval,
            "undoSendSeconds": undo_seconds,
            "syncRange": sync_range,
            "syncDeleted": sync_deleted,
            "signature": signature,
            "geminiKey": ""
        }
    }


@app.post("/api/mail/settings")
async def api_mail_settings_post(request: Request, current_user: dict = Depends(login_required)):
    """更新邮件设置"""
    data = await request.json()

    if 'syncInterval' in data:
        set_sync_interval(data['syncInterval'])
    if 'undoSendSeconds' in data:
        set_undo_send_seconds(data['undoSendSeconds'])
    if 'syncRange' in data:
        set_sync_range(data['syncRange'])
    if 'syncDeleted' in data:
        set_sync_deleted(data['syncDeleted'])
    if 'signature' in data:
        from Sills.db_mail import set_signature
        set_signature(data['signature'])
    if 'geminiKey' in data:
        # Gemini API key 设置需要单独处理
        pass

    return {"success": True, "message": "设置已保存"}


@app.post("/api/mail/config/batch")
async def api_mail_config_batch(
    request: Request,
    current_user: dict = Depends(login_required)
):
    """设置分批同步配置"""
    from Sills.db_mail import update_mail_account, get_mail_config
    try:
        data = await request.json()
        batch_size = data.get('batch_size', 100)
        pause_seconds = data.get('pause_seconds', 1.0)

        # 获取当前账户
        config = get_mail_config()
        if not config:
            return {"success": False, "message": "未找到邮件账户"}

        account_id = config.get('account_id')

        # 更新配置
        update_mail_account(account_id, {
            'sync_batch_size': batch_size,
            'sync_pause_seconds': pause_seconds
        })

        return {"success": True, "message": f"分批配置已保存"}
    except Exception as e:
        return {"success": False, "message": f"设置失败: {str(e)}"}


@app.post("/api/mail/config")
async def api_mail_config_update(
    request: Request,
    current_user: dict = Depends(login_required)
):
    """更新邮件配置（含连接验证）"""
    from pydantic import BaseModel
    from Sills.mail_service import IMAPClient

    class MailConfigRequest(BaseModel):
        imap_server: str = ""
        imap_port: int = 993
        smtp_server: str = ""
        smtp_port: int = 587
        username: str = ""
        password: str = ""
        use_tls: int = 1
        sync_interval: int = 5

    try:
        data = await request.json()
        config_data = MailConfigRequest(**data)
    except Exception as e:
        return {"success": False, "message": f"请求数据格式错误: {str(e)}"}

    # 验证必填字段
    if not config_data.imap_server or not config_data.smtp_server or not config_data.username:
        return {"success": False, "message": "服务器地址和用户名不能为空"}

    # 验证IMAP连接（如果提供了密码）
    if config_data.password and config_data.password != "******":
        test_config = {
            'imap_server': config_data.imap_server,
            'imap_port': config_data.imap_port,
            'username': config_data.username,
            'password': config_data.password,
            'use_tls': config_data.use_tls
        }
        try:
            imap_client = IMAPClient(test_config)
            imap_client.connect()
            imap_client.disconnect()
        except Exception as e:
            return {"success": False, "message": f"IMAP连接验证失败: {str(e)}"}

    config = {
        "imap_server": config_data.imap_server,
        "imap_port": config_data.imap_port,
        "smtp_server": config_data.smtp_server,
        "smtp_port": config_data.smtp_port,
        "username": config_data.username,
        "use_tls": config_data.use_tls,
        "sync_interval": config_data.sync_interval
    }

    # 只有提供了新密码才更新
    if config_data.password and config_data.password != "******":
        config["password"] = config_data.password

    try:
        result = update_mail_config(config)
        if result:
            return {"success": True, "message": "设置保存成功"}
        else:
            return {"success": False, "message": "保存失败"}
    except ValueError as e:
        # 加密密钥未配置
        return {"success": False, "message": f"系统配置错误: {str(e)}"}
    except Exception as e:
        return {"success": False, "message": f"保存失败: {str(e)}"}


@app.get("/api/mail/accounts")
async def api_mail_accounts_list(current_user: dict = Depends(login_required)):
    """获取所有邮件账户列表"""
    accounts = get_all_mail_accounts()
    return {
        "success": True,
        "accounts": accounts
    }


@app.get("/api/mail/account/current")
async def api_mail_account_current(current_user: dict = Depends(login_required)):
    """获取当前邮件账户配置"""
    config = get_mail_config()
    if config:
        # 隐藏密码
        config['password'] = '******' if config.get('password') else ''
    return {
        "success": True,
        "config": config
    }


@app.get("/api/mail/account/{account_id}")
async def api_mail_account_get(account_id: str, current_user: dict = Depends(login_required)):
    """获取指定邮件账户配置"""
    config = get_mail_account_by_id(account_id)
    if not config:
        return {"success": False, "message": "账户不存在"}

    # 隐藏密码
    config['password'] = '******' if config.get('password') else ''
    return {
        "success": True,
        "config": config
    }


@app.get("/api/mail/sync-interval")
async def api_mail_sync_interval_get(current_user: dict = Depends(login_required)):
    """获取同步间隔设置"""
    interval = get_sync_interval()
    return {
        "success": True,
        "interval": interval
    }


@app.post("/api/mail/sync-interval")
async def api_mail_sync_interval_set(
    request: Request,
    current_user: dict = Depends(login_required)
):
    """设置同步间隔"""
    try:
        data = await request.json()
        interval = data.get('interval', 5)
        if not isinstance(interval, int) or interval < 1:
            return {"success": False, "message": "同步间隔必须为正整数"}

        set_sync_interval(interval)
        return {"success": True, "message": f"同步间隔已设置为 {interval} 分钟"}
    except Exception as e:
        return {"success": False, "message": f"设置失败: {str(e)}"}


@app.get("/api/mail/sync-days")
async def api_mail_sync_days_get(current_user: dict = Depends(login_required)):
    """获取同步时间范围设置"""
    from Sills.db_mail import get_sync_days
    days = get_sync_days()
    return {
        "success": True,
        "days": days
    }


@app.post("/api/mail/sync-days")
async def api_mail_sync_days_set(
    request: Request,
    current_user: dict = Depends(login_required)
):
    """设置同步时间范围"""
    from Sills.db_mail import set_sync_days, clear_sync_date_range
    try:
        data = await request.json()
        days = data.get('days', 90)
        if not isinstance(days, int) or days < 1 or days > 365:
            return {"success": False, "message": "同步时间范围必须在1-365天之间"}

        set_sync_days(days)
        # 清除自定义日期范围
        clear_sync_date_range()
        return {"success": True, "message": f"同步时间范围已设置为 {days} 天"}
    except Exception as e:
        return {"success": False, "message": f"设置失败: {str(e)}"}


@app.get("/api/mail/sync-deleted")
async def api_mail_sync_deleted_get(current_user: dict = Depends(login_required)):
    """获取"同步已删除邮件"开关设置"""
    from Sills.db_mail import get_sync_deleted_setting
    enabled = get_sync_deleted_setting()
    return {
        "success": True,
        "enabled": enabled
    }


@app.post("/api/mail/sync-deleted")
async def api_mail_sync_deleted_set(
    request: Request,
    current_user: dict = Depends(login_required)
):
    """设置"同步已删除邮件"开关"""
    from Sills.db_mail import set_sync_deleted_setting
    try:
        data = await request.json()
        enabled = data.get('enabled', True)
        if not isinstance(enabled, bool):
            return {"success": False, "message": "enabled必须为布尔值"}

        set_sync_deleted_setting(enabled)
        return {"success": True, "message": f"设置已更新"}
    except Exception as e:
        return {"success": False, "message": f"设置失败: {str(e)}"}


@app.get("/api/mail/sync-range")
async def api_mail_sync_range_get(current_user: dict = Depends(login_required)):
    """获取同步范围设置（快捷或自定义）"""
    from Sills.db_mail import get_sync_days, get_sync_date_range
    start_date, end_date = get_sync_date_range()
    if start_date and end_date:
        return {
            "success": True,
            "mode": "custom",
            "start_date": start_date,
            "end_date": end_date
        }
    else:
        return {
            "success": True,
            "mode": "quick",
            "days": get_sync_days()
        }


@app.post("/api/mail/sync-date-range")
async def api_mail_sync_date_range_set(
    request: Request,
    current_user: dict = Depends(login_required)
):
    """设置自定义同步日期范围"""
    from Sills.db_mail import set_sync_date_range
    try:
        data = await request.json()
        start_date = data.get('start_date', '')
        end_date = data.get('end_date', '')

        if not start_date or not end_date:
            return {"success": False, "message": "请选择起始日期和结束日期"}

        # 验证日期格式
        from datetime import datetime
        try:
            datetime.strptime(start_date, '%Y-%m-%d')
            datetime.strptime(end_date, '%Y-%m-%d')
        except ValueError:
            return {"success": False, "message": "日期格式无效，请使用 YYYY-MM-DD 格式"}

        set_sync_date_range(start_date, end_date)
        return {"success": True, "message": f"同步范围已设置为 {start_date} 至 {end_date}"}
    except Exception as e:
        return {"success": False, "message": f"设置失败: {str(e)}"}


@app.get("/api/mail/undo-send-seconds")
async def api_mail_undo_send_seconds_get(current_user: dict = Depends(login_required)):
    """获取发送撤销时间设置"""
    from Sills.db_mail import get_undo_send_seconds
    seconds = get_undo_send_seconds()
    return {
        "success": True,
        "seconds": seconds
    }


@app.post("/api/mail/undo-send-seconds")
async def api_mail_undo_send_seconds_set(
    request: Request,
    current_user: dict = Depends(login_required)
):
    """设置发送撤销时间"""
    from Sills.db_mail import set_undo_send_seconds
    try:
        data = await request.json()
        seconds = data.get('seconds', 5)
        if not isinstance(seconds, int) or seconds < 0 or seconds > 30:
            return {"success": False, "message": "撤销时间必须在0-30秒之间"}

        set_undo_send_seconds(seconds)
        return {"success": True, "message": f"撤销时间已设置为 {seconds} 秒"}
    except Exception as e:
        return {"success": False, "message": f"设置失败: {str(e)}"}


@app.get("/api/mail/signature")
async def api_mail_signature_get(current_user: dict = Depends(login_required)):
    """获取邮件签名"""
    from Sills.db_mail import get_signature
    signature = get_signature()
    return {
        "success": True,
        "signature": signature
    }


@app.post("/api/mail/signature")
async def api_mail_signature_set(
    request: Request,
    current_user: dict = Depends(login_required)
):
    """设置邮件签名"""
    from Sills.db_mail import set_signature
    try:
        data = await request.json()
        signature = data.get('signature', '')
        set_signature(signature)
        return {"success": True, "message": "签名设置成功"}
    except Exception as e:
        return {"success": False, "message": f"设置失败: {str(e)}"}


@app.post("/api/mail/account/add")
async def api_mail_account_add(
    request: Request,
    current_user: dict = Depends(login_required)
):
    """添加新邮件账户（含连接验证）"""
    from Sills.mail_service import IMAPClient

    try:
        data = await request.json()

        # 验证必填字段
        if not data.get('imap_server') or not data.get('smtp_server') or not data.get('username'):
            return {"success": False, "message": "服务器地址和用户名不能为空"}

        # 验证IMAP连接（如果提供了密码）
        if data.get('password') and data['password'] != "******":
            test_config = {
                'imap_server': data.get('imap_server'),
                'imap_port': data.get('imap_port', 993),
                'username': data.get('username'),
                'password': data['password'],
                'use_tls': data.get('use_tls', 1)
            }
            try:
                imap_client = IMAPClient(test_config)
                imap_client.connect()
                imap_client.disconnect()
            except Exception as e:
                return {"success": False, "message": f"IMAP连接验证失败: {str(e)}"}

        account_id = add_mail_account(data)
        return {
            "success": True,
            "message": "账户添加成功",
            "account_id": account_id
        }

    except ValueError as e:
        return {"success": False, "message": f"系统配置错误: {str(e)}"}
    except Exception as e:
        return {"success": False, "message": f"添加失败: {str(e)}"}


@app.post("/api/mail/account/update")
async def api_mail_account_update(
    request: Request,
    current_user: dict = Depends(login_required)
):
    """更新邮件账户（含连接验证）"""
    from Sills.mail_service import IMAPClient

    try:
        data = await request.json()
        account_id = data.get('id')

        if not account_id:
            return {"success": False, "message": "账户ID不能为空"}

        # 验证必填字段
        if not data.get('imap_server') or not data.get('smtp_server') or not data.get('username'):
            return {"success": False, "message": "服务器地址和用户名不能为空"}

        # 验证IMAP连接（如果提供了新密码）
        if data.get('password') and data['password'] != "******":
            test_config = {
                'imap_server': data.get('imap_server'),
                'imap_port': data.get('imap_port', 993),
                'username': data.get('username'),
                'password': data['password'],
                'use_tls': data.get('use_tls', 1)
            }
            try:
                imap_client = IMAPClient(test_config)
                imap_client.connect()
                imap_client.disconnect()
            except Exception as e:
                return {"success": False, "message": f"IMAP连接验证失败: {str(e)}"}

        result = update_mail_account(account_id, data)
        if result:
            return {"success": True, "message": "账户更新成功"}
        else:
            return {"success": False, "message": "更新失败"}

    except ValueError as e:
        return {"success": False, "message": f"系统配置错误: {str(e)}"}
    except Exception as e:
        return {"success": False, "message": f"更新失败: {str(e)}"}


@app.post("/api/mail/account/switch")
async def api_mail_account_switch(
    request: Request,
    current_user: dict = Depends(login_required)
):
    """切换当前邮件账户"""
    try:
        data = await request.json()
        account_id = data.get('account_id')

        if not account_id:
            return {"success": False, "message": "账户ID不能为空"}

        result = switch_current_account(account_id)
        if result:
            return {"success": True, "message": "已切换到新账户"}
        else:
            return {"success": False, "message": "切换失败，账户不存在"}

    except Exception as e:
        return {"success": False, "message": f"切换失败: {str(e)}"}


@app.delete("/api/mail/account/{account_id}")
async def api_mail_account_delete(
    account_id: str,
    current_user: dict = Depends(login_required)
):
    """删除邮件账户"""
    try:
        result = delete_mail_account(account_id)
        if result.get('success'):
            return {"success": True, "message": result.get('message', '删除成功')}
        else:
            return {"success": False, "message": result.get('message', '删除失败')}
    except Exception as e:
        return {"success": False, "message": f"删除失败: {str(e)}"}


# ==================== 邮件文件夹 API (必须在 /api/mail/{mail_id} 之前) ====================

@app.get("/api/mail/folders")
def api_get_folders(current_user: dict = Depends(login_required)):
    """获取文件夹列表"""
    account = get_mail_config()
    account_id = account.get('id') if account else None
    folders = get_folders(account_id)
    # 为每个文件夹添加邮件数量
    for folder in folders:
        folder['mail_count'] = get_mail_count_by_folder(folder['id'], account_id)
    return {"success": True, "folders": folders}


@app.post("/api/mail/folder/add")
async def api_add_folder(request: Request, current_user: dict = Depends(login_required)):
    """添加文件夹"""
    data = await request.json()
    folder_name = data.get('folder_name', '').strip()
    if not folder_name:
        return {"success": False, "message": "文件夹名称不能为空"}

    account = get_mail_config()
    account_id = account.get('id') if account else None

    folder_id = add_folder({
        'folder_name': folder_name,
        'folder_icon': data.get('folder_icon', 'folder'),
        'sort_order': data.get('sort_order', 0),
        'account_id': account_id
    })
    return {"success": True, "folder_id": folder_id}


@app.post("/api/mail/folder/update")
async def api_update_folder(request: Request, current_user: dict = Depends(login_required)):
    """更新文件夹"""
    data = await request.json()
    folder_id = data.get('folder_id')
    if not folder_id:
        return {"success": False, "message": "缺少文件夹ID"}

    success = update_folder(folder_id, {
        'folder_name': data.get('folder_name'),
        'folder_icon': data.get('folder_icon'),
        'sort_order': data.get('sort_order', 0)
    })
    return {"success": success}


@app.post("/api/mail/folder/delete")
async def api_delete_folder(request: Request, current_user: dict = Depends(login_required)):
    """删除文件夹"""
    data = await request.json()
    folder_id = data.get('folder_id')
    if not folder_id:
        return {"success": False, "message": "缺少文件夹ID"}

    success = delete_folder(folder_id)
    return {"success": success}


# ==================== 邮件过滤规则 API ====================

@app.get("/api/mail/filter-rules")
async def api_get_filter_rules(folder_id: int = None, current_user: dict = Depends(login_required)):
    """获取过滤规则列表"""
    rules = get_filter_rules(folder_id)
    return {"success": True, "rules": rules}


@app.post("/api/mail/filter-rule/add")
async def api_add_filter_rule(request: Request, current_user: dict = Depends(login_required)):
    """添加过滤规则"""
    data = await request.json()
    folder_id = data.get('folder_id')
    keyword = data.get('keyword', '').strip()

    if not folder_id or not keyword:
        return {"success": False, "message": "文件夹和关键词不能为空"}

    rule_id = add_filter_rule({
        'folder_id': folder_id,
        'keyword': keyword,
        'priority': data.get('priority', 0),
        'is_enabled': data.get('is_enabled', 1)
    })
    return {"success": True, "rule_id": rule_id}


@app.post("/api/mail/filter-rule/update")
async def api_update_filter_rule(request: Request, current_user: dict = Depends(login_required)):
    """更新过滤规则"""
    data = await request.json()
    rule_id = data.get('rule_id')
    if not rule_id:
        return {"success": False, "message": "缺少规则ID"}

    success = update_filter_rule(rule_id, {
        'keyword': data.get('keyword'),
        'priority': data.get('priority', 0),
        'is_enabled': data.get('is_enabled', 1)
    })
    return {"success": success}


@app.post("/api/mail/filter-rule/delete")
async def api_delete_filter_rule(request: Request, current_user: dict = Depends(login_required)):
    """删除过滤规则"""
    data = await request.json()
    rule_id = data.get('rule_id')
    if not rule_id:
        return {"success": False, "message": "缺少规则ID"}

    success = delete_filter_rule(rule_id)
    return {"success": success}


# ==================== 自动分类 API ====================

@app.post("/api/mail/auto-classify")
async def api_auto_classify(current_user: dict = Depends(login_required)):
    """自动分类邮件（文件夹规则 + 邮件类型分类）"""
    account = get_mail_config()
    account_id = account.get('id') if account else None

    # 文件夹规则分类
    folder_result = auto_classify_emails(account_id)

    # 邮件类型分类（已读/未读回执、退信）
    type_result = classify_mails(account_id)

    return {
        "success": True,
        "classified_count": folder_result['classified_count'],
        "rule_count": folder_result['rule_count'],
        "type_classification": {
            "read_receipts": type_result['read_receipts'],
            "unread_receipts": type_result['unread_receipts'],
            "bounced": type_result['bounced'],
            "recipients_extracted": type_result['recipients_extracted']
        }
    }


@app.get("/api/mail/folder/{folder_id}")
def api_get_mails_by_folder(
    folder_id: int,
    page: int = 1,
    page_size: int = 20,
    search: str = None,
    include_content: bool = False,
    current_user: dict = Depends(login_required)
):
    """获取指定文件夹的邮件列表"""
    page_size = max(1, min(1000, page_size))
    account = get_mail_config()
    account_id = account.get('id') if account else None

    result = get_mails_by_folder(folder_id, page, page_size, search, account_id, include_content=include_content)
    return result


@app.get("/api/mail/trash")
def api_mail_trash_list(
    page: int = 1,
    page_size: int = 20,
    search: str = None,
    include_content: bool = False,
    current_user: dict = Depends(login_required)
):
    """获取回收站邮件列表"""
    from Sills.db_mail import get_trash_list
    page_size = max(1, min(1000, page_size))
    account = get_mail_config()
    account_id = account.get('id') if account else None
    result = get_trash_list(page=page, limit=page_size, search=search, account_id=account_id, include_content=include_content)
    return result


@app.post("/api/mail/trash/empty")
async def api_mail_empty_trash(current_user: dict = Depends(login_required)):
    """清空回收站"""
    from Sills.db_mail import empty_trash
    deleted = empty_trash()
    return {"success": True, "deleted": deleted}


@app.post("/api/mail/folder/clear")
async def api_mail_clear_folder(request: Request, current_user: dict = Depends(login_required)):
    """按当前邮件箱清空邮件（草稿箱/回收站彻底删除，其余邮件箱移入回收站）"""
    from Sills.db_mail import clear_folder_mails
    data = await request.json()
    folder = (data.get("folder") or "").strip()
    if not folder:
        return {"success": False, "message": "缺少邮件箱类型参数"}
    account = get_mail_config()
    account_id = account.get("id") if account else None
    result = clear_folder_mails(folder=folder, account_id=account_id)
    return result


# ============ 草稿箱 API ============

@app.get("/api/mail/draft")
def api_mail_draft_list(
    page: int = 1,
    page_size: int = 20,
    search: str = None,
    include_content: bool = False,
    current_user: dict = Depends(login_required)
):
    """获取草稿列表"""
    from Sills.db_mail import get_draft_list
    page_size = max(1, min(1000, page_size))
    account = get_mail_config()
    account_id = account.get('id') if account else None
    result = get_draft_list(page=page, limit=page_size, search=search, account_id=account_id, include_content=include_content)
    return result


@app.post("/api/mail/draft")
async def api_mail_save_draft(request: Request, current_user: dict = Depends(login_required)):
    """保存或原地更新草稿（传入 draft_id 时复用原草稿，避免重复生成）"""
    from Sills.db_mail import save_draft, update_draft
    data = await request.json()

    account = get_mail_config()
    account_id = account.get('id') if account else None

    draft_data = {
        'subject': data.get('subject', ''),
        'to_addr': data.get('to', ''),
        'cc_addr': data.get('cc', ''),
        'content': data.get('body', ''),
        'html_content': data.get('html_body', ''),
        'account_id': account_id
    }

    raw_draft_id = data.get('draft_id')
    draft_id = None
    if raw_draft_id not in (None, '', 'null', 'undefined'):
        try:
            existing_id = int(raw_draft_id)
            if update_draft(existing_id, draft_data):
                draft_id = existing_id
                # 无附件保存时清理旧附件，保持与当前编辑状态一致
                _delete_draft_attachments(draft_id)
        except Exception:
            draft_id = None
    if not draft_id:
        draft_id = save_draft(draft_data)
    return {"success": True, "draft_id": draft_id}


# ============ 草稿附件本地持久化（零改表方案） ============

_DRAFT_ATT_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "draft_attachments")


def _safe_att_filename(name: str) -> str:
    import re
    base = os.path.basename(name or "attachment").strip() or "attachment"
    return re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", base)[:180]


def _save_draft_attachments(draft_id: int, attachments: list) -> list:
    """将草稿附件保存到 data/draft_attachments/{draft_id}/ 并写入 manifest.json"""
    if not draft_id or not attachments:
        return []
    import shutil
    draft_dir = os.path.join(_DRAFT_ATT_ROOT, str(int(draft_id)))
    os.makedirs(draft_dir, exist_ok=True)
    manifest = []
    for idx, att in enumerate(attachments):
        filename = att.get("filename") or f"attachment_{idx}"
        content_type = att.get("content_type") or "application/octet-stream"
        stored_name = f"{idx}_{_safe_att_filename(filename)}"
        dst_path = os.path.join(draft_dir, stored_name)
        size = 0
        if att.get("content") is not None:
            data_bytes = att["content"]
            with open(dst_path, "wb") as f:
                f.write(data_bytes)
            size = len(data_bytes)
        elif att.get("path") and os.path.exists(att["path"]):
            shutil.copy2(att["path"], dst_path)
            size = os.path.getsize(dst_path)
        else:
            continue
        manifest.append({
            "stored_name": stored_name,
            "filename": filename,
            "content_type": content_type,
            "size": size,
            "url": f"/api/mail/draft/{int(draft_id)}/attachment/{stored_name}",
        })
    if manifest:
        with open(os.path.join(draft_dir, "manifest.json"), "w", encoding="utf-8") as mf:
            json.dump(manifest, mf, ensure_ascii=False, indent=2)
    return manifest


def _load_draft_attachments(draft_id: int) -> list:
    """读取草稿附件清单"""
    if not draft_id:
        return []
    draft_dir = os.path.join(_DRAFT_ATT_ROOT, str(int(draft_id)))
    manifest_path = os.path.join(draft_dir, "manifest.json")
    if not os.path.exists(manifest_path):
        return []
    try:
        with open(manifest_path, "r", encoding="utf-8") as mf:
            items = json.load(mf)
        return [
            item for item in items
            if item.get("stored_name") and os.path.exists(os.path.join(draft_dir, os.path.basename(item["stored_name"])))
        ]
    except Exception:
        return []


def _delete_draft_attachments(draft_id: int) -> None:
    """删除草稿对应的附件目录"""
    if not draft_id:
        return
    import shutil
    draft_dir = os.path.join(_DRAFT_ATT_ROOT, str(int(draft_id)))
    if os.path.isdir(draft_dir):
        shutil.rmtree(draft_dir, ignore_errors=True)


@app.post("/api/mail/draft-with-attachments")
async def api_mail_save_draft_with_attachments(
    request: Request,
    current_user: dict = Depends(login_required)
):
    """保存或原地更新带附件的草稿（传入 draft_id 时复用原草稿并覆盖附件）"""
    from Sills.db_mail import save_draft, update_draft
    form = await request.form(max_part_size=50 * 1024 * 1024)
    account = get_mail_config()
    account_id = account.get('id') if account else None

    draft_data = {
        'subject': form.get('subject', ''),
        'to_addr': form.get('to', ''),
        'cc_addr': form.get('cc', ''),
        'content': form.get('body', ''),
        'html_content': form.get('html_body', ''),
        'account_id': account_id
    }
    raw_draft_id = form.get('draft_id')
    draft_id = None
    if raw_draft_id not in (None, '', 'null', 'undefined'):
        try:
            existing_id = int(raw_draft_id)
            if update_draft(existing_id, draft_data):
                draft_id = existing_id
        except Exception:
            draft_id = None
    if not draft_id:
        draft_id = save_draft(draft_data)

    attachments = []
    for value in form.getlist('attachments'):
        if hasattr(value, 'filename') and value.filename:
            content = await value.read()
            if content:
                attachments.append({
                    'filename': value.filename,
                    'content_type': value.content_type or 'application/octet-stream',
                    'content': content,
                })
    _delete_draft_attachments(draft_id)
    saved_atts = _save_draft_attachments(draft_id, attachments)
    return {"success": True, "draft_id": draft_id, "attachments": saved_atts}


@app.get("/api/mail/draft/{draft_id}/attachment/{stored_name}")
async def api_mail_get_draft_attachment(
    draft_id: int,
    stored_name: str,
    current_user: dict = Depends(login_required)
):
    """下载/恢复草稿附件"""
    if os.path.basename(stored_name) != stored_name:
        raise HTTPException(status_code=400, detail="非法文件名")
    draft_dir = os.path.join(_DRAFT_ATT_ROOT, str(int(draft_id)))
    file_path = os.path.join(draft_dir, stored_name)
    if not os.path.isfile(file_path):
        raise HTTPException(status_code=404, detail="附件不存在")
    filename = stored_name
    media_type = "application/octet-stream"
    for item in _load_draft_attachments(draft_id):
        if item.get("stored_name") == stored_name:
            filename = item.get("filename") or stored_name
            media_type = item.get("content_type") or media_type
            break
    from fastapi.responses import FileResponse
    return FileResponse(file_path, media_type=media_type, filename=filename)


@app.get("/api/mail/draft/{draft_id}")
async def api_mail_get_draft(draft_id: int, current_user: dict = Depends(login_required)):
    """获取草稿详情"""
    from Sills.db_mail import get_draft_by_id
    draft = get_draft_by_id(draft_id)
    if not draft:
        raise HTTPException(status_code=404, detail="草稿不存在")
    draft["attachments"] = _load_draft_attachments(draft_id)
    return {"success": True, "draft": draft}


@app.put("/api/mail/draft/{draft_id}")
async def api_mail_update_draft(
    draft_id: int,
    request: Request,
    current_user: dict = Depends(login_required)
):
    """更新草稿"""
    from Sills.db_mail import update_draft
    data = await request.json()

    draft_data = {
        'subject': data.get('subject', ''),
        'to_addr': data.get('to', ''),
        'cc_addr': data.get('cc', ''),
        'content': data.get('body', ''),
        'html_content': data.get('html_body', '')
    }

    success = update_draft(draft_id, draft_data)
    return {"success": success}


@app.delete("/api/mail/draft/{draft_id}")
async def api_mail_delete_draft(draft_id: int, current_user: dict = Depends(login_required)):
    """删除草稿"""
    from Sills.db_mail import delete_draft
    success = delete_draft(draft_id)
    if success:
        _delete_draft_attachments(draft_id)
    return {"success": success}


# ============ 黑名单邮件箱 API ============

@app.get("/api/mail/blacklisted")
def api_mail_blacklisted_list(
    page: int = 1,
    page_size: int = 20,
    search: str = None,
    include_content: bool = False,
    current_user: dict = Depends(login_required)
):
    """获取黑名单邮件列表"""
    from Sills.db_mail import get_blacklisted_list
    page_size = max(1, min(1000, page_size))
    account = get_mail_config()
    account_id = account.get('id') if account else None
    result = get_blacklisted_list(page=page, limit=page_size, search=search, account_id=account_id, include_content=include_content)
    return result


@app.get("/api/mail/spam")
def api_mail_spam_list(
    page: int = 1,
    page_size: int = 20,
    search: str = None,
    include_content: bool = False,
    current_user: dict = Depends(login_required)
):
    """获取垃圾邮件列表"""
    from Sills.db_mail import get_spam_list
    page_size = max(1, min(1000, page_size))
    account = get_mail_config()
    account_id = account.get('id') if account else None
    result = get_spam_list(page=page, limit=page_size, search=search, account_id=account_id, include_content=include_content)
    return result


@app.post("/api/mail/{mail_id}/move")
async def api_mail_move_to_folder(
    mail_id: int,
    request: Request,
    current_user: dict = Depends(login_required)
):
    """移动邮件到指定文件夹"""
    from Sills.db_mail import move_email_to_folder
    data = await request.json()
    folder_id = data.get('folder_id')  # None表示移回收件箱
    success = move_email_to_folder(mail_id, folder_id)
    return {"success": success}


@app.post("/api/mail/batch-move")
async def api_mail_batch_move(request: Request, current_user: dict = Depends(login_required)):
    """批量移动邮件到指定文件夹（支持 folder_id='spam' 移入垃圾邮件箱）"""
    from Sills.db_mail import move_emails_to_folder, get_or_create_spam_folder
    data = await request.json()
    mail_ids = data.get('ids', [])
    folder_id = data.get('folder_id')  # None表示移回收件箱, 'spam'表示垃圾邮件箱
    if not mail_ids:
        return {"success": False, "message": "No mail ids provided"}
    if folder_id == 'spam':
        account = get_mail_config()
        account_id = account.get('id') if account else None
        folder_id = get_or_create_spam_folder(account_id)
    moved = move_emails_to_folder(mail_ids, folder_id)
    return {"success": True, "moved": moved}


@app.post("/api/mail/batch-blacklist")
async def api_mail_batch_blacklist(request: Request, current_user: dict = Depends(login_required)):
    """批量将邮件移入黑名单邮件箱，并自动将发件人加入服务器黑名单"""
    from Sills.db_mail import blacklist_emails_and_senders
    data = await request.json()
    mail_ids = data.get('ids', [])
    reason = data.get('reason', '拖入黑名单')
    if not mail_ids:
        return {"success": False, "message": "未选择邮件"}
    account = get_mail_config()
    account_id = account.get('id') if account else None
    result = blacklist_emails_and_senders(mail_ids, account_id=account_id, reason=reason)
    return {"success": True, **result}


@app.post("/api/mail/{mail_id}/blacklist")
async def api_mail_mark_blacklisted(mail_id: int, current_user: dict = Depends(login_required)):
    """将邮件移入黑名单邮件箱"""
    from Sills.db_mail import mark_email_as_blacklisted
    success = mark_email_as_blacklisted(mail_id)
    return {"success": success}


@app.post("/api/mail/{mail_id}/unblacklist")
async def api_mail_unmark_blacklisted(mail_id: int, current_user: dict = Depends(login_required)):
    """将邮件移出黑名单邮件箱"""
    from Sills.db_mail import unmark_email_as_blacklisted
    success = unmark_email_as_blacklisted(mail_id)
    return {"success": success}


@app.post("/api/mail/blacklist/classify")
async def api_mail_auto_classify_blacklist(current_user: dict = Depends(login_required)):
    """自动分类黑名单邮件"""
    from Sills.db_mail import auto_classify_blacklist
    account = get_mail_config()
    account_id = account.get('id') if account else None
    count = auto_classify_blacklist(account_id)
    return {"success": True, "classified_count": count}


# ==================== 黑名单地址管理 API ====================

@app.get("/api/mail/blacklist")
async def api_get_blacklist(current_user: dict = Depends(login_required)):
    """获取黑名单列表"""
    from Sills.db_mail import get_blacklist_list
    account = get_mail_config()
    account_id = account.get('id') if account else None
    blacklist = get_blacklist_list(account_id)
    return {"success": True, "blacklist": blacklist}


@app.post("/api/mail/blacklist")
async def api_add_blacklist(request: Request, current_user: dict = Depends(login_required)):
    """添加黑名单"""
    from Sills.db_mail import add_to_blacklist
    data = await request.json()
    email_addr = data.get('email_addr', '').strip()
    reason = data.get('reason', '')

    if not email_addr:
        return {"success": False, "message": "邮箱地址不能为空"}

    account = get_mail_config()
    account_id = account.get('id') if account else None

    success = add_to_blacklist(email_addr, reason, account_id)
    if success:
        return {"success": True, "message": "已添加到黑名单"}
    else:
        return {"success": False, "message": "添加失败或已存在"}


@app.delete("/api/mail/blacklist/{blacklist_id}")
async def api_remove_blacklist(blacklist_id: int, current_user: dict = Depends(login_required)):
    """移除黑名单"""
    from Sills.db_mail import remove_from_blacklist
    success = remove_from_blacklist(blacklist_id)
    return {"success": success}


@app.get("/api/mail/ai-models")
async def api_mail_ai_models(current_user: dict = Depends(login_required)):
    """返回所有已启用的 AI 模型账号摘要，供邮件页面下拉选择（不含密钥）"""
    from Sills.ai_agent_config import list_enabled_ai_models
    return {"success": True, "models": list_enabled_ai_models()}


@app.get("/api/mail/{mail_id}")
async def api_mail_detail(mail_id: int, current_user: dict = Depends(login_required)):
    """获取邮件详情（含关联信息、附件清单与最近一次 AI 分析缓存）"""
    from Sills.ai_agent_config import get_mail_analysis_cache
    from Sills.db_mail_core import load_mail_attachments, has_mail_attachments_manifest

    email = get_mail_by_id(mail_id)
    if not email:
        raise HTTPException(status_code=404, detail="邮件不存在")

    # 获取关联信息
    relations = get_mail_relations(mail_id)
    ai_analysis = get_mail_analysis_cache(mail_id)
    attachments = load_mail_attachments(mail_id)
    attachments_checked = has_mail_attachments_manifest(mail_id)

    return {
        "success": True,
        "email": email,
        "relations": relations,
        "ai_analysis": ai_analysis,
        "attachments": attachments,
        "attachments_checked": attachments_checked,
    }


@app.post("/api/mail/{mail_id}/fetch-attachments")
async def api_mail_fetch_attachments(mail_id: int, current_user: dict = Depends(login_required)):
    """按需从 IMAP 服务器补取单封历史邮件的附件并缓存到本地"""
    from Sills.db_mail_core import save_mail_attachments, load_mail_attachments
    from Sills.mail_service import IMAPClient

    email = get_mail_by_id(mail_id)
    if not email:
        raise HTTPException(status_code=404, detail="邮件不存在")

    imap_uid = email.get("imap_uid")
    imap_folder = email.get("imap_folder") or "INBOX"
    if not imap_uid:
        return {"success": True, "attachments": load_mail_attachments(mail_id), "message": "该邮件无服务器 UID"}

    config = get_mail_config()
    if not config or not config.get("imap_server"):
        return {"success": False, "message": "未配置 IMAP 邮箱账户"}

    imap_client = IMAPClient(config)
    try:
        imap_client.connect()
        fetched = imap_client.fetch_emails_by_uid(imap_folder, [int(imap_uid)])
        if fetched:
            saved = save_mail_attachments(mail_id, fetched[0].get("attachments") or [], write_empty_manifest=True)
            return {"success": True, "attachments": saved}
        save_mail_attachments(mail_id, [], write_empty_manifest=True)
        return {"success": True, "attachments": []}
    except Exception as e:
        return {"success": False, "message": f"拉取附件失败: {str(e)}"}
    finally:
        imap_client.disconnect()


@app.get("/api/mail/{mail_id}/attachment/{stored_name}")
async def api_mail_download_attachment(mail_id: int, stored_name: str, current_user: dict = Depends(login_required)):
    """下载邮件详情附件"""
    from fastapi.responses import FileResponse
    from Sills.db_mail_core import get_mail_attachment_file

    info = get_mail_attachment_file(mail_id, stored_name)
    if not info:
        raise HTTPException(status_code=404, detail="附件不存在")
    return FileResponse(info["path"], media_type=info["content_type"], filename=info["filename"])


@app.post("/api/mail/{mail_id}/attachment/{stored_name}/save-local")
async def api_mail_save_attachment_local(mail_id: int, stored_name: str, current_user: dict = Depends(login_required)):
    """将邮件详情附件直接下载保存到本地指定目录（默认 E:\\WorkPlace\\7_AI_APP\\UniMail\\down）"""
    from Sills.db_mail_core import save_mail_attachment_to_download_dir

    saved = save_mail_attachment_to_download_dir(mail_id, stored_name)
    if not saved:
        raise HTTPException(status_code=404, detail="附件不存在")
    return {"success": True, **saved}


@app.post("/api/mail/{mail_id}/attachment/{stored_name}/open-local")
async def api_mail_open_attachment_local(mail_id: int, stored_name: str, current_user: dict = Depends(login_required)):
    """使用系统默认程序直接打开本地附件文件"""
    from Sills.db_mail_core import get_mail_attachment_file

    info = get_mail_attachment_file(mail_id, stored_name)
    if not info:
        raise HTTPException(status_code=404, detail="附件不存在")
    try:
        os.startfile(os.path.normpath(info["path"]))
        return {"success": True, "path": info["path"], "filename": info["filename"]}
    except Exception as e:
        return {"success": False, "message": f"打开文件失败: {str(e)}"}


@app.post("/api/mail/{mail_id}/attachment/{stored_name}/open-folder")
async def api_mail_open_attachment_folder(mail_id: int, stored_name: str, current_user: dict = Depends(login_required)):
    """在资源管理器中打开附件所在本地目录并选中该文件"""
    import subprocess
    from Sills.db_mail_core import get_mail_attachment_file

    info = get_mail_attachment_file(mail_id, stored_name)
    if not info:
        raise HTTPException(status_code=404, detail="附件不存在")
    try:
        norm_path = os.path.normpath(info["path"])
        subprocess.Popen(["explorer", "/select,", norm_path])
        return {"success": True, "path": norm_path}
    except Exception as e:
        return {"success": False, "message": f"打开目录失败: {str(e)}"}


@app.post("/api/mail/{mail_id}/attachment/{stored_name}/copy-local")
async def api_mail_copy_attachment_local(mail_id: int, stored_name: str, current_user: dict = Depends(login_required)):
    """将本地附件文件复制到 Windows 剪贴板（可直接 Ctrl+V 粘贴到文件夹/微信/QQ）"""
    import subprocess
    from Sills.db_mail_core import get_mail_attachment_file

    info = get_mail_attachment_file(mail_id, stored_name)
    if not info:
        raise HTTPException(status_code=404, detail="附件不存在")
    try:
        norm_path = os.path.normpath(info["path"])
        escaped = norm_path.replace("'", "''")
        cmd = ["powershell", "-NoProfile", "-Command", f"Set-Clipboard -LiteralPath '{escaped}'"]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        if res.returncode != 0:
            return {"success": False, "message": f"复制失败: {(res.stderr or res.stdout or '').strip()}"}
        return {"success": True, "path": norm_path, "filename": info["filename"]}
    except Exception as e:
        return {"success": False, "message": f"复制失败: {str(e)}"}


@app.post("/api/mail/{mail_id}/relate")
async def api_mail_relate(
    mail_id: int,
    entity_type: str = Form(...),
    entity_id: str = Form(...),
    current_user: dict = Depends(login_required)
):
    """关联邮件到客户或订单"""
    if entity_type not in ["client", "order"]:
        return {"success": False, "message": "无效的实体类型"}

    result = create_mail_relation(mail_id, entity_type, entity_id)
    return result


@app.delete("/api/mail/{mail_id}/relate/{relation_id}")
async def api_mail_unrelate(
    mail_id: int,
    relation_id: int,
    current_user: dict = Depends(login_required)
):
    """移除邮件关联"""
    result = remove_mail_relation(relation_id)
    return result


@app.delete("/api/mail/{mail_id}")
async def api_mail_delete(mail_id: int, current_user: dict = Depends(login_required)):
    """删除邮件（移入回收站）"""
    result = delete_email(mail_id)
    return {"success": result}


@app.post("/api/mail/{mail_id}/restore")
async def api_mail_restore(mail_id: int, current_user: dict = Depends(login_required)):
    """恢复邮件（从回收站）"""
    from Sills.db_mail import restore_email
    result = restore_email(mail_id)
    return {"success": result}


@app.delete("/api/mail/{mail_id}/permanent")
async def api_mail_permanent_delete(mail_id: int, current_user: dict = Depends(login_required)):
    """永久删除邮件"""
    from Sills.db_mail import permanently_delete_email
    result = permanently_delete_email(mail_id)
    return {"success": result}


@app.post("/api/mail/batch-delete")
async def api_mail_batch_delete(request: Request, current_user: dict = Depends(login_required)):
    """批量删除邮件（移入回收站）"""
    from Sills.db_mail import batch_delete_emails
    data = await request.json()
    mail_ids = data.get('ids', [])
    if not mail_ids:
        return {"success": False, "message": "未选择邮件"}
    deleted = batch_delete_emails(mail_ids)
    return {"success": True, "deleted": deleted}


@app.post("/api/mail/batch-restore")
async def api_mail_batch_restore(request: Request, current_user: dict = Depends(login_required)):
    """批量恢复邮件（从回收站）"""
    from Sills.db_mail import batch_restore_emails
    data = await request.json()
    mail_ids = data.get('ids', [])
    if not mail_ids:
        return {"success": False, "message": "未选择邮件"}
    restored = batch_restore_emails(mail_ids)
    return {"success": True, "restored": restored}


@app.post("/api/mail/batch-permanent-delete")
async def api_mail_batch_permanent_delete(request: Request, current_user: dict = Depends(login_required)):
    """批量永久删除邮件"""
    from Sills.db_mail import batch_permanently_delete_emails
    data = await request.json()
    mail_ids = data.get('ids', [])
    if not mail_ids:
        return {"success": False, "message": "未选择邮件"}
    deleted = batch_permanently_delete_emails(mail_ids)
    return {"success": True, "deleted": deleted}


@app.post("/api/mail/cleanup-duplicates")
async def api_mail_cleanup_duplicates(current_user: dict = Depends(login_required)):
    """清理重复邮件"""
    from Sills.db_mail import cleanup_duplicate_emails
    result = cleanup_duplicate_emails()
    return {"success": True, **result}


@app.post("/api/mail/account/{account_id}/clear")
async def api_mail_clear_account(account_id: str, current_user: dict = Depends(login_required)):
    """清空指定账户的所有本地邮件"""
    from Sills.db_mail import clear_account_emails
    result = clear_account_emails(account_id)
    return {"success": True, **result}


@app.post("/api/mail/{mail_id}/read")
async def api_mail_mark_read(mail_id: int, current_user: dict = Depends(login_required)):
    """标记邮件为已读"""
    from Sills.db_mail import mark_email_read
    mark_email_read(mail_id)
    return {"success": True}


@app.post("/api/mail/check-platform-prices")
async def api_mail_check_platform_prices(request: Request, current_user: dict = Depends(login_required)):
    """查询邮件 AI 提取型号的三平台现货：单次实时查询（强制不走缓存）并给出最优现货推荐"""
    import asyncio
    from utils.price_engine import query_three_platforms
    from Sills.ai_agent_config import get_mail_analysis_cache, save_mail_analysis_cache

    data = await request.json()
    mpns = data.get("mpns") or []
    mail_id = data.get("mail_id")
    force_refresh = bool(data.get("force_refresh", False))
    verify_two_pass = data.get("verify_two_pass", True)
    req_qty_map = data.get("req_qty_map") if isinstance(data.get("req_qty_map"), dict) else {}
    if not isinstance(mpns, list) or not mpns:
        return {"success": False, "message": "缺少待查询型号", "items": []}

    import time as _time
    from Sills.spot_price_service import verify_platforms_spot_once
    _job_id = f"mail_{int(_time.time() * 1000)}"
    items = await asyncio.to_thread(verify_platforms_spot_once, mpns, req_qty_map, True, _job_id)

    # 若存在该邮件的 AI 分析缓存，顺便合并落盘，下次打开秒显三平台结果
    if mail_id:
        try:
            mid = int(mail_id)
            cached = get_mail_analysis_cache(mid)
            if cached and isinstance(cached.get("analysis"), dict):
                cached["analysis"]["platform_prices"] = items
                save_mail_analysis_cache(mid, cached["analysis"], cached.get("meta") or {})
        except Exception:
            pass

    return {"success": True, "items": items, "two_pass_verified": bool(verify_two_pass)}


@app.api_route("/api/mail/{mail_id}/analyze", methods=["GET", "POST"])
async def api_mail_analyze(mail_id: int, request: Request, current_user: dict = Depends(login_required)):
    """使用指定或默认优先 AGY 的 AI Agent 分析邮件并给出行动建议"""
    import re as _re
    from Sills.ai_agent_config import call_active_ai_agent
    from Sills.db_mail_core import _make_content_preview

    account_id = str(request.query_params.get("account_id") or "").strip()
    if not account_id and request.method == "POST":
        try:
            body_data = await request.json()
            if isinstance(body_data, dict):
                account_id = str(body_data.get("account_id") or "").strip()
        except Exception:
            pass

    email = get_mail_by_id(mail_id)
    if not email:
        raise HTTPException(status_code=404, detail="邮件不存在")

    raw_body = email.get("content") or email.get("html_content") or ""
    clean_body = _make_content_preview(raw_body, max_len=4000)

    # 将邮件切分为「当前最新正文」与「历史引用往来」，避免把历史回复里的旧型号误提取到 inquiry_lines
    history_sep_pattern = _re.compile(
        r"(?:"
        r"-{2,}\s*(?:Original Message|原始邮件|Forwarded message|转发邮件)\s*-{2,}"
        r"|Original\s*[:：]\s*(?:From|发件人|보낸\s*사람)"
        r"|(?:^|\s)From\s*[:：]\s*[^\n]{1,120}?\s+(?:Sent|Date)\s*[:：]"
        r"|(?:^|\s)发件人\s*[:：]\s*[^\n]{1,120}?\s+(?:发送时间|日期)\s*[:：]"
        r"|(?:^|\s)보낸\s*사람\s*[:：]\s*[^\n]{1,120}?\s+(?:보낸\s*날짜|날짜|받는\s*사람)\s*[:：]"
        r"|On\s+[A-Za-z0-9,\s:/-]{6,60}\s+wrote\s*[:：]"
        r"|在\s*20\d{2}[年/-]\d{1,2}[月/-]\d{1,2}[^\n]{0,60}写道\s*[:：]"
        r")",
        _re.IGNORECASE,
    )
    sep_match = history_sep_pattern.search(clean_body)
    if sep_match and sep_match.start() >= 15:
        current_body = clean_body[:sep_match.start()].strip()
        history_body = clean_body[sep_match.start():sep_match.start() + 1500].strip()
    else:
        current_body = clean_body
        history_body = ""

    subject = (email.get("subject") or "").strip()
    from_addr = (email.get("from_addr") or "").strip()
    from_name = (email.get("from_name") or "").strip()
    cli_id = (email.get("cli_id") or "").strip()
    cli_name = (email.get("cli_name") or "").strip()
    cli_full_name = (email.get("cli_full_name") or "").strip()
    customer_info = f"{cli_full_name} ({cli_name}, {cli_id})" if cli_id else "未关联客户"

    system_prompt = (
        "你是 天聚ERP平台的 AI 业务分析助手。分析必须简单明了、言简意赅、结论先行，禁止客套话、背景铺垫和复述邮件原文。"
        "我们面向韩国、欧美、日本等客户做电子元器件贸易，内部岗位编制为："
        "901 AI CEO / 902 需求与风控 / 903 寻源核价采购 / 904 商务报价与单证 / 905 财务核销 / 906 履约物流与售后 / 907 销售营销。"
        "请用简洁专业中文分析邮件，并严格返回合法 JSON 对象（不要加多余解释），字段如下：\n"
        "{\n"
        '  "intent": "邮件类型（如：客户询价(RFQ)/正式订单(PO)/交期催单/付款通知/售后异常/供应商报价/开发信回复/其他）",\n'
        '  "priority": "紧急|高|普通|低",\n'
        '  "summary": "一句话结论（不超过40个汉字），直接说清对方要做什么/要什么，不写寒暄客套",\n'
        '  "key_info": ["最多3条核心硬数据：型号/数量/目标价/交期/单号等，每条不超过18字，没有则空数组，不重复summary"],\n'
        '  "inquiry_lines": ["仅从【当前最新邮件正文】提取本次提及需要询价、采购、补货或售后补发的元器件型号，严禁提取【历史引用邮件】或 Original/From/Sent/原始邮件 之后的历史旧型号！若当前最新正文完全未提及具体元器件型号（如仅确认/催单/致谢），才返回空数组 []。格式严格按「型号 品牌 数量」用单个空格分隔（数量仅保留纯数字不含单位和逗号，品牌未提及时写未知，例如：LTM4644MPY#PBF ADI 70）"],\n'
        '  "risks": ["最多2条真实风险，每条不超过18字（如后缀不全/交期紧/无报价历史），无风险必须返回 []，禁止硬凑"],\n'
        '  "recommended_role": "建议交办岗位（如：902 需求与风控）",\n'
        '  "suggestions": ["最多2条下一步动作，以动词开头，每条不超过20字（如：回复确认交期 / 查询现货报价）"]\n'
        "}"
    )
    user_prompt = (
        f"发件人: {from_name} <{from_addr}>\n"
        f"关联客户: {customer_info}\n"
        f"邮件标题: {subject}\n"
        f"【当前最新邮件正文（仅从此区域提取 inquiry_lines 型号）】:\n{current_body}"
    )
    if history_body:
        user_prompt += f"\n\n【历史引用邮件（仅作背景参考，严禁从中提取 inquiry_lines 型号）】:\n{history_body}"

    ok, reply_text, meta = call_active_ai_agent(
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        max_tokens=3000,
        timeout=90,
        prefer_provider="agy",
        account_id=account_id,
    )
    if not ok:
        return {"success": False, "message": reply_text, "meta": meta}

    # 尝试解析模型返回的 JSON；若模型输出非严格 JSON，降级为纯文本展示
    analysis = None
    cleaned = reply_text.strip()
    fence = _re.search(r"```(?:json)?\s*([\s\S]*?)```", cleaned)
    if fence:
        cleaned = fence.group(1).strip()
    for candidate in (
        cleaned,
        cleaned[cleaned.find("{"):cleaned.rfind("}") + 1] if "{" in cleaned and "}" in cleaned else "",
    ):
        if not candidate:
            continue
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                analysis = parsed
                break
        except Exception:
            continue

    if analysis is None:
        analysis = {
            "intent": "AI 分析结果",
            "priority": "普通",
            "summary": reply_text,
            "key_info": [],
            "inquiry_lines": [],
            "risks": [],
            "recommended_role": "",
            "suggestions": [],
        }
    else:
        raw_lines = analysis.get("inquiry_lines")
        if isinstance(raw_lines, str):
            raw_lines = [ln.strip() for ln in raw_lines.splitlines() if ln.strip()]
        elif isinstance(raw_lines, list):
            raw_lines = [str(ln).strip() for ln in raw_lines if str(ln).strip()]
        else:
            raw_lines = []
        cleaned_lines = [" ".join(ln.split()) for ln in raw_lines if ln]
        # 二次硬过滤：若检测到历史引用区，仅保留确实出现在当前最新正文中的型号，彻底杜绝历史旧型号混入
        if history_body and cleaned_lines:
            cur_norm = _re.sub(r"\s+", "", current_body).upper()
            hist_norm = _re.sub(r"\s+", "", history_body).upper()
            filtered_lines = []
            for ln in cleaned_lines:
                mpn_tok = _re.sub(r"\s+", "", ln.split()[0]).upper()
                if mpn_tok in cur_norm:
                    filtered_lines.append(ln)
                elif mpn_tok not in hist_norm:
                    # 既不在历史区也不在原样正文（如模型做了轻微规范化），保留；仅明确只存在于历史区的才过滤
                    filtered_lines.append(ln)
            cleaned_lines = filtered_lines
        analysis["inquiry_lines"] = cleaned_lines

    # 简洁性硬护栏：即使模型偶发啰嗦，也对展示字段做条数与长度收敛（不改动 inquiry_lines 型号提取）
    def _short_txt(s, max_len):
        t = _re.sub(r"\s+", " ", str(s or "")).strip()
        t = _re.sub(r"^(尊敬的客户您好|您好|你好|感谢来信|感谢您的来信)[，,：:\s]*", "", t)
        if len(t) <= max_len:
            return t
        cut = max(t.rfind(p, 0, max_len + 1) for p in ("。", "；", "，", "；", ",", ";", " "))
        if cut < int(max_len * 0.5):
            cut = max_len - 1
        return t[:cut].rstrip("，,；;。 ") + "…"

    def _short_list(val, max_items, max_len):
        if isinstance(val, str):
            items = [ln.strip() for ln in _re.split(r"[\n;；]+", val) if ln.strip()]
        elif isinstance(val, list):
            items = [str(x).strip() for x in val if str(x or "").strip()]
        else:
            items = []
        return [_short_txt(x, max_len) for x in items[:max_items]]

    analysis["summary"] = _short_txt(analysis.get("summary"), 58)
    analysis["key_info"] = _short_list(analysis.get("key_info"), 3, 26)
    analysis["risks"] = _short_list(analysis.get("risks"), 2, 26)
    analysis["suggestions"] = _short_list(analysis.get("suggestions"), 2, 30)

    from Sills.ai_agent_config import save_mail_analysis_cache
    cached = save_mail_analysis_cache(mail_id, analysis, meta)
    return {
        "success": True,
        "analysis": analysis,
        "meta": meta,
        "analyzed_at": cached.get("analyzed_at", ""),
    }


def _build_mail_reply_context(mail_id: int) -> Optional[dict]:
    """收集邮件回复所需的完整上下文：当前正文、历史往来（含已发送）、真实邮件签名、已有AI分析缓存。"""
    import re as _re
    from Sills.db_mail import get_signature
    from Sills.db_mail_core import _make_content_preview, get_mail_list
    from Sills.ai_agent_config import get_mail_analysis_cache

    email = get_mail_by_id(mail_id)
    if not email:
        return None

    raw_body = email.get("content") or email.get("html_content") or ""
    clean_body = _make_content_preview(raw_body, max_len=2800)
    orig_subject = (email.get("subject") or "").strip()
    from_addr = (email.get("from_addr") or "").strip()
    from_name = (email.get("from_name") or "").strip()
    default_re_subject = orig_subject if orig_subject.lower().startswith("re:") else f"Re: {orig_subject}"

    cli_id = (email.get("cli_id") or "").strip()
    cli_name = (email.get("cli_name") or "").strip()
    cli_full_name = (email.get("cli_full_name") or "").strip()
    customer_hint = f"{cli_full_name} ({cli_name}, {cli_id})" if cli_id else (cli_full_name or cli_name or "未知公司")

    # 1. 动态读取系统配置的真实邮件签名模板
    raw_sig = (get_signature() or "").strip()
    plain_sig = _re.sub(r"<br\s*/?>", "\n", raw_sig, flags=_re.I)
    plain_sig = _re.sub(r"</div>|</p>", "\n", plain_sig, flags=_re.I)
    plain_sig = _re.sub(r"<[^>]+>", "", plain_sig)
    plain_sig = plain_sig.replace("&nbsp;", " ")
    plain_sig = _re.sub(r"\n{3,}", "\n\n", plain_sig).strip()
    has_sal_slot = bool(_re.search(r"公司名\s*姓\+职位|[，,]\s*안녕하세요", raw_sig))
    has_content_slot = ("内容" in raw_sig) or ("Joy Kim입니다" in raw_sig) or ("추가로 문의 사항이" in raw_sig)

    # 2. 抽取历史往来邮件（优先参考我方「已发送」给该联系人的历史回复，用于学习称呼与固定语句）
    def _strip_quote_tail(txt: str, max_len: int = 450) -> str:
        t = _make_content_preview(txt or "", max_len=1200)
        m = _re.search(
            r"(?:-{2,}\s*(?:Original Message|原始邮件)|Original\s*[:：]\s*From|From\s*[:：][^\n]{1,100}\s+(?:Sent|Date)\s*[:：]|发件人\s*[:：][^\n]{1,100}\s+(?:发送时间|日期)\s*[:：])",
            t,
            _re.I,
        )
        if m and m.start() >= 15:
            t = t[:m.start()].strip()
        return t[:max_len].strip()

    sent_samples = []
    recv_samples = []
    if from_addr:
        try:
            sent_res = get_mail_list(page=1, limit=5, is_sent=1, search=from_addr)
            for item in (sent_res.get("items") or []):
                if item.get("id") == mail_id:
                    continue
                snippet = _strip_quote_tail(item.get("content_preview") or "", max_len=480)
                if snippet:
                    dt = str(item.get("sent_at") or item.get("received_at") or "")[:16]
                    sent_samples.append(f"[{dt}] 主题: {item.get('subject') or ''}\n{snippet}")
                if len(sent_samples) >= 3:
                    break
        except Exception:
            pass
        try:
            recv_res = get_mail_list(page=1, limit=4, is_sent=0, search=from_addr)
            for item in (recv_res.get("items") or []):
                if item.get("id") == mail_id:
                    continue
                snippet = _strip_quote_tail(item.get("content_preview") or "", max_len=320)
                if snippet:
                    dt = str(item.get("received_at") or "")[:16]
                    recv_samples.append(f"[{dt}] 主题: {item.get('subject') or ''}\n{snippet}")
                if len(recv_samples) >= 2:
                    break
        except Exception:
            pass

    # 3. 如有已缓存的 AI 分析结果，提取摘要/型号/风险供参考
    analysis_hint = ""
    cached_ai = get_mail_analysis_cache(mail_id)
    if isinstance(cached_ai, dict) and isinstance(cached_ai.get("analysis"), dict):
        ca = cached_ai["analysis"]
        lines = []
        if ca.get("summary"):
            lines.append(f"摘要: {ca.get('summary')}")
        if ca.get("inquiry_lines"):
            lines.append("提取型号: " + "; ".join(str(x) for x in ca.get("inquiry_lines")[:8]))
        if ca.get("risks"):
            lines.append("需确认/风险点: " + "; ".join(str(x) for x in ca.get("risks")[:4]))
        analysis_hint = "\n".join(lines)

    return {
        "email": email,
        "clean_body": clean_body,
        "orig_subject": orig_subject,
        "default_re_subject": default_re_subject,
        "from_addr": from_addr,
        "from_name": from_name,
        "customer_hint": customer_hint,
        "plain_sig": plain_sig,
        "has_sal_slot": has_sal_slot,
        "has_content_slot": has_content_slot,
        "sent_samples": sent_samples,
        "recv_samples": recv_samples,
        "analysis_hint": analysis_hint,
    }


@app.post("/api/mail/{mail_id}/ai-reply-suggest")
async def api_mail_ai_reply_suggest(mail_id: int, request: Request, current_user: dict = Depends(login_required)):
    """点击 AI 回复时，自动结合原邮件、历史往来与邮件签名，先生成可编辑的中文回复要点建议。"""
    import re as _re
    from Sills.ai_agent_config import call_active_ai_agent

    ctx = _build_mail_reply_context(mail_id)
    if not ctx:
        raise HTTPException(status_code=404, detail="邮件不存在")

    account_id = ""
    try:
        data = await request.json()
        if isinstance(data, dict):
            account_id = str(data.get("account_id") or "").strip()
    except Exception:
        pass

    system_prompt = (
        "你是 天聚ERP平台的专业商务邮件助理。\n"
        "现在业务员刚点开「AI 回复」，请先根据当前邮件、与该联系人的历史往来记录以及系统邮件签名，"
        "用**简洁清晰的中文**提出一份可直接编辑修改的回复要点建议（供业务员审核和补充具体价格/交期后再生成正式外语邮件）。\n"
        "要求：\n"
        "1. `suggestion`：严格遵循「**简单明了、先总结后详细、礼貌得体、不卑不亢**」四原则，用简洁自然的中文列出建议回复要点：第一条先给出一句礼貌且明确的核心结论/回复摘要，随后 1~3 条分点列出具体细节（例如：确认型号与数量、核价/交期安排、需客户确认的事项），语气平等专业、不卑不亢。不要使用`【待填】`之类的占位符，也不要写内部风控话术，绝不编造未给出的具体价格或库存数字。\n"
        "2. `detected_salutation`：综合历史已发送邮件中的称呼习惯与对方来信落款，推断出最恰当的对方称呼（如 `에스아이티 강이사님`、`창세이노베이션 윤재환 팀장님`、`アークテイク 小浜様`、`John`），不要带 `안녕하세요` 或逗号。\n"
        "3. `detected_language`：判断最终正式邮件应使用的语言（韩语 / 日语 / 英语 / 中文）。\n"
        "4. `style_note`：一句话简述你从历史对话与签名里识别到的称呼/固定语句习惯（没有历史记录则说明依据当前邮件与签名）。\n"
        "5. 严格返回合法 JSON 对象（不要加多余解释）：\n"
        '{"suggestion": "中文回复要点（多行用\\n换行）", "detected_salutation": "推断称呼", "detected_language": "韩语|日语|英语|中文", "style_note": "一句话说明"}'
    )

    parts = [
        f"【当前邮件】\n关联客户: {ctx['customer_hint']}\n发件人: {ctx['from_name']} <{ctx['from_addr']}>\n标题: {ctx['orig_subject']}\n正文:\n{ctx['clean_body']}"
    ]
    if ctx["analysis_hint"]:
        parts.append(f"【AI 邮件分析参考】\n{ctx['analysis_hint']}")
    if ctx["sent_samples"]:
        parts.append("【我方历史已发送给该联系人的邮件（重点学习称呼与固定语句）】\n" + "\n---\n".join(ctx["sent_samples"]))
    if ctx["recv_samples"]:
        parts.append("【近期收到的该联系人历史邮件】\n" + "\n---\n".join(ctx["recv_samples"]))
    if ctx["plain_sig"]:
        parts.append(f"【当前系统配置的邮件签名模板】\n{ctx['plain_sig']}")

    ok, reply_text, meta = call_active_ai_agent(
        system_prompt=system_prompt,
        user_prompt="\n\n".join(parts),
        max_tokens=2000,
        temperature=0.3,
        timeout=90,
        prefer_provider="agy",
        account_id=account_id,
    )
    if not ok:
        return {"success": False, "message": reply_text, "meta": meta}

    parsed_out = None
    cleaned = reply_text.strip()
    fence = _re.search(r"```(?:json)?\s*([\s\S]*?)```", cleaned)
    if fence:
        cleaned = fence.group(1).strip()
    for candidate in (
        cleaned,
        cleaned[cleaned.find("{"):cleaned.rfind("}") + 1] if "{" in cleaned and "}" in cleaned else "",
    ):
        if not candidate:
            continue
        try:
            obj = json.loads(candidate)
            if isinstance(obj, dict) and obj.get("suggestion"):
                parsed_out = {
                    "suggestion": str(obj.get("suggestion") or "").strip(),
                    "detected_salutation": str(obj.get("detected_salutation") or "").strip(),
                    "detected_language": str(obj.get("detected_language") or "").strip(),
                    "style_note": str(obj.get("style_note") or "").strip(),
                }
                break
        except Exception:
            continue

    if parsed_out is None:
        parsed_out = {
            "suggestion": reply_text.strip(),
            "detected_salutation": "",
            "detected_language": "",
            "style_note": "",
        }

    return {"success": True, "data": parsed_out, "meta": meta}


@app.post("/api/mail/{mail_id}/ai-reply-draft")
async def api_mail_ai_reply_draft(mail_id: int, request: Request, current_user: dict = Depends(login_required)):
    """根据原邮件 + 历史对话 + 真实邮件签名 + 用户修改后的中文要点 + 多轮意见生成回复草稿预览（绝不直接写入草稿箱）。"""
    import re as _re
    from Sills.ai_agent_config import call_active_ai_agent

    ctx = _build_mail_reply_context(mail_id)
    if not ctx:
        raise HTTPException(status_code=404, detail="邮件不存在")

    data = await request.json()
    account_id = str(data.get("account_id") or "").strip()
    instruction = str(data.get("instruction") or "").strip()
    feedback = str(data.get("feedback") or "").strip()
    current_subject = str(data.get("current_subject") or "").strip()
    current_body = str(data.get("current_body") or "").strip()
    history = data.get("history") if isinstance(data.get("history"), list) else []

    if not instruction and not feedback:
        return {"success": False, "message": "请输入想发送的核心内容或修改意见"}

    default_re_subject = ctx["default_re_subject"]
    sig_block = ctx["plain_sig"] or (
        "公司名 姓+职位，안녕하세요\n"
        "홍콩유니콘테크 Joy Kim입니다.\n"
        "内容\n"
        "추가로 문의 사항이 있으시면 언제든지 연락 주시기 바랍니다.\n"
        "오늘도 활기차고 풍요로운 하루 되십시요.\n"
        "감사합니다.\n"
        "김정 올림(Joy Kim) / Unicorn Technology"
    )

    if ctx["has_content_slot"] or ctx["has_sal_slot"]:
        slot_rule = (
            "系统会自动把你的 `salutation` 精准插入签名模板的「，안녕하세요」之前，并把 `body` 精准插入「홍콩유니콘테크 Joy Kim입니다.」之后、「추가로 문의 사항이 있으시면...」之前！\n"
            "因此请严格遵守：\n"
            "1. `salutation`：只填写对方称呼（优先沿用历史已发送邮件中对该联系人的称呼习惯，如 `SIT 강대필 이사님`、`창세이노베이션 윤재환 팀장님`；不要带 `안녕하세요` 或末尾逗号）。\n"
            "2. `body`：只填写夹在中间的核心业务正文！**严禁在开头写 `안녕하세요` 或 `홍콩유니콘테크 Joy Kim입니다`，也严禁在结尾重复输出签名模板里已经自带的 `추가로 문의 사항이...`、`오늘도 활기차고...`、`감사합니다`、落款人姓名、公司名及联系方式**；如历史往来中有针对该客户的业务固定语句（如 100% 原装正品保证、1年质保、标签/包装说明等）且符合本次意图，请自然延续该风格与固定表述。"
        )
    else:
        slot_rule = (
            "系统会在你生成的正文下方自动追加上述签名模板！\n"
            "因此请严格遵守：\n"
            "1. `salutation`：填写恰当的对方称呼（优先沿用历史已发送邮件中对该联系人的称呼习惯）。\n"
            "2. `body`：填写核心业务正文，**不要重复输出签名模板里已有的落款与联系方式**，自然延续历史邮件的语气与固定语句。"
        )

    system_prompt = (
        "你是 天聚ERP平台的专业商务邮件助理。\n"
        f"当前系统配置的真实邮件签名模板如下：\n```\n{sig_block}\n```\n"
        f"{slot_rule}\n"
        "3. 语言严格与原邮件正文及历史往来语言保持一致（韩语/日语/英语/中文），若用户修改意见明确指定语言则以用户为准。**当目标语言为韩语、日语或英语时，正文中严禁出现任何中文字符（包括中文标点`【】`）以及`【待填】`、`[待填]`、`TBD`等占位符！** 若要点中存在未填写具体数值的项目，请自然改写为地道商务表达（如“确认后尽快发正式报价单”或礼貌请对方确认），绝不把占位符直出。\n"
        "4. **写邮件四大核心原则（必须严格遵守）**：\n"
        "   - **简单明了**：短句直达重点，剔除多余铺垫与废话，让收件人一眼看懂；\n"
        "   - **先总结后详细**：正文开头第一句先给出明确的核心结论或回复摘要，然后再分条或分段展开具体细节（型号、价格、数量、交期、后续安排等）；\n"
        "   - **礼貌得体**：使用目标语言地道的商务敬语，语气专业、尊重对方；\n"
        "   - **不卑不亢**：以平等互利的合作伙伴姿态沟通，既不傲慢生硬，也不过度谦卑讨好，展现自身专业度与供应链底气；不暴露公司内部审核/风控话术；严格忠实用户提供的回复要点与事实，绝不编造未提及的数据或承诺。\n"
        "5. 严格返回合法 JSON 对象（不要加多余解释），格式如下：\n"
        '{"subject": "回复邮件标题", "salutation": "对方称呼", "body": "核心业务正文（纯文本用\\n换行）", "note": "一句话说明本版要点/修改点"}'
    )

    parts = [
        f"【当前原邮件】\n关联客户: {ctx['customer_hint']}\n发件人: {ctx['from_name']} <{ctx['from_addr']}>\n标题: {ctx['orig_subject']}\n正文摘要:\n{ctx['clean_body']}",
    ]
    if ctx["sent_samples"]:
        parts.append("【我方历史已发送给该联系人的邮件（请严格参考其中的称呼习惯、敬语风格与常用固定语句）】\n" + "\n---\n".join(ctx["sent_samples"]))
    if ctx["recv_samples"]:
        parts.append("【近期收到的该联系人历史邮件（上下文参考）】\n" + "\n---\n".join(ctx["recv_samples"]))
    if instruction:
        parts.append(f"【用户确认/修改后的回复核心要点（请严格按此内容撰写）】\n{instruction}")
    if current_body:
        parts.append(f"【上一版草稿】\n标题: {current_subject or default_re_subject}\n正文:\n{current_body}")
    if history:
        hist_text = "\n".join(f"- {h}" for h in history[-8:])
        parts.append(f"【此前修改意见记录】\n{hist_text}")
    if feedback:
        parts.append(f"【本轮最新修改意见（请重点落实）】\n{feedback}")

    user_prompt = "\n\n".join(parts)
    ok, reply_text, meta = call_active_ai_agent(
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        max_tokens=2400,
        temperature=0.3,
        timeout=90,
        prefer_provider="agy",
        account_id=account_id,
    )
    if not ok:
        return {"success": False, "message": reply_text, "meta": meta}

    draft = None
    cleaned = reply_text.strip()
    fence = _re.search(r"```(?:json)?\s*([\s\S]*?)```", cleaned)
    if fence:
        cleaned = fence.group(1).strip()
    for candidate in (
        cleaned,
        cleaned[cleaned.find("{"):cleaned.rfind("}") + 1] if "{" in cleaned and "}" in cleaned else "",
    ):
        if not candidate:
            continue
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict) and (parsed.get("body") or parsed.get("subject")):
                draft = {
                    "subject": str(parsed.get("subject") or default_re_subject).strip(),
                    "salutation": str(parsed.get("salutation") or "").strip(),
                    "body": _re.sub(r"[【\[]\s*待填[^】\]]*[】\]]", "", str(parsed.get("body") or "")).strip(),
                    "note": str(parsed.get("note") or "").strip(),
                }
                break
        except Exception:
            continue

    if draft is None:
        draft = {
            "subject": current_subject or default_re_subject,
            "salutation": "",
            "body": reply_text.strip(),
            "note": "已生成回复草稿",
        }

    return {"success": True, "draft": draft, "meta": meta}


@app.get("/api/mail/{mail_id}/suggest-reply")
async def api_mail_suggest_reply(mail_id: int, current_user: dict = Depends(login_required)):
    """AI 建议回复"""
    email = get_mail_by_id(mail_id)
    if not email:
        raise HTTPException(status_code=404, detail="邮件不存在")

    content = email.get("content", "") or email.get("html_content", "")
    sender = email.get("from_addr", "")

    # 解析发件人名称
    sender_name = ""
    if sender:
        from email.utils import parseaddr
        sender_name, _ = parseaddr(sender)

    reply = smart_replier.generate_reply(content, {"client_name": sender_name})
    return {
        "success": True,
        "suggested_reply": reply
    }

# ==================== SmartMail 路由结束 ====================

# ==================== 联系人管理模块（营销） ====================

@app.get("/contact", response_class=HTMLResponse)
async def contact_page(request: Request, current_user: dict = Depends(login_required)):
    """联系人管理页面"""
    from Sills.db_contact import get_contact_countries, get_marketing_stats
    countries = get_contact_countries()
    stats = get_marketing_stats()
    return templates.TemplateResponse("contact.html", {
        "request": request,
        "active_page": "contact",
        "current_user": current_user,
        "countries": countries,
        "stats": stats
    })


@app.get("/api/contact/list")
async def api_contact_list(
    page: int = 1,
    page_size: int = 20,
    search: str = None,
    cli_id: str = None,
    country: str = None,
    is_bounced: int = None,
    is_read: int = None,
    has_sent: int = None,
    prospect_tag: str = None,
    no_prospect_tag: str = None,
    current_user: dict = Depends(login_required)
):
    """获取联系人列表（支持按标识 prospect_tag 筛选，与 stats/export 口径一致）"""
    from Sills.db_contact import get_contact_list
    filters = {}
    if cli_id:
        filters['cli_id'] = cli_id
    if country:
        filters['country'] = country
    if is_bounced is not None:
        filters['is_bounced'] = is_bounced
    if is_read is not None:
        filters['is_read'] = is_read
    if has_sent is not None:
        filters['has_sent'] = has_sent
    # 标识筛选：no_prospect_tag 优先（无标识 = 无prospect关联 或 tag=0）；否则精确匹配 tag
    if no_prospect_tag in ('1', 'true', 'True', 'yes'):
        filters['no_prospect_tag'] = True
    elif prospect_tag is not None and prospect_tag != '':
        filters['prospect_tag'] = prospect_tag

    items, total = get_contact_list(
        page=page,
        page_size=page_size,
        search_kw=search or "",
        filters=filters if filters else None
    )
    return {"items": items, "total": total, "page": page, "page_size": page_size}


@app.get("/api/contact/template")
async def api_contact_template(current_user: dict = Depends(login_required)):
    """下载联系人导入模板"""
    from openpyxl import Workbook
    from fastapi.responses import StreamingResponse
    import io

    wb = Workbook()
    ws = wb.active
    ws.title = "联系人导入模板"
    ws.append(['域名*', '邮箱*', '姓名', '职位', '备注'])
    ws.append(['example.com', 'zhangsan@example.com', '张三', '经理', '备注信息'])
    ws.append(['test.com', 'lisi@test.com', '李四', '总监', ''])

    # 设置列宽
    ws.column_dimensions['A'].width = 20
    ws.column_dimensions['B'].width = 25
    ws.column_dimensions['C'].width = 15
    ws.column_dimensions['D'].width = 15
    ws.column_dimensions['E'].width = 30

    output = io.BytesIO()
    wb.save(output)
    output.seek(0)

    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=contact_template.xlsx"}
    )


@app.get("/api/contact/countries")
async def api_contact_countries(current_user: dict = Depends(login_required)):
    """获取所有国家列表"""
    from Sills.db_contact import get_contact_countries
    return {"countries": get_contact_countries()}


@app.get("/api/contact/stats")
async def api_contact_stats(
    search: str = None,
    cli_id: str = None,
    country: str = None,
    is_bounced: int = None,
    is_read: int = None,
    has_sent: int = None,
    prospect_tag: str = None,
    no_prospect_tag: str = None,
    current_user: dict = Depends(login_required)
):
    """获取营销统计数据（支持按筛选条件联动统计）

    不传参数 → 全表统计（向后兼容）
    传参数 → 5 个数字按筛选范围统计，与 /api/contact/list 筛选逻辑一致
    """
    from Sills.db_contact import get_marketing_stats

    filters = {}
    if cli_id:
        filters['cli_id'] = cli_id
    if country:
        filters['country'] = country
    if is_bounced is not None:
        filters['is_bounced'] = is_bounced
    if is_read is not None:
        filters['is_read'] = is_read
    if has_sent is not None:
        filters['has_sent'] = has_sent
    if no_prospect_tag in ('1', 'true', 'True', 'yes'):
        filters['no_prospect_tag'] = True
    elif prospect_tag is not None and prospect_tag != '':
        filters['prospect_tag'] = prospect_tag

    return get_marketing_stats(
        search_kw=search or "",
        filters=filters if filters else None
    )


@app.get("/api/contact/prospect_tags")
async def api_contact_prospect_tags(current_user: dict = Depends(login_required)):
    """获取所有 prospect.tag 的 distinct 值（用于筛选下拉框，仅 pending 状态）"""
    from Sills.base import get_db_connection
    with get_db_connection() as conn:
        rows = conn.execute(
            "SELECT DISTINCT tag FROM uni_prospect WHERE status = 'pending' "
            "AND tag IS NOT NULL ORDER BY tag"
        ).fetchall()
    tags = [r['tag'] if isinstance(r, dict) or hasattr(r, 'keys') else r[0] for r in rows]
    return {"tags": tags}


@app.get("/api/contact/export")
async def api_contact_export(
    search: str = None,
    cli_id: str = None,
    country: str = None,
    is_bounced: int = None,
    is_read: int = None,
    has_sent: int = None,
    prospect_tag: str = None,
    no_prospect_tag: str = None,
    current_user: dict = Depends(login_required)
):
    """导出联系人为 Excel（支持按筛选条件导出，与列表页筛选逻辑一致）

    不传任何参数 → 全量导出（向后兼容）
    传参数 → 按 /api/contact/list 相同的筛选规则导出匹配的联系人

    导出字段：域名、邮箱、姓名、职位、备注、发送、退信、已读、状态、国家、标识
    - 国家：与列表页一致，优先 c.country，空则回退 prospect.country（Python || 语义）
    - 标识：prospect.tag（无 prospect 关联时为空）
    """
    from openpyxl import Workbook
    from fastapi.responses import StreamingResponse
    from Sills.db_contact import get_contact_list
    from urllib.parse import quote
    from datetime import datetime
    import io

    # 构建与 list 一致的 filters
    filters = {}
    if cli_id:
        filters['cli_id'] = cli_id
    if country:
        filters['country'] = country
    if is_bounced is not None:
        filters['is_bounced'] = is_bounced
    if is_read is not None:
        filters['is_read'] = is_read
    if has_sent is not None:
        filters['has_sent'] = has_sent
    # 标识筛选：no_prospect_tag 优先
    if no_prospect_tag in ('1', 'true', 'True', 'yes'):
        filters['no_prospect_tag'] = True
    elif prospect_tag is not None and prospect_tag != '':
        filters['prospect_tag'] = prospect_tag

    # 复用 get_contact_list 取数据（page_size 设大值导出全部匹配）
    # 国家用 Python || 回退（修复 Bug A：原 SQL COALESCE 不把空字符串 '' 当 NULL）
    rows, total = get_contact_list(
        page=1, page_size=1000000,
        search_kw=search or "",
        filters=filters if filters else None
    )

    wb = Workbook()
    ws = wb.active
    ws.title = "联系人导出"
    ws.append(['域名*', '邮箱*', '姓名', '职位', '备注', '发送', '退信', '已读', '状态', '国家', '标识'])

    for r in rows:
        # 状态：与列表页一致，is_bounced=退信，send_count>0=已发送，可叠加
        status_parts = []
        if r.get('is_bounced'):
            status_parts.append('退信')
        if (r.get('send_count') or 0) > 0:
            status_parts.append('已发送')
        status = ' '.join(status_parts) if status_parts else '未发送'

        # 国家：与列表页前端一致 c.country || prospect_country（'' 视为 falsy 回退）
        country_val = r.get('country') or r.get('prospect_country') or ''
        # 标识：prospect.tag（无 prospect 关联时为空）
        tag_val = r.get('prospect_tag') if r.get('prospect_tag') not in (None, '') else ''

        ws.append([
            r.get('domain') or '',
            r.get('email') or '',
            r.get('contact_name') or '',
            r.get('position') or '',
            r.get('remark') or '',
            r.get('send_count') or 0,
            '是' if r.get('is_bounced') else '否',
            '是' if r.get('is_read') else '否',
            status,
            country_val,
            tag_val,
        ])

    # 列宽
    ws.column_dimensions['A'].width = 20
    ws.column_dimensions['B'].width = 25
    ws.column_dimensions['C'].width = 15
    ws.column_dimensions['D'].width = 15
    ws.column_dimensions['E'].width = 30
    ws.column_dimensions['F'].width = 10
    ws.column_dimensions['G'].width = 8
    ws.column_dimensions['H'].width = 8
    ws.column_dimensions['I'].width = 12
    ws.column_dimensions['J'].width = 15
    ws.column_dimensions['K'].width = 8

    output = io.BytesIO()
    wb.save(output)
    output.seek(0)

    # 文件名按确认方案：contacts_export_YYYYMMDDHHMM_共N条.xlsx
    # 同时提供 ASCII fallback，兼容不识别 RFC 5987 filename* 的浏览器/下载器
    ts = datetime.now().strftime('%Y%m%d%H%M')
    filename_utf8 = f"contacts_export_{ts}_共{len(rows)}条.xlsx"
    filename_ascii = f"contacts_export_{ts}_{len(rows)}.xlsx"
    encoded_filename = quote(filename_utf8)

    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": (
                f'attachment; filename="{filename_ascii}"; '
                f"filename*=UTF-8''{encoded_filename}"
            )
        }
    )


@app.get("/api/contact/{contact_id}")
async def api_contact_get(contact_id: str, current_user: dict = Depends(login_required)):
    """获取联系人详情"""
    from Sills.db_contact import get_contact_by_id
    contact = get_contact_by_id(contact_id)
    if not contact:
        raise HTTPException(status_code=404, detail="联系人不存在")
    return contact


@app.post("/api/contact/add")
async def api_contact_add(request: Request, current_user: dict = Depends(login_required)):
    """添加联系人"""
    from Sills.db_contact import add_contact
    data = await request.json()
    success, message = add_contact(data)
    return {"success": success, "message": message}


@app.post("/api/contact/update")
async def api_contact_update(request: Request, current_user: dict = Depends(login_required)):
    """更新联系人"""
    from Sills.db_contact import update_contact
    data = await request.json()
    contact_id = data.get('contact_id')
    if not contact_id:
        return {"success": False, "message": "缺少联系人ID"}

    # 移除不应更新的字段
    update_data = {k: v for k, v in data.items() if k != 'contact_id'}
    success, message = update_contact(contact_id, update_data)
    return {"success": success, "message": message}


@app.post("/api/contact/delete")
async def api_contact_delete(request: Request, current_user: dict = Depends(login_required)):
    """删除联系人"""
    from Sills.db_contact import delete_contact
    data = await request.json()
    contact_id = data.get('contact_id')
    if not contact_id:
        return {"success": False, "message": "缺少联系人ID"}
    success, message = delete_contact(contact_id)
    return {"success": success, "message": message}


@app.post("/api/contact/batch_delete")
async def api_contact_batch_delete(request: Request, current_user: dict = Depends(login_required)):
    """批量删除联系人"""
    from Sills.db_contact import batch_delete_contacts
    data = await request.json()
    contact_ids = data.get('contact_ids', [])
    deleted, failed, message = batch_delete_contacts(contact_ids)
    return {"success": True, "deleted": deleted, "failed": failed, "message": message}


@app.post("/api/contact/clear_all")
async def api_contact_clear_all(current_user: dict = Depends(login_required)):
    """清空所有联系人"""
    from Sills.base import get_db_connection
    with get_db_connection() as conn:
        deleted = conn.execute("SELECT COUNT(*) FROM uni_contact").fetchone()[0]
        conn.execute("DELETE FROM uni_contact")
        conn.commit()
    return {"success": True, "deleted": deleted}


@app.post("/api/contact/import")
async def api_contact_import(request: Request, current_user: dict = Depends(login_required)):
    """批量导入联系人（支持文本和JSON数组）"""
    from Sills.db_contact import batch_import_contacts
    import re
    data = await request.json()
    auto_create_cli = data.get('auto_create_cli', False)

    # 支持两种格式：contacts数组或data文本
    contacts = data.get('contacts', [])
    if not contacts and data.get('data'):
        text = data.get('data', '')

        # 第一步：清理引号和回车符
        text = text.replace('"', '').replace("'", "").replace('\r', '')

        # 第二步：将连续多个空格/制表符替换为单个制表符
        text = re.sub(r'[ \t]{2,}', '\t', text)

        # 第三步：智能合并跨行数据
        # Excel复制时，带引号的单元格会导致换行，需要合并
        lines = text.strip().split('\n')
        merged_lines = []
        i = 0
        while i < len(lines):
            line = lines[i].strip()
            if not line:
                i += 1
                continue

            # 检查当前行是否缺少邮箱（只有域名，没有@）
            parts = line.split('\t') if '\t' in line else line.split(',')
            has_email = any('@' in p for p in parts)

            if not has_email and i + 1 < len(lines):
                # 当前行没有邮箱，检查下一行是否是邮箱
                next_line = lines[i + 1].strip()
                if '@' in next_line and ('@' in next_line.split('\t')[0] if '\t' in next_line else '@' in next_line.split(',')[0]):
                    # 下一行是邮箱，合并
                    line = line + '\t' + next_line
                    i += 2
                    merged_lines.append(line)
                    continue

            merged_lines.append(line)
            i += 1

        # 第四步：解析合并后的行
        for line in merged_lines:
            line = line.strip()
            if not line:
                continue
            parts = line.split('\t') if '\t' in line else line.split(',')
            # 清理每个字段内的换行符
            parts = [p.strip().replace('\n', '').replace('\r', '') for p in parts]

            # 需要至少2个字段，且第二个字段是有效邮箱
            if len(parts) >= 2:
                domain = parts[0] if len(parts) > 0 else ''
                email = parts[1] if len(parts) > 1 else ''

                # 验证邮箱格式
                if email and '@' in email:
                    contacts.append({
                        'domain': domain,
                        'email': email,
                        'contact_name': parts[2] if len(parts) > 2 else '',
                        'position': parts[3] if len(parts) > 3 else '',
                        'remark': parts[4] if len(parts) > 4 else ''
                    })

    if not contacts:
        return {"success": False, "message": "未提供数据"}

    success_count, skipped_count, errors, new_clients = batch_import_contacts(contacts, auto_create_cli)
    return {
        "success": True,
        "imported": success_count,
        "skipped": skipped_count,
        "errors": errors[:10] if errors else [],
        "new_clients": new_clients
    }


@app.post("/api/contact/import/file")
async def api_contact_import_file(request: Request, current_user: dict = Depends(login_required)):
    """通过Excel文件批量导入联系人"""
    import io
    from fastapi import UploadFile, File
    from openpyxl import load_workbook
    from Sills.db_contact import batch_import_contacts

    print("===== 联系人文件导入开始 =====")
    print(f"用户: {current_user}")

    form = await request.form()
    print(f"FormData keys: {list(form.keys())}")
    file = form.get('file')
    if not file:
        print("错误: 未上传文件")
        return {"success": False, "message": "未上传文件"}

    print(f"文件名: {file.filename if hasattr(file, 'filename') else 'unknown'}")

    try:
        contents = await file.read()
        print(f"文件大小: {len(contents)} bytes")
        wb = load_workbook(io.BytesIO(contents))
        ws = wb.active
        print(f"Sheet名称: {ws.title}, 行数: {ws.max_row}, 列数: {ws.max_column}")

        # 打印表头
        header_row = [cell.value for cell in ws[1]]
        print(f"表头: {header_row}")

        contacts = []
        row_num = 2
        for row in ws.iter_rows(min_row=2, values_only=True):  # 跳过标题行
            if not row or len(row) < 2 or not row[1]:  # 邮箱为空跳过
                row_num += 1
                continue
            # 安全获取每个字段，避免索引越界
            contact = {
                'domain': str(row[0]).strip() if len(row) > 0 and row[0] else '',
                'email': str(row[1]).strip() if len(row) > 1 and row[1] else '',
                'contact_name': str(row[2]).strip() if len(row) > 2 and row[2] else '',
                'position': str(row[3]).strip() if len(row) > 3 and row[3] else '',
                'phone': str(row[4]).strip() if len(row) > 4 and row[4] else '',
                'remark': str(row[5]).strip() if len(row) > 5 and row[5] else ''
            }
            contacts.append(contact)
            row_num += 1

        print(f"解析出的联系人数量: {len(contacts)}")
        if not contacts:
            print("错误: 文件中没有有效数据")
            return {"success": False, "message": "文件中没有有效数据"}

        print("调用 batch_import_contacts...")
        success_count, skipped_count, errors, new_clients = batch_import_contacts(contacts, False)
        print(f"导入结果: 成功={success_count}, 跳过={skipped_count}, 错误={errors}, 新客户={new_clients}")
        print("===== 联系人文件导入结束 =====")
        return {
            "success": True,
            "imported": success_count,
            "skipped": skipped_count,
            "errors": errors[:10] if errors else [],
            "new_clients": new_clients
        }
    except Exception as e:
        import traceback
        print("===== 联系人导入异常 =====")
        traceback.print_exc()
        print(f"错误类型: {type(e).__name__}")
        print(f"错误信息: {str(e)}")
        print("===== 异常结束 =====")
        return {"success": False, "message": f"解析文件失败: {str(e)}"}


# ==================== 待开发客户(Prospect)模块 ====================

@app.get("/api/prospect/list")
async def api_prospect_list(
    page: int = 1,
    page_size: int = 20,
    search: str = None,
    country: str = None,
    status: str = None,
    tag: str = None,
    is_public: int = None,
    current_user: dict = Depends(login_required)
):
    """获取Prospect列表（支持按标识 tag 筛选）"""
    from Sills.db_prospect import get_prospect_list, get_prospect_stats
    filters = {}
    if country:
        filters['country'] = country
    if status:
        filters['status'] = status
    # 标识筛选：tag=0 视为"无标识"，其他值精确匹配
    if tag is not None and tag != '':
        filters['tag'] = tag
    if is_public is not None:
        filters['is_public'] = is_public

    prospects, total = get_prospect_list(page, page_size, search or "", filters)
    stats = get_prospect_stats()
    return {"success": True, "prospects": prospects, "total": total, "stats": stats}


# ========== 数据同步 API ==========
@app.post("/api/sync/start")
async def api_sync_start(current_user: dict = Depends(login_required)):
    """开始数据同步（异步执行）"""
    from Sills.db_sync import run_sync_async
    success, message = run_sync_async()
    return {"success": success, "message": message}


@app.get("/api/sync/status")
async def api_sync_status(current_user: dict = Depends(login_required)):
    """获取同步状态和进度"""
    from Sills.db_sync import get_sync_status
    return get_sync_status()


@app.post("/api/sync/stop")
async def api_sync_stop(current_user: dict = Depends(login_required)):
    """停止同步"""
    from Sills.db_sync import stop_sync
    stop_sync()
    return {"success": True, "message": "同步已停止"}


@app.get("/api/contact/template")
async def api_contact_template(current_user: dict = Depends(login_required)):
    """下载联系人导入模板"""
    from openpyxl import Workbook
    from fastapi.responses import StreamingResponse
    import io

    wb = Workbook()
    ws = wb.active
    ws.title = "联系人导入模板"
    ws.append(['域名', '邮箱*', '姓名', '职位', '电话', '备注'])
    ws.append(['samsung.com', 'john@samsung.com', 'John Doe', 'Manager', '+82-10-1234-5678', '重要客户'])
    ws.append(['lg.com', 'jane@lg.com', 'Jane Smith', 'Director', '+1-555-123-4567', '潜在客户'])

    # 设置列宽
    ws.column_dimensions['A'].width = 18
    ws.column_dimensions['B'].width = 25
    ws.column_dimensions['C'].width = 15
    ws.column_dimensions['D'].width = 12
    ws.column_dimensions['E'].width = 18
    ws.column_dimensions['F'].width = 20

    output = io.BytesIO()
    wb.save(output)
    output.seek(0)

    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=contact_template.xlsx"}
    )


@app.get("/api/prospect/template")
async def api_prospect_template(current_user: dict = Depends(login_required)):
    """下载Prospect导入模板"""
    from openpyxl import Workbook
    from openpyxl.comments import Comment
    from fastapi.responses import StreamingResponse
    import io
    from urllib.parse import quote

    wb = Workbook()
    ws = wb.active
    ws.title = "Prospect导入模板"
    # 模板字段（10列，倒数第二列为状态、最后一列为标识）：与 /api/prospect/export 完全对齐
    # 状态值可填：待开发 / 已转化 / 无效；留空默认 待开发
    # 标识：用户自定义整数标识，默认 0
    # 注意：导入"已转化"时会按域名自动匹配已有客户，匹配不到则降级为"待开发"
    ws.append(['客户名称*', '公司网站', '域名*', '国家', '主要业务', '业务明细', '价值分级(1-3)', '备注', '状态', '标识'])
    ws.append(['示例公司', 'https://example.com', 'example.com', '中国', '电子元器件', '半导体分销', '2', '备注信息', '待开发', '0'])

    # 给状态表头加批注，告诉用户取值范围
    ws['I1'].comment = Comment(
        "状态取值：待开发 / 已转化 / 无效\n留空默认为 待开发\n注意：导入'已转化'时按域名自动匹配客户，未匹配到则降级为'待开发'",
        "System"
    )
    # 给标识表头加批注
    ws['J1'].comment = Comment(
        "标识：用户自定义整数（默认 0），用于区分/分组客户\n例：0=普通  1=重点  2=已联系...",
        "System"
    )

    # 设置列宽
    ws.column_dimensions['A'].width = 20
    ws.column_dimensions['B'].width = 25
    ws.column_dimensions['C'].width = 20
    ws.column_dimensions['D'].width = 15
    ws.column_dimensions['E'].width = 15
    ws.column_dimensions['F'].width = 20
    ws.column_dimensions['G'].width = 15
    ws.column_dimensions['H'].width = 30
    ws.column_dimensions['I'].width = 12
    ws.column_dimensions['J'].width = 10

    output = io.BytesIO()
    wb.save(output)
    output.seek(0)

    filename_utf8 = "prospect_template.xlsx"
    filename_ascii = "prospect_template.xlsx"
    encoded_filename = quote(filename_utf8)
    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": (
                f'attachment; filename="{filename_ascii}"; '
                f"filename*=UTF-8''{encoded_filename}"
            )
        }
    )


@app.get("/api/prospect/stats")
async def api_prospect_stats(current_user: dict = Depends(login_required)):
    """获取Prospect统计数据"""
    from Sills.db_prospect import get_prospect_stats
    return {"success": True, **get_prospect_stats()}


@app.get("/api/prospect/countries")
async def api_prospect_countries(current_user: dict = Depends(login_required)):
    """获取Prospect国家列表"""
    from Sills.db_prospect import get_prospect_countries
    return {"success": True, "countries": get_prospect_countries()}


@app.get("/api/prospect/export")
async def api_prospect_export(current_user: dict = Depends(login_required)):
    """导出所有待开发客户为Excel"""
    from Sills.db_prospect import get_prospect_list
    from openpyxl import Workbook
    from openpyxl.styles import Font, Alignment, PatternFill

    # 获取全部数据（按 created_at DESC 排序，由 get_prospect_list 内部处理）
    prospects, _total = get_prospect_list(page=1, page_size=100000, search_kw="", filters=None)

    wb = Workbook()
    ws = wb.active
    ws.title = "待开发客户"

    # 表头（与页面展示及业务要求一致）
    headers = [
        "客户名称*", "公司网站", "域名*", "国家",
        "主要业务", "业务明细", "价值分级(1-3)", "备注", "状态", "标识"
    ]
    ws.append(headers)

    # 表头样式
    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill(start_color="4472C4", end_color="4472C4", fill_type="solid")
    header_align = Alignment(horizontal="center", vertical="center")
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = header_align

    # 状态映射
    status_map = {
        'pending': '待开发',
        'converted': '已转化',
        'invalid': '无效',
    }

    # 数据行
    for p in prospects:
        status_raw = p.get('status') or 'pending'
        status_text = status_map.get(status_raw, status_raw)
        ws.append([
            p.get('prospect_name') or '',
            p.get('company_website') or '',
            p.get('domain') or '',
            p.get('country') or '',
            p.get('business_type') or '',
            p.get('business_detail') or '',
            p.get('value_level') if p.get('value_level') not in (None, '', 0) else '',
            p.get('remark') or '',
            status_text,
            p.get('tag') if p.get('tag') not in (None, '') else 0,
        ])

    # 列宽
    col_widths = [25, 30, 25, 12, 20, 30, 14, 30, 10, 10]
    for i, w in enumerate(col_widths, start=1):
        ws.column_dimensions[chr(64 + i)].width = w

    # 冻结首行
    ws.freeze_panes = "A2"

    output = io.BytesIO()
    wb.save(output)
    output.seek(0)

    from urllib.parse import quote
    ts = datetime.now().strftime('%Y%m%d_%H%M%S')
    filename_utf8 = f"待开发客户_{ts}.xlsx"
    filename_ascii = f"prospects_export_{ts}.xlsx"
    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": (
                f'attachment; filename="{filename_ascii}"; '
                f"filename*=UTF-8''{quote(filename_utf8)}"
            )
        }
    )


@app.get("/api/prospect/{prospect_id}")
async def api_prospect_get(prospect_id: str, current_user: dict = Depends(login_required)):
    """获取单个Prospect详情"""
    from Sills.db_prospect import get_prospect_by_id
    prospect = get_prospect_by_id(prospect_id)
    if not prospect:
        return {"success": False, "message": "Prospect不存在"}
    return {"success": True, "prospect": prospect}


@app.post("/api/prospect/update")
async def api_prospect_update(request: Request, current_user: dict = Depends(login_required)):
    """更新Prospect"""
    from Sills.db_prospect import update_prospect
    data = await request.json()
    prospect_id = data.get('prospect_id')
    if not prospect_id:
        return {"success": False, "message": "缺少prospect_id"}
    ok, msg = update_prospect(prospect_id, data)
    return {"success": ok, "message": msg}


@app.post("/api/prospect/delete")
async def api_prospect_delete(request: Request, current_user: dict = Depends(login_required)):
    """删除Prospect"""
    from Sills.db_prospect import delete_prospect
    data = await request.json()
    prospect_id = data.get('prospect_id')
    if not prospect_id:
        return {"success": False, "message": "缺少prospect_id"}
    ok, msg = delete_prospect(prospect_id)
    return {"success": ok, "message": msg}


@app.post("/api/prospect/batch_delete")
async def api_prospect_batch_delete(request: Request, current_user: dict = Depends(login_required)):
    """批量删除Prospect"""
    from Sills.db_prospect import batch_delete_prospects
    print("===== Prospect批量删除开始 =====")
    data = await request.json()
    print(f"请求数据: {data}")
    prospect_ids = data.get('prospect_ids', [])
    print(f"要删除的ID列表: {prospect_ids}")
    if not prospect_ids:
        print("错误: 未选择任何记录")
        return {"success": False, "message": "未选择任何记录"}

    print("调用 batch_delete_prospects...")
    ok, msg = batch_delete_prospects(prospect_ids)
    print(f"删除结果: ok={ok}, msg={msg}")

    if msg is None or msg == '':
        msg = "删除操作返回空消息"
        print(f"消息为空，设置为: {msg}")

    print(f"返回: success={ok}, message={msg}")
    print("===== Prospect批量删除结束 =====")
    return {"success": ok, "message": msg}


@app.post("/api/prospect/clear_all")
async def api_prospect_clear_all(current_user: dict = Depends(login_required)):
    """清空所有Prospect"""
    from Sills.base import get_db_connection
    with get_db_connection() as conn:
        deleted = conn.execute("SELECT COUNT(*) FROM uni_prospect").fetchone()[0]
        conn.execute("DELETE FROM uni_prospect")
        conn.commit()
    return {"success": True, "deleted": deleted}


@app.post("/api/prospect/add")
async def api_prospect_add(request: Request, current_user: dict = Depends(login_required)):
    """添加Prospect"""
    from Sills.db_prospect import add_prospect
    data = await request.json()
    ok, msg = add_prospect(data)
    return {"success": ok, "message": msg}


@app.post("/api/prospect/import")
async def api_prospect_import(request: Request, current_user: dict = Depends(login_required)):
    """批量导入Prospect"""
    from Sills.db_prospect import import_prospects
    from openpyxl import load_workbook
    import io

    print("===== Prospect文件导入开始 =====")
    print(f"用户: {current_user}")

    form = await request.form()
    print(f"FormData keys: {list(form.keys())}")
    file = form.get('file')
    if not file:
        print("错误: 未上传文件")
        return {"success": False, "message": "未上传文件"}

    print(f"文件名: {file.filename if hasattr(file, 'filename') else 'unknown'}")

    try:
        content = await file.read()
        print(f"文件大小: {len(content)} bytes")
        wb = load_workbook(io.BytesIO(content))
        ws = wb.active
        print(f"Sheet名称: {ws.title}, 行数: {ws.max_row}, 列数: {ws.max_column}")

        # 打印表头
        header_row = [cell.value for cell in ws[1]]
        print(f"表头: {header_row}")

        # 解析Excel数据
        # 状态中文→英文映射；不识别的值或空都降级为 pending
        # 注意：导入"已转化"时会按 domain 自动匹配 cli_id，匹配不到则降级为 pending
        STATUS_MAP = {
            '待开发': 'pending', 'pending': 'pending', '': 'pending',
            '已转化': 'converted', 'converted': 'converted',
            '无效': 'invalid', 'invalid': 'invalid',
        }
        data_list = []
        downgraded_rows = []  # 收集被降级的行号，最后并入 errors 提示用户
        row_num = 2
        for row in ws.iter_rows(min_row=2, values_only=True):
            print(f"第{row_num}行数据: {row}")
            if not row or not row[0]:
                print(f"  -> 跳过: 数据为空或客户名称为空")
                row_num += 1
                continue
            # 状态列（第9列，索引8）—— 模板没有这列时 row 长度可能 <9，兼容旧模板
            raw_status = ''
            if len(row) >= 9 and row[8] is not None:
                raw_status = str(row[8]).strip()
            mapped = STATUS_MAP.get(raw_status, 'pending')
            if mapped == 'converted_blocked':
                downgraded_rows.append(row_num)
                mapped = 'pending'

            item = {
                'prospect_name': str(row[0] or '').strip(),
                'company_website': str(row[1] or '').strip(),
                'domain': str(row[2] or '').strip(),
                'country': str(row[3] or '').strip(),
                'business_type': str(row[4] or '').strip(),
                'business_detail': str(row[5] or '').strip(),
                'value_level': row[6] if row[6] else 0,
                'remark': str(row[7] or '').strip(),
                'status': mapped,
                # 第10列：标识（兼容旧模板没有此列的情况）
                'tag': (row[9] if len(row) >= 10 and row[9] not in (None, '') else 0),
            }
            print(f"  -> 解析结果: {item}")
            data_list.append(item)
            row_num += 1

        print(f"解析出的数据数量: {len(data_list)}")
        if not data_list:
            print("错误: 文件中没有有效数据")
            return {"success": False, "message": "文件中没有有效数据"}

        print("调用 import_prospects...")
        imported, skipped, errors = import_prospects(data_list)
        # 把"已转化降级"提示并入 errors 列表返回给前端
        if downgraded_rows:
            errors = [
                f"行 {n}: 状态'已转化'已自动降级为'待开发'（请通过页面转化操作创建客户）"
                for n in downgraded_rows
            ] + errors
        print(f"导入结果: 成功={imported}, 跳过={skipped}, 错误={errors}")

        # 导入后自动刷新关联联系人数量
        if imported > 0:
            from Sills.db_prospect import refresh_all_contact_counts
            refresh_all_contact_counts()
            print("已自动刷新关联联系人数量")

        print("===== Prospect文件导入结束 =====")
        return {
            "success": True,
            "imported": imported,
            "skipped": skipped,
            "errors": errors[:20] if errors else []
        }
    except Exception as e:
        import traceback
        print("===== Prospect导入异常 =====")
        traceback.print_exc()
        print(f"错误类型: {type(e).__name__}")
        print(f"错误信息: {str(e)}")
        print("===== 异常结束 =====")
        return {"success": False, "message": f"解析文件失败: {str(e)}"}


@app.post("/api/prospect/import/text")
async def api_prospect_import_text(request: Request, current_user: dict = Depends(login_required)):
    """批量导入Prospect (文本格式)"""
    from Sills.db_prospect import import_prospects

    data = await request.json()
    data_list = data.get('data_list', [])

    if not data_list:
        return {"success": False, "message": "未提供数据"}

    imported, skipped, errors = import_prospects(data_list)
    return {
        "success": True,
        "imported": imported,
        "skipped": skipped,
        "errors": errors[:10] if errors else []
    }


@app.post("/api/prospect/convert")
async def api_prospect_convert(request: Request, current_user: dict = Depends(login_required)):
    """将Prospect转化为CLI客户"""
    from Sills.db_prospect import convert_prospect_to_cli
    data = await request.json()
    prospect_id = data.get('prospect_id')
    if not prospect_id:
        return {"success": False, "message": "缺少prospect_id"}

    ok, result = convert_prospect_to_cli(prospect_id)
    if ok and isinstance(result, dict):
        return {"success": True, "message": "转化成功", **result}
    return {"success": ok, "message": result}


@app.post("/api/prospect/refresh_counts")
async def api_prospect_refresh_counts(current_user: dict = Depends(login_required)):
    """刷新所有Prospect的关联联系人数量"""
    from Sills.db_prospect import refresh_all_contact_counts
    updated = refresh_all_contact_counts()
    return {"success": True, "message": f"已更新 {updated} 条记录的联系人数量"}


# ==================== 开发信管理模块 (Email Task Manager) ====================
# 替换原有Marketing模块,支持任务管理、联系人组、发件人账号等功能

from Sills.db_contact_group import (
    get_group_list, get_group_by_id, add_group, update_group, delete_group,
    get_group_contacts, get_all_groups_contacts, refresh_all_groups_contact_count
)
from Sills.db_email_account import (
    get_account_list, get_account_by_id, get_account_by_email,
    add_account, update_account, delete_account, reset_daily_count,
    can_send_today, get_smtp_server_for_email
)
from Sills.db_email_task import (
    get_task_list, get_task_by_id, get_active_task, has_running_task,
    create_task, start_task, update_task_progress, cancel_task,
    complete_task, get_task_progress, get_task_contacts,
    delete_task, delete_tasks_batch,
    get_task_contacts_with_excluded, exclude_task_contact, restore_task_contact
)
from Sills.db_email_template import (
    get_template_list, get_template_by_id, create_template,
    update_template, delete_template, delete_templates_batch,
    prune_templates
)
from Sills.db_email_log import (
    get_task_logs, get_failed_logs, get_task_stats
)
from Sills.email_sender import (
    start_email_worker, send_test_email
)


# ==================== 联系人组管理 ====================

@app.get("/api/group/list")
async def api_group_list(
    page: int = 1,
    page_size: int = 20,
    search: str = None,
    current_user: dict = Depends(login_required)
):
    """获取联系人组列表"""
    groups, total = get_group_list(page, page_size, search or "")
    return {"success": True, "groups": groups, "total": total, "page": page, "page_size": page_size}


@app.post("/api/group/add")
async def api_group_add(request: Request, current_user: dict = Depends(login_required)):
    """添加联系人组"""
    data = await request.json()
    group_name = data.get('group_name', '')
    filter_criteria = data.get('filter_criteria', {})

    success, message = add_group(group_name, filter_criteria)
    return {"success": success, "message": message}


@app.post("/api/group/delete")
async def api_group_delete(request: Request, current_user: dict = Depends(login_required)):
    """删除联系人组"""
    data = await request.json()
    group_id = data.get('group_id', '')

    success, message = delete_group(group_id)
    return {"success": success, "message": message}


@app.post("/api/group/update")
async def api_group_update(request: Request, current_user: dict = Depends(login_required)):
    """更新联系人组"""
    data = await request.json()
    group_id = data.get('group_id', '')
    group_name = data.get('group_name', '')
    filter_criteria = data.get('filter_criteria', {})

    success, message = update_group(group_id, group_name, filter_criteria)
    return {"success": success, "message": message}


@app.post("/api/group/refresh")
async def api_group_refresh(current_user: dict = Depends(login_required)):
    """全量刷新所有联系人组的联系人数量"""
    success, message, stats = refresh_all_groups_contact_count()
    return {"success": success, "message": message, "stats": stats}


# ==================== 客户组管理 ====================

@app.get("/api/cli_group/options")
async def api_cli_group_options(current_user: dict = Depends(login_required)):
    """获取客户组筛选选项（region和credit_level列表）"""
    from Sills.db_contact_group import get_cli_regions, get_cli_credit_levels
    regions = get_cli_regions()
    credit_levels = get_cli_credit_levels()
    return {"success": True, "regions": regions, "credit_levels": credit_levels}


@app.post("/api/cli_group/count")
async def api_cli_group_count(request: Request, current_user: dict = Depends(login_required)):
    """预览客户组筛选条件的联系人数量"""
    from Sills.db_contact_group import count_cli_group_contacts
    data = await request.json()
    criteria = {
        'credit_levels': data.get('credit_levels', []),
        'regions': data.get('regions', []),
        'cli_name': data.get('cli_name', ''),
        'is_key': data.get('is_key', ''),
        'status': data.get('status', '')
    }
    count = count_cli_group_contacts(criteria)
    return {"success": True, "count": count}


@app.post("/api/cli_group/add")
async def api_cli_group_add(request: Request, current_user: dict = Depends(login_required)):
    """添加客户组"""
    from Sills.db_contact_group import add_cli_group
    data = await request.json()
    group_name = data.get('group_name', '')
    criteria = {
        'credit_levels': data.get('credit_levels', []),
        'regions': data.get('regions', []),
        'cli_name': data.get('cli_name', ''),
        'is_key': data.get('is_key', ''),
        'status': data.get('status', '')
    }
    description = data.get('description', '')

    success, message = add_cli_group(group_name, criteria, description)
    return {"success": success, "message": message}


@app.post("/api/cli_group/update")
async def api_cli_group_update(request: Request, current_user: dict = Depends(login_required)):
    """更新客户组"""
    from Sills.db_contact_group import update_cli_group
    data = await request.json()
    group_id = data.get('group_id', '')
    group_name = data.get('group_name')
    has_criteria = any(k in data for k in ('credit_levels', 'regions', 'cli_name', 'is_key', 'status'))
    criteria = {
        'credit_levels': data.get('credit_levels', []),
        'regions': data.get('regions', []),
        'cli_name': data.get('cli_name', ''),
        'is_key': data.get('is_key', ''),
        'status': data.get('status', '')
    } if has_criteria else None
    description = data.get('description')

    success, message = update_cli_group(group_id, group_name, criteria, description)
    return {"success": success, "message": message}


@app.get("/api/cli_group/{group_id}/preview")
async def api_cli_group_preview(
    group_id: str,
    page: int = 1,
    page_size: int = 100,
    current_user: dict = Depends(login_required)
):
    """预览客户组联系人"""
    from Sills.db_contact_group import get_group_by_id, get_cli_group_contacts
    import json
    group = get_group_by_id(group_id)
    if not group or group.get('group_type') != 'cli_group':
        return {"success": False, "message": "客户组不存在"}

    criteria = json.loads(group.get('filter_criteria', '{}') or '{}')
    contacts, total = get_cli_group_contacts(criteria, page, page_size)
    return {"success": True, "contacts": contacts, "total": total}


@app.get("/api/cli_group/{group_id}/contacts")
async def api_cli_group_contacts_for_edit(
    group_id: str,
    page: int = 1,
    page_size: int = 50,
    current_user: dict = Depends(login_required)
):
    """获取客户组联系人列表（用于编辑弹框，带排除标记）"""
    from Sills.db_contact_group import get_cli_group_contacts_for_edit
    contacts, total, excluded_count = get_cli_group_contacts_for_edit(group_id, page, page_size)
    return {
        "success": True,
        "contacts": contacts,
        "total": total,
        "excluded_count": excluded_count,
        "page": page,
        "page_size": page_size
    }


@app.post("/api/cli_group/{group_id}/exclude")
async def api_cli_group_exclude_email(
    group_id: str,
    request: Request,
    current_user: dict = Depends(login_required)
):
    """从客户组排除邮箱"""
    from Sills.db_contact_group import exclude_email_from_cli_group
    data = await request.json()
    email = data.get('email', '')
    if not email:
        return {"success": False, "message": "邮箱地址不能为空"}

    success, message = exclude_email_from_cli_group(group_id, email)
    return {"success": success, "message": message}


@app.post("/api/cli_group/{group_id}/restore")
async def api_cli_group_restore_email(
    group_id: str,
    request: Request,
    current_user: dict = Depends(login_required)
):
    """恢复客户组中被排除的邮箱"""
    from Sills.db_contact_group import restore_email_to_cli_group
    data = await request.json()
    email = data.get('email', '')
    if not email:
        return {"success": False, "message": "邮箱地址不能为空"}

    success, message = restore_email_to_cli_group(group_id, email)
    return {"success": success, "message": message}


@app.get("/api/group/{group_id}/detail")
async def api_group_detail(group_id: str, current_user: dict = Depends(login_required)):
    """获取单个联系人组的完整详情（供编辑弹框准确回显）"""
    import json
    group = get_group_by_id(group_id)
    if not group:
        return {"success": False, "message": "联系人组不存在"}
    try:
        filter_criteria = json.loads(group.get('filter_criteria') or '{}') if group.get('filter_criteria') else {}
    except Exception:
        filter_criteria = {}
    try:
        email_list = json.loads(group.get('email_list') or '[]') if group.get('email_list') else []
    except Exception:
        email_list = []
    return {
        "success": True,
        "group": {
            "group_id": group.get('group_id', ''),
            "group_name": group.get('group_name', ''),
            "description": group.get('description', ''),
            "group_type": group.get('group_type') or 'dynamic',
            "contact_count": group.get('contact_count', 0),
            "filter_criteria": filter_criteria,
            "email_list": email_list,
        }
    }


@app.post("/api/group/update-static")
async def api_group_update_static(request: Request, current_user: dict = Depends(login_required)):
    """更新静态邮件组"""
    from Sills.db_contact_group import update_static_group
    data = await request.json()
    group_id = data.get('group_id', '')
    group_name = data.get('group_name')
    email_list = data.get('email_list')
    description = data.get('description')
    success, message = update_static_group(group_id, group_name, email_list, description)
    return {"success": success, "message": message}


@app.get("/api/group/{group_id}/contacts")
async def api_group_contacts(
    group_id: str,
    page: int = 1,
    page_size: int = 100,
    current_user: dict = Depends(login_required)
):
    """预览组内联系人"""
    contacts, total = get_group_contacts(group_id, page, page_size)
    return {"success": True, "contacts": contacts, "total": total}


@app.get("/api/group/{group_id}/export")
async def api_group_export(group_id: str, current_user: dict = Depends(login_required)):
    """导出联系人组为Excel"""
    from openpyxl import Workbook
    from fastapi.responses import StreamingResponse
    import io
    from Sills.db_contact_group import get_group_by_id, get_group_contacts_all_types

    group = get_group_by_id(group_id)
    if not group:
        return {"success": False, "message": "组不存在"}

    # 使用统一的 get_group_contacts_all_types 函数，支持静态组和动态组
    contacts, _ = get_group_contacts_all_types(group_id, page_size=10000)  # 获取全部

    wb = Workbook()
    ws = wb.active
    ws.title = group.get('group_name', '联系人')
    ws.append(['联系人ID', '客户ID', '邮箱', '域名', '姓名', '专属简称', '国家', '职位',
               '电话', '公司', '是否退信', '是否已读', '发送次数', '退信次数',
               '已读次数', '最后发送时间', '备注', '待开发客户名'])

    for c in contacts:
        ws.append([
            c.get('contact_id', ''),
            c.get('cli_id', ''),
            c.get('email', ''),
            c.get('domain', ''),
            c.get('contact_name', ''),
            c.get('salutation_short') or c.get('salutation', ''),
            c.get('country', ''),
            c.get('position', ''),
            c.get('phone', ''),
            c.get('company', ''),
            '是' if c.get('is_bounced') else '否',
            '是' if c.get('is_read') else '否',
            c.get('send_count', 0),
            c.get('bounce_count', 0),
            c.get('read_count', 0),
            c.get('last_sent_at', ''),
            c.get('remark', ''),
            c.get('prospect_name', '')
        ])

    output = io.BytesIO()
    wb.save(output)
    output.seek(0)

    filename = f"{group.get('group_name', 'group')}_contacts.xlsx"
    # 使用 URL 编码处理中文文件名
    from urllib.parse import quote
    encoded_filename = quote(filename)

    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{encoded_filename}"}
    )


# ==================== 发件人账号管理 ====================

@app.get("/api/account/list")
async def api_account_list(
    page: int = 1,
    page_size: int = 20,
    search: str = None,
    current_user: dict = Depends(login_required)
):
    """获取发件人账号列表"""
    accounts, total = get_account_list(page, page_size, search or "")
    return {"success": True, "accounts": accounts, "total": total}


@app.post("/api/account/add")
async def api_account_add(request: Request, current_user: dict = Depends(login_required)):
    """添加发件人账号"""
    data = await request.json()
    email = data.get('email', '')
    password = data.get('password', '')
    smtp_server = data.get('smtp_server', None)
    daily_limit = data.get('daily_limit', 1800)

    success, message = add_account(email, password, smtp_server, daily_limit)
    return {"success": success, "message": message}


@app.post("/api/account/update")
async def api_account_update(request: Request, current_user: dict = Depends(login_required)):
    """更新发件人账号"""
    data = await request.json()
    account_id = data.get('account_id', '')
    password = data.get('password', None)
    smtp_server = data.get('smtp_server', None)
    daily_limit = data.get('daily_limit', None)

    success, message = update_account(account_id, password, smtp_server, daily_limit)
    return {"success": success, "message": message}


@app.post("/api/account/delete")
async def api_account_delete(request: Request, current_user: dict = Depends(login_required)):
    """删除发件人账号"""
    data = await request.json()
    account_id = data.get('account_id', '')

    success, message = delete_account(account_id)
    return {"success": success, "message": message}


@app.post("/api/account/test")
async def api_account_test(request: Request, current_user: dict = Depends(login_required)):
    """发送测试邮件"""
    data = await request.json()
    account_id = data.get('account_id', '')
    to_email = data.get('to_email', '')

    success, message = send_test_email(account_id, to_email)
    return {"success": success, "message": message}


# ==================== 邮件任务管理 ====================

@app.get("/api/task/list")
async def api_task_list(
    page: int = 1,
    page_size: int = 20,
    status: str = None,
    search: str = None,
    current_user: dict = Depends(login_required)
):
    """获取邮件任务列表"""
    tasks, total = get_task_list(page, page_size, status or "", search or "")
    return {"success": True, "tasks": tasks, "total": total, "page": page, "page_size": page_size}


@app.get("/api/task/active")
async def api_task_active(current_user: dict = Depends(login_required)):
    """获取当前活跃任务"""
    task = get_active_task()
    if task:
        # 解密密码供前端显示(可选)
        progress = get_task_progress(task['task_id'])
        return {"success": True, "task": task, "progress": progress}
    return {"success": True, "task": None}


@app.post("/api/task/create")
async def api_task_create(request: Request, current_user: dict = Depends(login_required)):
    """创建邮件任务"""
    data = await request.json()

    task_name = data.get('task_name', '')
    account_ids = data.get('account_ids', [])    # 多账号ID列表（支持轮换）
    group_ids = data.get('group_ids', [])
    subject = data.get('subject', '')
    body = data.get('body', '')
    placeholders = data.get('placeholders', None)
    # 已移除发送时间段限制，schedule_start/end 强制写 NULL
    schedule_start = None
    schedule_end = None
    send_interval = data.get('send_interval', 2)  # 发送间隔（秒）
    skip_enabled = data.get('skip_enabled', 1)    # 是否启用跳过规则（默认开启）
    skip_days = data.get('skip_days', 7)          # 跳过天数（默认7天）
    daily_limit_per_account = data.get('daily_limit_per_account', 1800)  # 单账号日发送上限

    success, result = create_task(
        task_name, account_ids, group_ids, subject, body,
        placeholders, schedule_start, schedule_end, send_interval,
        skip_enabled, skip_days, daily_limit_per_account
    )

    if success:
        # 自动保存邮件模板（名称：模板-<任务名称>），只保留当前用户最新的10个，先进后出
        emp_id = current_user.get('emp_id', '')
        tpl_success, _ = create_template(f"模板-{task_name}", subject, body, emp_id)
        if tpl_success:
            prune_templates(emp_id, keep=10)
        # 创建成功，不自动启动，等待用户手动执行
        return {"success": True, "task_id": result}
    else:
        return {"success": False, "message": result}


@app.post("/api/task/start")
async def api_task_start(request: Request, current_user: dict = Depends(login_required)):
    """手动启动任务执行"""
    data = await request.json()
    task_id = data.get('task_id', '')

    if not task_id:
        return {"success": False, "message": "任务ID不能为空"}

    # 检查任务状态
    task = get_task_by_id(task_id)
    if not task:
        return {"success": False, "message": "任务不存在"}

    if task.get('status') == 'running':
        return {"success": False, "message": "任务已在执行中"}

    if task.get('status') == 'completed':
        return {"success": False, "message": "任务已完成，无法重新执行"}

    # 启动任务
    start_task(task_id)
    start_email_worker(task_id)
    return {"success": True, "message": "任务已启动"}


@app.post("/api/task/cancel")
async def api_task_cancel(request: Request, current_user: dict = Depends(login_required)):
    """取消任务（暂停执行）"""
    data = await request.json()
    task_id = data.get('task_id', '')

    success, message = cancel_task(task_id)
    return {"success": success, "message": message}


@app.post("/api/task/delete")
async def api_task_delete(request: Request, current_user: dict = Depends(login_required)):
    """删除单个任务"""
    data = await request.json()
    task_id = data.get('task_id', '')

    if not task_id:
        return {"success": False, "message": "任务ID不能为空"}

    success, message = delete_task(task_id)
    return {"success": success, "message": message}


@app.post("/api/task/update-account")
async def api_task_update_account(request: Request, current_user: dict = Depends(login_required)):
    """更新任务发件人账号（仅非执行状态可用）"""
    from Sills.db_email_task import update_task_account
    data = await request.json()
    task_id = data.get('task_id', '')
    new_account_id = data.get('account_id', '')

    if not task_id or not new_account_id:
        return {"success": False, "message": "任务ID和账号ID不能为空"}

    success, message = update_task_account(task_id, new_account_id)
    return {"success": success, "message": message}


@app.post("/api/task/batch-delete")
async def api_task_batch_delete(request: Request, current_user: dict = Depends(login_required)):
    """批量删除任务"""
    data = await request.json()
    task_ids = data.get('task_ids', [])

    if not task_ids or len(task_ids) == 0:
        return {"success": False, "message": "请选择要删除的任务"}

    success_count, failed_list = delete_tasks_batch(task_ids)
    return {
        "success": True,
        "message": f"成功删除 {success_count} 个任务",
        "success_count": success_count,
        "failed_list": failed_list
    }


@app.get("/api/task/{task_id}/progress")
async def api_task_progress(task_id: str, current_user: dict = Depends(login_required)):
    """获取任务实时进度"""
    progress = get_task_progress(task_id)
    if progress:
        stats = get_task_stats(task_id)
        return {"success": True, "progress": progress, "stats": stats}
    return {"success": False, "message": "任务不存在"}


@app.get("/api/task/{task_id}/logs")
async def api_task_logs(
    task_id: str,
    page: int = 1,
    page_size: int = 50,
    current_user: dict = Depends(login_required)
):
    """获取任务发送日志"""
    logs, total = get_task_logs(task_id, page, page_size)
    return {"success": True, "logs": logs, "total": total, "page": page, "page_size": page_size}


@app.get("/api/task/{task_id}/failed")
async def api_task_failed(task_id: str, current_user: dict = Depends(login_required)):
    """获取任务失败日志"""
    failed = get_failed_logs(task_id)
    return {"success": True, "failed": failed}


@app.post("/api/task/retry")
async def api_task_retry(request: Request, current_user: dict = Depends(login_required)):
    """重试任务中发送失败的邮件"""
    from Sills.db_email_task import retry_failed_task, get_task_by_id
    from Sills.email_sender import start_email_worker

    data = await request.json()
    task_id = data.get('task_id', '')

    success, message = retry_failed_task(task_id)
    if success:
        # 启动后台Worker（重试模式）
        start_email_worker(task_id, retry_mode=True)
        return {"success": True, "message": message}
    return {"success": False, "message": message}


@app.post("/api/task/reexecute")
async def api_task_reexecute(request: Request, current_user: dict = Depends(login_required)):
    """重新执行任务：重置进度并对全部联系人重新发送"""
    from Sills.db_email_task import reexecute_task
    from Sills.email_sender import start_email_worker

    data = await request.json()
    task_id = data.get('task_id', '')

    if not task_id:
        return {"success": False, "message": "任务ID不能为空"}

    success, message = reexecute_task(task_id)
    if success:
        # 启动后台Worker（重新执行模式，重发全部联系人）
        start_email_worker(task_id, reexecute_mode=True)
        return {"success": True, "message": message}
    return {"success": False, "message": message}


@app.get("/api/task/{task_id}/stats")
async def api_task_stats(task_id: str, current_user: dict = Depends(login_required)):
    """获取任务完整统计信息"""
    from Sills.db_email_task import get_task_full_stats
    stats = get_task_full_stats(task_id)
    if stats:
        return {"success": True, "stats": stats}
    return {"success": False, "message": "任务不存在"}


@app.get("/api/task/{task_id}/contacts")
async def api_task_contacts(
    task_id: str,
    search: str = "",
    current_user: dict = Depends(login_required)
):
    """获取任务联系人列表（用于编辑名单弹窗）"""
    contacts, excluded_count, total = get_task_contacts_with_excluded(task_id, search)
    return {
        "success": True,
        "contacts": contacts,
        "excluded_count": excluded_count,
        "total": total
    }


@app.post("/api/task/{task_id}/contacts/exclude")
async def api_task_exclude_contact(
    task_id: str,
    request: Request,
    current_user: dict = Depends(login_required)
):
    """从任务名单中排除联系人"""
    data = await request.json()
    email = data.get('email', '')
    if not email:
        return {"success": False, "message": "邮箱地址不能为空"}

    success, message = exclude_task_contact(task_id, email)
    return {"success": success, "message": message}


@app.post("/api/task/{task_id}/contacts/restore")
async def api_task_restore_contact(
    task_id: str,
    request: Request,
    current_user: dict = Depends(login_required)
):
    """恢复任务名单中被排除的联系人"""
    data = await request.json()
    email = data.get('email', '')
    if not email:
        return {"success": False, "message": "邮箱地址不能为空"}

    success, message = restore_task_contact(task_id, email)
    return {"success": success, "message": message}


@app.get("/api/task/{task_id}/export")
async def api_task_export(task_id: str, current_user: dict = Depends(login_required)):
    """导出任务联系人发送状态到Excel（直接下载）"""
    from Sills.db_email_log import export_task_contacts_to_excel
    from fastapi.responses import FileResponse
    import os
    import tempfile

    # 使用临时目录生成文件
    timestamp = datetime.now().strftime('%Y%m%d%H%M%S')
    filename = f"task_{task_id}_contacts_{timestamp}.xlsx"

    # 保存到临时目录，浏览器会自动下载到用户指定目录
    temp_dir = tempfile.gettempdir()
    output_path = os.path.join(temp_dir, filename)

    success, result = export_task_contacts_to_excel(task_id, output_path)
    if success:
        # 直接返回文件供下载
        return FileResponse(
            path=output_path,
            filename=filename,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
    return {"success": False, "message": result}


# ==================== 邮件模板管理 ====================

@app.get("/api/template/list")
async def api_template_list(current_user: dict = Depends(login_required)):
    """获取邮件模板列表（当前用户创建的模板）"""
    emp_id = current_user.get('emp_id', '')
    templates = get_template_list(emp_id)
    return {"success": True, "templates": templates}


@app.get("/api/template/{template_id}")
async def api_template_get(template_id: str, current_user: dict = Depends(login_required)):
    """获取单个模板详情"""
    template = get_template_by_id(template_id)
    if template:
        return {"success": True, "template": template}
    return {"success": False, "message": "模板不存在"}


@app.post("/api/template/add")
async def api_template_add(request: Request, current_user: dict = Depends(login_required)):
    """创建邮件模板"""
    data = await request.json()
    template_name = data.get('template_name', '')
    subject = data.get('subject', '')
    body = data.get('body', '')
    emp_id = current_user.get('emp_id', '')

    success, message = create_template(template_name, subject, body, emp_id)
    return {"success": success, "message": message}


@app.post("/api/template/update")
async def api_template_update(request: Request, current_user: dict = Depends(login_required)):
    """更新邮件模板"""
    data = await request.json()
    template_id = data.get('template_id', '')
    template_name = data.get('template_name', '')
    subject = data.get('subject', '')
    body = data.get('body', '')

    success, message = update_template(template_id, template_name, subject, body)
    return {"success": success, "message": message}


@app.post("/api/template/delete")
async def api_template_delete(request: Request, current_user: dict = Depends(login_required)):
    """删除邮件模板"""
    data = await request.json()
    template_id = data.get('template_id', '')

    success, message = delete_template(template_id)
    return {"success": success, "message": message}


@app.post("/api/template/batch-delete")
async def api_template_batch_delete(request: Request, current_user: dict = Depends(login_required)):
    """批量删除邮件模板"""
    data = await request.json()
    template_ids = data.get('template_ids', [])

    if not template_ids or len(template_ids) == 0:
        return {"success": False, "message": "请选择要删除的模板"}

    success_count, failed_list = delete_templates_batch(template_ids)
    return {
        "success": True,
        "message": f"成功删除 {success_count} 个模板",
        "success_count": success_count,
        "failed_list": failed_list
    }


@app.post("/api/group/add-static")
async def api_group_add_static(request: Request, current_user: dict = Depends(login_required)):
    """添加静态邮件组（手动邮件列表）"""
    from Sills.db_contact_group import add_static_group

    data = await request.json()
    group_name = data.get('group_name', '')
    email_list = data.get('email_list', [])  # [{"email": "x@x.com", "company": "公司名"}, ...]
    description = data.get('description', '')

    success, message = add_static_group(group_name, email_list, description)
    return {"success": success, "message": message}


@app.post("/api/group/create-from-contacts")
async def api_group_create_from_contacts(request: Request, current_user: dict = Depends(login_required)):
    """从现有联系人组创建静态邮件组（用于测试）"""
    from Sills.db_contact_group import add_static_group, get_group_contacts_all_types

    data = await request.json()
    group_name = data.get('group_name', '')
    source_group_ids = data.get('source_group_ids', [])  # 源组ID列表
    description = data.get('description', '')

    if not source_group_ids:
        return {"success": False, "message": "请选择至少一个源联系人组"}

    # 从源组获取联系人
    contacts = []
    for group_id in source_group_ids:
        group_contacts, _ = get_group_contacts_all_types(group_id)
        for c in group_contacts:
            contacts.append({
                'email': c.get('email', ''),
                'company': c.get('company', ''),
                'contact_name': c.get('contact_name', ''),
                'salutation': c.get('salutation', '')
            })

    if not contacts:
        return {"success": False, "message": "源组中没有联系人"}

    success, message = add_static_group(group_name, contacts, description)
    return {"success": success, "message": message}


@app.get("/api/group/{group_id}/contacts-all")
async def api_group_contacts_all(
    group_id: str,
    page: int = 1,
    page_size: int = 100,
    current_user: dict = Depends(login_required)
):
    """获取联系人组内联系人（支持动态+手动邮件合并）"""
    from Sills.db_contact_group import get_group_contacts_all_types
    contacts, total = get_group_contacts_all_types(group_id, page, page_size)
    return {"success": True, "contacts": contacts, "total": total, "page": page, "page_size": page_size}


@app.get("/api/group/{group_id}/manual-emails")
async def api_group_manual_emails(group_id: str, current_user: dict = Depends(login_required)):
    """获取联系人组的手动邮件列表"""
    from Sills.db_contact_group import get_group_manual_emails
    emails = get_group_manual_emails(group_id)
    return {"success": True, "emails": emails}


@app.post("/api/group/{group_id}/add-emails")
async def api_group_add_emails(
    group_id: str,
    request: Request,
    current_user: dict = Depends(login_required)
):
    """向联系人组添加手动邮件（数量不限）"""
    from Sills.db_contact_group import add_manual_emails_to_group

    data = await request.json()
    emails = data.get('emails', [])  # [{"email": "x@x.com", "company": "公司名"}, ...]

    if not emails:
        return {"success": False, "message": "请提供要添加的邮件列表"}

    success, message = add_manual_emails_to_group(group_id, emails)
    return {"success": success, "message": message}


@app.post("/api/group/{group_id}/remove-email")
async def api_group_remove_email(
    group_id: str,
    request: Request,
    current_user: dict = Depends(login_required)
):
    """从联系人组移除手动邮件"""
    from Sills.db_contact_group import remove_manual_email_from_group

    data = await request.json()
    email = data.get('email', '')

    if not email:
        return {"success": False, "message": "请提供要移除的邮箱地址"}

    success, message = remove_manual_email_from_group(group_id, email)
    return {"success": success, "message": message}


@app.post("/api/group/update-with-emails")
async def api_group_update_with_emails(request: Request, current_user: dict = Depends(login_required)):
    """更新联系人组（支持筛选条件 + 手动邮件）"""
    data = await request.json()
    group_id = data.get('group_id', '')
    group_name = data.get('group_name', '')
    filter_criteria = data.get('filter_criteria', {})
    manual_emails = data.get('manual_emails', None)  # [{"email": "x@x.com", "company": "公司名"}, ...]

    success, message = update_group(group_id, group_name, filter_criteria, manual_emails)
    return {"success": success, "message": message}

# ==================== 开发信管理模块结束 ====================

if __name__ == "__main__":
    # 根据环境选择端口: Windows=8001, WSL=8000
    env = get_server_env()
    port = 8001 if env == "Windows" else 8000
    uvicorn.run("main:app", host="127.0.0.1", port=port, reload=True)


# ==================== Gemini AI API ====================

@app.get("/api/gemini/config")
async def api_get_gemini_config(current_user: dict = Depends(login_required)):
    """获取 Gemini 配置状态"""
    from Sills.gemini_service import is_gemini_configured, get_gemini_api_key
    return {
        "success": True,
        "configured": is_gemini_configured(),
        "api_key": get_gemini_api_key()
    }


@app.post("/api/gemini/config")
async def api_set_gemini_config(request: Request, current_user: dict = Depends(login_required)):
    """设置 Gemini API Key"""
    from Sills.gemini_service import set_gemini_api_key_permanent
    data = await request.json()
    api_key = data.get('api_key', '').strip()

    if not api_key:
        return {"success": False, "message": "API Key 不能为空"}

    result = set_gemini_api_key_permanent(api_key)

    if result["windows"] or result["wsl"]:
        return {
            "success": True,
            "message": "Gemini API Key 设置成功",
            "details": result
        }
    else:
        return {
            "success": False,
            "message": result.get("message", "设置失败")
        }


@app.post("/api/gemini/suggest-reply")
async def api_gemini_suggest_reply(request: Request, current_user: dict = Depends(login_required)):
    """
    Gemini AI 建议回复
    需要提供：邮件内容 + 用户回复意图
    """
    from Sills.gemini_service import suggest_email_reply
    data = await request.json()

    email_content = data.get('email_content', '')
    user_instruction = data.get('user_instruction', '')
    sender_name = data.get('sender_name', '')
    email_subject = data.get('email_subject', '')

    if not email_content:
        return {"success": False, "message": "邮件内容不能为空"}
    if not user_instruction:
        return {"success": False, "message": "请输入您想要回复的内容或方向"}

    result = suggest_email_reply(
        email_content=email_content,
        user_instruction=user_instruction,
        sender_name=sender_name,
        email_subject=email_subject
    )

    return result


# ==================== 数据中心模块路由 ====================

@app.get("/datacenter", response_class=HTMLResponse)
async def datacenter_page(request: Request, current_user: dict = Depends(login_required)):
    """数据中心页面 - 仅管理员可访问"""
    if current_user.get("rule") != "3":
        raise HTTPException(status_code=403, detail="需要管理员权限")
    return templates.TemplateResponse("datacenter.html", {
        "request": request,
        "active_page": "datacenter",
        "current_user": current_user
    })


@app.get("/api/datacenter/tables")
async def api_datacenter_tables(current_user: dict = Depends(login_required)):
    """获取所有数据库表"""
    if current_user.get("rule") != "3":
        raise HTTPException(status_code=403, detail="需要管理员权限")
    from Sills.db_datacenter import get_all_tables
    return get_all_tables()


@app.get("/api/datacenter/tables/{table_name}/structure")
async def api_datacenter_table_structure(table_name: str, current_user: dict = Depends(login_required)):
    """获取表结构"""
    if current_user.get("rule") != "3":
        raise HTTPException(status_code=403, detail="需要管理员权限")
    from Sills.db_datacenter import get_table_structure
    return get_table_structure(table_name)


@app.get("/api/datacenter/tables/{table_name}/data")
async def api_datacenter_table_data(table_name: str, current_user: dict = Depends(login_required)):
    """获取表数据"""
    if current_user.get("rule") != "3":
        raise HTTPException(status_code=403, detail="需要管理员权限")
    from Sills.db_datacenter import get_table_data
    data, columns = get_table_data(table_name)
    return {"data": data, "columns": columns}


@app.post("/api/datacenter/execute")
async def api_datacenter_execute(request: Request, current_user: dict = Depends(login_required)):
    """执行 SQL"""
    if current_user.get("rule") != "3":
        raise HTTPException(status_code=403, detail="需要管理员权限")
    from Sills.db_datacenter import execute_sql
    data = await request.json()
    sql = data.get("sql", "")
    if not sql:
        return {"success": False, "message": "SQL 不能为空", "data": []}

    success, result, message = execute_sql(sql)
    return {"success": success, "data": result if success else [], "message": message, "error": "" if success else str(result)}


@app.post("/api/datacenter/queries")
async def api_datacenter_save_query(request: Request, current_user: dict = Depends(login_required)):
    """保存查询"""
    if current_user.get("rule") != "3":
        raise HTTPException(status_code=403, detail="需要管理员权限")
    from Sills.db_datacenter import save_query
    data = await request.json()
    name = data.get("name", "").strip()
    sql = data.get("sql", "").strip()
    if not name or not sql:
        return {"success": False, "message": "名称和 SQL 不能为空"}

    success, message = save_query(name, sql, current_user.get("account"))
    return {"success": success, "message": message}


@app.get("/api/datacenter/queries")
async def api_datacenter_get_queries(current_user: dict = Depends(login_required)):
    """获取保存的查询"""
    if current_user.get("rule") != "3":
        raise HTTPException(status_code=403, detail="需要管理员权限")
    from Sills.db_datacenter import get_saved_queries
    return get_saved_queries()


@app.delete("/api/datacenter/queries/{query_id}")
async def api_datacenter_delete_query(query_id: int, current_user: dict = Depends(login_required)):
    """删除保存的查询"""
    if current_user.get("rule") != "3":
        raise HTTPException(status_code=403, detail="需要管理员权限")
    from Sills.db_datacenter import delete_saved_query
    success, message = delete_saved_query(query_id)
    return {"success": success, "message": message}


@app.post("/api/datacenter/export")
async def api_datacenter_export(request: Request, current_user: dict = Depends(login_required)):
    """导出 Excel"""
    if current_user.get("rule") != "3":
        raise HTTPException(status_code=403, detail="需要管理员权限")
    from Sills.db_datacenter import export_to_excel
    from fastapi.responses import Response

    data = await request.json()
    result_data = data.get("data", [])
    columns = data.get("columns", [])
    selected_fields = data.get("selected_fields", None)

    # 限制最大导出行数
    if len(result_data) > 10000:
        return {"success": False, "message": "导出数据不能超过 10000 行"}

    excel_bytes = export_to_excel(result_data, columns, selected_fields)

    return Response(
        content=excel_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=data_export.xlsx"}
    )

    return result


# ============ 银行流水管理（财务管理模块） ============

@app.get("/bank", response_class=HTMLResponse)
async def bank_page(request: Request, current_user: dict = Depends(login_required)):
    """银行流水管理页面"""
    return templates.TemplateResponse("bank.html", {
        "request": request,
        "current_user": current_user,
        "active_page": "bank"
    })


@app.get("/bank/import", response_class=HTMLResponse)
async def bank_import_page(request: Request, current_user: dict = Depends(login_required)):
    """银行流水导入页面"""
    return templates.TemplateResponse("bank_import.html", {
        "request": request,
        "current_user": current_user,
        "active_page": "bank"
    })


@app.get("/api/bank/list")
async def api_bank_list(
    page: int = 1,
    page_size: int = 20,
    start_date: str = "",
    end_date: str = "",
    transaction_type: str = "",
    is_matched: str = "",
    payer_name: str = "",
    transaction_no: str = "",
    ledger_no: str = "",
    min_amount: str = "",
    max_amount: str = "",
    import_batch: str = "",
    keyword: str = "",
    current_user: dict = Depends(login_required)
):
    """获取银行流水列表"""
    results, total = get_transaction_list(
        page=page,
        page_size=page_size,
        start_date=start_date,
        end_date=end_date,
        transaction_type=transaction_type,
        is_matched=is_matched,
        payer_name=payer_name,
        min_amount=min_amount,
        max_amount=max_amount,
        import_batch=import_batch,
        keyword=keyword,
        transaction_no=transaction_no,
        ledger_no=ledger_no
    )
    return {
        "items": results,
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": (total + page_size - 1) // page_size
    }


@app.get("/api/bank/template")
async def api_bank_template(current_user: dict = Depends(login_required)):
    """下载银行流水导入模板"""
    import pandas as pd
    from fastapi.responses import StreamingResponse

    # 创建模板DataFrame
    columns = ['交易时间', '交易编号', '记账流水号', '交易类型', '交易详情', '币种',
               '交易金额', '总余额', '付款人名称', '付款银行', '付款账号',
               '收款人名称', '收款银行', '收款账号', '收款人备注名', '附言', '重复']

    # 示例数据（帮助用户理解格式）
    sample_data = [
        ['2026-04-20 17:33:20', '81990102355000026042005520183', '8990100034000026042072297477',
         '手续费', '银行账户管理费', 'CNY', 41.09, 0.00, '', '', '', '', '', '', '', '', ''],
        ['2026-04-20 17:33:20', '81990102355000026042005520184', '8990100034000026042072297475',
         '支出', '转账-货款支付', 'CNY', 10229.95, 41.09, '深圳某科技有限公司', '', '',
         '收款方公司', '招商银行', '6225880123456789', '', '备注信息', ''],
        ['2026-04-20 17:33:19', '10990102137000026042007242615', '8990100034000026042072297471',
         '收入', '收入-货款收款', 'CNY', 10271.04, 10271.04, '', '', '',
         '付款方公司名', '工商银行', '1234567890', '', '', ''],
    ]

    df = pd.DataFrame(sample_data, columns=columns)

    # 导出为Excel
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine='openpyxl') as writer:
        df.to_excel(writer, index=False, sheet_name='银行流水模板')
    output.seek(0)

    return StreamingResponse(
        io.BytesIO(output.getvalue()),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=bank_transaction_template.xlsx"}
    )


@app.get("/api/bank/export")
async def api_bank_export(current_user: dict = Depends(login_required)):
    """全量导出所有银行流水（17列格式与导入模板完全一致）"""
    rows = get_all_transactions()

    columns = [
        '交易时间', '交易编号', '记账流水号', '交易类型', '交易详情', '币种',
        '交易金额', '总余额', '付款人名称', '付款银行', '付款账号',
        '收款人名称', '收款银行', '收款账号', '收款人备注名', '附言', '重复'
    ]
    # 长数字编号/账号列（1-based）：交易编号(2)、记账流水号(3)、付款账号(11)、收款账号(14)
    text_col_indices = {2, 3, 11, 14}

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = '银行流水模板'
    ws.append(columns)

    for r in rows:
        tx_time = r.get('transaction_time')
        if isinstance(tx_time, datetime):
            tx_time_str = tx_time.strftime('%Y-%m-%d %H:%M:%S')
        else:
            tx_time_str = str(tx_time or '').replace('T', ' ')[:19]

        balance_val = r.get('balance')
        row_values = [
            tx_time_str,
            str(r.get('transaction_no') or ''),
            str(r.get('ledger_no') or ''),
            str(r.get('transaction_type') or ''),
            str(r.get('transaction_detail') or ''),
            str(r.get('currency') or 'CNY'),
            float(r.get('transaction_amount') or 0),
            float(balance_val) if balance_val is not None and balance_val != '' else '',
            str(r.get('payer_name') or ''),
            str(r.get('payer_bank') or ''),
            str(r.get('payer_account') or ''),
            str(r.get('payee_name') or ''),
            str(r.get('payee_bank') or ''),
            str(r.get('payee_account') or ''),
            str(r.get('payee_remark_name') or ''),
            str(r.get('remark_text') or ''),
            '',
        ]
        ws.append(row_values)
        cur_row = ws.max_row
        for col_idx in text_col_indices:
            ws.cell(row=cur_row, column=col_idx).number_format = '@'

    _style_export_worksheet(ws, [
        20, 30, 26, 10, 22, 8, 14, 14, 24, 20, 24, 24, 20, 24, 18, 28, 8
    ])

    output = io.BytesIO()
    wb.save(output)
    output.seek(0)

    filename = f"bank_transactions_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename={filename}"}
    )


@app.get("/api/bank/batches")
async def api_bank_batches(current_user: dict = Depends(login_required)):
    """获取导入批次列表"""
    batches = get_batch_list()
    return {"items": batches}


@app.get("/api/bank/{transaction_id}")
async def api_bank_detail(transaction_id: str, current_user: dict = Depends(login_required)):
    """获取流水详情"""
    tx = get_transaction_by_id(transaction_id)
    if not tx:
        raise HTTPException(status_code=404, detail="流水不存在")
    return tx


@app.post("/api/bank/import")
async def api_bank_import(request: Request, current_user: dict = Depends(login_required)):
    """Excel批量导入银行流水"""
    data = await request.json()
    rows = data.get("rows", [])
    source_file = data.get("source_file", "")

    if not rows:
        return {"success": False, "message": "无数据"}

    success_count, skip_count, errors, batch_id = batch_import_transactions(rows, source_file)

    # 构建提示信息
    msg_parts = []
    if success_count > 0:
        msg_parts.append(f"成功导入 {success_count} 条流水")
    if skip_count > 0:
        msg_parts.append(f"跳过 {skip_count} 条重复数据")
    if errors:
        msg_parts.append(f"失败 {len(errors)} 条")

    return {
        "success": success_count > 0,
        "message": "，".join(msg_parts) if msg_parts else "无数据导入",
        "batch_id": batch_id,
        "errors": errors,
        "skip_count": skip_count
    }


@app.post("/api/bank/upload")
async def api_bank_upload(
    file: UploadFile = File(...),
    current_user: dict = Depends(login_required)
):
    """上传Excel文件并解析"""
    import pandas as pd

    try:
        # 按字符串读取Excel，防止交易编号/记账流水号/付款账号/收款账号首位 0 被去掉或变成浮点 .0
        contents = await file.read()
        df = pd.read_excel(io.BytesIO(contents), dtype=str)

        # 字段映射（Excel列名 -> 数据库字段名）
        column_mapping = {
            '交易时间': 'transaction_time',
            '交易编号': 'transaction_no',
            '记账流水号': 'ledger_no',
            '交易类型': 'transaction_type',
            '交易详情': 'transaction_detail',
            '币种': 'currency',
            '交易金额': 'transaction_amount',
            '总余额': 'balance',
            '付款人名称': 'payer_name',
            '付款银行': 'payer_bank',
            '付款账号': 'payer_account',
            '收款人名称': 'payee_name',
            '收款银行': 'payee_bank',
            '收款账号': 'payee_account',
            '收款人备注名': 'payee_remark_name',
            '附言': 'remark_text',
            '重复': 'duplicate_flag'
        }

        # 转换列名（去除首尾空格）
        df.columns = [column_mapping.get(str(col).strip(), str(col).strip()) for col in df.columns]

        # 转换为字典列表
        rows = []
        for _, row in df.iterrows():
            row_dict = {}
            for col in df.columns:
                value = row[col]
                if pd.isna(value):
                    row_dict[col] = ''
                elif col == 'transaction_amount' or col == 'balance':
                    raw_num = str(value).strip().replace(',', '')
                    try:
                        row_dict[col] = float(raw_num) if raw_num else 0
                    except ValueError:
                        row_dict[col] = 0
                else:
                    s = str(value).strip()
                    row_dict[col] = '' if s.lower() in ('nan', 'none', 'nat') else s
            rows.append(row_dict)

        return {
            "success": True,
            "rows": rows,
            "count": len(rows),
            "source_file": file.filename
        }

    except Exception as e:
        return {"success": False, "message": f"解析失败：{str(e)}"}


@app.post("/api/bank/update")
async def api_bank_update(request: Request, current_user: dict = Depends(login_required)):
    """更新流水信息（仅备注）"""
    data = await request.json()
    transaction_id = data.get("transaction_id")
    if not transaction_id:
        return {"success": False, "message": "缺少流水ID"}

    success, message = update_transaction(transaction_id, data)
    return {"success": success, "message": message}


@app.post("/api/bank/delete")
async def api_bank_delete(request: Request, current_user: dict = Depends(login_required)):
    """删除单条流水"""
    data = await request.json()
    transaction_id = data.get("transaction_id")
    if not transaction_id:
        return {"success": False, "message": "缺少流水ID"}

    success, message = delete_transaction(transaction_id)
    return {"success": success, "message": message}


@app.post("/api/bank/batch_delete")
async def api_bank_batch_delete(request: Request, current_user: dict = Depends(login_required)):
    """按批次删除流水"""
    data = await request.json()
    import_batch = data.get("import_batch")
    if not import_batch:
        return {"success": False, "message": "缺少批次号"}

    success, message = batch_delete_by_batch(import_batch)
    return {"success": success, "message": message}


@app.post("/api/bank/batch_delete_selected")
async def api_bank_batch_delete_selected(request: Request, current_user: dict = Depends(login_required)):
    """批量删除勾选的流水"""
    data = await request.json()
    transaction_ids = data.get("transaction_ids", [])
    if not transaction_ids:
        return {"success": False, "message": "未选择任何流水"}

    success, message = batch_delete_selected(transaction_ids)
    return {"success": success, "message": message}


# ============ 台账关联管理 ============

@app.get("/api/ledger/by_transaction/{transaction_id}")
async def api_ledger_by_transaction(transaction_id: str, current_user: dict = Depends(login_required)):
    """查询流水关联的所有订单"""
    ledgers = get_ledger_by_transaction(transaction_id)
    return {"items": ledgers}


@app.get("/api/ledger/by_order/{manager_id}")
async def api_ledger_by_order(manager_id: str, current_user: dict = Depends(login_required)):
    """查询订单关联流水：货款列表与退款/退货邮费流水分组返回，已收款只统计货款。"""
    ledgers, _ = get_ledger_by_manager(manager_id)
    from Sills.db_bank_ledger import summarize_ledgers_rmb
    for l in ledgers:
        l["biz_type"] = l.get("biz_type") or "payment"
    pay_items = [l for l in ledgers if l["biz_type"] == "payment"]
    refund_items = [l for l in ledgers if l["biz_type"] == "refund"]
    rship_items = [l for l in ledgers if l["biz_type"] == "return_ship"]

    total_received = round(sum(float(l.get("allocation_amount") or 0) for l in pay_items), 2)
    total_received_rmb, cur_totals = summarize_ledgers_rmb(pay_items)
    paid_currency = next((l.get("currency") for l in pay_items if l.get("is_primary") == 1 and l.get("currency")), None) or (pay_items[0].get("currency") if pay_items else "RMB")
    if len(cur_totals) > 1:
        paid_currency = "多币种"

    mgr = get_manager_by_id(manager_id) or {}
    return {
        "items": pay_items,
        "refund_items": refund_items,
        "return_ship_items": rship_items,
        "refund_count": len(refund_items),
        "return_ship_count": len(rship_items),
        "refund_amount": float(mgr.get("refund_amount") or 0),
        "return_shipping_fee": float(mgr.get("return_shipping_fee") or 0),
        "total_received": total_received,
        "total_received_rmb": total_received_rmb, "currency_totals": cur_totals,
        "paid_currency": paid_currency
    }


@app.get("/api/ledger/summary/{manager_id}")
async def api_ledger_summary(manager_id: str, current_user: dict = Depends(login_required)):
    """获取订单收款摘要"""
    summary = get_ledger_summary(manager_id)
    return summary


@app.post("/api/ledger/link")
async def api_ledger_link(request: Request, current_user: dict = Depends(login_required)):
    """创建流水与订单的关联"""
    data = await request.json()
    transaction_id = data.get("transaction_id")
    manager_id = data.get("manager_id")
    allocation_amount = data.get("allocation_amount")

    if not transaction_id or not manager_id or not allocation_amount:
        return {"success": False, "message": "缺少必要参数"}

    biz_type = str(data.get("biz_type") or "payment").strip()
    success, result = create_ledger(
        transaction_id=transaction_id,
        manager_id=manager_id,
        allocation_amount=float(allocation_amount),
        match_type=data.get("match_type", "manual"),
        created_by=current_user.get("emp_id"),
        remark=data.get("remark", ""),
        biz_type=biz_type
    )

    if success:
        return {"success": True, "ledger_id": result.get("ledger_id")}
    else:
        return {"success": False, "message": result}


@app.post("/api/ledger/unlink")
async def api_ledger_unlink(request: Request, current_user: dict = Depends(login_required)):
    """解除流水与订单的关联"""
    data = await request.json()
    ledger_id = data.get("ledger_id")
    if not ledger_id:
        return {"success": False, "message": "缺少台账ID"}

    success, message = delete_ledger(ledger_id)
    return {"success": success, "message": message}


@app.post("/api/ledger/update")
async def api_ledger_update(request: Request, current_user: dict = Depends(login_required)):
    """更新关联信息"""
    data = await request.json()
    ledger_id = data.get("ledger_id")
    if not ledger_id:
        return {"success": False, "message": "缺少台账ID"}

    success, message = update_ledger(
        ledger_id=ledger_id,
        allocation_amount=data.get("allocation_amount"),
        remark=data.get("remark"),
        biz_type=data.get("biz_type")
    )
    return {"success": success, "message": message}


@app.post("/api/ledger/set_primary")
async def api_ledger_set_primary(request: Request, current_user: dict = Depends(login_required)):
    """设置主要匹配记录"""
    data = await request.json()
    manager_id = data.get("manager_id")
    ledger_id = data.get("ledger_id")
    if not manager_id or not ledger_id:
        return {"success": False, "message": "缺少必要参数"}

    success, message = set_primary_ledger(manager_id, ledger_id)
    return {"success": success, "message": message}


@app.get("/api/ledger/validate/{transaction_id}")
async def api_ledger_validate(transaction_id: str, amount: float, current_user: dict = Depends(login_required)):
    """验证分配金额是否有效"""
    is_valid, remaining = validate_allocation_amount(transaction_id, amount)
    return {"is_valid": is_valid, "remaining": remaining}
