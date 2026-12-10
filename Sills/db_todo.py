"""
个人/团队任务管理数据库操作模块（记事本替代版）
独立表 uni_todo_task，兼容 PostgreSQL 与 SQLite
"""
import json
from datetime import datetime
from typing import Optional

from Sills.base import get_db_connection, gen_unique_id

VALID_STATUSES = ('not_started', 'in_progress', 'long_term', 'completed', 'abandoned')
ACTIVE_STATUSES = ('not_started', 'in_progress', 'long_term')
ARCHIVE_STATUSES = ('completed', 'abandoned')


def _fmt_dt(val) -> str:
    """将数据库时间字段统一格式化为字符串"""
    if val is None:
        return ''
    if isinstance(val, datetime):
        return val.strftime('%Y-%m-%d %H:%M:%S')
    s = str(val)
    return s[:19].replace('T', ' ')


def _parse_steps(steps_json) -> list:
    """安全解析步骤 JSON 数组"""
    if not steps_json:
        return []
    if isinstance(steps_json, list):
        return [str(x).strip() for x in steps_json if str(x).strip()]
    try:
        data = json.loads(steps_json)
        if isinstance(data, list):
            return [str(x).strip() for x in data if str(x).strip()]
    except (ValueError, TypeError):
        pass
    return []


def _serialize_row(row) -> dict:
    """将数据库行转为前端友好的字典结构"""
    d = dict(row)
    steps = _parse_steps(d.get('steps_json'))
    cursor = d.get('cursor_index')
    if cursor is None:
        cursor = -1
    else:
        cursor = int(cursor)
    if cursor >= len(steps):
        cursor = len(steps) - 1
    if cursor < -1:
        cursor = -1

    return {
        'task_id': d['task_id'],
        'parent_id': d.get('parent_id'),
        'title': d.get('title') or '',
        'status': d.get('status') or 'not_started',
        'is_urgent': int(d.get('is_urgent') or 0),
        'steps': steps,
        'cursor_index': cursor,
        'is_done_sub': int(d.get('is_done_sub') or 0),
        'is_collapsed': int(d.get('is_collapsed') or 0),
        'sort_order': int(d.get('sort_order') or 0),
        'created_by': d.get('created_by') or '',
        'created_at': _fmt_dt(d.get('created_at')),
        'updated_at': _fmt_dt(d.get('updated_at')),
        'status_updated_at': _fmt_dt(d.get('status_updated_at') or d.get('created_at')),
        'finished_at': _fmt_dt(d.get('finished_at')),
    }


def init_todo_table():
    """初始化 uni_todo_task 表及索引（幂等操作，兼容 PostgreSQL 与 SQLite）"""
    with get_db_connection() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS uni_todo_task (
                task_id       VARCHAR(32) PRIMARY KEY,
                parent_id     VARCHAR(32) DEFAULT NULL,
                title         TEXT NOT NULL,
                status        VARCHAR(20) NOT NULL DEFAULT 'not_started',
                is_urgent     SMALLINT NOT NULL DEFAULT 0,
                steps_json    TEXT NOT NULL DEFAULT '[]',
                cursor_index  INTEGER NOT NULL DEFAULT -1,
                is_done_sub   SMALLINT NOT NULL DEFAULT 0,
                is_collapsed  SMALLINT NOT NULL DEFAULT 0,
                sort_order    INTEGER NOT NULL DEFAULT 0,
                created_by    VARCHAR(20) DEFAULT NULL,
                created_at    TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at    TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                status_updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                finished_at   TIMESTAMP DEFAULT NULL
            )
        """)
        # 兼容已有表：检查并补充 status_updated_at 列
        try:
            conn.execute("SELECT status_updated_at FROM uni_todo_task LIMIT 1")
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
            conn.execute(
                "ALTER TABLE uni_todo_task ADD COLUMN status_updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP"
            )
            conn.execute(
                "UPDATE uni_todo_task SET status_updated_at = COALESCE(finished_at, updated_at, created_at, datetime('now', 'localtime')) WHERE status_updated_at IS NULL"
            )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_todo_status_sort ON uni_todo_task(status, sort_order)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_todo_parent ON uni_todo_task(parent_id, sort_order)"
        )


def get_todo_by_id(task_id: str) -> Optional[dict]:
    """根据 task_id 查询单条任务"""
    with get_db_connection() as conn:
        row = conn.execute(
            "SELECT * FROM uni_todo_task WHERE task_id = ?", (task_id,)
        ).fetchone()
        return _serialize_row(row) if row else None


def get_todo_tree(view: str = 'active', keyword: str = '') -> dict:
    """获取任务树列表与各分区统计计数

    Args:
        view: 'active'（主工作台）或 'archive'（归档库）
        keyword: 可选搜索关键词，匹配标题或步骤文字
    """
    target_statuses = ARCHIVE_STATUSES if view == 'archive' else ACTIVE_STATUSES
    kw = (keyword or '').strip().lower()

    with get_db_connection() as conn:
        # 统计各分区顶层任务数量
        count_rows = conn.execute("""
            SELECT status, is_urgent, COUNT(*) AS cnt
            FROM uni_todo_task
            WHERE parent_id IS NULL
            GROUP BY status, is_urgent
        """).fetchall()

        counts = {
            'active': 0,
            'archive': 0,
            'not_started': 0,
            'urgent': 0,
            'normal': 0,
            'in_progress': 0,
            'long_term': 0,
            'completed': 0,
            'abandoned': 0,
        }
        for r in count_rows:
            rd = dict(r)
            st = rd['status']
            cnt = int(rd['cnt'] or 0)
            if st in counts:
                counts[st] += cnt
            if st == 'not_started':
                if int(rd['is_urgent'] or 0) == 1:
                    counts['urgent'] += cnt
                else:
                    counts['normal'] += cnt
            if st in ACTIVE_STATUSES:
                counts['active'] += cnt
            elif st in ARCHIVE_STATUSES:
                counts['archive'] += cnt

        # 同步统计父项仍在活跃、但子项已单独归档的数量
        ind_arch_counts = conn.execute("""
            SELECT c.status, COUNT(*) AS cnt
            FROM uni_todo_task c
            JOIN uni_todo_task p ON c.parent_id = p.task_id
            WHERE c.parent_id IS NOT NULL
              AND c.status IN ('completed', 'abandoned')
              AND p.status IN ('not_started', 'in_progress', 'long_term')
            GROUP BY c.status
        """).fetchall()
        for r in ind_arch_counts:
            rd = dict(r)
            st = rd['status']
            cnt = int(rd['cnt'] or 0)
            if st in counts:
                counts[st] += cnt
            counts['archive'] += cnt

        # 查询目标视图下的顶层任务
        placeholders = ','.join(['?'] * len(target_statuses))
        order_clause = (
            "ORDER BY finished_at DESC, updated_at DESC"
            if view == 'archive'
            else "ORDER BY sort_order ASC, created_at ASC"
        )
        parent_rows = conn.execute(
            f"SELECT * FROM uni_todo_task WHERE parent_id IS NULL AND status IN ({placeholders}) {order_clause}",
            target_statuses
        ).fetchall()

        parents = [_serialize_row(r) for r in parent_rows]
        parent_ids = [p['task_id'] for p in parents]

        children_map = {pid: [] for pid in parent_ids}
        if parent_ids:
            pid_placeholders = ','.join(['?'] * len(parent_ids))
            if view == 'active':
                child_rows = conn.execute(
                    f"SELECT * FROM uni_todo_task WHERE parent_id IN ({pid_placeholders}) AND status IN ('not_started', 'in_progress', 'long_term') ORDER BY sort_order ASC, created_at ASC",
                    tuple(parent_ids)
                ).fetchall()
            else:
                child_rows = conn.execute(
                    f"SELECT * FROM uni_todo_task WHERE parent_id IN ({pid_placeholders}) ORDER BY sort_order ASC, created_at ASC",
                    tuple(parent_ids)
                ).fetchall()
            for cr in child_rows:
                cd = _serialize_row(cr)
                pid = cd['parent_id']
                if pid in children_map:
                    children_map[pid].append(cd)

        items = []
        for p in parents:
            p_children = children_map.get(p['task_id'], [])
            if kw:
                p_match = (kw in p['title'].lower()) or any(kw in s.lower() for s in p['steps'])
                matched_children = [
                    c for c in p_children
                    if (kw in c['title'].lower()) or any(kw in s.lower() for s in c['steps'])
                ]
                if not p_match and not matched_children:
                    continue
                p['children'] = p_children if p_match else matched_children
            else:
                p['children'] = p_children
            items.append(p)

        # 归档库视图：补充查询父任务仍活跃、但子项已单独归档的记录
        if view == 'archive':
            ind_rows = conn.execute("""
                SELECT c.*, p.title AS parent_title, p.status AS parent_status
                FROM uni_todo_task c
                JOIN uni_todo_task p ON c.parent_id = p.task_id
                WHERE c.parent_id IS NOT NULL
                  AND c.status IN ('completed', 'abandoned')
                  AND p.status IN ('not_started', 'in_progress', 'long_term')
                ORDER BY c.finished_at DESC, c.updated_at DESC
            """).fetchall()
            for ir in ind_rows:
                ird = dict(ir)
                item = _serialize_row(ird)
                item['is_archived_child'] = True
                item['parent_title'] = ird.get('parent_title') or ''
                item['parent_active'] = True
                item['children'] = []
                if kw:
                    hit = (
                        (kw in item['title'].lower())
                        or (kw in item['parent_title'].lower())
                        or any(kw in s.lower() for s in item['steps'])
                    )
                    if not hit:
                        continue
                items.append(item)
            items.sort(key=lambda x: (x.get('finished_at') or '', x.get('updated_at') or ''), reverse=True)

        return {'items': items, 'counts': counts}


def add_todo(
    title: str,
    status: str = 'not_started',
    is_urgent: int = 0,
    parent_id: Optional[str] = None,
    created_by: Optional[str] = None,
    steps: Optional[list] = None,
    cursor_index: int = -1,
) -> tuple:
    """新建主任务或一级子任务"""
    clean_title = (title or '').strip()
    if not clean_title:
        return False, '任务标题不能为空', None

    if status not in VALID_STATUSES:
        return False, f'无效状态: {status}', None

    urgent_val = 1 if int(is_urgent or 0) == 1 else 0
    clean_steps = [str(s).strip() for s in (steps or []) if str(s).strip()]
    cursor_val = int(cursor_index) if cursor_index is not None else -1
    if cursor_val >= len(clean_steps):
        cursor_val = len(clean_steps) - 1
    if cursor_val < -1:
        cursor_val = -1

    with get_db_connection() as conn:
        if parent_id:
            parent = conn.execute(
                "SELECT task_id, parent_id, status FROM uni_todo_task WHERE task_id = ?",
                (parent_id,)
            ).fetchone()
            if not parent:
                return False, '父任务不存在', None
            pd = dict(parent)
            if pd.get('parent_id'):
                return False, '仅支持一级父子缩进，不能在子任务下继续嵌套', None
            status = pd['status']
            urgent_val = 0
            max_row = conn.execute(
                "SELECT COALESCE(MAX(sort_order), -1) AS max_ord FROM uni_todo_task WHERE parent_id = ?",
                (parent_id,)
            ).fetchone()
        else:
            max_row = conn.execute(
                "SELECT COALESCE(MAX(sort_order), -1) AS max_ord FROM uni_todo_task WHERE parent_id IS NULL AND status = ? AND is_urgent = ?",
                (status, urgent_val)
            ).fetchone()

        next_order = int(dict(max_row)['max_ord']) + 1
        task_id = gen_unique_id('TD')
        steps_json = json.dumps(clean_steps, ensure_ascii=False)
        finished_expr = "datetime('now', 'localtime')" if status in ARCHIVE_STATUSES else "NULL"

        conn.execute(
            f"""
            INSERT INTO uni_todo_task (
                task_id, parent_id, title, status, is_urgent,
                steps_json, cursor_index, is_done_sub, is_collapsed,
                sort_order, created_by, created_at, updated_at, status_updated_at, finished_at
            ) VALUES (
                ?, ?, ?, ?, ?,
                ?, ?, 0, 0,
                ?, ?, datetime('now', 'localtime'), datetime('now', 'localtime'), datetime('now', 'localtime'), {finished_expr}
            )
            """,
            (
                task_id, parent_id or None, clean_title, status, urgent_val,
                steps_json, cursor_val, next_order, created_by or ''
            )
        )

        # 若新增了子任务，确保父任务处于展开态
        if parent_id:
            conn.execute(
                "UPDATE uni_todo_task SET is_collapsed = 0, updated_at = datetime('now', 'localtime') WHERE task_id = ?",
                (parent_id,)
            )

        created = conn.execute(
            "SELECT * FROM uni_todo_task WHERE task_id = ?", (task_id,)
        ).fetchone()
        task_dict = _serialize_row(created)
        task_dict['children'] = []
        return True, '创建成功', task_dict


def update_todo(task_id: str, data: dict) -> tuple:
    """更新任务标题、状态、紧急度、折叠态或子项完成标记"""
    with get_db_connection() as conn:
        row = conn.execute(
            "SELECT * FROM uni_todo_task WHERE task_id = ?", (task_id,)
        ).fetchone()
        if not row:
            return False, '任务不存在', None

        current = dict(row)
        updates = []
        params = []
        status_changed = False

        if 'title' in data and data['title'] is not None:
            new_title = str(data['title']).strip()
            if not new_title:
                return False, '任务标题不能为空', None
            updates.append("title = ?")
            params.append(new_title)

        new_status = None
        if 'status' in data and data['status'] is not None:
            new_status = str(data['status']).strip()
            if new_status not in VALID_STATUSES:
                return False, f'无效状态: {new_status}', None
            if new_status != current['status']:
                status_changed = True
            updates.append("status = ?")
            params.append(new_status)
            if new_status in ARCHIVE_STATUSES:
                updates.append("finished_at = datetime('now', 'localtime')")
            else:
                updates.append("finished_at = NULL")
            # 如果切换了分区，放到目标分区末尾（仅未开始区分紧急/不紧急）
            if new_status != current['status'] and not current.get('parent_id'):
                target_urgent = int(data.get('is_urgent', current['is_urgent'] or 0))
                if new_status != 'not_started':
                    target_urgent = 0
                max_row = conn.execute(
                    "SELECT COALESCE(MAX(sort_order), -1) AS max_ord FROM uni_todo_task WHERE parent_id IS NULL AND status = ? AND is_urgent = ?",
                    (new_status, target_urgent)
                ).fetchone()
                updates.append("sort_order = ?")
                params.append(int(dict(max_row)['max_ord']) + 1)

        if 'is_urgent' in data and data['is_urgent'] is not None:
            urgent_val = 1 if int(data['is_urgent']) == 1 else 0
            if urgent_val != int(current.get('is_urgent') or 0):
                status_changed = True
            updates.append("is_urgent = ?")
            params.append(urgent_val)

        if 'is_collapsed' in data and data['is_collapsed'] is not None:
            updates.append("is_collapsed = ?")
            params.append(1 if int(data['is_collapsed']) == 1 else 0)

        if 'is_done_sub' in data and data['is_done_sub'] is not None:
            done_val = 1 if int(data['is_done_sub']) == 1 else 0
            if done_val != int(current.get('is_done_sub') or 0):
                status_changed = True
            updates.append("is_done_sub = ?")
            params.append(done_val)

        # 子项提升为独立主任务（继承原父项所在分区与紧急度，保留步骤与游标）
        if data.get('promote_to_parent') and current.get('parent_id'):
            parent_row = conn.execute(
                "SELECT status, is_urgent FROM uni_todo_task WHERE task_id = ?",
                (current['parent_id'],)
            ).fetchone()
            target_status = dict(parent_row)['status'] if parent_row else current['status']
            target_urgent = int(dict(parent_row)['is_urgent'] or 0) if parent_row else 0
            if target_status != 'not_started':
                target_urgent = 0
            max_row = conn.execute(
                "SELECT COALESCE(MAX(sort_order), -1) AS max_ord FROM uni_todo_task WHERE parent_id IS NULL AND status = ? AND is_urgent = ?",
                (target_status, target_urgent)
            ).fetchone()
            updates.append("parent_id = NULL")
            updates.append("status = ?")
            params.append(target_status)
            updates.append("is_urgent = ?")
            params.append(target_urgent)
            updates.append("is_done_sub = 0")
            updates.append("sort_order = ?")
            params.append(int(dict(max_row)['max_ord']) + 1)

        # 已单独归档的子项恢复回原父任务
        if data.get('restore_to_parent') and current.get('parent_id'):
            parent_row = conn.execute(
                "SELECT status FROM uni_todo_task WHERE task_id = ?",
                (current['parent_id'],)
            ).fetchone()
            status_changed = True
            if parent_row and dict(parent_row)['status'] in ACTIVE_STATUSES:
                updates.append("status = ?")
                params.append(dict(parent_row)['status'])
                updates.append("finished_at = NULL")
                conn.execute(
                    "UPDATE uni_todo_task SET is_collapsed = 0, updated_at = datetime('now', 'localtime') WHERE task_id = ?",
                    (current['parent_id'],)
                )
            else:
                updates.append("parent_id = NULL")
                updates.append("status = 'not_started'")
                updates.append("finished_at = NULL")

        if not updates:
            return True, '无变更', _serialize_row(row)

        if status_changed:
            updates.append("status_updated_at = datetime('now', 'localtime')")
        updates.append("updated_at = datetime('now', 'localtime')")
        params.append(task_id)

        conn.execute(
            f"UPDATE uni_todo_task SET {', '.join(updates)} WHERE task_id = ?",
            tuple(params)
        )

        # 父任务切换状态时，同步子任务状态（不覆盖已单独归档的子项）
        if new_status and not current.get('parent_id'):
            if new_status in ARCHIVE_STATUSES:
                conn.execute(
                    "UPDATE uni_todo_task SET status = ?, finished_at = datetime('now', 'localtime'), status_updated_at = datetime('now', 'localtime'), updated_at = datetime('now', 'localtime') WHERE parent_id = ? AND status NOT IN ('completed', 'abandoned')",
                    (new_status, task_id)
                )
            elif current['status'] in ARCHIVE_STATUSES:
                # 从归档恢复父任务时，一并恢复下属子项
                conn.execute(
                    "UPDATE uni_todo_task SET status = ?, finished_at = NULL, status_updated_at = datetime('now', 'localtime'), updated_at = datetime('now', 'localtime') WHERE parent_id = ?",
                    (new_status, task_id)
                )
            else:
                # 活跃态之间流转，仅同步未归档的子项
                conn.execute(
                    "UPDATE uni_todo_task SET status = ?, finished_at = NULL, status_updated_at = datetime('now', 'localtime'), updated_at = datetime('now', 'localtime') WHERE parent_id = ? AND status NOT IN ('completed', 'abandoned')",
                    (new_status, task_id)
                )

        updated = conn.execute(
            "SELECT * FROM uni_todo_task WHERE task_id = ?", (task_id,)
        ).fetchone()
        return True, '更新成功', _serialize_row(updated)


def update_todo_steps(task_id: str, steps: list, cursor_index: Optional[int] = None) -> tuple:
    """更新任务步骤列表并自动修正游标下标"""
    clean_steps = [str(s).strip() for s in (steps or []) if str(s).strip()]

    with get_db_connection() as conn:
        row = conn.execute(
            "SELECT * FROM uni_todo_task WHERE task_id = ?", (task_id,)
        ).fetchone()
        if not row:
            return False, '任务不存在', None

        old_cur = int(dict(row).get('cursor_index') or -1)
        cur_val = int(old_cur if cursor_index is None else cursor_index)
        if cur_val >= len(clean_steps):
            cur_val = len(clean_steps) - 1
        if cur_val < -1:
            cur_val = -1

        steps_json = json.dumps(clean_steps, ensure_ascii=False)
        if cur_val != old_cur:
            conn.execute(
                "UPDATE uni_todo_task SET steps_json = ?, cursor_index = ?, status_updated_at = datetime('now', 'localtime'), updated_at = datetime('now', 'localtime') WHERE task_id = ?",
                (steps_json, cur_val, task_id)
            )
        else:
            conn.execute(
                "UPDATE uni_todo_task SET steps_json = ?, cursor_index = ?, updated_at = datetime('now', 'localtime') WHERE task_id = ?",
                (steps_json, cur_val, task_id)
            )
        updated = conn.execute(
            "SELECT * FROM uni_todo_task WHERE task_id = ?", (task_id,)
        ).fetchone()
        return True, '步骤已更新', _serialize_row(updated)


def update_todo_cursor(task_id: str, cursor_index: int) -> tuple:
    """快速更新 👈 游标位置"""
    with get_db_connection() as conn:
        row = conn.execute(
            "SELECT * FROM uni_todo_task WHERE task_id = ?", (task_id,)
        ).fetchone()
        if not row:
            return False, '任务不存在', None

        old_cur = int(dict(row).get('cursor_index') or -1)
        steps = _parse_steps(dict(row).get('steps_json'))
        cur_val = int(cursor_index)
        if cur_val >= len(steps):
            cur_val = len(steps) - 1
        if cur_val < -1:
            cur_val = -1

        if cur_val != old_cur:
            conn.execute(
                "UPDATE uni_todo_task SET cursor_index = ?, status_updated_at = datetime('now', 'localtime'), updated_at = datetime('now', 'localtime') WHERE task_id = ?",
                (cur_val, task_id)
            )
        else:
            conn.execute(
                "UPDATE uni_todo_task SET cursor_index = ?, updated_at = datetime('now', 'localtime') WHERE task_id = ?",
                (cur_val, task_id)
            )
        updated = conn.execute(
            "SELECT * FROM uni_todo_task WHERE task_id = ?", (task_id,)
        ).fetchone()
        return True, '游标已更新', _serialize_row(updated)


def reorder_todos(ordered_ids: list) -> tuple:
    """更新同级任务排序权重"""
    if not isinstance(ordered_ids, list):
        return False, 'ordered_ids 必须为数组'
    with get_db_connection() as conn:
        for idx, tid in enumerate(ordered_ids):
            if tid:
                conn.execute(
                    "UPDATE uni_todo_task SET sort_order = ?, updated_at = datetime('now', 'localtime') WHERE task_id = ?",
                    (idx, str(tid))
                )
    return True, '排序已更新'


def delete_todo(task_id: str) -> tuple:
    """删除任务（若为父任务则级联删除其子任务）"""
    with get_db_connection() as conn:
        row = conn.execute(
            "SELECT task_id FROM uni_todo_task WHERE task_id = ?", (task_id,)
        ).fetchone()
        if not row:
            return False, '任务不存在'

        conn.execute("DELETE FROM uni_todo_task WHERE parent_id = ?", (task_id,))
        conn.execute("DELETE FROM uni_todo_task WHERE task_id = ?", (task_id,))
    return True, '已删除'
