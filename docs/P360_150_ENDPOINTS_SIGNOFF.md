# P201–P360 150 端点整阶段封版交付总览 (`v4.7.0`)

- **治理 API 契约**：**150 / 150** 实时端点全覆盖（OpenAPI 3.1.0 + 实时 HTTP 2xx 矩阵）
- **Streamable HTTP MCP (`2025-03-26`)**：**28 Tools / 5 Resources / 3 Prompts** + 活跃会话健康探针（`GET /api/v1/mcp/health`）
- **SQLite WAL 迁移体系**：20 步幂等无损迁移（兼容旧库原地升迁 + 自动 `.bak` 备份）
- **桌面端 / Web / 鸿蒙全端生态**：
  - Windows 10 x64 PySide6 **9 标签页**桌面工作台（新增 Tab 9 `ComplianceAndRulesWidget` 合规与字段规则配置面板）+ 托盘 + 免 UAC 自启 + PyInstaller `.spec` + Inno Setup `.iss` + PowerShell 后台服务脚本
  - 局域网零安装只读 Web 大盘（`/dashboard`，新增「合规总览 / 字段违规」与「联邦主备首选节点」KPI 卡片）
  - 鸿蒙 Next（ArkTS / ArkUI）6 页面完整生态（`MainTabsPage`、`CamLedgerDashboardPage`、`NetOpsDeskDiagnosticsPage`、`PatrolReportTicketPage`、`McpAssistantPage`、`MaintenanceCalendarPage`）
- **质量门禁**：**458 组参数化回归矩阵 + 114 项全量自动化冒烟门禁（合计 572 项离线一键实时校验）** + WAL 12 并发性能 SLA 基线 + SHA-256 发行清单签收
