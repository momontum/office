# momontum/office `v5.5.0` — P1–P400 四百阶段全周期终验封版总览

## 关键架构与量化交付总账
- **研发迭代里程碑**：**P1 – P400**（400 阶段持续演进，全流程本地可编译、离线可测试、端到端实跑验收）
- **局域网治理 REST API**：**184 / 184** 全量实时端点（OpenAPI 3.1.0 规范校验 + 100% HTTP 2xx 路由矩阵）
- **Streamable HTTP MCP (`2025-03-26`)**：**36 只读工具 / 5 只读资源 / 3 排障 Prompt** + Session TTL 回收 + MCP 健康探针
- **SQLite WAL 持久化内核**：**23 步** 幂等无损 Schema 迁移（兼容旧库原地升级与自动 `.bak` 留底）
- **五大后台无人值守调度器**：
  1. `PatrolScheduler`（定时巡检抓图与日报生成）
  2. `AutoBackupScheduler`（滚动脱敏热备）
  3. `FederationSyncScheduler`（多节点联邦周期同步与降级告警）
  4. `AlertEscalationScheduler`（告警工单 SLA 超时自动升级）
  5. `ReportArchiveScheduler`（运维合集/固件整改计划/巡检日报周期自动归档与滚动清理）
- **三端全栈生态形态**：
  - **Windows 10 x64 桌面工作台（PySide6）**：10 个功能标签页 + 系统托盘 + 免 UAC 自启 + PyInstaller 单文件 `.exe` + Inno Setup 6 `.iss` 安装包 + PowerShell 服务脚本
  - **局域网零安装只读 Web 大盘（`/dashboard`）**：实时 SSE 告警流、按标签/状态/关键词筛选台账、巡检日报、审计日志、SLA 升级、固件整改计划、历史归档检索抽屉与 Grafana v4 JSON 导出
  - **HarmonyOS Next（ArkTS / ArkUI）**：6 个页面完整生态（`CamLedger Pro` / `NetOps Desk` / 巡检工单 / 检修日历与固件转检修 / MCP 助手 / 四标签主导航）
- **质量与完整性门禁**：**526 组参数化回归矩阵 + 146 项自动化冒烟门禁（合计 672 项离线一键实时校验）** + WAL 12 并发性能 SLA 基线 + 全仓 SHA-256 发行清单签收
