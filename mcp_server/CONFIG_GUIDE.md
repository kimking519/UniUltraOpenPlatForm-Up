# UniUltra ERP MCP 业务端接入配置文档（v1.1）

本文档用于在 **Antigravity 业务端（AI 虚拟公司工作区）** 快速配置并接入 `UniUltraOpenPlatForm` 的 MCP 服务，使 `901 AI CEO` 及 `902`~`907` 六大职能岗位能够安全读写 ERP 数据并与网页端 **「董事长审批台（`/approval`）」** 实时同步。

> **v1.1 升级摘要（对应需求单 v1.0）**：
> - 新增 **6 个受控写工具**：`offer_create`、`offer_update`、`todo_create`、`todo_update`、`mail_draft_create`、`mail_draft_update`（总工具数由 29 升级至 **35**）；
> - 增强 **2 个只读工具**：`customer_order_list` 与 `customer_order_detail` 完整透出韩元报价（`price_kwr` / `total_price_kwr`）、美元报价（`price_usd` / `total_price_usd`）、日元报价及 `combined_info` / `combined_offer_info` / `order_combined_info` / `items_summary`；
> - **全量审计与硬性红线**：所有写操作自动写入 `uni_ai_audit_log` 留痕；严禁任何 `mail_send` 直发接口与物理删除接口，发信与最终审批权仍归董事长。

---

## 一、环境前置确认

- **Python 解释器**：`C:\Users\96272\AppData\Local\Programs\Python\Python312\python.exe`（已安装 `mcp==2.4.0`）
- **MCP 服务入口**：`e:\WorkPlace\7_AI_APP\UniUltraOpenPlatForm\mcp_server\server.py`
- **数据库**：PostgreSQL（`localhost:5433/uni_platform`，由项目根目录 `.env` 控制；`server.py` 启动时会自动切换到 ERP 根目录，支持从任意业务端目录拉起）

---

## 二、Antigravity 配置文件位置

- **全局配置路径（推荐，一次配置所有工作区通用）**：
  ```text
  C:\Users\96272\.gemini\config\mcp_config.json
  ```
- **界面快捷打开方式**：
  在 Antigravity 右上角点击 **`...`（Additional Options） → `MCP Servers` → `Manage MCP Servers` → `View raw config`**。

---

## 三、开箱即用配置模板

> [!IMPORTANT]
> 如果您的 `mcp_config.json` 中原本已有其他 MCP（例如 `google-flow`），**请勿直接覆盖整个文件**，只需将 `"uniultra-erp": { ... }` 这一项追加到现有的 `"mcpServers"` 对象内部即可。

### 1. 业务端标准配置（推荐：`--role ceo`，34 个工具）
适合 **AI 虚拟公司业务工作区**：开放全量只读查询、报价录入/更新、总控制台建任务/更进度、写邮件草稿、901~907 工单立案/提交/打回重提/标记执行以及 CEO 内部打回权；**严禁 AI 自行最终批准或直发邮件**（审批权在 `/approval`，发信在 `/mail` 草稿箱人工确认）。

```json
{
  "mcpServers": {
    "uniultra-erp": {
      "command": "C:\\Users\\96272\\AppData\\Local\\Programs\\Python\\Python312\\python.exe",
      "args": [
        "e:\\WorkPlace\\7_AI_APP\\UniUltraOpenPlatForm\\mcp_server\\server.py",
        "--role",
        "ceo"
      ]
    }
  }
}
```

### 2. 董事长全权配置（`--role chairman`，35 个工具）
在 `ceo` 基础上额外开放 `work_order_approve`（最终批准工具），适合希望在对话端与网页端双端批单的场景（仍严禁直发邮件与删除数据）：

```json
{
  "mcpServers": {
    "uniultra-erp": {
      "command": "C:\\Users\\96272\\AppData\\Local\\Programs\\Python\\Python312\\python.exe",
      "args": [
        "e:\\WorkPlace\\7_AI_APP\\UniUltraOpenPlatForm\\mcp_server\\server.py",
        "--role",
        "chairman"
      ]
    }
  }
}
```

### 3. 纯只读查询配置（`--role readonly`，23 个工具）
仅查询 ERP 数据与审批台状态，不允许写入任何业务数据或工单：

```json
{
  "mcpServers": {
    "uniultra-erp-readonly": {
      "command": "C:\\Users\\96272\\AppData\\Local\\Programs\\Python\\Python312\\python.exe",
      "args": [
        "e:\\WorkPlace\\7_AI_APP\\UniUltraOpenPlatForm\\mcp_server\\server.py",
        "--role",
        "readonly"
      ]
    }
  }
}
```

### 4. 与已有 MCP 共存的合并示例

```json
{
  "mcpServers": {
    "google-flow": {
      "command": "...",
      "args": ["..."]
    },
    "uniultra-erp": {
      "command": "C:\\Users\\96272\\AppData\\Local\\Programs\\Python\\Python312\\python.exe",
      "args": [
        "e:\\WorkPlace\\7_AI_APP\\UniUltraOpenPlatForm\\mcp_server\\server.py",
        "--role",
        "ceo"
      ]
    }
  }
}
```

---

## 四、角色权限矩阵与工具清单（共 35 个）

| `--role` 模式 | 对应工号 | 工具数 | 开放范围 |
| :--- | :--- | :---: | :--- |
| `readonly`（默认） | - | 23 | 全部只读查询（销售/财务/档案/邮件任务/营销/工单与审计） |
| `finance` | `905` | 29 | 23 只读 + 4 工单流转 + `todo_create` / `todo_update` |
| `demand` / `buyer` | `902` / `903` | 31 | 23 只读 + 4 工单流转 + `offer_create` / `offer_update` + `todo_create` / `todo_update` |
| `fulfillment` / `marketing` | `906` / `907` | 31 | 23 只读 + 4 工单流转 + `todo_create` / `todo_update` + `mail_draft_create` / `mail_draft_update` |
| `sales` | `904` | 33 | 23 只读 + 4 工单流转 + 报价读写 + 任务读写 + 邮件草稿读写 |
| `ceo` | `901` | 34 | `sales` 全部 33 工具 + `work_order_reject`（**无最终批准权、无直发邮件权**） |
| `chairman` / `full` | `000` | 35 | 全部 35 工具，含 `work_order_approve`（最终批准）与 `work_order_reject` |

### 工具分类速查
- **销售与采购（4 只读 + 2 受控写）**：
  - 只读：`offer_list`、`customer_order_list`（含整单 `total_price_kwr`/`total_price_usd`/`combined_info`/`items_summary`）、`customer_order_detail`（含明细 `combined_info`/`combined_offer_info` 与整单 `order_combined_info`）、`buy_list`
  - 受控写：`offer_create`（单条/批量录入，自动按推荐汇率补算多币种报价与利润）、`offer_update`（回填实盘成本/报价/交期/D/C/状态并重算）
- **银行流水与财务（5 只读）**：`bank_transaction_list`、`bank_unmatched_list`、`bank_ledger_by_transaction`、`bank_ledger_summary`、`exchange_rates_get`
- **基础档案（3 只读）**：`customer_list`、`vendor_list`、`employee_list`（已脱敏去密码）
- **邮件与总控制台任务（4 只读 + 4 受控写）**：
  - 只读：`mail_list`（摘要去 HTML）、`mail_detail`、`todo_list`、`todo_detail`
  - 受控写：`todo_create`（主任务/子任务 + `steps`）、`todo_update`（仅允许更新 `cursor_index` 或追加/替换 `steps`，无删除权）、`mail_draft_create`（仅落 ERP 草稿箱，支持 `reply_to_mail_id` 自动引用原邮件及本地附件路径挂接）、`mail_draft_update`（仅改草稿，**绝不开放 `mail_send`**）
- **销售营销（3 只读）**：`prospect_list`、`contact_list`、`email_template_list`
- **工单治理与审计（4 只读 + 6 受控写）**：
  - 只读：`work_order_list`、`work_order_detail`、`work_order_stats`、`audit_log_list`（含全部 `mcp:*` 写操作留痕）
  - 岗位流转：`work_order_create`、`work_order_submit`、`work_order_resubmit`、`work_order_mark_executed`
  - 审批裁决：`work_order_reject`（`ceo`/`chairman`）、`work_order_approve`（仅 `chairman`）

---

## 五、生效与验收测试

1. **刷新连接**：升级代码后，在 Antigravity **`...` → `MCP Servers`** 面板点击刷新（重新拉起 `server.py`），确认 `uniultra-erp` 已加载 **34 个工具**（`--role ceo`）或 **35 个工具**（`--role chairman`）。
2. **只读增强验收**：调用 `customer_order_list(page=1, page_size=3)` 和 `customer_order_detail(...)`，确认返回了 `total_price_kwr`、`total_price_usd`、`order_combined_info`、`items_summary` 以及明细的 `combined_info` / `combined_offer_info`。
3. **受控写与留痕验收**：
   - `offer_create` 录入一条含 `cost_price_rmb` 与 `margin_rate` 的测试报价 → 验证自动生成 `offer_price_rmb` / `price_kwr` / `price_usd` / `combined_info`；
   - `todo_create` 创建一个带 `steps` 的任务 → 在 ERP 右侧总控制台任务栏即时可见；
   - `mail_draft_create` 生成一封回复草稿 → 在 ERP `/mail` 草稿箱即时可见，等待董事长审核点击发送；
   - 调用 `audit_log_list` 确认上述 `mcp:offer_create`、`mcp:todo_create`、`mcp:mail_draft_create` 均已留痕。
4. **本地自动化回归命令**：
   ```bash
   python -m pytest mcp_server/test_readonly_mcp.py -v
   ```

---

## 六、常见问题排查

| 现象 | 排查与处理 |
| :--- | :--- |
| MCP 连接失败 / 启动报错 | 检查 `mcp_config.json` 中 Windows 路径是否使用双反斜杠 `\\`，并确认 Python 绝对路径存在。 |
| 刷新后仍看不到新工具 | 在 Antigravity `MCP Servers` 面板点击 **Restart / Refresh** 重启 `uniultra-erp` 子进程。 |
| 工具调用返回数据库报错 | 确认本机 PostgreSQL 服务（`localhost:5433/uni_platform`）已启动。 |
| 业务端无法批准工单或直发邮件 | 正常安全红线：`--role ceo` 无批准权（请在 `/approval` 审批）；全角色均不提供 `mail_send`（请在 `/mail` 草稿箱人工审核发送）。 |
