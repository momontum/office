# P201–P300 整百里程碑交付总览 (`v3.5.0` Century Release)

- **治理 API 契约**：**100 / 100** 实时端点全覆盖（OpenAPI 3.1.0 + 实时 HTTP 2xx 矩阵）
- **Streamable HTTP MCP (`2025-03-26`)**：**16 Tools / 5 Resources / 3 Prompts** + Session TTL 回收与手动清理
- **SQLite WAL 迁移体系**：11 步幂等无损迁移（兼容 `v4.2` 旧库原地升迁 + 自动 `.bak` 备份）
- **安全纵深防线**：局域网 CIDR 白名单 + 防 DNS Rebinding + 防 SSRF + RBAC 三级角色持久化 + 5 次防爆破锁定 + 局域网 TLS/HTTPS + Encrypt-then-MAC 离线同步
- **全端覆盖**：
  - Windows 10 x64 PySide6 **7 标签页**桌面工作台 + 系统托盘 + 免 UAC 开机自启 + PyInstaller `.spec` + Inno Setup `.iss` 安装向导 + TaskScheduler/NSSM 服务脚本
  - 局域网零安装轻量只读 Web 大盘（`/dashboard`，含实时 SSE 告警、健康分、巡检日报与安全审计抽屉）
  - 鸿蒙 Next（ArkTS / ArkUI）5 页面完整生态（`MainTabsPage`、`CamLedgerDashboardPage`、`NetOpsDeskDiagnosticsPage`、`PatrolReportTicketPage`、`McpAssistantPage` + 离线快照降级 + SSE 实时流）
- **质量门禁**：**358 组参数化回归矩阵 + 66 项自动化冒烟门禁（424 项实时校验）** + 7 类红队渗透测试 + WAL 12 并发性能 SLA 基线
