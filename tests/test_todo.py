"""
任务管理模块（uni_todo_task）单元测试与接口回归测试
每次测试自动清理自己产生的测试数据，不污染生产/开发数据库
"""
import pytest
from fastapi.testclient import TestClient

from main import app
from Sills.db_todo import (
    init_todo_table,
    add_todo,
    get_todo_tree,
    get_todo_by_id,
    update_todo,
    update_todo_steps,
    update_todo_cursor,
    reorder_todos,
    delete_todo,
)


@pytest.fixture(autouse=True)
def ensure_table_and_cleanup():
    """确保表存在，并在每个测试结束后清理创建的任务"""
    init_todo_table()
    created_ids = []
    yield created_ids
    for tid in reversed(created_ids):
        try:
            delete_todo(tid)
        except Exception:
            pass


def test_crud_and_one_level_hierarchy(ensure_table_and_cleanup):
    created = ensure_table_and_cleanup

    ok, _, parent = add_todo(title="[TEST] taeju", status="long_term", created_by="001")
    assert ok and parent["task_id"].startswith("TD")
    created.append(parent["task_id"])

    ok, _, child = add_todo(title="[TEST] BSS138 测试", parent_id=parent["task_id"], created_by="001")
    assert ok and child["parent_id"] == parent["task_id"]
    assert child["status"] == "long_term"

    # 不允许二级嵌套
    ok_nested, msg_nested, _ = add_todo(title="[TEST] 二级子任务", parent_id=child["task_id"])
    assert not ok_nested
    assert "一级" in msg_nested

    tree = get_todo_tree(view="active", keyword="[TEST] BSS138")
    matched = [x for x in tree["items"] if x["task_id"] == parent["task_id"]]
    assert len(matched) == 1
    assert len(matched[0]["children"]) == 1
    assert matched[0]["children"][0]["task_id"] == child["task_id"]


def test_steps_and_cursor_boundaries(ensure_table_and_cleanup):
    created = ensure_table_and_cleanup

    ok, _, task = add_todo(title="[TEST] changsei CSR1206", status="long_term")
    assert ok
    tid = task["task_id"]
    created.append(tid)

    ok, _, updated = update_todo_steps(tid, ["PI盖章", "采购", "发货", "结款"], cursor_index=2)
    assert ok
    assert updated["steps"] == ["PI盖章", "采购", "发货", "结款"]
    assert updated["cursor_index"] == 2

    # 游标越界自动钳制
    ok, _, clamped = update_todo_cursor(tid, 99)
    assert ok and clamped["cursor_index"] == 3

    # 取消游标
    ok, _, reset = update_todo_cursor(tid, -1)
    assert ok and reset["cursor_index"] == -1

    # 缩减步骤时游标自动修正
    update_todo_cursor(tid, 3)
    ok, _, shrunk = update_todo_steps(tid, ["PI盖章", "采购"])
    assert ok and shrunk["cursor_index"] == 1


def test_status_flow_archive_and_cascade_delete(ensure_table_and_cleanup):
    created = ensure_table_and_cleanup

    ok, _, parent = add_todo(title="[TEST] 见XT工作人员", status="not_started", is_urgent=1)
    assert ok
    pid = parent["task_id"]
    created.append(pid)

    ok, _, child = add_todo(title="[TEST] 转账汇款问题", parent_id=pid)
    assert ok
    cid = child["task_id"]

    # 归档父任务 -> 同步归档子任务并记录 finished_at
    ok, _, done_parent = update_todo(pid, {"status": "completed"})
    assert ok and done_parent["status"] == "completed" and done_parent["finished_at"] != ""
    done_child = get_todo_by_id(cid)
    assert done_child["status"] == "completed" and done_child["finished_at"] != ""

    # 恢复到进行中 -> 清空 finished_at
    ok, _, restored = update_todo(pid, {"status": "in_progress"})
    assert ok and restored["status"] == "in_progress" and restored["finished_at"] == ""
    assert get_todo_by_id(cid)["status"] == "in_progress"

    # 级联删除父任务
    ok, _ = delete_todo(pid)
    assert ok
    assert get_todo_by_id(pid) is None
    assert get_todo_by_id(cid) is None


def test_status_updated_at_semantics(ensure_table_and_cleanup):
    import time
    created = ensure_table_and_cleanup

    ok, _, task = add_todo(title="[TEST] 时间戳语义", status="not_started")
    assert ok and task["status_updated_at"] != ""
    tid = task["task_id"]
    created.append(tid)
    initial_status_ts = task["status_updated_at"]

    time.sleep(1.1)
    # 仅改标题不更新 status_updated_at
    ok, _, renamed = update_todo(tid, {"title": "[TEST] 时间戳语义-改名"})
    assert ok and renamed["status_updated_at"] == initial_status_ts

    # 切换状态会更新 status_updated_at
    ok, _, moved = update_todo(tid, {"status": "in_progress"})
    assert ok and moved["status_updated_at"] != initial_status_ts
    after_status_ts = moved["status_updated_at"]

    time.sleep(1.1)
    # 添加步骤并移动游标会更新 status_updated_at
    ok, _, with_steps = update_todo_steps(tid, ["步骤A", "步骤B"], cursor_index=0)
    assert ok and with_steps["status_updated_at"] != after_status_ts


def test_reorder_and_api_endpoints(ensure_table_and_cleanup):
    created = ensure_table_and_cleanup
    client = TestClient(app)
    client.cookies.set("emp_id", "001")
    client.cookies.set("rule", "3")
    client.cookies.set("account", "Admin")

    # 首页总控制台包含任务管理面板
    res_home = client.get("/")
    assert res_home.status_code == 200
    assert "todo-panel-root" in res_home.text

    # API 新建两条任务并排序
    r1 = client.post("/api/todo/add", json={"title": "[TEST] API任务A", "status": "not_started", "is_urgent": 0})
    assert r1.status_code == 200 and r1.json()["success"]
    id1 = r1.json()["item"]["task_id"]
    created.append(id1)

    r2 = client.post("/api/todo/add", json={"title": "[TEST] API任务B", "status": "not_started", "is_urgent": 0})
    assert r2.status_code == 200 and r2.json()["success"]
    id2 = r2.json()["item"]["task_id"]
    created.append(id2)

    r_ord = client.post("/api/todo/reorder", json={"ordered_ids": [id2, id1]})
    assert r_ord.status_code == 200 and r_ord.json()["success"]

    r_list = client.get("/api/todo/list", params={"view": "active", "keyword": "[TEST] API任务"})
    assert r_list.status_code == 200
    ids = [x["task_id"] for x in r_list.json()["items"]]
    assert ids.index(id2) < ids.index(id1)

    # API 步骤与游标
    r_steps = client.post("/api/todo/steps", json={"task_id": id1, "steps": ["步骤1", "步骤2"], "cursor_index": 0})
    assert r_steps.status_code == 200 and r_steps.json()["item"]["cursor_index"] == 0

    r_cur = client.post("/api/todo/cursor", json={"task_id": id1, "cursor_index": 1})
    assert r_cur.status_code == 200 and r_cur.json()["item"]["cursor_index"] == 1

    # API 删除
    r_del = client.delete(f"/api/todo/{id1}")
    assert r_del.status_code == 200 and r_del.json()["success"]


def test_promote_child_to_parent(ensure_table_and_cleanup):
    created = ensure_table_and_cleanup

    ok, _, parent = add_todo(title="[TEST] 父任务组", status="not_started", is_urgent=1)
    assert ok
    pid = parent["task_id"]
    created.append(pid)

    ok, _, child = add_todo(title="[TEST] 子任务提升", parent_id=pid)
    assert ok
    cid = child["task_id"]
    created.append(cid)

    update_todo_steps(cid, ["测试", "报告"], cursor_index=1)
    ok, _, promoted = update_todo(cid, {"promote_to_parent": True})
    assert ok
    assert promoted["parent_id"] is None
    assert promoted["status"] == "not_started"
    assert promoted["is_urgent"] == 1
    assert promoted["steps"] == ["测试", "报告"]
    assert promoted["cursor_index"] == 1
    assert promoted["is_done_sub"] == 0


def test_archive_and_restore_child_independently(ensure_table_and_cleanup):
    created = ensure_table_and_cleanup

    ok, _, parent = add_todo(title="[TEST] taeju组", status="long_term")
    assert ok
    pid = parent["task_id"]
    created.append(pid)

    ok, _, c1 = add_todo(title="[TEST] 子项1-先归档", parent_id=pid)
    ok2, _, c2 = add_todo(title="[TEST] 子项2-继续跟进", parent_id=pid)
    assert ok and ok2

    # 单独归档子项1
    ok, _, arch_c1 = update_todo(c1["task_id"], {"status": "completed"})
    assert ok and arch_c1["status"] == "completed" and arch_c1["finished_at"] != ""

    # 主工作台仅显示未归档的子项2
    active_tree = get_todo_tree(view="active", keyword="[TEST] taeju组")
    p_item = [x for x in active_tree["items"] if x["task_id"] == pid][0]
    assert [c["task_id"] for c in p_item["children"]] == [c2["task_id"]]

    # 归档库可查到单独归档的子项1，并带原父项名
    arch_tree = get_todo_tree(view="archive", keyword="[TEST] 子项1")
    matched = [x for x in arch_tree["items"] if x["task_id"] == c1["task_id"]]
    assert len(matched) == 1
    assert matched[0]["is_archived_child"] is True
    assert matched[0]["parent_title"] == "[TEST] taeju组"

    # 恢复回原父项
    ok, _, restored = update_todo(c1["task_id"], {"restore_to_parent": True})
    assert ok and restored["status"] == "long_term" and restored["finished_at"] == ""
    active_after = get_todo_tree(view="active", keyword="[TEST] taeju组")
    p_after = [x for x in active_after["items"] if x["task_id"] == pid][0]
    assert len(p_after["children"]) == 2
