"""
任务管理 API 路由模块（嵌入总控制台空白区）
全员共享面板，复用 main.py 的登录鉴权依赖
"""
from fastapi import APIRouter, Request, Depends, Query
from fastapi.responses import JSONResponse

from Sills.db_todo import (
    get_todo_tree,
    add_todo,
    update_todo,
    update_todo_steps,
    update_todo_cursor,
    reorder_todos,
    delete_todo,
)


def create_todo_router(login_dep) -> APIRouter:
    """创建任务管理 API 路由，注入 main.py 的 login_required 依赖"""
    api_router = APIRouter(tags=["todo-api"])

    @api_router.get("/api/todo/list")
    async def api_todo_list(
        view: str = Query("active", description="视图: active / archive"),
        keyword: str = Query("", description="搜索关键词"),
        current_user: dict = Depends(login_dep),
    ):
        """获取任务树列表与分区统计"""
        try:
            data = get_todo_tree(view=view, keyword=keyword)
            return {"success": True, **data}
        except Exception as e:
            return JSONResponse(
                status_code=500,
                content={"success": False, "message": f"查询任务失败: {str(e)}"},
            )

    @api_router.post("/api/todo/add")
    async def api_todo_add(
        request: Request,
        current_user: dict = Depends(login_dep),
    ):
        """新建主任务或一级子任务"""
        try:
            data = await request.json()
            ok, msg, item = add_todo(
                title=data.get("title", ""),
                status=data.get("status", "not_started"),
                is_urgent=data.get("is_urgent", 0),
                parent_id=data.get("parent_id"),
                created_by=current_user.get("emp_id") if current_user else "",
                steps=data.get("steps"),
                cursor_index=data.get("cursor_index", -1),
            )
            if ok:
                return {"success": True, "message": msg, "item": item}
            return JSONResponse(status_code=400, content={"success": False, "message": msg})
        except Exception as e:
            return JSONResponse(
                status_code=500,
                content={"success": False, "message": f"创建任务失败: {str(e)}"},
            )

    @api_router.post("/api/todo/update")
    async def api_todo_update(
        request: Request,
        current_user: dict = Depends(login_dep),
    ):
        """更新任务标题、状态、紧急度、折叠状态或子项完成标记"""
        try:
            data = await request.json()
            task_id = data.get("task_id")
            if not task_id:
                return JSONResponse(
                    status_code=400,
                    content={"success": False, "message": "缺少 task_id"},
                )
            ok, msg, item = update_todo(task_id, data)
            if ok:
                return {"success": True, "message": msg, "item": item}
            return JSONResponse(status_code=400, content={"success": False, "message": msg})
        except Exception as e:
            return JSONResponse(
                status_code=500,
                content={"success": False, "message": f"更新任务失败: {str(e)}"},
            )

    @api_router.post("/api/todo/steps")
    async def api_todo_steps(
        request: Request,
        current_user: dict = Depends(login_dep),
    ):
        """增删改任务步骤列表"""
        try:
            data = await request.json()
            task_id = data.get("task_id")
            steps = data.get("steps")
            if not task_id or not isinstance(steps, list):
                return JSONResponse(
                    status_code=400,
                    content={"success": False, "message": "缺少 task_id 或 steps 参数"},
                )
            ok, msg, item = update_todo_steps(
                task_id=task_id,
                steps=steps,
                cursor_index=data.get("cursor_index"),
            )
            if ok:
                return {"success": True, "message": msg, "item": item}
            return JSONResponse(status_code=400, content={"success": False, "message": msg})
        except Exception as e:
            return JSONResponse(
                status_code=500,
                content={"success": False, "message": f"更新步骤失败: {str(e)}"},
            )

    @api_router.post("/api/todo/cursor")
    async def api_todo_cursor(
        request: Request,
        current_user: dict = Depends(login_dep),
    ):
        """更新 👈 游标位置"""
        try:
            data = await request.json()
            task_id = data.get("task_id")
            cursor_index = data.get("cursor_index")
            if not task_id or cursor_index is None:
                return JSONResponse(
                    status_code=400,
                    content={"success": False, "message": "缺少 task_id 或 cursor_index"},
                )
            ok, msg, item = update_todo_cursor(task_id, int(cursor_index))
            if ok:
                return {"success": True, "message": msg, "item": item}
            return JSONResponse(status_code=400, content={"success": False, "message": msg})
        except Exception as e:
            return JSONResponse(
                status_code=500,
                content={"success": False, "message": f"更新游标失败: {str(e)}"},
            )

    @api_router.post("/api/todo/reorder")
    async def api_todo_reorder(
        request: Request,
        current_user: dict = Depends(login_dep),
    ):
        """更新同级任务排序"""
        try:
            data = await request.json()
            ordered_ids = data.get("ordered_ids")
            if not isinstance(ordered_ids, list):
                return JSONResponse(
                    status_code=400,
                    content={"success": False, "message": "ordered_ids 必须为数组"},
                )
            ok, msg = reorder_todos(ordered_ids)
            if ok:
                return {"success": True, "message": msg}
            return JSONResponse(status_code=400, content={"success": False, "message": msg})
        except Exception as e:
            return JSONResponse(
                status_code=500,
                content={"success": False, "message": f"更新排序失败: {str(e)}"},
            )

    @api_router.delete("/api/todo/{task_id}")
    async def api_todo_delete(
        task_id: str,
        current_user: dict = Depends(login_dep),
    ):
        """删除任务（若为父任务则连带删除子任务）"""
        try:
            ok, msg = delete_todo(task_id)
            if ok:
                return {"success": True, "message": msg}
            return JSONResponse(status_code=404, content={"success": False, "message": msg})
        except Exception as e:
            return JSONResponse(
                status_code=500,
                content={"success": False, "message": f"删除任务失败: {str(e)}"},
            )

    return api_router
