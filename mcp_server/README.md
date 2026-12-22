# UniUltraOpenPlatForm MCP 服务（只读查询 + AI 组织治理与审批）

本目录提供独立解耦的 MCP Server（基于官方 Python `mcp` SDK 2.x，stdio 传输模式），支持**按岗位 `--role` 最小权限隔离**，并与 ERP 网页端 **「董事长审批台」（`/approval`）** 实时共享同一套工单与审计数据库。

## 角色权限矩阵（`--role`）

| `--role` 模式 | 对应工号 | 开放工具数 | 权限说明 |
| :--- | :--- | :---: | :--- |
| `readonly`（默认） | - | 23 | 严格只读（16 基础查询 + 3 营销查询 + 4 工单/审计查询） |
| `demand` / `buyer` / `sales` / `finance` / `fulfillment` / `marketing` | `902`~`907` | 27 | 23 只读 + 工单立案/提交/打回重提/标记执行（**严禁自批**） |
| `ceo` | `901` | 28 | 27 工具 + `work_order_reject`（内部复核打回权，**无最终批准权**） |
| `chairman` / `full` | `000` | 29 | 全部工具，含 `work_order_approve`（最终批准）与 `work_order_reject`（打回返工） |

## 接入 Antigravity 配置示例

在 `mcp_config.json` 中按需配置（例如给 AI 团队工作区配 `ceo` 模式，给董事长主控工作区配 `chairman` 模式）：

```json
{
  "mcpServers": {
    "uniultra-ceo": {
      "command": "C:\\Users\\96272\\AppData\\Local\\Programs\\Python\\Python312\\python.exe",
      "args": [
        "e:\\WorkPlace\\7_AI_APP\\UniUltraOpenPlatForm\\mcp_server\\server.py",
        "--role",
        "ceo"
      ],
      "cwd": "e:\\WorkPlace\\7_AI_APP\\UniUltraOpenPlatForm"
    }
  }
}
```

## 运行验证测试

```bash
python -m pytest mcp_server/test_readonly_mcp.py -v
```
