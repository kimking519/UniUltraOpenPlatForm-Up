# UniUltra ERP MCP 业务端接入配置文档

本文档用于在 **Antigravity 业务端（AI 虚拟公司工作区）** 快速配置并接入 `UniUltraOpenPlatForm` 的 MCP 服务，使 `901 AI CEO` 及 `902`~`907` 六大职能岗位能够安全读写 ERP 数据并与网页端 **「董事长审批台（`/approval`）」** 实时同步。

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

### 1. 业务端标准配置（推荐：`--role ceo`，28 个工具）
适合 **AI 虚拟公司业务工作区**：开放全量只读查询、901~907 工单立案/提交/打回重提/标记执行以及 CEO 内部打回权，**严禁 AI 自行最终批准**（最终批准权保留在 ERP 网页端「董事长审批台」）。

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

### 2. 董事长全权配置（`--role chairman`，29 个工具）
在 `ceo` 基础上额外开放 `work_order_approve`（最终批准工具），适合希望在对话端与网页端双端批单的场景：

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
仅查询 ERP 数据与审批台状态，不允许写入任何工单：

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

## 四、角色权限矩阵与工具清单（共 29 个）

| `--role` 模式 | 对应工号 | 工具数 | 开放范围 |
| :--- | :--- | :---: | :--- |
| `readonly`（默认） | - | 23 | 全部只读查询（销售/财务/档案/邮件任务/营销/工单与审计） |
| `demand` / `buyer` / `sales` / `finance` / `fulfillment` / `marketing` | `902`~`907` | 27 | 23 只读 + 工单立案 / 提交 `v1` / 打回重提 `v2` / 标记执行 |
| `ceo` | `901` | 28 | 27 工具 + `work_order_reject`（内部复核打回，**无最终批准权**） |
| `chairman` / `full` | `000` | 29 | 全部工具，含 `work_order_approve`（最终批准）与 `work_order_reject` |

### 工具分类速查
- **销售与采购（4 个只读）**：`offer_list`、`customer_order_list`、`customer_order_detail`、`buy_list`
- **银行流水与财务（5 个只读）**：`bank_transaction_list`、`bank_unmatched_list`、`bank_ledger_by_transaction`、`bank_ledger_summary`、`exchange_rates_get`
- **基础档案（3 个只读）**：`customer_list`、`vendor_list`、`employee_list`（已脱敏去密码）
- **邮件与任务（4 个只读）**：`mail_list`（摘要去 HTML）、`mail_detail`、`todo_list`、`todo_detail`
- **销售营销（3 个只读）**：`prospect_list`、`contact_list`、`email_template_list`
- **工单治理与审计（4 只读 + 6 受控写）**：
  - 只读：`work_order_list`、`work_order_detail`、`work_order_stats`、`audit_log_list`
  - 岗位流转：`work_order_create`、`work_order_submit`、`work_order_resubmit`、`work_order_mark_executed`
  - 审批裁决：`work_order_reject`（`ceo`/`chairman`）、`work_order_approve`（仅 `chairman`）

---

## 五、生效与验收测试

1. **刷新连接**：保存 `mcp_config.json` 后，在 Antigravity **`...` → `MCP Servers`** 面板点击刷新，确认 `uniultra-erp` 状态为已连接。
2. **对话内快速验收**：在业务端对话发送：
   > 请调用 `offer_list` 和 `work_order_stats`，汇报当前报价总数和待审批工单统计。
   - 正常应返回实时 PostgreSQL 数据（如报价总数 `2995` 条）及审批台各状态计数。
3. **端到端联动验收**：在业务端让 `903 寻源采购员` 调用 `work_order_create(..., submit_immediately=True)` 提交一条测试工单 → 打开浏览器访问 ERP **`/approval`（董事长审批台）**，应能实时看到该工单并一键点击 **[批准通过]** 或 **[打回返工]**。

---

## 六、常见问题排查

| 现象 | 排查与处理 |
| :--- | :--- |
| MCP 连接失败 / 启动报错 | 检查 `mcp_config.json` 中 Windows 路径是否使用双反斜杠 `\\`，并确认 Python 绝对路径存在。 |
| 工具调用返回数据库报错 | 确认本机 PostgreSQL 服务（`localhost:5433/uni_platform`）已启动。 |
| 业务端无法批准工单 | 正常安全策略：`--role ceo` 无批准权，请在 ERP 网页端 `/approval` 审批，或改用 `--role chairman`。 |
| 本地回归自检命令 | 在项目根目录运行：`python -m pytest mcp_server/test_readonly_mcp.py -v` |
