# 回归测试用例表

用于确保系统功能稳定性和回归测试。

---

## 测试环境配置

- **测试数据库**: `uni_platform_test.db` (独立测试库)
- **测试框架**: pytest + pytest-cov
- **执行命令**: `pytest tests/ -v --cov=Sills`

---

## 测试用例清单

### 1. 用户认证模块 (AUTH)

| 用例 ID | 测试项 | 测试步骤 | 预期结果 | 状态 |
|---------|--------|----------|----------|------|
| AUTH-TC001 | 正常登录 | 使用正确的账号密码登录 | 登录成功，返回用户信息 | ⬜ |
| AUTH-TC002 | 错误密码 | 使用错误密码登录 | 登录失败，提示"密码错误" | ⬜ |
| AUTH-TC003 | 账号不存在 | 使用不存在的账号登录 | 登录失败，提示"账号不存在" | ⬜ |
| AUTH-TC004 | 禁用账号登录 | 使用 rule=4 的账号登录 | 登录失败，提示"此账号被限制登录" | ⬜ |
| AUTH-TC005 | 修改密码 | 修改当前用户密码 | 密码修改成功，新密码可登录 | ⬜ |
| AUTH-TC006 | 默认管理员 | 使用 Admin/uni519 登录 | 登录成功，拥有管理员权限 | ⬜ |

---

### 2. 员工管理模块 (EMP)

| 用例 ID | 测试项 | 测试步骤 | 预期结果 | 状态 |
|---------|--------|----------|----------|------|
| EMP-TC001 | 获取员工列表 | 调用 get_emp_list() | 返回员工列表和总数 | ⬜ |
| EMP-TC002 | 员工分页 | 设置 page=2, page_size=10 | 返回第 11-20 条记录 | ⬜ |
| EMP-TC003 | 员工搜索 | 搜索姓名包含"张"的员工 | 返回匹配的员工 | ⬜ |
| EMP-TC004 | 添加员工 | 调用 add_employee() 添加新员工 | 添加成功，emp_id 自增 | ⬜ |
| EMP-TC005 | 员工编号唯一 | 添加相同 emp_id 的员工 | 添加失败，提示已存在 | ⬜ |
| EMP-TC006 | 批量导入员工 | 调用 batch_import_text() 导入 CSV | 成功导入，返回成功数 | ⬜ |
| EMP-TC007 | 更新员工 | 调用 update_employee() 更新信息 | 更新成功 | ⬜ |
| EMP-TC008 | 删除员工 | 调用 delete_employee() 删除员工 | 删除成功 | ⬜ |

---

### 3. 客户管理模块 (CLI)

| 用例 ID | 测试项 | 测试步骤 | 预期结果 | 状态 |
|---------|--------|----------|----------|------|
| CLI-TC001 | 获取客户列表 | 调用 get_cli_list() | 返回客户列表和总数 | ⬜ |
| CLI-TC002 | 客户搜索 | 搜索客户名称或地区 | 返回匹配的客户 | ⬜ |
| CLI-TC003 | 添加客户 | 调用 add_cli() 添加新客户 | 添加成功，cli_id 自动生成 (C001) | ⬜ |
| CLI-TC004 | 客户编号唯一 | 添加相同 cli_id 的客户 | 添加失败 | ⬜ |
| CLI-TC005 | 默认利润率 | 添加客户未指定 margin_rate | 默认为 10.0 | ⬜ |
| CLI-TC006 | 批量导入客户 | 调用 batch_import_cli_text() | 成功导入，返回成功数 | ⬜ |
| CLI-TC007 | 更新客户 | 调用 update_cli() 更新信息 | 更新成功 | ⬜ |
| CLI-TC008 | 删除客户 | 调用 delete_cli() 删除客户 | 删除成功 | ⬜ |
| CLI-TC009 | 删除有订单的客户 | 删除已有关联订单的客户 | 删除失败 (外键约束) | ⬜ |

---

### 4. 供应商管理模块 (VEN)

| 用例 ID | 测试项 | 测试步骤 | 预期结果 | 状态 |
|---------|--------|----------|----------|------|
| VEN-TC001 | 获取供应商列表 | 调用 get_paginated_list('uni_vendor') | 返回供应商列表 | ⬜ |
| VEN-TC002 | 添加供应商 | 调用 add_vendor() | 添加成功，vendor_id 自动生成 (V001) | ⬜ |
| VEN-TC003 | 批量导入供应商 | 调用 batch_import_vendor_text() | 成功导入 | ⬜ |
| VEN-TC004 | 更新供应商 | 调用 update_vendor() | 更新成功 | ⬜ |
| VEN-TC005 | 删除供应商 | 调用 delete_vendor() | 删除成功 | ⬜ |

---

### 5. 询价管理模块 (QUO)

| 用例 ID | 测试项 | 测试步骤 | 预期结果 | 状态 |
|---------|--------|----------|----------|------|
| QUO-TC001 | 获取询价列表 | 调用 get_quote_list() | 返回询价列表和总数 | ⬜ |
| QUO-TC002 | 询价多条件筛选 | 按日期、客户、状态筛选 | 返回筛选后的结果 | ⬜ |
| QUO-TC003 | 添加询价 | 调用 add_quote() | 添加成功，quote_id 自动生成 | ⬜ |
| QUO-TC004 | 批量导入询价 | 调用 batch_import_quote_text() | 成功导入 | ⬜ |
| QUO-TC005 | 更新询价 | 调用 update_quote() | 更新成功 | ⬜ |
| QUO-TC006 | 删除询价 | 调用 delete_quote() | 删除成功 | ⬜ |
| QUO-TC007 | 批量删除询价 | 调用 batch_delete_quote() | 批量删除成功 | ⬜ |
| QUO-TC008 | 批量复制询价 | 调用 batch_copy_quote() | 成功复制，生成新 quote_id | ⬜ |
| QUO-TC009 | 询价转报价 | 调用 batch_convert_from_quote() | 生成报价单，询价标记为已转 | ⬜ |

---

### 6. 报价管理模块 (OFF)

| 用例 ID | 测试项 | 测试步骤 | 预期结果 | 状态 |
|---------|--------|----------|----------|------|
| OFF-TC001 | 获取报价列表 | 调用 get_offer_list() | 返回报价列表和总数 | ⬜ |
| OFF-TC002 | 报价多条件筛选 | 按日期、客户、供应商筛选 | 返回筛选后的结果 | ⬜ |
| OFF-TC003 | 添加报价 | 调用 add_offer() | 添加成功，offer_id 自动生成 | ⬜ |
| OFF-TC004 | 报价自动利润率 | 添加报价时自动计算 offer_price | 按客户 margin_rate 计算 | ⬜ |
| OFF-TC005 | 报价汇率换算 | 添加报价后检查 price_kwr/price_usd | 按最新汇率换算 | ⬜ |
| OFF-TC006 | 批量导入报价 | 调用 batch_import_offer_text() | 成功导入 | ⬜ |
| OFF-TC007 | 更新报价 | 调用 update_offer() | 更新成功 | ⬜ |
| OFF-TC008 | 删除报价 | 调用 delete_offer() | 删除成功 | ⬜ |
| OFF-TC009 | 批量删除报价 | 调用 batch_delete_offer() | 批量删除成功 | ⬜ |
| OFF-TC010 | 报价转订单 | 调用 batch_convert_from_offer() | 生成订单，报价标记为已转 | ⬜ |
| OFF-TC011 | 重复转换检查 | 对已转换的询价再次转换 | 转换失败，提示已存在 | ⬜ |
| OFF-TC012 | 更新报价-解析匹配当天 | 输入"型号 成本价 批号 交期"调 preview_update_cost | 匹配当天录入同型号最新一条，预览含旧值/新值 | ✅ |
| OFF-TC013 | 更新报价-字段不足解析 | 仅输入"型号 成本价" | 只更新成本价，批号/交期不变 | ✅ |
| OFF-TC014 | 更新报价-执行落库 | 预览确认后调 execute_update_cost | 库中 cost_price_rmb/date_code/delivery_date 更新，offer_price 不联动 | ✅ |
| OFF-TC015 | 更新报价-历史数据不动 | 把记录 created_at 改为昨天再 preview | 匹配不到当天记录，进 errors，库值不变 | ✅ |
| OFF-TC016 | 更新报价-非法成本价跳过 | 成本价填非数字(abc) | 该行报"成本价格式错误"跳过，不更新 | ✅ |
| OFF-TC017 | 更新报价-韩元列全字段更新 | 输入"型号 成本价 批号 交期 韩元"(5字段)调 preview_update_cost | preview_list 含 update_price_kwr=True，old/new_price_kwr 正确；执行后 price_kwr 落库 | ✅ 新增 (2026-07-14) |
| OFF-TC018 | 更新报价-韩元列缺省不更新 | 输入仅4字段(无韩元)或占位"型号 成本价,,,韩元" | 韩元留空时 update_price_kwr=False，price_kwr 保持原值不变 | ✅ 新增 (2026-07-14) |
| OFF-TC019 | 更新报价-韩元非法值跳过 | 韩元位填非数字(abc) | 该行报"韩元价格式错误"跳过，不更新 | ✅ 新增 (2026-07-14) |
| OFF-TC020 | 复制组合-追加明细行 | 选中多行点"复制组合"，粘贴剪贴板 | 前N行为原 combined_info；空一行后追加N行明细，每行 5 字段(报价型号/成本价/批号/交期/报价KRW)以 Tab 分隔；无分隔线；alert 提示条数 | ✅ 新增 (2026-07-15) |
| OFF-TC021 | 文档生成-行序按列表顺序 | 取3条offer，打乱顺序传入 offer_ids 调 get_offers_for_document / get_offers_for_ci_with_currency (PG环境) | 返回行序 = 列表顺序(offer_date DESC, created_at DESC, offer_id DESC)，不受传入顺序/PG默认乱序影响 | ✅ 新增 (2026-07-16) |
| OFF-TC022 | Shift 当前页范围勾选 | 普通点击确定新起点后 Shift 点击，验证正向、反向、重复 Shift 和页面刷新 | 新起点的首次 Shift 清空旧选择，仅勾选新范围；未重设起点时重复 Shift 保留旧选择并沿用原起点；刷新后起点重置 | ✅ |
| OFF-TC023 | 智能带入保留中英文逗号 | 分别用竖线和空格分隔字段，在型号/品牌中加入中英文逗号，执行解析填入及直接插入预览 | 逗号不作为分隔符且保留在字段内容中，型号/品牌/数量解析正确 | ✅ |
| OFF-TC024 | 智能带入高度记忆 | 首次打开新增报价检查输入框高度，手动纵向拉高后刷新页面并重开弹窗 | 首次默认5行；调整后保存像素高度，刷新及重开弹窗均恢复上次高度 | ✅ |
| OFF-TC025 | 新增报价弹框响应式宽度 | 分别在1200px和600px宽视口打开新增报价弹框 | 宽屏弹框为750px；窄屏自动缩小且不横向溢出，弹框左右边距保留 | ✅ |
| OFF-TC026 | 新增报价框外点击关闭 | 填写型号后点击弹框内部，再点击框外遮罩，重新打开弹框 | 框内点击不关闭；框外点击直接关闭且无确认提示；重开后未提交型号仍保留 | ✅ |
| OFF-TC027 | 新增报价移除更新报价区域 | 打开新增报价弹框，检查更新报价标题、输入框、按钮、说明及消息区域 | 整个更新报价区域不存在且不占空间；智能带入和新增报价字段正常；后端更新报价接口保留 | ✅ |
| OFF-TC028 | 直接插入数量清理及无效行跳过 | 多行输入数量1,000pcs、1.5、abc，检查直接插入预览并确认提交 | 前两行数量显示并提交1000、15；无数字行跳过且提示数量无效；其他有效行正常提交 | ✅ |
| OFF-TC029 | 取消预览恢复新增报价 | 打开直接插入预览后分别点击取消和右上角×，并检查确认插入路径 | 取消/×均关闭预览并恢复新增报价，原输入保留；确认插入只关闭预览，不恢复新增报价 | ✅ |
| OFF-TC030 | 直接插入空客户统一回退 | 分别测试有效行含空客户/未匹配客户、全部客户已匹配、表单客户为空三种场景 | 有空客户且表单已选时所有有效行预览及提交客户统一为表单客户；全匹配不覆盖；表单为空时保持原客户及“-” | ✅ |

---

### 7. 销售订单模块 (ORD)

| 用例 ID | 测试项 | 测试步骤 | 预期结果 | 状态 |
|---------|--------|----------|----------|------|
| ORD-TC001 | 获取订单列表 | 调用 get_order_list() | 返回订单列表和总数 | ⬜ |
| ORD-TC002 | 订单多条件筛选 | 按日期、客户、完成状态筛选 | 返回筛选后的结果 | ⬜ |
| ORD-TC003 | 添加订单 | 调用 add_order() | 添加成功，order_no 自动生成 | ⬜ |
| ORD-TC004 | 订单编号唯一 | 添加相同 order_id 的订单 | 添加失败 | ⬜ |
| ORD-TC005 | 订单利润计算 | 检查返回的 profit/total_profit | 计算正确 | ⬜ |
| ORD-TC006 | 批量导入订单 | 调用 batch_import_order() | 成功导入 | ⬜ |
| ORD-TC007 | 更新订单状态 | 调用 update_order_status() | 状态更新成功 | ⬜ |
| ORD-TC008 | 更新订单信息 | 调用 update_order() | 更新成功 | ⬜ |
| ORD-TC009 | 删除订单 | 调用 delete_order() | 删除成功 | ⬜ |
| ORD-TC010 | 删除有采购的订单 | 删除已被采购引用的订单 | 删除失败 (外键约束) | ⬜ |
| ORD-TC011 | 批量删除订单 | 调用 batch_delete_order() | 批量删除成功 | ⬜ |
| ORD-TC012 | 订单转采购 | 调用 batch_convert_from_order() | 生成采购单，订单标记为已转 | ⬜ |

---

### 8. 采购管理模块 (BUY)

| 用例 ID | 测试项 | 测试步骤 | 预期结果 | 状态 |
|---------|--------|----------|----------|------|
| BUY-TC001 | 获取采购列表 | 调用 get_buy_list() | 返回采购列表和总数 | ⬜ |
| BUY-TC002 | 采购多条件筛选 | 按日期、订单、发货状态筛选 | 返回筛选后的结果 | ⬜ |
| BUY-TC003 | 添加采购 | 调用 add_buy() | 添加成功，buy_id 自动生成 | ⬜ |
| BUY-TC004 | 批量导入采购 | 调用 batch_import_buy() | 成功导入 | ⬜ |
| BUY-TC005 | 更新采购节点 | 调用 update_buy_node() 更新 4 节点状态 | 节点更新成功 | ⬜ |
| BUY-TC006 | 更新采购信息 | 调用 update_buy() | 更新成功，自动计算 total_amount | ⬜ |
| BUY-TC007 | 删除采购 | 调用 delete_buy() | 删除成功 | ⬜ |
| BUY-TC008 | 批量删除采购 | 调用 batch_delete_buy() | 批量删除成功 | ⬜ |

---

### 9. 汇率管理模块 (EXR)

| 用例 ID | 测试项 | 测试步骤 | 预期结果 | 状态 |
|---------|--------|----------|----------|------|
| EXR-TC001 | 获取汇率列表 | 调用 get_daily_list() | 返回汇率列表 | ⬜ |
| EXR-TC002 | 添加汇率 | 调用 add_daily() | 添加成功 | ⬜ |
| EXR-TC003 | 重复日期币种 | 添加相同 date+currency 的记录 | 添加失败 (唯一约束) | ⬜ |
| EXR-TC004 | 更新汇率 | 调用 update_daily() | 更新成功 | ⬜ |
| EXR-TC005 | 获取最新汇率 | 查询最新 USD/KRW 汇率 | 返回最新记录 | ⬜ |

---

### 10. 数据库基础模块 (BASE)

| 用例 ID | 测试项 | 测试步骤 | 预期结果 | 状态 |
|---------|--------|----------|----------|------|
| BASE-TC001 | 数据库初始化 | 调用 init_db() | 所有表创建成功 | ⬜ |
| BASE-TC002 | 双环境隔离 | prod/dev 环境使用不同数据库 | 数据隔离正确 | ⬜ |
| BASE-TC003 | 分页查询 | 调用 get_paginated_list() | 返回正确的分页数据 | ⬜ |
| BASE-TC004 | 外键约束开启 | 检查 PRAGMA foreign_keys | ON | ⬜ |

---

## 集成测试用例

| 用例 ID | 测试项 | 测试步骤 | 预期结果 | 状态 |
|---------|--------|----------|----------|------|
| INT-TC001 | 完整业务流程 | 客户→询价→报价→订单→采购 | 全流程数据关联正确 | ⬜ |
| INT-TC002 | 利润计算链路 | 报价成本→订单售价→采购成本 | 利润计算正确 | ⬜ |
| INT-TC003 | 汇率换算链路 | 汇率→报价 KRW/USD→订单 KRW/USD | 换算正确 | ⬜ |
| INT-TC004 | 状态流转 | 询价→报价→订单→采购状态变更 | 状态标记正确传递 | ⬜ |

---

## 测试数据 fixtures

```python
# tests/conftest.py
import pytest
from Sills.base import get_db_connection, init_db

@pytest.fixture(scope="session")
def test_db():
    """初始化测试数据库"""
    init_db()
    yield
    # 清理测试数据

@pytest.fixture
def sample_emp():
    """示例员工数据"""
    return {
        "emp_name": "测试员工",
        "account": "test001",
        "password": "123456",
        "rule": "2"
    }

@pytest.fixture
def sample_cli():
    """示例客户数据"""
    return {
        "cli_name": "测试公司",
        "region": "韩国",
        "margin_rate": 15.0
    }
```

---

## 覆盖率要求

| 模块 | 目标覆盖率 |
|------|----------|
| Sills/base.py | 90% |
| Sills/db_emp.py | 90% |
| Sills/db_cli.py | 90% |
| Sills/db_vendor.py | 90% |
| Sills/db_quote.py | 85% |
| Sills/db_offer.py | 85% |
| Sills/db_order.py | 85% |
| Sills/db_buy.py | 85% |
| Sills/db_daily.py | 90% |

---

## 执行测试

```bash
# 运行所有测试
pytest tests/ -v

# 运行特定模块测试
pytest tests/test_emp.py -v
pytest tests/test_quote.py -v

# 生成覆盖率报告
pytest tests/ --cov=Sills --cov-report=html

# 运行并生成 JUnit XML 报告
pytest tests/ --junitxml=test-results.xml
```

---

*最后更新：2026-02-28*

---

## 测试用例: ID 生成器批量唯一性

**新增日期**: 2026-06-16
**触发 Bug**: errors.md Bug 3

### TC-ID-001: 6 个 ID 生成器在 5000 次连续调用中零重复
**模块**: `Sills/base.py::gen_unique_id` 及调用方
**步骤**:
```python
from Sills.db_prospect import get_next_prospect_id
from Sills.db_contact import get_next_contact_id
from Sills.db_contact_group import get_next_group_id
from Sills.db_email_task import get_next_task_id
from Sills.db_email_template import get_next_template_id
from Sills.db_email_account import get_next_account_id

for f in [get_next_prospect_id, get_next_contact_id, get_next_group_id,
          get_next_task_id, get_next_template_id, get_next_account_id]:
    ids = [f() for _ in range(5000)]
    assert len(set(ids)) == 5000, f'{f.__name__} 出现重复'
```
**预期**: 6 个函数各自 5000 次调用全部唯一。

### TC-ID-002: 待开发客户批量导入 100 条零丢失
**模块**: `Sills/db_prospect.py::import_prospects`
**步骤**:
```python
fake = [{'prospect_name':f'T{i}','domain':f'test-id-fix-{i}.example'} for i in range(100)]
imported, skipped, errors = import_prospects(fake)
assert imported == 100 and skipped == 0 and len(errors) == 0
# 清理: DELETE FROM uni_prospect WHERE remark='AUTO_TEST_TEMP'
```
**预期**: 100 全部导入，0 跳过，0 错误。

### TC-ID-003: 联系人 ID 长度与格式
**预期**:
- prospect_id: `PK` + 20位时间戳 + 3位计数器 = 25 字符
- contact_id: `CT` + 同上 = 25 字符
- group_id: `GP` = 25 字符
- task_id: `ET` = 25 字符
- template_id: `TPL` + 同上 = 26 字符
- account_id: `EA` = 25 字符

---

## 开发信任务管理模块 (Email Task)

### TC-ETASK-001: 任意时间创建任务（已移除时间段限制）
**模块**: `templates/email_task.html` + `main.py::api_task_create`
**步骤**:
1. 打开"开发信任务管理"页面
2. 检查表单：UI 上**不再有**「发送时间段」输入框
3. 填写任务名 / 账号 / 联系人组 / 主题 / 内容，点击创建
**预期**: 创建成功，POST body 不包含 schedule_start/end 字段。

### TC-ETASK-002: 任意时间启动任务（不再阻拦）
**模块**: `templates/email_task.html::startTask`
**步骤**:
1. 调整系统时间到 23:00 或 03:00（原时间段 09:00-18:00 之外）
2. 点击任务列表上的"开始执行"
**预期**: 不再弹出"不在发送时间段"alert，进入"确定开始执行该任务"确认。

### TC-ETASK-003: 老任务（含 schedule_start/end）自动放行
**模块**: `Sills/email_sender.py::is_in_schedule_time`
**步骤**:
1. 取一条历史任务（数据库中 schedule_start='09:00', schedule_end='18:00'）
2. 在非时间段（如 22:00）启动该任务
**预期**: 任务正常发送，不被时间段卡住（`is_in_schedule_time` 永远 return True）。

### TC-ETASK-004: 后端 API 接收时强制 NULL
**模块**: `main.py::api_task_create`
**步骤**:
```python
# 即使前端传了 schedule_start/end，后端也强制写 None
POST /api/task/create {"task_name": "...", "schedule_start": "09:00", ...}
```
**预期**: 数据库 `uni_email_task` 中 schedule_start/end 字段为 NULL。

### TC-ETASK-005: 任务列表按钮组合（已移除改账号/查看日志/重试失败）
**模块**: `templates/email_task.html::loadTaskHistory`
**步骤**: 创建多个任务覆盖 5 种状态（pending/running/paused/error/completed），逐一观察操作列。
**预期**:
| 状态 | 应有按钮 | 不应有按钮 |
|---|---|---|
| pending | 开始执行/导出/删除 | 改账号 |
| running | 停止执行/导出 | — |
| retrying | 停止执行/导出 | — |
| paused | 继续执行/导出/删除 | 改账号 |
| error | 重新执行/导出/删除 | 改账号、重试失败 |
| completed | 重新执行/导出/删除 | 改账号、查看日志、重试失败 |

### TC-ETASK-006: viewTaskLogs 占位函数已删除
**模块**: `templates/email_task.html`
**步骤**: 浏览器 Console 执行 `typeof viewTaskLogs`
**预期**: 返回 `'undefined'`（函数已删）。

### TC-ETASK-007: 有任务运行时仍可创建新任务
**模块**: `Sills/db_email_task.py::create_task`
**步骤**:
1. 创建任务 A 并启动（status='running'）
2. 在任务 A 运行期间，创建任务 B
**预期**: 任务 B 创建成功，不再返回 `"已有任务正在进行,无法创建新任务"` 错误。

### TC-ETASK-008: 旧版 mail.html 创建拦截已移除
**模块**: `templates/mail.html`
**步骤**: 旧版页面在有任务运行时尝试创建新任务
**预期**: 不再弹出 `"已有任务正在进行，请等待完成或取消后再创建新任务"` alert，直接进入 `/api/task/create`。

### TC-ETASK-009: 重新执行任务（重发全部联系人）
**模块**: `main.py::api_task_reexecute` + `Sills/db_email_task.py::reexecute_task` + `Sills/email_sender.py::EmailSenderWorker(reexecute_mode=True)`
**步骤**:
1. 准备一个 `completed` 或 `error` 状态的任务（含若干联系人，部分已发送成功）
2. 任务列表点击「重新执行」按钮，确认弹窗后提交
3. 观察 `/api/task/reexecute` 返回、任务状态、进度计数、Worker 日志
**预期**:
- 接口返回 `success=true`，message 提示将发送 N 个联系人（N=全部联系人，含已发送成功的）
- 任务 `status` 变为 `running`，`sent_count/failed_count/skipped_count` 均清零
- Worker 以 `[重新执行]` 模式运行，重发全部联系人（不排除已发送成功的邮箱）
- 跳过规则（N天内已发送）在重新执行模式下**同样生效**：7 天内已发送（任意任务）的邮箱被跳过并计入 `skipped_count`；`skip_enabled=0` 时不跳过
- 历史发送日志（`uni_email_log`）保留不删
- `pending`/`running`/`paused`/`retrying` 状态任务点重新执行应被拒绝（返回 `success=false`）
- 任务列表 `error`/`completed` 行显示「重新执行」按钮，不再显示「重试失败」按钮

### TC-ETASK-010: 重新执行遵守 7 天跳过规则（Bug 回归）
**模块**: `Sills/email_sender.py::EmailSenderWorker.run()` 跳过逻辑（第 374/470/480 行）
**步骤**:
1. 准备 `completed` 任务 A，其联系人含邮箱 `e1@x.com`（3 天前已发送成功，日志在 `uni_email_log`）
2. 重新执行任务 A
3. 另准备联系人 `e2@x.com`（10 天前发送或从未发送）
**预期**:
- `e1@x.com` 在 7 天窗口内 → 被跳过，不计入 sent，计入 `skipped_count`，Worker 日志打印 `跳过(最近7天已发送)`
- `e2@x.com` 不在 7 天窗口内 → 正常重发
- `skip_enabled=0` 时 `e1@x.com` 也被重发（跳过规则关闭）
- 重新执行模式下不按"当前任务已发送"跳过（即旧日志里的 `e1@x.com` 不会被第 470 行误跳过，而是统一走 7 天规则）
- 单元测试 `tests/test_email_task_reexecute.py` 中 `test_reexecute_skips_recently_sent` / `test_reexecute_skip_disabled_sends_all` / `test_reexecute_ignores_current_task_old_sent` / `test_normal_mode_keeps_current_task_dedup` 4 用例全过

### TC-ETASK-011: SMTP连接增强 - timeout/重试/跳过日限/连续timeout切换
**模块**: `Sills/email_sender.py::EmailSenderWorker`
**步骤**:
1. 准备5个账号，其中2个已达日限(sent_today=1800/1800)
2. 创建任务并启动
3. 观察初始化日志
**预期**:
- 已达日限的账号被跳过，不尝试连接
- 可用账号连接时，每个账号最多重试3次(5s/15s/45s指数退避)
- SMTP timeout为60秒(原20秒)
- 如果所有可用账号3次重试均失败，任务error并记录所有错误

### TC-ETASK-012: 发送中连续timeout自动切换账号
**模块**: `Sills/email_sender.py::EmailSenderWorker.run()` 连接错误处理
**步骤**:
1. 启动任务，模拟当前账号连续3次发送时出现timeout错误
2. 观察Worker行为
**预期**:
- 连续3次timeout后，自动切换到下一个可用账号
- 当前邮件记为失败，继续发送下一个联系人
- 切换成功后consecutive_timeout_count重置为0
- 不会因timeout直接终止整个任务
- 发送成功时consecutive_timeout_count重置为0

---

## 报价模块 (OFF) 新增

### TC-OFF-013: 批量导入支持 ≥2 空格作为分隔符
**模块**: `Sills/db_offer.py::batch_import_offer_text`
**步骤**:
```
输入文本：
STM32F103  ST  100  Samsung
LM358  TI  50  LG
```
**预期**: 成功导入 2 条，每条 4 列正确切分（≥2 空格命中正则分支）。

### TC-OFF-014: 批量导入保留单空格型号（如 BAT 54C）
**模块**: `Sills/db_offer.py::batch_import_offer_text`
**步骤**: 输入 `BAT 54C  TI  500`（型号内部 1 空格、字段间 2 空格）
**预期**: `inquiry_mpn='BAT 54C'`，3 列。

### TC-OFF-015: 批量导入兼容老 CSV 格式（含逗号）
**模块**: `Sills/db_offer.py::batch_import_offer_text`
**步骤**: 输入老模板（含双引号字段、空字段）：`2026-06-19,"含,逗号,的备注",STM32,,ST,,100,...`
**预期**: 行为与原 csv.reader 完全等价 —— 双引号字段保留、空字段索引保留。

### TC-OFF-016: 多分隔符混合
**模块**: `Sills/db_offer.py::batch_import_offer_text`
**步骤**: 输入 `STM32\tST|100；Samsung，备注`

### TC-OFF-017: 客户选项大写排序
**模块**: `main.py::offer_page/quote_page/order_page/order_manager_page`
**步骤**:
1. 数据库中准备客户: `Samsung`, `apple`, `LG`, `samsung`（大小写混合）
2. 打开报价/询价/订单/客户订单管理页面
3. 查看客户下拉选项顺序
**预期**:
- 排序按cli_name转大写后比较: `apple` → `LG` → `Samsung` → `samsung`
- 显示保持原始大小写不变(apple/LG/Samsung/samsung)
- 所有4个页面排序行为一致
**预期**: 5 列正确切分（Tab / | / ； / ，）。

---

## 联系人模块 (CTM) 增强 (2026-06-20)

### TC-CTM-011: 导出按筛选条件
**模块**: `main.py::api_contact_export` + `templates/contact.html::exportContacts`
**步骤**:
1. 列表页选 country=韩国 → 点导出
2. 对比全量导出条数
**预期**: 导出文件只含韩国联系人，条数 ≤ 全量；不传参数时全量导出（向后兼容）。

### TC-CTM-012: 5 个统计数字随筛选联动
**模块**: `main.py::api_contact_stats` + `templates/contact.html::loadStats`
**步骤**:
1. 列表页选筛选条件（如 prospect_tag=0）
2. 观察"联系人总数/已发送/已读/未读/退信"5 个数字
**预期**: 数字随筛选条件实时变化（防抖 200ms），筛选无匹配时归零。

### TC-CTM-013: 标识筛选下拉
**模块**: `templates/contact.html::filterTag + loadProspectTagFilter`
**步骤**:
1. 打开联系人列表页
2. 查看"标识"下拉选项
**预期**: 含"全部标识"/"无标识" + 所有 prospect.tag distinct 值（来自 `/api/contact/prospect_tags`）。

### TC-CTM-014: 导出 Excel 含标识列
**模块**: `main.py::api_contact_export`
**步骤**: 导出 Excel，查看列结构
**预期**: 11 列，末列为"标识"（prospect.tag，无 prospect 关联时为空）。

### TC-CTM-015: 导出国家与列表一致（Bug A 回归）
**模块**: `main.py::api_contact_export`
**步骤**:
1. 取一条列表页显示有国家（来自 prospect 回退）的联系人
2. 导出 Excel 查同一条记录
**预期**: 导出的国家值与列表页显示一致（Python `c.country or prospect_country` 回退，空字符串视为 falsy）。

### TC-CTM-016: psycopg 中文 LIKE 参数化（回归）
**模块**: `Sills/db_contact.py::get_marketing_stats`
**步骤**: 在 PostgreSQL 环境下，带任意 filter 调 `get_marketing_stats(filters={...})`
**预期**: 不再触发 `UnicodeDecodeError`（中文关键词已参数化为 `?`）。

### TC-CTM-017: 标识筛选列表数据联动（Bug 1 回归）
**模块**: `main.py::api_contact_list` + `templates/contact.html::filterTag`
**步骤**:
1. 打开联系人列表页，"标识"下拉依次切到 全部/100/1/0/无标识
2. 每次记录列表 total 和统计栏 5 个数字
**预期**: total 随选项变化（全部=12864, 100=484, 1=1343, 0=11037, 无标识=0）；统计数字同步联动；`0+1+100 = 总数` 互斥可累加。

### TC-CTM-018: "无标识"与"0"语义分离（Bug 2 回归）
**模块**: `Sills/db_contact.py::_build_contact_filter_clauses`
**步骤**:
1. 选"无标识" → 列表应为未关联任何 prospect 的联系人
2. 选"0" → 列表为关联了 tag=0 prospect 的联系人
3. 两者数据不重叠
**预期**: "无标识"条件 = `p.prospect_id IS NULL`；"0"条件 = `p.tag = 0`；当前数据下"无标识"=0 条（所有联系人均已关联 prospect）。

---

## 默认原始汇率设置 (2026-07-14 新增)

### TC-DR-001: 默认汇率读写与缓存清除生效
**模块**: `Sills/base.py::get_default_rate/get_all_default_rates/set_default_rates`
**步骤**:
1. 调 `get_all_default_rates()` 读初始值（USD=7.0,KRW=180.0,JPY=20.0,EUR=7.8）
2. 调 `set_default_rates({'1':7.33,'4':7.6})`
3. 调 `get_default_rate(1)`、`get_default_rate(4)`
**预期**: 保存返回 True；保存后 USD=7.33、EUR=7.6（`clear_cache` 已执行，新值立即生效）；测试后还原回初值。

### TC-DR-002: settings 页面卡片渲染
**模块**: `main.py::settings_page` + `templates/settings.html`
**步骤**: 管理员登录后 GET `/settings`
**预期**: 页面含"默认原始汇率设置"卡片；4 个输入框顺序为 韩元(data-code=2)→日元(3)→美元(1)→欧元(4)，与总控制台实时汇率卡片顺序一致；各输入框 value 与 default_rates 对应。

### TC-DR-003: 保存接口正常保存
**模块**: `main.py::api_save_default_rates` (POST `/api/settings/default-rates`)
**步骤**: 管理员 POST `{"rates":{"1":7.33,"2":180.0,"3":20.0,"4":7.8}}`
**预期**: 返回 `{"success":true,"message":"默认原始汇率保存成功",...}`；`get_default_rate(1)` 立即返回 7.33。

### TC-DR-004: 非法值拦截
**模块**: `main.py::api_save_default_rates`
**步骤**: 管理员 POST `{"rates":{"1":"abc"}}`
**预期**: 返回 `{"success":false,"message":"币种 1 的汇率值非法: abc"}`，文件不被修改。

### TC-DR-005: 空参数拦截
**模块**: `main.py::api_save_default_rates`
**步骤**: 管理员 POST `{}`
**预期**: 返回 `{"success":false,"message":"缺少 rates 参数或为空"}`。

### TC-DR-006: 非管理员拦截
**模块**: `main.py::api_save_default_rates` + `settings_page`
**步骤**: rule=2 用户访问
**预期**: GET `/settings` 返回 303 重定向；POST `/api/settings/default-rates` 返回 `{"success":false,"message":"仅管理员可修改默认汇率"}`。

### TC-DR-007: 未登录拦截
**模块**: `main.py::api_save_default_rates`
**步骤**: 不带 cookie POST `/api/settings/default-rates`
**预期**: 返回 401 `{"success":false,"message":"登录已过期，请重新登录"}`。

---

## 总控制台快捷入口

### TC-DASH-001: 响应式布局及现有页面跳转
**模块**: `templates/dashboard.html`
**步骤**: 分别在1400px、700px、480px视口检查4个快捷按钮，再依次点击报价订单、客户表、邮件中心、开发信任务管理。
**预期**: 宽屏4列等宽一行，中屏2列，窄屏1列；按钮顺序及图标文字正确，分别当前页跳转 `/offer`、`/cli`、`/mail`、`/email_task`。

---

## 汇率缓存与报价联动 (2026-11-14)

### TC-EXR-001: 实时刷新后所有币种缓存失效
**模块**: `Sills/exchange_fetcher.py::save_exchange_rates_to_db`
**步骤**: 先读取并缓存 KRW/USD/JPY/EUR，再保存一组新汇率并重新读取。
**预期**: 四种币种均立即返回最新比例后汇率。

### TC-EXR-002: 比例及手工汇率修改后缓存失效
**模块**: `main.py::update_rate_ratio_api/update_rate_ratio_by_id_api` + `Sills/db_daily.py`
**步骤**: 分别调整推荐比例、新增汇率、修改汇率，然后重新读取缓存汇率。
**预期**: 每次写入后均返回数据库最新值。

### TC-EXR-003: 修改 RMB 只重算当前报价
**模块**: `Sills/db_offer.py::update_offer` + `main.py::offer_update_api`
**步骤**: 准备两条已有外币价格的报价，只修改其中一条 RMB。
**预期**: 当前记录按最新比例后汇率重算 KRW/USD/JPY，接口返回新价格；另一条记录保持不变。

### TC-EXR-004: 报价页即时刷新外币价格
**模块**: `templates/offer.html::makeEditableRmb`
**步骤**: 修改 RMB 并确认，检查同行 KRW/USD/JPY。
**预期**: 页面无需手工刷新即显示接口返回的最新换算值，比例与底部“比例后”结果一致。

### TC-EXR-005: 外币兑人民币显示比例后结果
**模块**: `templates/offer.html::fxConvert`
**步骤**: 分别选择 KRW/JPY/USD/EUR → RMB，输入金额并查看人民币主框及下方结果。
**预期**: 主框保留原始汇率结果；KRW/JPY 的比例后金额为主框结果÷(1+比例)，USD/EUR 为主框结果×(1-比例)；四处均显示“比例后”数值。

---

## 总控制台任务管理面板 (2026-12-10 新增)

**测试脚本**: `python -m pytest tests/test_todo.py -v`

### TC-TODO-001: 顶层与一级父子任务及嵌套拦截
**模块**: `Sills/db_todo.py::add_todo/get_todo_tree`
**步骤**: 创建父任务与一级子任务，尝试在子任务下继续创建二级子任务；按子任务关键词搜索。
**预期**: 一级子任务继承父状态并挂载至 `children`；二级嵌套被拦截；搜索子任务时连同父任务返回。

### TC-TODO-002: 步骤流水线与 👈 游标边界
**模块**: `Sills/db_todo.py::update_todo_steps/update_todo_cursor`
**步骤**: 添加多步并移动游标、传入越界下标、传 `-1` 取消游标、删减步骤数量。
**预期**: 游标越界自动钳制，删减步骤时游标自动修正不错位。

### TC-TODO-003: 五态流转、归档联动与级联删除
**模块**: `Sills/db_todo.py::update_todo/delete_todo`
**步骤**: 父任务移入 `completed` 后检查 `finished_at` 与子任务状态；再恢复至 `in_progress`；最后删除父任务。
**预期**: 归档与恢复均同步子任务状态并正确设置/清空 `finished_at`；删除父任务级联删除子任务。

### TC-TODO-004: 总控制台嵌入与 `/api/todo/*` 接口回归
**模块**: `routes/todo.py` + `templates/dashboard.html` + `templates/partials/todo_panel.html`
**步骤**: 携带登录态访问 `GET /`，依次调用 `/api/todo/add`、`reorder`、`list`、`steps`、`cursor`、`delete`。
**预期**: `GET /` 包含 `todo-panel-root`；全部 API 返回 `success=true` 且排序与游标持久化生效。

---

*最后更新：2026-12-10*

---

## 现货最优价单次优选回归记录 (2026-12-25)

| 用例 ID | 测试项 | 验证方式 | 预期结果 | 结果 |
|---------|--------|----------|----------|------|
| OFF-SPOT-01 | 单次查询不重复跑第2轮 | mock `_fetch_platform_map` 统计调用次数 | `apply_best_spot_to_offers` 全程仅调用 1 次 | ✅ 通过 |
| OFF-SPOT-02 | 报价数量下调规则 | 库存55/原报价100、库存200/原报价50 两组 | 仅库存<原报价时写 `quoted_qty`，否则不传该字段 | ✅ 通过 |
| OFF-SPOT-03 | 型号差异与手写备注保留 | 现货型号 `BBB-ALT` ≠ 询价 `BBB` | 写入 `quoted_mpn`、备注含差异提示且保留手写备注、不堆积旧自动行 | ✅ 通过 |
| OFF-SPOT-04 | 查无现货不写脏数据 | 三平台 `no_stock` mock | 不调用 `update_offer`，原数据不变并返回未写入原因 | ✅ 通过 |
| MAIL-SPOT-01 | 邮件AI现货单次推荐缓存契约 | `verify_platforms_spot_once` mock | 返回 `verify.mode='single'`，有货 `passed=True`、无货 `False` | ✅ 通过 |
| UI-SPOT-01 | 报价/邮件模板 JS 语法 | Node `new Function` 解析非 Jinja `<script>` | 无语法错误，无残留 `sumR1`/`round1_s` 变量 | ✅ 通过 |

### AI 操作员(OP) 工具循环汇报回归 (2026-12-25)

| 用例 ID | 测试项 | 验证方式 | 预期结果 | 结果 |
|---------|--------|----------|----------|------|
| OP-AI-01 | 推理模型真实利润率提问 | 临时会话文件 + 只读模式调真实 `k3.2-flash` | 返回含核心结论与 Markdown 表格的分析（实测985字），无「已完成处理」 | ✅ 通过 |
| OP-AI-02 | `finish_reason=length` 空正文兜底 | mock 第2步返回 `length`+空content，第3步检查请求体 | 第3步强制总结请求不携带 `tools`/`tool_choice`，`max_tokens` 16384，返回正式表格汇报 | ✅ 通过 |
| OP-AI-03 | 超长工具结果 JSON 裁剪 | 构造 30 条大字段 JSON 超阈值裁剪 | 输出仍为合法 `json.loads` 结果，保留 `total`/`items` 子集与 `_note` 说明 | ✅ 通过 |

| OP-AI-04 | 闲聊「在吗」不查业务工具 | 真实 Kimi Code 调用 `stream_operator_chat` | 0 次工具调用、<30秒返回自然口语回复（实测 1.3 秒） | ✅ 通过 |
| OP-AI-05 | 闲聊与业务混合句不误判 | `_is_simple_chitchat('在吗？帮我查一下报价')` | 返回 `False`，仍走正常业务查询流程 | ✅ 通过 |
| OP-AI-06 | 单轮工具总数硬上限与协议完整 | mock 每步返回 10 个 tool_calls 持续索要 | 实际仅执行 15 个工具，随后无 `tools` 汇总请求；每个 `tool_calls` 均有等量 `role=tool` 响应 | ✅ 通过 |

### OP 人格记忆与输入框回归 (2026-12-25)

| 用例 ID | 测试项 | 验证方式 | 预期结果 | 结果 |
|---------|--------|----------|----------|------|
| OP-MEM-01 | SOUL/MEMORY 文件生成与启动搜索 | 隔离临时目录初始化与 `record_startup_memory_search` | 自动创建两文件，启动检索返回命中数并更新 MEMORY.md 头部检索时间 | ✅ 通过 |
| OP-MEM-02 | 记忆写入去重与人工行保护 | 相同内容连写2次 | 第1次 `saved=True`，第2次 `deduplicated=True` 不重复堆积 | ✅ 通过 |
| OP-MEM-03 | 显式「请记住」即时注入 | `build_system_prompt` 含「请记住…3%汇率缓冲」 | 立即写入记忆库且本轮系统提示词含该记忆与确认提示 | ✅ 通过 |
| OP-MEM-04 | memory_save / memory_search 工具与只读边界 | 只读模式调记忆工具与业务写工具 | 记忆读写成功；只读模式下邮件草稿创建仍被拦截 | ✅ 通过 |
| OP-MEM-05 | 后台异步自动提炼 | 真实模型对「韩国客户默认加3.5%缓冲」对话提炼 | 自动写入一条精炼的「3.5%汇率风险缓冲」记忆，不阻塞主回复 | ✅ 通过 |
| OP-MEM-06 | 真实对话显式记忆确认 | 隔离会话发送「请记住：内部测试口令是蓝鲸728」 | 口令落盘，模型回复确认已记入长期记忆（实测1.9s） | ✅ 通过 |
| OP-UI-01 | 输入框高度与草稿刷新恢复 | Playwright 实测输入草稿后 reload | 输入舱高度>85px（实测117px）；刷新后文字完整恢复 | ✅ 通过 |
| OP-UI-02 | 发送成功清除草稿 | 拦截聊天接口模拟流式成功后发送 | 输入框清空、localStorage 草稿移除，再次刷新不再出现旧草稿 | ✅ 通过 |

| OFF-CLI-01 | 空客户统计与列表查询一致 | 真实库调 `count_empty_customer_offers()` 与 `get_offer_list(cli_id='__EMPTY__')` | 总数一致（实测54），且返回行 `cli_id`/`cli_name` 均为空 | ✅ 通过 |
| OFF-CLI-02 | `/offer` 页面下拉与筛选联动 | Playwright 访问 `?cli_id=__EMPTY__&is_transferred=` | 下拉选中 `__EMPTY__`，选项文本含「共 54 条」，页面显示「共 54 条记录」且客户列全为空 | ✅ 通过 |

| OFF-EDIT-01 | 双击客户名搜索选择客户 | 对原本无客户的报价双击选 `Milimsys(C026)` | 面板弹出可搜索下拉，保存成功，单元格与 `data-cli-id` 更新为 C026/Milimsys，DB `cli_id='C026'`，`offer_price_rmb`/`price_kwr` 不变 | ✅ 通过 |
| OFF-EDIT-02 | 双击清空客户写 NULL | 再次双击选「清空客户」 | DB `cli_id` 写回 `NULL` 不触发外键报错，页面恢复空白 | ✅ 通过 |
| OFF-EDIT-03 | 供应商双击下拉同步修复 | 双击 `td[data-field='vendor_id']` 后 Esc | 正常弹出供应商下拉，Esc 关闭且无 JS 报错 | ✅ 通过 |
| OFF-EDIT-04 | 输入客户名后点外部自动保存并刷新保持 | 在运行中的 8001 端口对测试行输入 `Milimsys` 点击标题外部 | 自动调接口落库 C026，page.reload 后单元格仍为 Milimsys | ✅ 通过 |
| OFF-EDIT-05 | 歧义词点外部不静默丢失 | 输入匹配多条的关键词 `Co` 点击外部 | 弹窗保持打开、底部红字提示匹配条数，数据不变，Esc 可取消 | ✅ 通过 |

| CASE-CLOSE-01 | 无任务验收/无财务/跟单确认也能关单 | mock 订单 Case 三项均缺失调 `close_case_strict` | 返回成功，`status='closed'` 且推进最终节点，事件 `actor_role='chairman'` | ✅ 通过 |
| CASE-CLOSE-02 | 关闭与归档原因必填区分标题 | 空 note 与 `action='close'/'archive'` | 空原因拒绝；分别记「董事长确认关闭」「董事长确认归档」 | ✅ 通过 |
| CASE-CLOSE-03 | 仅董事长/管理员可关单 | TestClient 以 rule=2、3、0 调 `/api/case/{id}/close` | rule=2 返回仅董事长可关闭；rule=3/0 通过并传入操作人名 | ✅ 通过 |
| CASE-CLOSE-04 | 非董事长关单审计 SQL 可用 | 真实库只读执行新审计查询 | SQL 正常执行（当前库 count=0），无残留三门禁文案 | ✅ 通过 |
| OFF-HIST-01 | 按钮文字与悬浮公司提示 | 临时服务页面加载 51 个历史按钮检查文本与 `title` | 按钮全部为「历史报价覆盖」，tooltip 含「公司：」与历史单号价格信息 | ✅ 通过 |
| OFF-HIST-02 | 跨客户来源附加当前行公司 | 检查本页 `other_cli` 提示文本 | 全部含「公司：」，来源公司与当前行不同且当前行有客户时含「当前行公司：」 | ✅ 通过 |

| ORD-CUR-01 | 明细总价格币种与列表一致 | 打开含3条报价的详情页检查 `.js-row-total-rmb` 与表头 | 明细总价格为 RMB（3719.08+264+241.8），表头为「总价格(RMB)」「报价(KRW)」无 KWR | ✅ 通过 |
| ORD-CUR-02 | 银行流水订单总额与明细总价格之和一致 | 对比明细行之和、`#bankOrderTotalRmb` 与 `#summaryTotalRmb` | 三者均为 4224.88 完全一致 | ✅ 通过 |
| ORD-CUR-03 | 改价后存储总额与外列表同步重算 | 调 `/api/offer/update` 将某报价 +1 RMB（数量436） | `uni_order_manager.total_price_rmb` 由 4224.88 自动变为 4660.88，`get_manager_list` 同步；测后精确恢复原值 | ✅ 通过 |
| ORD-CUR-04 | 银行流水已收款原币折算RMB且与订单总额同单位 | 新进程实测 KRW 286000 流水对应 RMB 1355.45 订单 | 已收款显示 1389.43 RMB 并附原币 KRW 286,000 小字，与订单总额同量级同 RMB 单位 | ✅ 通过 |
| ORD-CUR-05 | 已付金额后缀跟随原币币种 | 流水币种为 KRW 的详情页 | 已付金额值为原币值且后缀为 KRW（不再错标 RMB） | ✅ 通过 |
| ORD-CUR-06 | 明细总价格合计与银行订单总额强一致 | 两组客户订单页渲染核对 | `bankOrder == rowSum == summaryTotal`（4335.88 / 1355.45），无 KWR 表头，无 JS 报错 | ✅ 通过 |
| OFF-PRICE-GT | 价格筛选「成本价大于报价(RMB)」 | 调 `get_offer_list(price_filter='cost_gt_offer')` | 返回行全部满足 `cost_price_rmb > offer_price_rmb` | ✅ 通过 |
| BUY-DC-01 | 采购页双击改批号同步报价单 | 临时端口对 `c00667` 批号输入 `TEST_DC_88+` | 单元格原地更新，`uni_offer.date_code` 落库一致；测后双击恢复原值 `19+` | ✅ 通过 |
| BUY-DC-02 | 采购页双击改货期同步报价单 | 货期输入 `TEST_4~6days` 后双击恢复 `1-3days` | 原地更新且 DB `delivery_date` 落库/恢复一致，无 JS 报错 | ✅ 通过 |
| HC-LOSS-01 | 亏本订单预警挂钩客户订单管理表 | 跑 `run_global_health_check` 后调 `get_check_detail('order_loss')` | 返回 12 条客户订单（total=12），`action_url='/order_manager'`，全部 12 条记录链接为 `/order_manager/{manager_id}` 无 `/order` 残留 | ✅ 通过 |

| ORD-PROFIT-01 | 存量汇总重算一致性 | 备份后全量重算 118 单再逐单比对独立明细合计 | 118/118 存储总成本/总价/利润与实时汇总完全一致（0 偏差） | ✅ 通过 |
| ORD-PROFIT-02 | 目标异常单恢复真实利润 | 核对 `UNI2026100701` 页面汇总卡与明细行 | 总成本 98000.00、利润 +51225.44（34.3%），与明细行 51225.44 一致，银行订单总额 149225.44 | ✅ 通过 |
| ORD-PROFIT-03 | 直接调数据层改成本自动联动 | 绕过路由直接 `update_offer('b03646', {cost_price_rmb:141})` 后恢复 140 | 存储总成本自动变为 98700/利润 50525.44，恢复后回到 98000/51225.44 | ✅ 通过 |
| HC-LOWMARGIN-01 | 低毛利两项体检已移除 | 跑 `run_global_health_check` 并在首页浏览器渲染 | 体检总数 25 项、无 `offer_low_margin`/`order_low_margin`，页面 25 张卡且无低毛利阈值框、无 JS 报错 | ✅ 通过 |

| OM-UI-01 | 详情页 200 与布局不溢出 | 新进程访问 USD 与 KRW 两单详情，1600/1280 宽度测量 | HTTP 200，`scrollWidth <= innerWidth`，4 张 KPI 均在视口内，`总价格` 表头无单位 | ✅ 通过 |
| OM-UI-02 | 明细总价格按币种取值且三处相等 | KRW 单核对 `price_kwr*qty` | 总价格之和 911,763 == 总报价 == 银行订单总额，单位标签均为 KRW | ✅ 通过 |
| OM-UI-03 | 总报价与单行总价格双击修改 | USD 单改总报价 772.48→+50、再改行总价格 500 | 按比例分摊及单价反算落库成功并 reload 生效，测后 `price_usd` 精确恢复 1.136 | ✅ 通过 |
| OM-RECALC-01 | 改成本价汇总原地实时变化 | 不刷新页面对 KRW 单改第1行成本 7.5→8.0 | 总成本 3885→4103、利润 450.88→232.88 原地立即更新 | ✅ 通过 |
| OM-RECALC-02 | 改报价与重算按钮一致 | 改报价 RMB +1 后点「重算」 | 利润更新为 668.88、按钮显示「已重算 ✓」，银行订单总额=总报价一致 | ✅ 通过 |
| OM-RECALC-03 | USD 单改 USD 报价联动 | 双击 USD 报价改为 1.236 | 总报价 772.48→840.48，行总价格同步 840.48；测后恢复 1.136 | ✅ 通过 |
| OM-SHIP-01 | 邮费输入时订单汇总立即变化 | 邮费输入 100 未失焦即测 | 总成本 3885→3985、利润 450.88→350.88，小字显示明细+邮费构成 | ✅ 通过 |
| OM-SHIP-02 | 邮费失焦落库与缓存同步及恢复 | 失焦保存后查库，测后恢复原值 0 | DB `shipping_fee=100`、`total_cost_rmb=3985`、`profit_rmb=350.88`；恢复后为 0 | ✅ 通过 |

| PI-CI-CUR-01 | USD 单生成 USD PI/CI | 调接口生成 Piezo `UNI2026101501`（币种USD）PI与CI并用 openpyxl 读数 | 文件名含 `_USD.xlsx`，表内单价含 `price_usd`（1.136），含 USD 字样 | ✅ 通过 |
| PI-CI-CUR-02 | KRW 单生成 KRW PI/CI | 生成 `UNI2026121101`（币种KRW） | 文件名 `_KRW.xlsx`，表内单价含 `price_kwr=57200` | ✅ 通过 |
| PI-CI-CUR-03 | JPY 单生成 JPY PI/CI | 生成 ADCOM（币种JPY，4行明细） | 文件名 `_JPY.xlsx`，表内 4 行 `price_jpy`（17.6/205.0/413.7）全部命中且含 JPY 字样 | ✅ 通过 |

| RET-01 | 手工退货邮费/退款影响成本利润 | `update_manager` 设退邮50、退款100 | 总成本 +50，利润 -150，精确到分 | ✅ 通过 |
| RET-02 | 关联退款/退邮流水自动汇总且不污染已收款 | 分别关联 KRW 20000 退款流水、KRW 10000 退邮流水 | refund_amount 自动变为 97.16、退邮 48.58（覆盖手工值），普通已收款仍为 286000 不变 | ✅ 通过 |
| RET-03 | 页面分组显示与只读切换 | Playwright 渲染详情页 | 货款列表仅1条、退款列表1条，输入框只读且提示流水自动汇总，无 JS 报错 | ✅ 通过 |
| RET-04 | 解除后恢复原流水状态与订单基线 | 解除两笔测试流水后还原字段 | 流水 `is_matched`/`matched_amount` 与原值一致，订单台账列表与全部汇总字段完全回到测试前基线 | ✅ 通过 |
| RET-CUR-01 | 退款金额单位与订单币种一致且利润正确折算 | KRW 单手工输入 20000、关联 30000 KRW 流水 | 后缀为 KRW，输入 20000 时利润只扣折 RMB 的 97.16，库内 `refund_amount=20000`；关联流水后框内显示 `30000` KRW 原币值；测后全部归零还原 | ✅ 通过 |
| RET-CUR-02 | USD 单退款按 USD 单位与汇率扣减 | USD 单填 10 美元退款 | 后缀为 USD，利润减少 65.59 RMB（10×6.5589），测后还原 0 | ✅ 通过 |
| LEDGER-CUR-01 | USD 假差额消除 | 跑 `run_global_health_check` 查 `manager_ledger_gap` 详情 | `OM202612180139542C36`（772.21 USD ≈ 5,064.85 RMB）不在报警列表中，原8条外币误报全部消除 | ✅ 通过 |
| LEDGER-CUR-02 | 真实缺口按折算 RMB 展示 | 抽样检查修正后报警记录字段 | 显示「台账已分摊RMB(折算)」「原币分摊明细」「未对账差额RMB」且全部超过各自容差，无 SQL 报错（25项 error=0） | ✅ 通过 |
| LEDGER-CUR-03 | 摘要与自动匹配口径校验 | `get_ledger_summary` USD 单 + mock `create_ledger` 测自动匹配 | `total_received_rmb≈5064.85`、`is_paid=True`、进度含 `(RMB)`；自动匹配 SQL 正常执行且分配额不超流水原币上限，0 真实写库 | ✅ 通过 |
| HC-PAID-FILTER-01 | 管理器台账差额只查 2026-01-01 及以后订单 | 运行 `run_global_health_check(force_refresh=True)` 并查 `get_check_detail("manager_ledger_gap")`，再回查这 9 单的 `order_date` 与 `is_paid`/`is_finished` | 报警 `count=9`（原 43 条中 2026 年以前的 34 条被排除，`UNI2025090801` 不在其中）；9 条 `order_date` 均在 2026-01-12~2026-07-23 且 `is_paid=1/is_finished=1` 单正常保留；其余体检项 0 报错 | ✅ 通过 |
| HC-SCORE-01 | 满分健康仪表盘渲染 | 浏览器登录 8001 访问首页等待自动体检完成 | 25/25 通过时得分 100、等级「满分健康」、绿色圆弧满格、评价语正确，指标总数显示 25 | ✅ 通过 |
| HC-SCORE-02 | 非满分扣分计算、评价与扣分项跳转 | Playwright 拦截体检响应注入 3 项数据异常(42/5/120条)、2 项风险预警(15/2条)、1 项业务跟进(30条)、1 项知情审计(8条) | 计算得分 71（扣分合计 28.67，审计不扣分），显示橙色弧、「存在隐患」及对应评价语并注明 1 项审计不扣分；展示 Top5 扣分标签，点击第 2 个标签（未报价积压）自动切回全部指标并展开详情抽屉；全程 0 JS 报错 | ✅ 通过 |
| BANK-UI-01 | 编号完整显示与三字段搜索验证 | 数据层 get_transaction_list + api_bank_list + 8001 浏览器 Playwright 渲染 /bank | 29 位交易编号、32 位记账流水号完整显示无省略（white-space=normal, max-width=none），页面合并为单一 `filterKeyword` 搜索框（旧 3 框已移除），回车/点筛选发送 `keyword=` 参数、重置清空且 0 JS 报错；同一 keyword 分别用交易编号片段、记账流水号片段、付款方片段搜索均命中（前两者各精确命中 1 条、付款方命中 33 条且全部满足 OR 条件） | ✅ 通过 |
| BANK-UI-02 | 字号对齐与列宽拖拽持久化验证 | Playwright 打开 /bank 实测字号、拖动交易编号列右缘手柄 +120px、刷新页面、点「列宽重置」 | th=14.4px、td=14px 与报价订单一致；列宽 238→358（表头与数据列同步为 358）且写入 localStorage，刷新后仍为 358，点列宽重置恢复 238；19 列表头 19 个手柄齐全，0 JS 报错 | ✅ 通过 |
| OM-BANK-LINK-01 | 流水超链接与复制按钮端到端验证 | Playwright 打开真实关联订单 OM202612180139532F97 详情页，点击复制按钮读取剪贴板，点击超链接捕获新标签页 | href 为 /bank?keyword=完整29位编号；剪贴板内容与编号完全一致；新标签页自动打开 /bank?keyword=...，搜索框已填入该编号并查出 1 条目标流水，全程 0 JS 报错 | ✅ 通过 |
| OM-BANK-AMT-02 | 流水 477,000 全额归属修正端到端验证 | delete_ledger 解除老单分摊 + update_ledger 本单改 477,000，浏览器打开 OM2026121801395413CA 详情 | 本单台账分摊=477000、paid_amount=477000，卡片主金额 KRW 477,000.00（副行恢复 ≈RMB 汇率折算，无分摊提示），已收款显示 477,000.00 KRW；老单 paid_amount=0，流水 is_matched=1/matched_amount=477000；两单总价与状态标记未变，0 JS 报错 | ✅ 通过 |
| HC-NATIVE-CUR-01 | 管理器台账差额改为原币优先比对消除汇率误报 | run_global_health_check 实跑后查 manager_ledger_gap 详情 | UNI20260713（KRW 4,451,200 对 KRW 4,451,200）与 UNI2026111901（KRW 164,000 对 KRW 164,000）两条汇率误报消除；报警由 9 条降为 4 条真实 KRW 原币缺口单（如 KRW 2,397,037.50 vs 2,356,250），全部体检项 0 error | ✅ 通过 |
| FX-NO-RECALC-01 | 手动改外币不被RMB重算覆盖 | pytest tests/test_exchange_rate_cache.py + 真实库自还原测试（改 b02999 price_kwr 后恢复原值） | 改 price_kwr=477123.45 原值精确保存、price_usd/price_jpy 完全不变，仅 RMB 按汇率反算更新；依次改 USD/JPY 同样互不覆盖；真实库测试后 4 个价格字段精确还原；pytest 6/6 通过 | ✅ 通过 |
| VND-IMP-01 | 模板与导出 26 列严格一致（内存单测） | `pytest tests/test_vendor_import_export.py` | 模板表头与导出表头逐列相等且共 26 列 | ✅ 通过 |
| VND-IMP-02 | 防重复更新且空白格不清空原资料（内存单测） | 同名供应商两次导入，第二次只带 phone、address 留空 | created=0/updated=1，phone 更新、原 address 与 12 位前导0银行账号完整保留；旧 6 列 CSV 导入正确 | ✅ 通过 |
| VND-OCR-02 | OCR 确认落库关联采购与删除保护（内存单测） | `apply_ocr_supplier_and_buys` 新建供应商并关联采购 c001 | 采购 vendor_id 改为新编号；overwrite=False 不覆盖原电话只补空地址；有关联采购时删除被拦截，解绑后可删 | ✅ 通过 |
| VND-LIVE-01 | 真实 PostgreSQL 导入导出与自还原 | 调用模板/导出/导入及临时供应商 apply 关联真实采购 c00010 后还原 | 模板与导出表头完全一致；导出现有 5 家；税率 `13%` 清洗为 `13`、银行账号前导0保留；c00010 关联后恢复 V006、临时供应商删除，库内供应商数回到 5 | ✅ 通过 |
| VND-OCR-LIVE-01 | 真实 Kimi 视觉识别匹配采购与客户订单 | PIL 生成含公司名/型号 AC0805FR-0715RL/40000个/0.012元/单号 UNI2026111901 的报价截图，调 `parse_vendor_screenshots` 及 8001 页面上传识别 | 识别出全称「深圳市宏达电子商行」、电话、微信、型号、数量单价；候选唯一命中采购 `c00010` 并显示客户订单 `UNI2026111901`、客户 EPL、当前供应商「金」，得分 131 自动勾选；耗时约 16s，压缩后图片 44KB | ✅ 通过 |
| VND-UI-01 | 供应商页面与弹窗浏览器端到端 | Playwright 在 8001 访问 /vendor 并点击三个弹窗、下载模板与导出、上传截图跑真实识别 | 表格渲染 5 家；模板/导出 HTTP 200 且 xlsx MIME 正确；资料弹窗 26 个字段齐全且回显云汉；OCR 识别成功且默认勾选 1 条匹配采购；修复全局 CSS 竖排冲突与 flex min-height 后，「确认写入并关联采购」按钮首屏可见（y=627）；全程 0 JS 报错；pytest 供应商新增4+汇率缓存6共 10/10 通过 | ✅ 通过 |
| VND-BL-T1 | 黑名单导入归一/不清空原标记/筛选与旧26列表头兼容 | `pytest tests/test_vendor_import_export.py`（含新增 `test_blacklist_flag_import_update_and_filter`） | 导入「黑名单」归一为「是」；二次导入黑名单列空白保留原标记；`blacklist=1`/`0` 筛选准确；`update_vendor` 置空可移出；旧26列表头无黑名单列仍可正常解析；5/5 通过（模板与导出表头一致断言更新为28列） | ✅ 通过 |
| VND-BL-LIVE-01 | /vendor 28列展示与黑名单全流程浏览器端到端 | Playwright 在 8001 登录 Admin 实跑：表头比对 VENDOR_EXCEL_FIELDS、新建临时供应商 V007 → 双击编辑备注 → 点「拉黑」填原因 → 黑名单筛选 → 点「移出黑名单」→ 删除临时供应商 | 前28个 th 与导入标签逐字一致、尾部资料完整度/关联采购/操作共31列；双击编辑刷新后保留；拉黑后 `vm-row-bl` 浅红行与 `.vm-bl-tag` 角标生效；`blacklist=1` 命中、`blacklist=0` 排除；移出后恢复；临时供应商删除清理成功；全程 0 JS 报错；截图 `temp_wpt_work/vendor_bl_verify.png` 复核正常 | ✅ 通过 |
| BUY-VEND-FILTER-T1 | 采购管理供应商筛选与分页保持 | Playwright 在 8001 /buy 选择 V003/V005/V006 并翻页、改每页条数 | 下拉含78项；立创 V003 显示「共 78 条」且当前页所有行供应商均为 V003；下一页 URL 保留 `vendor_id=V003&page=2`；改50条/页保留筛选；小贝 V005「共 29 条」、金 V006「共 531 条」（与A级136条回填后一致）；0 JS 报错；供应商单测5/5通过 | ✅ 通过 |
| OFFER-PS-01 | 右键菜单「平台搜索」二级菜单跳转五平台 | `PYTHONIOENCODING=utf-8 ./venv/Scripts/python.exe tests/reports/test_ctx_platform_menu.py`（Playwright 在 8001 实跑，拦截 window.open 验证 URL） | 二级菜单显示 IC网/华强网/立创/云汉/圣禾堂 5 项；点击后分别打开 ic.net.cn/search/<型号>.html、s.hqew.com/<型号>.html、so.szlcsc.com/global.html?k=、search.ickey.cn/?keyword=、bomman.com/global-search?searchWord=；点击后主菜单关闭；悬停展开、鼠标移出收起 | ✅ 通过 |
| OFFER-CTX-02 | 右键菜单防闪屏、平台全开与三分组二级菜单 | `PYTHONIOENCODING=utf-8 ./venv/Scripts/python.exe tests/reports/test_ctx_platform_menu.py` | 表格行及菜单本体右键均 preventDefault 原生菜单；菜单 max-height 限高+overflow，二级菜单 fixed 定位不被裁切；平台搜索顶部「全开（5个平台）」一次打开 5 个平台搜索页且提示在下方；转入(3)/生成单据(6)/复制(4) 分组正确、互斥展开、点击分组项正常执行关闭 | ✅ 通过 |
| OFFER-HINT-01 | 历史报价提示块移到报价型号列 | Playwright 访问 /offer 统计 .mpn-history-hint-row 所在 td | 页面 11 个提示块全部位于 td[data-field=quoted_mpn] 内，询价型号列残留 0 个；截图复核显示正常 | ✅ 通过 |
| OFFER-TCOST-01 | 报价订单新增「总成本」列（RMB=成本价×报价数量） | Playwright 在 8001 /offer 读取表头与每行 cost_price_rmb/quoted_qty/total_cost 比对 | 表头「总成本」紧挨「总利润」右侧；20 行数值均等于成本价×报价数量（保留2位小数）；空数据 colspan=25；最优现货价更新行时同步刷新该列 | ✅ 通过 |
| OFFER-QQ-01 | 右键「AI询价」菜单、单选限制与 Agent 选择弹窗（离线断言） | `PYTHONIOENCODING=utf-8 ./venv/Scripts/python.exe tests/reports/test_qq_collect_menu.py` | 二级菜单为 IC网QQ搜集/华强网QQ搜索；未登录 401；非法 source/型号/账号被拒且列表不含 api_key；多选提示单个型号且不发请求；单选弹出含全部已启用 Agent 的弹窗且可取消 | ✅ 通过 |
| OFFER-QQ-02 | ego lite 跑插件 + Chrome 打开 UniQQ（核心与多 Agent 实测） | 华强 `L829-1J1T-43`、IC `L829-1J1T-43`、DeepSeek/Kimi Code 工具调用、AGY CLI 子进程实测 | IC 插件 ego lite 采到 63 个 QQ；华强采到 37 个 QQ（AGY 跑 STM32F103C8T6 采 823 个）；均在 ego Profile 1 运行插件且 ego 内未弹 UniAdd；Chrome 以 --new-window 打开 UniQQ 并自动导入全部 QQ（Win32 校验窗口标题「QQ 临时会话工具 - Google Chrome」，#icImport 校验导入行数一致）；DeepSeek 与 Kimi Code 正确调用工具并输出中文汇报；AGY 亲执行脚本完成采集（其总结步骤遇账号配额 429 已转友好提示） | ✅ 通过 |
| OFFER-QQ-03 | UniQQ 导入标题与参考会话新版插件对齐 | 模拟 pages/finished 组合调 run_collect_core 验证标题并在 UniQQ 页面核对 #task-name | 标题格式为「型号 \| IC网采集/华强网采集 \| N个 \| 已取X页 \| 已取完/未取完 \| YYYYMMDDHHMMSS」，已取页数与是否取完取自插件 helper.js 同款进度逻辑；长标题（43字符）在 UniQQ #task-name 完整显示不截断；另加华强「安全验证」识别提示 | ✅ 通过 |
| OFFER-QQ-04 | QQ采集筛选条件（精确/页数/库存/批号/说明含与排除/厂商/发布日期天数） | 参数校验单测、合成 DOM 附加筛选单测、真实插件 original.js 原生筛选单测、页面弹窗交互测试 | 弹窗默认精确匹配勾选、其余全空；留空/0页校验与恢复默认正常；原生库存/批号/需含关键词用真实 original.js 验证通过；附加排除/厂商/发布日期/精确开关在合成 DOM 上按预期保留或隐藏行；后端 normalize_filters 拦截负数/非整数/超长/换行；页数限制设上限时接管翻页并标记「未取完」 | ✅ 通过 |
| OFFER-SPOT-EGO-01 | 右键「最优现货价」固定在本机 ego lite 执行（立创/云汉/圣禾堂） | 用 8001 运行环境的 Python 调 query_three_platforms(["STM32F103C8T6"], force_refresh=True) | 三平台全部 status=ok（立创库存 29944、云汉 16580、圣禾堂 32097，阶梯价/链接解析正常，耗时 15.9s）；查询结束后 ego 内残留现货临时任务空间为 0；弹窗说明标注固定使用 ego lite | ✅ 通过 |
| OFFER-UNIFIED-AI-01 | 报价订单右上角统一 AI 选择与本页 AI 共用/记忆 | `C:/Users/96272/AppData/Local/Programs/Python/Python312/python.exe tests/reports/test_unified_ai_offer.py` | AI 下拉位于汇率换算右侧；按 provider 分组列出已启用 AI 账号；切换并刷新页面后仍保持选中；IC网QQ搜集弹确认框时展示右上角 AI（无单选列表）且提交 job.account_id 与右上角一致；最优现货价点击后不弹框直接用右上角 AI 执行（job.account_id 一致，经 KimiCode Cli 工具触发真实 ego lite 三平台查询并输出中文汇报）；测试报价原字段已精确还原 | ✅ 通过 |
| OFFER-SPOT-AGENT-02 | 最优现货价纳入 Agent 工具调用统一执行 | 重构 qq_collect_service Agent 适配层为通用 task spec 并新增 Sills/spot_agent_service.py（单测+e2e 同上） | 模型只能触发无参数 execute_best_spot_price 工具，目标 offer_ids 由后端绑定不可篡改；按每批 5 条调用 apply_best_spot_to_offers（force_refresh=True, ego lite）并轮询进度，完成后前端 applySpotRowToDom 即时更新行；路由校验 rule 3/0 管理员权限与回环 IP | ✅ 通过 |
| OFFER-FILTER-REAL-01 | QQ 采集筛选参数真实网站生效验证 | 华强验证码恢复后实测 `L829-1J1T-43` 限1页基准 vs 叠加库存≥2000+批号≥26+近7天发布日期 | 基准（仅精确匹配+限1页）采到 27 个 QQ；强过滤采到 7 个 QQ，强过滤结果严格为基准子集；标题均为「已取1页 \| 已取完」且 Chrome UniQQ 正常导入 | ✅ 通过 |
| OFFER-UI-NAVYGOLD-01 | 报价订单蓝黄（藏青蓝+黄铜金）主题 UI 优化与右键防误关 | frontend-ui-ux 设计规范 + Playwright 浅色/深色模式截图及全部菜单回归脚本 | 与 cli_contacts 同源配色变量；双行式顶部（首行藏青金徽标标题+右侧按钮/AI下拉，次行筛选条 10 项全可见）；表头黄铜金下划线、型号等宽字体、右冻结列不透明；深色模式同步适配；修复菜单 350ms 内被平滑滚动事件误关问题；test_qq_collect_menu.py 与 test_ctx_platform_menu.py 全部通过 | ✅ 通过 |
| TOPBAR-NAVYGOLD-01 | 全站顶部导航栏蓝黄主题与新 Logo/favicon | layout.html/login.html 覆盖样式 + Playwright 校验图片 HTTP 与尺寸 | 选中菜单藏青渐变底、金图标、底部金线；Logo 换为用户提供的独角兽盾牌图（白底金边容器在深浅色下清晰），浏览器 tab favicon 同步换为 uni_logo.png（带版本号防缓存），登录页也加上同一 favicon | ✅ 通过 |
| OFFER-SPOT-PREVIEW-01 | 最优现货价改为弹窗查询三平台明细对比，人工确认后才改价 | tests/reports/test_spot_preview_modal.py + test_unified_ai_offer.py + 切换平台/取消勾选/结构断言实测 | 右键 AI询价→最优现货价 弹出对比窗，用 ego lite 查立创/云汉/圣禾堂并展示库存/DC/阶梯价（命中档高亮）/包含匹配提示/商品链接；预览完成前后及取消关闭 DB 均零改动；可勾选/取消（未勾选禁用确认按钮）、可手动切换立创/云汉/圣禾堂方案；高于原成本与型号差异给出醒目提醒；确认写入后服务端按缓存阶梯价重算写库并即时更新行，未勾选行不改；AI 对比建议使用右上角统一 AI 给参考不改价；骨架单元格 <td> 结构完整无游离文本 | ✅ 通过 |
| OFFER-MODAL-SIZE-ESC-01 | 现货对比弹窗默认缩至2/3、拖拽改大小并记忆、报价弹窗支持ESC关闭 | Playwright 真实鼠标拖拽右下角 resize 手柄 + ESC 按键测试 | 默认尺寸 854x60vh(=576px@960h) 为原 1280x90vh 的2/3；拖拽变为 974x656 并保存 localStorage spcModalSizeV1，关闭重开精确恢复 974x656；fixed 遮罩可见性判断改 getComputedStyle；ESC 可依次关闭现货对比/QQ确认/addModal/importModal/cfoModal/sppModal 与标准 modal-overlay，右键菜单存在时一并收起；点击外部遮罩不再误关预览窗 | ✅ 通过 |
| OFFER-MPN-KEEP-AND-PAGELIMIT-01 | QQ采集限页数卡死修复 + 搜索/现货询价全程不改报价型号 | IC `MAX4649EKA+T` 限2页真跑 + 5平台跳转URL解码 + 现货写回前后DB校验（测后还原） | 限页数时外层主动点击下一页并在第N页停止；实测 MAX4649EKA+T 限2页10秒完成（第1页59个→第2页累计119个QQ），标题「已取2页 \| 未取完」，不再卡160秒超时，进度「已累N个QQ」去重；IC/华强/立创/云汉/圣禾堂跳转URL用标准encodeURIComponent，两站实测解码回显精确为原型号（+、/ 原样）；取消现货写回中的 quoted_mpn 覆盖（新预览确认与旧接口一致），平台匹配型号只在备注/预览提示，报价型号保持原样，测后DB快照精确还原 | ✅ 通过 |
| MAIL-UI-NAVYGOLD-01 | 邮件中心页面蓝黄（藏青蓝+黄铜金）主题优化 | mail.html 末尾 mailNavyGoldTheme 覆盖层 + Playwright 浅色/深色/写信面板实测 | 三栏卡片边框与阴影统一藏青金调；写邮件按钮改为藏青金边渐变；选中文件夹黄铜金浅底+左侧金条+金底未读数角标；普通未读数角标改藏青淡底；工具栏按钮/输入聚焦蓝金环；列表头浅蓝灰底+金色底线；未读点改黄铜金；客户胶囊标签由紫改蓝；分页与子页签蓝金化；写信弹窗打开正常（藏青标题栏）且0 JS 报错 | ✅ 通过 |
| OFFER-IC-CAPTCHA-RESUME-01 | IC网QQ采集遇人工验证时交人工点击、通过后自动续跑 | IC驱动循环重写+node语法检查+IC正常限2页真跑回归+前端need_human状态序列拦截测试 | 遇限速/验证码不再调用_qqStop清空结果，暂停自动翻页并保留qqCollect累计QQ与筛选；每2.5秒只读检测页面回/search/且列表恢复后，从lastCollectedPg+1页直接跳转续跑（无qqCollect存档时回到开始分支防autoRun空态卡死）；人工耗时顺延deadline不占160秒采集预算，最长等15分钟/最多5轮后才部分结果兜底；前端need_human显示加粗红字rgb(220,38,38)+淡红底卡片+一次红底toast提醒，恢复后自动清除；正常限2页回归采119个QQ成功 | ✅ 通过 |
| EMAIL-TASK-NAVYGOLD-01 | 开发信任务管理「任务管理」与「个性化营销（老客户）」页面及tab蓝金化 | email_task.html 末尾 emailTaskNavyGoldTheme + Playwright 浅深色截图与计算样式 | 选中 tab 为藏青渐变金边（深/浅色一致）、未选中干净白底描边；顶部标题卡与区块 h3 配黄铜金左竖条；主按钮藏青金边、普通按钮描边款；输入聚焦蓝色光圈；表格头浅蓝灰底+金线；AI营销页占位符药丸改黄铜金软底、账号chip激活蓝调；0 JS 报错 | ✅ 通过 |
| MAIL-DETAIL-UI-CC-01 | 邮件详情蓝金优化 + 全部回复 CC 只填纯邮箱且不遗漏 | mail.html 详情CSS覆盖 + replyAllEmail 重写（两组真实格式断言） | 详情工具栏回复/全部回复改藏青金边主按钮，AI分析/AI回复改黄铜金软底药丸；标题卡加左金边与藏青标题；回复全部 CC 用正则提取全部纯邮箱地址（去姓名/尖括号/折叠换行），去重并排除自己与 To 重复，非自发邮件 To=发件人、CC=原其余To+CC纯邮箱，自发邮件保留原To/CC逻辑；实测4个CC纯邮箱地址精确命中、自发场景 To/CC 无重叠，0 JS 报错 | ✅ 通过 |
| MAIL-COMPONENTS-NAVYGOLD-01 | AI回复草稿助手/新邮件/AI分析/录入询价蓝金化 | mailNavyGoldTheme 追加覆盖 + Playwright 逐一打开截图与计算样式断言 | 录入询价按钮由绿改黄铜金软底，展开框金边左竖条，提交按钮改藏青金边渐变；AI回复草稿助手卡加藏青顶线与金边、确定生成/保存草稿按钮改藏青金边、生成建议/重新生成改金调、内联紫色修改框与label覆盖为金调；新邮件头部改藏青渐变、发送按钮改藏青金边（原亮蓝）；AI分析卡边框金调且标题改藏青（dark下金色）；下拉框/输入聚焦统一蓝金；全程0 JS报错 | ✅ 通过 |
| MAIL-AI-BRIEF-01 | 邮件中心AI分析结论简单明了言简意赅 | main.py system_prompt 字段长度/条数约束 + 返回前 _short_txt/_short_list 护栏 + KimiCode Cli 真实分析实测 | 摘要限制1句话（提示≤40字/护栏≤58字），关键信息≤3条且每条精简，风险无则空数组（≤2条），建议≤2条动词开头；实测新年祝福邮件摘要仅15字「客户发来新年问候，无采购需求」、key_info与risks为[]不渲染区块、建议1条「回复新年问候」，耗时约2秒卡片清爽展示 | ✅ 通过 |
| OFFER-QQ-RESTART-FRESH-01 | 重复执行IC/华强QQ询价从头开始并取消旧任务 | 后端取消与替换单测 + 子进程中断实测 + 前端旧卡片清理拦截测试 | 同来源同型号再次提交时取消所有该型号 queued/running 旧任务（含卡15分钟人工等待的旧任务）、置位 cancel_event、kill 进程树释放串行队列，返回 replaced_job_ids 前端立即移除旧卡片；新建全新 job_id 与 need_human=False；IC/HQ驱动初始清 localStorage 中当前型号的 *PartsStoreV1 存档、*LastSentSigV1 与残留 #_qqp 面板后从第1页开始；实测取消中断在1.63s杀掉子进程，前端旧卡清零只留新卡 | ✅ 通过 |
| OFFER-QQ-LATEST-ONLY-01 | QQ采集结果不自动弹Chrome、同平台+型号只留最新结果文件且重启可恢复 | Sills/qq_collect_history.py 单测 + 新子进程内存任务表为空恢复测试 | run_collect_core 完成后不再自动打开 Chrome（patch open_uniadd_in_chrome 抛异常全程未调用）；同 (source,mpn) 新结果采到QQ才清理旧 JSON 及附属 .progress.json/.job.json，0结果重搜不误删上一份好结果；存量重复文件去重清理后 LTM8049IY#PBF+IC 仅剩最新 111 个 QQ 文件；内存任务表为空的新进程 get_qq_collect_status 仍从磁盘恢复终态 | ✅ 通过 |
| OFFER-QQ-INDEP-INQ-01 | AddQQ 在独立宿主窗口按型号去重打开，传入组合信息询价语句并支持双击复制 | desktop_client open_new_window 原生去重 mock 单测 + Playwright（同源 HTTP 与 file:// UniAdd、报价页右键/选择器/卡片按钮链路） | 去重键为型号大写：EXE 原生窗口已开则不 create_window，仅 restore+show 并 evaluate_js 注入参数；浏览器已开则复用窗口且直调 applyExternalImport 不整页刷新（window.__mark 标记保持），不同型号各自独立窗口互不覆盖；UniAdd 新增「询价语句（双击文本直接复制）」卡片与复制按钮，localStorage 记忆、?inquiry= 与 #icImport payload.inquiry 均生效，HTTP 与 file:// 下双击均真实复制成功；格式为「你好，{组合信息}，这个料有吗？」，右键取行内实时组合信息覆盖旧语句，卡片复制询价/打开UniQQ/跨刷新30分钟恢复（最多5张）/手动关闭清理 localStorage 全部通过，ESC 可关历史选择器，全程不自动弹外部 Chrome | ✅ 通过 |
| OFFER-RETRY-BTN-01 | IC/华强QQ采集与最优现货价失败时提供重试按钮 | Playwright mock 后端拦截（不碰真实库与真实采集）端到端测试 | IC/华强QQ卡片 error/no_result/partial 终态显示「↻ 重试（按原筛选条件）」，点击提交新任务并沿用原 filters 与询价语句、移除旧卡并替换 localStorage 恢复记录、成功后不再显示重试；最优现货弹窗新增右上角「↻ 重试失败项 (N)」与行内/平台单元格「↻ 重试」、写回失败行「↻ 重试写入」；失败行区分「查询中」与「未返回失败」（修复永久卡在「查询中...」bug 及结束时重试按钮残留 disabled bug）；局部重试只发送失败 offer_ids 且保持同一 preview_id 不影响其他已查好行后续确认写回，ESC 可关闭弹窗 | ✅ 通过 |
| UNIQQ-GOLDBLUE-THEME-01 | UniQQ 群发助手改为参考图「午夜藏蓝 + 香槟金线菱形」金蓝主题与 2:1 双栏 | Playwright 深/浅色截图目视复核 + 元素坐标/对比度/伪元素断言 | 背景为午夜藏蓝径向柔光，顶部分隔细金线中央带金色菱形装饰（::after），背景有淡香槟四角星芒缓慢呼吸（pointer-events 不挡点击，reduced-motion 关闭动画）；主题切换三档「◐ 跟随系统 / ◆ 金蓝 / ☀ 浅色」记忆选择；左:右宽度比 2:1，询价语句在当前任务正下方；深色主文字对比度 ≥8.5；打开会话自动复制询价语句并可在设置中关闭，重置按钮在右栏最上方可恢复初态 | ✅ 通过 |
| UNIQQ-FAIL-DETECT-01 | 修正 UniQQ「无法发起会话的 QQ」判断不准与网页无法访问处理 | Playwright 模拟窗口句柄（正常弹窗/到时关闭/拦截返回 null/手动标记/重开/tencent协议）测试 | 不再把「停留时间到期窗口未关」判为失败（到时关闭仅关窗、状态显示「到时关闭」、不进异常列表、失败卡片不弹出）；修复拦截后状态被无条件覆盖成「已打开」bug，仅 window.open 返回 null 才记「未弹出(拦截)」；卡片改为「未打开成功 / 待核查的 QQ」带说明，按钮「收集失败」改「标记待核查」且仅手动点击才把仍开窗口归入待核查；队列 ↻ 修复为真正关闭旧窗并重开新会话窗口，成功后自动移出异常列表；新增「会话打开方式」下拉（wpa v3 / wpa V1 备用 / tencent:// 协议直拉本机 QQ 绕过网页无法访问，协议调起不误记失败），选择记忆到 localStorage；5 项场景全通过 0 JS 报错 | ✅ 通过 |
| OFFER-QQ-3D-LATEST-01 | IC/华强确认采集弹窗加「3天内最新结果打开 UniQQ」按钮（无则不加） | 后端时效/平台隔离单测 + 8001 真实服务 Playwright 验证（含 found:false 拦截与点击弹窗核对） | 新接口 `/api/offer/qq-collect-latest` 按当前平台(source)+型号精确匹配、文件修改时间在 3 天内且 count>0 才返回最新一条：实测 4 天前记录不返回、2 天前返回、华强网不串 IC 结果；前端在确认弹窗筛选条件上方仅在查到记录时渲染「↗ 用最新结果打开 UniQQ」（显示平台、QQ 数与保存时间），点击在独立宿主窗口带入该批 QQ 与当前行实时组合信息询价语句（实测 MAX4649EKA+T 119 个 QQ 完整导入）；3 天内无结果时按钮完全不创建、容器隐藏 | ✅ 通过 |

| UNIQQ-PRECHECK-01 | 通过企点官方接口精确预检临时会话可用性，未开通项不再误判成功也不弹错误网页 | 逆向定位 getWpaUrl 签名算法并用 Python SHA1 复现 + Playwright 走真实后端与真实企点网关测试 | 官方网关 `gateway.qidian.qq.com/v1/b2b/wpa/getWpaUrl` 签名公式实测还原为 `sha1("wpaIJSOD29whda@hqfD#21;;"+query+";"+nonce+";"+ts)`；新增 `Sills/wpa_precheck.py` 与 `POST /api/uniqq/precheck`（含 OPTIONS/CORS，线程池并发最多10，3个QQ并发实测0.18s）；`code==0` 返回官方带签名 `tencent://` 链接（code==459003「未开通临时会话」确定失败，网络异常返回 ok=None 未知不误判）；UniAdd 默认「智能预检直开」：先批量预检，ok=False 绝不开网页直接进「无法发起会话」列表并显示真实原因（点击原因卡可重新预检），ok=True 用官方签名 `tencent://` 链接直调 QQ 聊天窗进「已成功的 QQ」；wpa 网页模式同样先预检过滤失败号码。实测 `3868350295` 正确判为「未开通临时会话（需先加好友）」且 0 窗口弹出，供应商号 `2885726643` 正常进成功列表并拿到官方协议链接；点击成功号码芯片也先拿最新签名链接直开 QQ | ✅ 通过 |

| OFFER-SEARCH-DIRECT-LINK-01 | IC网/华强网搜索结果加直达链接（UniQQ 与报价页双处） | Playwright 编码/合并/刷新恢复断言 + ERP 列表链接检查 | UniQQ「当前任务」卡内新增 `#search-source-links` 直达链接按钮（「🔗 IC网搜索直达 ↗」「🔗 华强网搜索直达 ↗（型号）」）：IC 链接 `https://www.ic.net.cn/search/<encodeURIComponent(mpn)>.html`、华强 `https://s.hqew.com/<encodeURIComponent(mpn)>.html`，从 payload.source 或标题自动识别来源，同型号先后导入两平台时两个链接并存、切换型号自动清理旧链接、刷新页面经 localStorage 恢复；报价页 QQ 完成卡片按钮区新增「IC网/华强网搜索页 ↗」按钮、右上角「UniQQ / 采集记录」表格平台列改为可点击直达链接（均 target=_blank 新窗口打开）。实测 `MAX4649EKA+T` 编码为 `%2B`、`RM412/123#PBF` 编码为 `%2F`/`%23` 完整保留特殊字符 | ✅ 通过 |

备注（桌面 EXE 原生去重窗口）：`desktop_client/app.py` 与 `desktop_client/window_registry.py` 已支持 `open_new_window` 按 `dedupe_key` 原生去重；若运行的是改动前打包的 EXE，旧 JS API 只接受 2 个参数，前端会自动 `.catch()` 回退为浏览器命名独立窗口（同样按型号去重不重复开）。重跑 `desktop_client/build_exe.bat` 重新打包后即启用原生 pywebview 去重窗口。

| UNIQQ-SUCCESS-LIST-01 | UniQQ 去掉处理队列改为可点击直开的「已成功的 QQ」列表 | Playwright 模拟成功/拦截混合批次 + 点击芯片 + 重置测试及金蓝截图复核 | 旧 `#bc-qq-items` 容器与「处理队列」可见列表完全移除，保留统计卡与进度条（空闲自动收起）；左栏「群发设置」正下方常驻「✅ 已成功的 QQ（点击号码直接打开 QQ）」卡片：成功弹出窗口或协议调起的 QQ 自动去重加入网格芯片，被拦截或手动标记待核查的自动移出；点击芯片直接按当前会话方式（wpa v3 / wpa V1 / tencent 协议）打开该 QQ 会话并遵守自动复制询价语句开关；支持「复制全部」，点重置按钮清空列表回到初始状态，全程 0 JS 报错 | ✅ 通过 |

| OFFER-QQ-DIRECT-URL-01 | IC/华强 AI 搜索全程直拼 URL 打开（不进主页搜索）+ 无结果提示精确区分 | 模板 JS `node --check` + 真实 ego lite 四组实跑验证（结果写临时目录，不动业务历史） | 华强驱动删除 `www.hqew.com` 主页 `#J_inputSearch` 填词回车回退分支；两站首次搜索与限页翻页（IC `?page=N`、HQ `_N.html`）均直接 `goto` 拼接 URL（HQ 协议/验证码人工通过后也从下一页直达 URL 续跑，并补齐 HQ 循环限速等待逻辑）；识别两站不同无结果文案：IC「抱歉，未能查询到 X 的相关数据」与 HQ「抱歉，您搜索的 X 无结果 / 共 0 条」均返回 `status=no_result`（不再误判为验证码/限速或空等超时）。实测 `RM412-164-192-9503-914`：IC 5 秒报「抱歉，未能查询到 RM412…的相关数据」，HQ 10 秒报「抱歉，未搜索到 RM412…（华强网页面显示无结果）」；正常型号回归：HQ `L829-1J1T-43` 限1页 12 秒 27 个 QQ 完成，IC `MAX4649EKA+T` 限1页 7.3 秒 62 个 QQ 完成 | ✅ 通过 |
| DASHBOARD-NAVYGOLD-01 | 总控制台蓝金主题（浅/深色适配、交互与功能保留） | Playwright 登录 8001 访问 `/` 分别在 light/dark 模式截图复核 + 计算样式断言 + 交互回归 | 主按钮 `.hc-btn-primary` 计算背景为藏青渐变；页签切换正常切换 active；待办「新建任务」展开新建栏后点取消正常（未写库）；「派AI」行内色浅 rgb(29,60,115)/深 rgb(244,211,140)；时区时钟正常走动；样式作用域限定 `.dash-navy-gold`（子面板 `.hc-panel` 与 `#todo-panel-root` 均在容器内）；全程 0 JS 报错。注：运行 `pytest tests/test_exchange_rate_cache.py` 出现 4 个既有失败（`update_offer` 在测试临时库返回 False / API 响应无 prices），属报价 Python 汇率逻辑与测试临时 schema 的既有不匹配，与本次纯 CSS 改动无关，未改动相关 Python 代码 | ✅ 通过 |
| MAIL-DRAFT-TO-DISPLAY-01 | 邮件草稿箱群发草稿收件人撑高行修复 | Playwright 登录 8001 打开真实草稿箱（含11人/2人等多个群发草稿）在浅色与深色模式下测行高、单行样式、复制邮箱与截图复核 | 所有 20 封草稿行高统一 74px（原异常行 400+px）；群发草稿左侧显示「草稿收件人」+「共N人」徽标与首位收件人纯邮箱（无逗号、white-space=nowrap、单行省略），悬停显示全部收件人；主题/预览/日期同行对齐；徽标深色模式文字为亮金 rgb(244,211,140)，浅模式藏青 rgb(15,36,71)；全程 0 JS 报错 | ✅ 通过 |

| UI-NAVYGOLD-REG-01 | 蓝金主题批量页面浅/深色计算样式、弹窗/右键菜单交互与 0 JS 报错回归 | Playwright (Edge channel=msedge, 1920x1050, localStorage.theme=light/dark) 登录 8001 逐页访问并断言主按钮藏青渐变金字金边、th 金底线、卡片金边/金顶线、右键菜单/二级菜单展开与 ESC 关闭、宽表 sticky 列与黑名单行一致性，弹窗只开并点取消/关闭，绝不提交写库；截图用 Read 目视复核 | 82 项自动化断言通过（含修复 settings 深色激活导航文字被覆盖为灰白的真实 CSS 优先级 bug 后复测通过）；buy/cli/emp/bank/vendor/datacenter/case_center/order_manager/mail/contact/settings/daily 在浅色与深色下 HTTP 200 且 pageerror 全为 0；目视复核登录页、报价操作子菜单、供应商标题筛选、银行无统计卡、动态参数、邮件设置与联系人等关键截图无紫块残留与遮挡 | ✅ 通过 |

| UI-FOLLOWUP-FIXES-01 | 报价右键操作分组/去UniQQ、银行去统计卡、供应商标题筛选、客户联系人搜索宽度、登录更名回归 | Playwright 双模式 DOM 存在性 + getBoundingClientRect 几何断言 + 计算样式断言 + 截图目视检查 | 报价右键顶层分组依次为操作/平台搜索/AI询价/转入/生成单据/复制/导出记录/删除，操作子菜单含 pin/unpin/price-inc/reinsert 4 项且 ESC 正常关闭，AI询价子菜单仅剩最优现货价/IC网QQ搜集/华强网QQ搜索（UniQQ 项为 0）；跟单中心两个指定按钮为 0 且录 Case 保留；银行 4 个统计值与 stats-grid 为 0 且表格 20 行正常加载；供应商筛选表单位于标题右 16px、操作按钮左侧（标题说明段已删）；客户联系人 #fltSearch 宽 240px 与包装器一致且右侧无遮挡/无重叠清除钮；登录页 h1/title 为优尼肯ERP平台、无 UniUltra 文案、Logo 加载完成、移动端 390px 正常显示 | ✅ 通过 |

| CONTACT-STATS-INLINE-01 | 联系人管理两个 Tab 统计栏内联到筛选工具行中间不单独占行 | Playwright 1920x1050 浅/深双模式断言统计栏在工具行内、位于左侧筛选与右侧操作按钮之间且下方紧邻表格卡片，工具行单行高度 <55px，并截图目视复核 | 「联系人」5 项统计与「待开发客户」3 项统计均保留原数值 ID，浅/深色工具行高度分别为 32px/34px（单行），下拉文字完整无裁切、无 JS 报错 | ✅ 通过 |

| DASH-TODO-CARDS-UI-01 | 我的待办任务卡片间距与独立边界回归 | Playwright 1920x1400 浅/深双模式访问总控制台读取 .todo-section 卡片/衬底计算样式与几何间距并截取 #todo-panel-root 全图目视检查 | 浅/深卡片内边距均为 14.4px 16.8px、圆角 12px；纵向相邻卡间距 16px、横向列间距 16.8px；卡片背景 rgb(255,255,255)/rgb(23,36,62) 与分区衬底 rgb(243,246,251)/rgb(11,20,37) 明确区分；分区头内边距 13.6px；未创建/移动/编辑任何任务，pageerror=0，截图目视独立感明显 | ✅ 通过 |

| NAV-SMOOTH-STYLE-MOVE-01 | 14 个模板蓝金样式块从底部前移至内容顶部零视觉变化校验 | Playwright 在移动前与移动后各采集 15 页 × 浅/深 = 30 份 DOM 元素计算样式指纹（每页最多 700 个按钮/表头/卡片/输入框/下拉/区块元素 × 20 个计算 CSS 属性）逐项严格比对 | 移动前后计算样式差异项为 0（TOTAL DIFF=0），所有页面采集过程 pageerror=0；消除了内容先按旧样式排版、解析到底部 <style> 后整页二次重排的问题；报价页 page-actions-group(853x34)、offerAiUnifiedBox(262px)、汇率条(516px) 从 DOMContentLoaded 到 +1.6s 几何尺寸完全一致 | ✅ 通过 |

| NAV-SMOOTH-CACHE-01 | 汇率缓存预填、采购精简 option、VSS 更换/回滚、银行骨架与悬停预取命中缓存回归 | Playwright（浅/深双模式 + CDP Network + 接口 route mock 拦截写请求，不触碰真实库）实测 FX 尺寸、报价按钮组尺寸、银行骨架/分页高度、分页只读翻页、VSS 换供应商模拟成功/失败回滚、悬停预取后点击缓存命中 | 银行骨架 tbody 高 863.8px vs 真实加载后 864.4px（差 0.6px）、分页高恒定 64px；采购供应商列固定 230px、VSS 模拟成功切换 V078→V006 标签同步更新、模拟失败完整回滚原值与原文案、采购弹窗下拉正常开关；静态 CSS 带 Cache-Control max-age=3600，报价页响应 content-encoding=gzip（线上传输字节由约 706KB 降至约 124KB）；鼠标悬停预取后点击 /offer 与 /bank 文档响应均为 fromDiskCache=True（浏览器 HTTP 缓存直出，未再向服务器发文档请求）；全部页面 pageerror=0 | ✅ 通过 |

| DARK-FOUC-AND-PERF-MEM-01 | 夜间模式点报价首帧无白闪且运行中切主题无内联残留 + 外部浏览器不计入进程树内存 | headed Edge 实测 add_init_script 捕获首个 readystatechange 根节点样式 + 运行时 setThemeMode 切换校验 + 线上 perf snapshot 接口与数据中心页面卡片读数 | 首帧 html inlineBg=rgb(15,23,42)、colorScheme=dark、computedBg=rgb(15,23,42)，点报价后夜间背景与 meta theme-color(#0f172a) 立即生效；setThemeMode('light') 后 data-theme 移除、inlineBg 清空、colorScheme=light、meta=#ffffff，切回 dark 全部恢复；Chrome 进程未关闭情况下进程树 8 个进程零 chrome.exe，API 客户端内存由 2674.8 MB 降至 912.6 MB，页面卡片显示 726.7 MB，pageerror=0 | ✅ 通过 |

| OFFER-SERVER-BATCH-CLS-01 | 夜间报价首帧纯深色行背景、无白底过渡及 JS 幂等回归 | 在 `/offer` `<head>` 注入 5ms 间隔行类名+计算背景序列探针，从首页真实点击顶部报价 tab 进入，分别在 dark/light 下断言所有采样点行类与背景值，并比对 DOMContentLoaded 与 +1.2s 全部行 className | 深色全程仅 1 种采样状态（even rgb(17,26,44) / odd rgb(23,36,60)），无 rgb(255,255,255) 白底和半透明渐变中间值；浅色首帧即 rgb(255,255,255)/rgb(240,245,252)；DCL 前后行类集合完全一致，今日徽标无重复，右键菜单正常打开/ESC 关闭，pageerror=0 | ✅ 通过 |

| HEADER-FILTERS-RESP-01 | 客户订单/老订单下拉宽度与报价顶栏多窗口宽度全显回归 | Playwright 浅/深双模式检查 .header-filters 各子项宽度、scrollW/clientW、最后控件右缘与页头行高，并用 expect_navigation 测真实筛选跳转；报价页 9 档视口宽度（1920~1320）断言无内部滚动、按钮不出屏、行对齐 | 全部通过（含 1850px 临界宽度不溢出）；截图 Read 目视检查报价单行与双行、客户订单单行均整齐完整，pageerror=0 | ✅ 通过 |

| SEARCH-WRAP-OVERLAP-01 | 报价搜索框与开始日期重叠修复及全站筛选栏零重叠回归 | Playwright 浅/深双模式在 offer/order_manager/order/buy/cli 多档视口宽度下做两两可见子元素矩形相交检测与包装器内 input 越界检测 | 所有页面所有档位 vertOverlap>3 且 horizOverlap>1 的控件对数量为 0，输入框超出包装器数量为 0，pageerror=0 | ✅ 通过 |

| APP-REBRAND-TOPBAR-REG-01 | 天聚ERP平台全局品牌标题与顶栏汇率框/导航/右侧图标零重叠回归 | Playwright 登录验证登录页 title/H1/页脚无旧品牌、5 个页面标签标题与顶栏 Logo 文案、系统设置平台名称、openapi.json title；顶栏在 12 档宽度（1920~1240）× 多页面浅/深双模式下断言 FX 右缘及子元素 ≤ 右侧图标区左缘、导航末项 ≤ FX 左缘、品牌与首项不重叠、无页面横向溢出，并点击展开基础档案下拉验证未裁切 | 全部通过，0 pageerror；顶栏下拉 bottom≈211 完整显示不被遮挡 | ✅ 通过 |

| MAIL-INSTANT-LIST-01 | 邮件中心缓存秒显、后台刷新与延后加载功能回归 | Playwright 首帧 rAF 探针 + DOM 节点身份比对 + route mock 修改新数据测试（拦截 POST /api/mail/refresh 防真实同步） | 二次进入第一帧画面即含全部 20 行缓存邮件（firstPaintHadRows=True），DOMContentLoaded 后 ~10-25ms 列表就绪；同数据 fresh 响应后保留原缓存 DOM 节点（isConnected=true 未重建），route 返回不同主题时旧缓存节点被替换更新；延后加载后 #relationRef 选项 82 项正常、openSettingsView 同步间隔值正常加载，pageerror=0 | ✅ 通过 |

| HEADER-BANK-UNIFORM-NAV3X-01 | 五页顶栏尺寸一致性与菜单 3 倍间距不重叠回归 | Playwright 浅/深双模式对 bank/order_manager/offer/buy/cli 在 1920/1600/1440/1320 宽度断言筛选控件字号 12.8px/圆角 8px/高度≤32.5px、筛选按钮同尺寸，右侧操作按钮全部 40px/13.6px/8px 且等高、全部不出视口且无横向滚动；对顶栏菜单在 5px 步长全区间（2100~1444px）断言 columnGap=12px、fontSize=14.5px 且导航/FX/右侧图标零重叠，1443 以下验证汉堡按钮显示与抽屉打开关闭 | 全部断言通过（topbar bad=0，gap/font=('12px','14.5px')），0 pageerror；截图目视复核五页按钮与筛选栏风格统一 | ✅ 通过 |
