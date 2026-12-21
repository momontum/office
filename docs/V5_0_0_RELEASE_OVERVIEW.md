# momontum/office `v5.0.0` 大版本交付总览（P201–P375 · 160 端点里程碑）

## 核心架构指标
- **局域网治理 REST API**：**160 / 160** 全量实时端点（OpenAPI 3.1.0 契约自检 + 全量 HTTP 2xx 回归）
- **Streamable HTTP MCP (`2025-03-26`)**：**31 只读工具 / 5 只读资源 / 3 排障 Prompt** + Session TTL 回收与健康探针
- **SQLite WAL 数据内核**：21 步幂等无损 Schema 迁移（含兼容旧库原地升级与自动 `.bak` 备份）
- **全生命周期可观测性闭环**：
  - `GET /api/v1/observability/stack-bundle` 一键导出带 `SHA256SUMS.txt` 的 Docker Compose 部署 ZIP（含 `prometheus.yml`、`alertmanager.yml`、`alertmanager_rules_v4.yml`、`grafana_dashboard_v4.json`）
  - `GET /api/v1/cameras/{id}/timeline` 贯通摄像头基础档案、红外采样、Alertmanager 工单、SLA 超时升级、计划检修与台账修订历史
- **多端一体化形态**：
  - Windows 10 x64 PySide6 **9 标签页**桌面工作台 + 系统托盘 + 免 UAC 自启 + PyInstaller `.spec` + Inno Setup `.iss` + PowerShell 后台服务脚本
  - 局域网零安装只读 Web 大盘（`/dashboard`，实时 SSE 告警、巡检日报、审计摘要、SLA 升级抽屉、Grafana v4 一键导出）
  - 鸿蒙 Next（ArkTS / ArkUI）6 页面完整生态（`CamLedger Pro` / `NetOps Desk` / 巡检工单 / 检修日历 / MCP 助手 / 四标签主导航）
- **自动化验证门禁**：**478 组参数化回归矩阵 + 126 项自动化冒烟门禁（合计 604 项离线一键实时校验）** + WAL 12 并发性能 SLA 基线 + SHA-256 发行清单签收
