# momontum/office Windows 工作台工程设计与交接手册（v5.8.0 候选版）

> 本文档由 `v5.7.0`（200 端点整百里程碑）真实代码库自动核对并生成，供 **OpenAI Codex** 或工程团队直接接手继续研发、重构、测试与发版。

> P417 范围修正：本项目唯一交付平台为 Windows 10/11 x64；保留其内嵌服务和 Web 大盘。下文的鸿蒙内容均为历史兼容资料，不继续开发或作为 Windows 发行验收条件。

## 1. 历史架构清单与 Windows 交付范围

本仓库以**单仓一体化（Monorepo）**方式承载 4 个协同应用形态，全部共享同一套 SQLite WAL 数据内核与 200 端点局域网治理服务：

| 序号 | 应用/子系统名称 | 目标平台与技术栈 | 入口文件 / 目录 | 当前核心形态 |
| :---: | :--- | :--- | :--- | :--- |
| 1 | **momontum/office Windows 桌面运维工作台** | Windows 10 x64 · Python 3.10+ · PySide6 · PyInstaller · Inno Setup 6 | `desktop/main_app.py`<br>`desktop/ops_dashboard_widgets.py` | **10 标签页 GUI** + 系统托盘常驻 + 免 UAC 注册表自启 + `--headless` 后台守护模式 + PowerShell NSSM/TaskScheduler 服务脚本 |
| 2 | **局域网治理、可观测性与 MCP 核心服务端** | Python 3.10+ 标准库 HTTP/TLS · SQLite WAL (FTS5) · Streamable HTTP MCP `2025-03-26` | `mcp_http_server.py`<br>`governance_catalog.py`<br>`schema_migrator.py` | **200 REST 端点**（OpenAPI 3.1.0）+ **38 MCP 只读工具 / 5 资源 / 3 Prompt** + **26 步无损迁移（33 张表）** + **5 大后台守护调度器** + Prometheus `/metrics` + Alertmanager 双向工单 + Grafana v4 + 离线加密同步 |
| 3 | **零安装局域网只读 Web 运维大盘** | 原生 HTML5/CSS3/ES6 + SSE 实时事件流 + CSP 加固 | `web_dashboard.py`（路由 `GET /dashboard`） | 浏览器直开零安装：实时告警流、健康/合规/主备/当班/固件 KPI 卡片、台账按标签/状态/关键词联动筛选、**6 个侧边抽屉**（巡检日报、审计摘要、SLA 升级、固件整改计划、历史归档检索、屏柜 SLA/MTTR）+ Grafana v4 JSON 一键下载 |
| 4 | **HarmonyOS Next 配套应用（CamLedger Pro & NetOps Desk）** | HarmonyOS Next · ArkTS / ArkUI (`@kit.NetworkKit`, `@kit.ArkData`, `@kit.AbilityKit`) | `harmonyos/entry/src/main/ets/` | **6 个完整页面** + 统一 `OpsGovernanceClient` / `OpsAlertStreamClient` + 持久化多主机与离线快照降级存储 `OpsHostStore` |

### 1.1 系统分层架构图（逻辑拓扑）
```text
┌──────────────────────────┐  ┌─────────────────────────┐  ┌──────────────────────────────┐
│ Windows 10 PySide6 GUI   │  │ LAN Browser (Read-Only) │  │ HarmonyOS Next (ArkTS/ArkUI) │
│ (10 Tabs + System Tray)  │  │ GET /dashboard + SSE    │  │ CamLedger Pro / NetOps Desk  │
└─────────────┬────────────┘  └────────────┬────────────┘  └──────────────┬───────────────┘
              │ HTTP/HTTPS (LAN + Bearer)  │                              │
              ▼                            ▼                              ▼
┌─────────────────────────────────────────────────────────────────────────────────────────┐
│                    Security Middleware Layer (security_headers.py)                      │
│   LAN CIDR Allowlist │ DNS Rebinding Origin/Host Guard │ Payload Limit │ RBAC 3-Tier    │
├─────────────────────────────────────────────────────────────────────────────────────────┤
│               OpsGovernanceHttpServer (mcp_http_server.py, v5.7.0)                      │
│  ┌──────────────────────────────┐  ┌─────────────────────────────────────────────────┐  │
│  │ 200 REST Governance Endpoints│  │ Streamable HTTP MCP (POST/DELETE /mcp, JSON-RPC)│  │
│  │ (governance_catalog.py)      │  │ 38 Tools │ 5 Resources │ 3 Prompts │ Session TTL│  │
│  └──────────────────────────────┘  └─────────────────────────────────────────────────┘  │
├─────────────────────────────────────────────────────────────────────────────────────────┤
│     5 Background Daemon Schedulers (orchestrated by scheduler_orchestrator.py)          │
│  Patrol │ AutoBackup │ FederationSync │ AlertEscalation │ ReportArchive                 │
│  + RealtimeAlertHub (SSE) -> AlertOutboundBridge -> WeCom / DingTalk / Feishu           │
├─────────────────────────────────────────────────────────────────────────────────────────┤
│           OpsRepository (Single Non-Reentrant threading.Lock + SQLite WAL)              │
│       schema_migrator.py (26 Idempotent Migrations -> 33 Relational + FTS5 Tables)      │
└─────────────────────────────────────────────────────────────────────────────────────────┘
```

## 2. 多端界面模块清单

### 2.1 Windows 10 x64 PySide6 桌面端 10 标签页 (`desktop/main_app.py` & `desktop/ops_dashboard_widgets.py`)

| Tab | 标题 | Widget 类 | 核心能力 |
| :---: | :--- | :--- | :--- |
| 1 | 红外测温 Top-5 热点 | `IrHotspotTop5Widget` | 实时展示 Top-5 测温热点、超温高亮告警、采样录入、动态阈值调整与模板切换 |
| 2 | 摄像头台账管理 | `CameraLedgerWidget` | 台账增删改查、自定义字段（备注置尾）、Excel/CSV 模板导出、批量导入预检/提交、修订历史回滚与标签管理 |
| 3 | 运维知识库 | `KnowledgeBaseWidget` | 排障知识库 CRUD、FTS5 多关键词加权检索与命中片段高亮 |
| 4 | 抓图故障诊断 | `CaptureDiagnosticsWidget` | 红外相机抓图失败自动诊断（ISAPI / RTSP-FFmpeg / 仿真驱动）、熔断器状态与支持包导出 |
| 5 | 实时告警与多节点联邦 | `FederationMonitorWidget` | SSE 实时告警流、多节点局域网联邦注册/扇出汇总、健康权重评分与主备故障转移 |
| 6 | 定时巡检与告警工单 | `PatrolAndTicketWidget` | 巡检调度热配置、巡检日报（MD/HTML）、Alertmanager 工单确认/解决/静默与 Runbook 一键排障 |
| 7 | 外发通道与自动热备 | `NotifierAndBackupWidget` | 企微/钉钉/飞书 Webhook 通道配置、重试队列、滚动热备调度、分卷备份与断点续传 |
| 8 | 交接班与联邦同步 | `ShiftHandoverWidget` | 多值班员交接班日志、未闭环事项自动继承、加密摆渡包差异预览与策略合并回执 |
| 9 | 合规与字段规则 | `ComplianceAndRulesWidget` | 自定义扩展字段校验规则（required/regex/enum）增删改、跨表质量审计与一键预检/回填默认值 |
| 10 | 值班排班与固件基线 | `OncallAndFirmwareWidget` | 值班排班表（含跨零点夜班）、当班路由预览、固件/配置漂移一键建单、转计划检修窗口与整改计划导出 |

### 2.2 HarmonyOS Next ArkTS/ArkUI 客户端 (`harmonyos/entry/src/main/ets/`)

| 文件路径 | 字节数 | 职责说明 |
| :--- | ---: | :--- |
| `harmonyos/entry/src/main/ets/pages/MainTabsPage.ets` | 5885 | 统一四标签主导航框架：整合升级预检状态、台账质量分、联邦趋势、当班值守与固件合规率状态条 |
| `harmonyos/entry/src/main/ets/pages/CamLedgerDashboardPage.ets` | 8547 | CamLedger Pro 台账与红外热点巡检主界面：支持多主机切换与离线缓存快照降级 |
| `harmonyos/entry/src/main/ets/pages/NetOpsDeskDiagnosticsPage.ets` | 8069 | NetOps Desk 治理与诊断台：本地库校验、质量体检分、联邦主备首选节点、审计日志与诊断缓存 |
| `harmonyos/entry/src/main/ets/pages/PatrolReportTicketPage.ets` | 6282 | 定时巡检日报阅读与 Alertmanager 告警工单确认/处置页 |
| `harmonyos/entry/src/main/ets/pages/MaintenanceCalendarPage.ets` | 4552 | 计划检修维护窗口日历、知识库多关键词加权检索与「固件转检修」一键触发按钮 |
| `harmonyos/entry/src/main/ets/pages/McpAssistantPage.ets` | 6789 | MCP 运维排障助手页：直连 Streamable HTTP MCP Resources & Prompts 与只读工具调用 |
| `harmonyos/entry/src/main/ets/network/OpsGovernanceClient.ets` | 19290 | 统一局域网治理 REST + MCP 封装客户端（覆盖台账、热点、巡检、工单、联邦、合规、值班、固件、归档、标签、SLA、200 端点签收等接口） |
| `harmonyos/entry/src/main/ets/network/OpsAlertStreamClient.ets` | 3758 | SSE 实时告警流订阅客户端与断线重连封装 |
| `harmonyos/entry/src/main/ets/storage/OpsHostStore.ets` | 4772 | 基于 `@kit.ArkData` 的局域网多主机配置持久化与离线诊断快照存储 |

## 3. 全仓代码模块索引（74 个核心后端模块 + 桌面 + 脚本 + 打包 + 40 套测试）

### 3.1 根目录核心 Python 模块（74 个）

| 模块文件 | 大小(B) | 模块定位与阶段来源 |
| :--- | ---: | :--- |
| `admin_auth.py` | 16158 | P212 + P271 + P276 + P281: RBAC 三级角色认证、SQLite 用户/审计双持久化、防爆破锁定与 CSV 导出 |
| `alert_escalation_policy.py` | 6536 | P362: 告警工单 SLA 超时自动升级策略引擎（按 severity 配置超时分钟数 + 幂等防重复升级） |
| `alert_ticket_service.py` | 8606 | P257: Alertmanager Webhook 双向闭环接收、告警静默窗口与工单确认/解决状态机 |
| `alertmanager_rules_v4.py` | 3522 | P367: Prometheus / Alertmanager v4 全景告警规则 YAML 生成器 |
| `backup_scheduler.py` | 6724 | P287: 定时自动脱敏热备调度器（后台周期生成 SHA-256 校验热备 ZIP + 滚动保留最近 N 份） |
| `backup_service.py` | 6706 | P216: SQLite 元信息探针与脱敏只读备份包导出服务 (ADM-03 / ADM-04) |
| `cabinet_sla_report.py` | 5516 | P402: 汇集屏柜维度 SLA 可用率与工单 MTTR 统计报表引擎 |
| `camera_lifecycle_timeline.py` | 5610 | P372: 摄像头台账与告警工单关联图谱及全生命周期时间线服务 |
| `camera_probe_service.py` | 4365 | P307: 摄像头台账批量并发测活与在线状态自动回写服务 |
| `camera_tag_service.py` | 8163 | P392: 摄像头台账批量标签（Tags）管理与按标签筛选/批量测活/CSV 导出服务 |
| `chunked_backup_service.py` | 3735 | P312: 离线备份包分卷导出与无损重组 SHA-256 校验服务 |
| `chunked_resume_service.py` | 3592 | P328: 离线备份分卷增量校验清单与断点续传辅助服务 |
| `chunked_state_store.py` | 1592 | P343: 离线备份分卷校验与断点续传状态持久化服务 |
| `concurrency_stress.py` | 4788 | P228: SQLite WAL 混合读写并发压测与 MCP 并发稳定性基准工具 |
| `crud_domain_service.py` | 11999 | P221 + P222: 台账 CRUD、知识库 CRUD 与红外采样/动态阈值领域服务 |
| `escalation_scheduler.py` | 3638 | P366: 告警工单 SLA 超时升级后台周期扫描调度器 |
| `failover_history_service.py` | 3507 | P337: 联邦主备故障转移历史记录与冷却防抖状态机 |
| `federation_diff_report.py` | 2132 | P352: 联邦同步快照差异对比 Markdown 简报生成器 |
| `federation_diff_service.py` | 3502 | P347: 联邦同步快照差异对比服务（相邻两次快照的节点变化与告警漂移） |
| `federation_failover_service.py` | 2593 | P331: 多节点联邦健康权重评分与自动故障转移路由服务 |
| `federation_merge_service.py` | 5139 | P322: 离线同步包冲突解决策略与增量合并回执生成器 |
| `federation_sync_scheduler.py` | 7105 | P311: 局域网多节点联邦后台周期同步调度器（定时扇出聚合 + 降级事件联动 + 快照留存） |
| `federation_trend_service.py` | 2264 | P342: 联邦节点健康历史快照趋势分析服务 |
| `field_rules_remediation.py` | 3228 | P351: 台账自定义扩展字段违规一键批量补默认值与修复服务 |
| `firmware_audit_service.py` | 5496 | P377: 摄像头固件版本与配置基线巡检记录、偏差审计与 CSV 导出服务 |
| `firmware_maintenance_bridge.py` | 2853 | P386: 摄像头固件升级计划一键转计划检修窗口与自动告警静默联动服务 |
| `firmware_remediation_service.py` | 5299 | P382: 摄像头固件与配置基线偏差一键生成告警工单与分组升级整改计划 |
| `governance_catalog.py` | 41407 | P206: 200 端点治理 API 契约注册中心、一致性校验与 OpenAPI 3.1.0 导出器 |
| `grafana_dashboard_v4.py` | 4960 | P361: Grafana v4 全景运维仪表盘 JSON 生成器（适配 Prometheus 指标与 Alertmanager 告警工单） |
| `ir_camera_adapter.py` | 12760 | P249: 工业红外相机抓图与测温适配器（Hikvision ISAPI / RTSP-FFmpeg / 仿真驱动 + 熔断保护） |
| `ir_capture_diagnostics.py` | 6052 | P217: 红外相机抓图失败自动诊断引擎 (IR-09) |
| `ir_observability.py` | 14371 | P207 + P262: 红外测温与全链路可观测性套件（Prometheus /metrics + Alertmanager 5 规则 + Grafana v3 6 面板 JSON） |
| `ir_trend_analyzer.py` | 6052 | P296: 红外测温温升趋势异常检测引擎与双次巡检差异对比分析 |
| `kb_fts_search.py` | 4329 | P301: 运维知识库全文检索与相关性排序引擎（SQLite FTS5 + 优雅降级加权匹配 + 命中片段高亮） |
| `ledger_field_rules.py` | 5218 | P346: 台账自定义扩展字段校验规则配置与批量合规校验服务 |
| `ledger_history_service.py` | 4372 | P321: 摄像头台账变更历史快照与一键回滚服务 |
| `ledger_import_service.py` | 9649 | P211: 摄像头台账模板导出、自定义字段治理（备注置尾）与批量导入预校验/事务提交引擎 |
| `ledger_qa_remediation.py` | 3222 | P336: 台账质量问题自动修复建议与 UTF-8 BOM 修复清单 CSV 导出 |
| `ledger_quality_audit.py` | 3931 | P332: 摄像头台账与红外热点跨表数据质量审计引擎 |
| `maintenance_window.py` | 3886 | P302: 计划检修维护窗口日历与自动告警静默联动服务 |
| `mcp_http_server.py` | 209267 | P202–P225: 全量 45 端点局域网治理、红外可观测性、台账/知识库 CRUD 与 Streamable HTTP MCP 服务 |
| `mcp_resources_prompts.py` | 8743 | P277: MCP Resources & Prompts 协议扩展模块（5 个只读运维资源 URI + 3 个标准化排障 Prompt 模板） |
| `milestone_signoff.py` | 5949 | P357: 150 端点整阶段里程碑摘要与全景合规快照服务 |
| `multi_node_aggregator.py` | 6330 | P251: 局域网多节点运维工作台联邦巡检聚合器（强局域网防 SSRF + 并发扇出汇总） |
| `observability_stack_bundle.py` | 4760 | P371: 全量可观测性部署包一键导出器（Prometheus + Alertmanager + Grafana v4 + Docker Compose） |
| `oncall_alert_router.py` | 3927 | P381: 值班排班动态外发告警路由引擎（按生效班次筛选外发通道并附带 @值班人 提醒） |
| `oncall_roster_service.py` | 3450 | P376: 值班排班表管理与按班次自动路由外发通道解析服务 |
| `ops_digest_bundle.py` | 3019 | P318: 全量运维合集报告生成器（Markdown 汇总巡检、屏柜、交接班、健康体检与温升趋势） |
| `ops_report_archive.py` | 3390 | P391: 巡检报告与运维合集报告归档、SHA-256 校验与历史关键词检索服务 |
| `outbound_notifier.py` | 13223 | P286: 企业微信 / 钉钉 / 飞书 / 通用局域网告警外发 Webhook 通道（模板渲染 + 限流防风暴 + 重试队列） |
| `patrol_scheduler.py` | 15160 | P256: 定时巡检调度器与自动化巡检日报生成器（Markdown / HTML + SQLite 历史落库） |
| `periodic_ops_report.py` | 5434 | P407: 全站运维周报/月报聚合报表生成与自动归档引擎 |
| `qa_batch_apply_service.py` | 3310 | P341: 台账质量孤立测温源补录草稿一键批量入库服务 |
| `realtime_alert_hub.py` | 7556 | P250 + P291: 实时告警 SSE 广播中心 + 非阻塞异步企业 IM 外发桥接器 |
| `report_archive_scheduler.py` | 5662 | P396: 运维报告周期自动归档与滚动清理调度器 |
| `reporting_export_service.py` | 7978 | P292: 台账与红外测温 Excel/CSV 批量导出及按汇集屏柜联合统计报表引擎 |
| `retention_policy.py` | 5360 | P261: 红外抓图快照与巡检日报双维度滚动清理引擎（按留存天数 + 容量配额 + 干跑预检） |
| `runbook_auto_trigger.py` | 5958 | P401: 告警工单自动触发排障 Runbook 联动引擎（规则管理 + 幂等扫描执行） |
| `runbook_engine.py` | 9920 | P266: 运维排障 Runbook 自动化工作流引擎（告警/点位触发 -> 自动诊断与抓图复核 -> 处置单草稿落库） |
| `scheduler_orchestrator.py` | 5592 | P406: 五大后台守护调度器批量编排与预设运行模式切换引擎 |
| `schema_migrator.py` | 26736 | P236: 多版本 SQLite Schema 幂等无损迁移引擎（支持从旧版 v4.2 台账库原地升迁至 v2.5.0 GA） |
| `security_audit_suite.py` | 6097 | P241: 自动化安全渗透与防线边界验证引擎 |
| `security_headers.py` | 4067 | P201: 安全加固响应头、局域网白名单与请求防线中间件（纯标准库，适配 Windows 打包） |
| `shift_handover.py` | 4033 | P306: 多值班员交接班日志与未闭环事项自动继承服务 |
| `smoke_gatekeeper.py` | 134224 | P204–P410: Windows 运维工作台 / CI 打包前自动化冒烟测试门禁（154 项 v5.7.0 200端点整百里程碑全量校验） |
| `support_bundle.py` | 7906 | P273: 离线运维全站健康体检评分与一键诊断支持包 (Support Bundle ZIP) 生成与验签 |
| `sync_bundle_service.py` | 9297 | P267: 离线跨机房台账与运维数据双向认证加密摆渡同步服务（纯标准库，零第三方加密库依赖） |
| `sync_diff_service.py` | 4448 | P316: 离线同步包差异预览引擎（对比台账新增/更新/冲突、知识库变更与阈值漂移） |
| `sync_preview_session.py` | 3532 | P326: 离线同步差异预览会话持久化与校验合并服务 |
| `thermal_cabinet_overrides.py` | 2460 | P327: 红外测温阈值按汇集屏柜差异化覆写与回退服务 |
| `thermal_profiles.py` | 3820 | P317: 红外测温多阈值模板库（按季节/负荷切换）与基线一键应用服务 |
| `tls_manager.py` | 4918 | P272: 局域网 TLS 自签名证书生成、指纹查验与 HTTPS 服务端安全上下文管理器 |
| `upgrade_preflight.py` | 5177 | P297: 系统运行态配置查验与离线版本升级预检引擎 |
| `web_dashboard.py` | 26624 | P268 + P278 + P288: 局域网零安装轻量只读 Web 运维大盘 v3.3.0（新增巡检日报阅读与审计日志摘要抽屉） |

### 3.2 桌面端、运维脚本、打包与 CI 配置文件

| 路径 | 大小(B) | 说明 |
| :--- | ---: | :--- |
| `desktop/main_app.py` | 12181 | 桌面主入口：支持 GUI 启动、`--headless` 后台守护、系统托盘、`--host`/`--port`/`--db`/`--tls` 参数 |
| `desktop/ops_dashboard_widgets.py` | 105194 | `OpsWorkbenchController` 全套 HTTP 客户端方法 + 10 个 PySide6 标签页 Widget + 登录/导入/弹窗 |
| `desktop/app_config.py` | 2740 | 原子 JSON 配置文件持久化（默认 `ops_workbench_config.json`，含 UI 偏好与自定义台账字段） |
| `desktop/win_autostart.py` | 4208 | Windows 免 UAC 当前用户开机自启（`HKCU\Software\Microsoft\Windows\CurrentVersion\Run`） |
| `scripts/run_all_tests_offline.py` | 1335 | 零第三方依赖离线全量验收器：实跑 558 组参数化矩阵 + 154 项冒烟门禁 = 712 项实时校验 |
| `scripts/verify_headless_launch.py` | 3319 | 独立子进程启动 `desktop/main_app.py --headless`，校验 `/api/v1/readyz`、`/api/v1/version` 与 SQLite 落盘 |
| `scripts/verify_windows_exe.ps1` | 4139 | Windows 打包产物 `.exe` 真机拉起与探针验收 PowerShell 脚本 |
| `scripts/manage_windows_service.ps1` | 4227 | Windows 10 后台服务管理脚本（支持 TaskScheduler / NSSM 注册、启停与卸载） |
| `scripts/generate_perf_baseline.py` | 7061 | SQLite WAL 12 并发 96 混合读写压测与性能 SLA 基线报告生成器 |
| `scripts/generate_release_manifest.py` | 3093 | 全仓工程文件 SHA-256 签收清单生成器（输出 `release_manifest.json` 与 `SHA256SUMS.txt`） |
| `packaging/momontum_office.spec` | 3099 | PyInstaller 单文件 Windows `.exe` 打包规范（含全部业务模块 `hiddenimports`） |
| `packaging/momontum_office_setup.iss` | 1873 | Inno Setup 6 Windows 安装向导脚本（`v5.7.0`） |
| `.github/workflows/build-windows-exe.yml` | 4051 | GitHub Actions 自动化 CI/CD：回归测试 + 154 项门禁 + 性能基线 + Windows `.exe` 构建与产物上传 |
| `pyproject.toml` | 586 | Python 项目元数据与依赖声明（`version = "5.7.0"`） |

## 4. SQLite WAL 数据库设计与全部 26 步迁移（33 张表）

### 4.1 迁移历史 (`schema_migrator.py`)

| 版本号 | 迁移标识 | 迁移函数 |
| :---: | :--- | :--- |
| #1 | `001_core_tables_v4_2_compat` | `_m001_core_tables` |
| #2 | `002_camera_custom_attrs_json` | `_m002_custom_attrs_column` |
| #3 | `003_soft_delete_and_kb_archive` | `_m003_soft_delete_and_archive` |
| #4 | `004_ir_thresholds_sync` | `_m004_ir_thresholds_table` |
| #5 | `005_query_performance_indexes` | `_m005_indexes_for_wal_perf` |
| #6 | `006_federation_nodes_v2_6` | `_m006_federation_nodes_table` |
| #7 | `007_patrol_runs_and_alert_tickets_v2_7` | `_m007_patrol_and_alert_tickets_v2_7` |
| #8 | `008_runbook_executions_v2_9` | `_m008_runbook_executions_v2_9` |
| #9 | `009_rbac_users_persistence_v3_1` | `_m009_rbac_users_persistence_v3_1` |
| #10 | `010_persistent_audit_logs_v3_2` | `_m010_persistent_audit_logs_v3_2` |
| #11 | `011_outbound_notifications_v3_3` | `_m011_outbound_notifications_v3_3` |
| #12 | `012_maintenance_windows_v3_6` | `_m012_maintenance_windows_v3_6` |
| #13 | `013_shift_handovers_v3_7` | `_m013_shift_handovers_v3_7` |
| #14 | `014_federation_snapshots_v3_8` | `_m014_federation_snapshots_v3_8` |
| #15 | `015_thermal_profiles_v3_9` | `_m015_thermal_profiles_v3_9` |
| #16 | `016_ledger_revisions_v4_0` | `_m016_ledger_revisions_v4_0` |
| #17 | `017_sync_preview_and_cabinet_overrides_v4_1` | `_m017_sync_preview_and_cabinet_overrides_v4_1` |
| #18 | `018_failover_events_v4_3` | `_m018_failover_events_v4_3` |
| #19 | `019_chunk_resume_states_v4_4` | `_m019_chunk_resume_states_v4_4` |
| #20 | `020_ledger_field_rules_v4_5` | `_m020_ledger_field_rules_v4_5` |
| #21 | `021_alert_escalation_v4_8` | `_m021_alert_escalation_v4_8` |
| #22 | `022_oncall_and_firmware_v5_1` | `_m022_oncall_and_firmware_v5_1` |
| #23 | `023_report_archives_and_camera_tags_v5_4` | `_m023_report_archives_and_camera_tags_v5_4` |
| #24 | `024_runbook_auto_triggers_v5_6` | `_m024_runbook_auto_triggers_v5_6` |
| #25 | `025_camera_pagination_indexes` | `_m025_camera_pagination_indexes` |
| #26 | `026_ir_monitoring_indexes` | `_m026_ir_monitoring_indexes` |

### 4.2 全量数据表 DDL（33 张表，运行期实时导出的权威结构）

#### `alert_escalation_logs`
```sql
CREATE TABLE alert_escalation_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ticket_id INTEGER NOT NULL,
            alertname TEXT NOT NULL,
            severity TEXT NOT NULL,
            age_minutes REAL NOT NULL DEFAULT 0.0,
            timeout_minutes REAL NOT NULL DEFAULT 30.0,
            target_channel TEXT NOT NULL,
            actor TEXT NOT NULL DEFAULT 'escalation_engine',
            escalated_at TEXT NOT NULL
        );
```

#### `alert_escalation_rules`
```sql
CREATE TABLE alert_escalation_rules (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            severity TEXT NOT NULL UNIQUE,
            timeout_minutes REAL NOT NULL DEFAULT 30.0,
            target_channel TEXT NOT NULL DEFAULT 'oncall-lead',
            notify_level TEXT NOT NULL DEFAULT 'critical',
            enabled INTEGER NOT NULL DEFAULT 1,
            updated_by TEXT NOT NULL DEFAULT 'system',
            updated_at TEXT NOT NULL
        );
```

#### `alert_silences`
```sql
CREATE TABLE alert_silences (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            alertname TEXT NOT NULL DEFAULT '',
            cabinet TEXT NOT NULL DEFAULT '',
            reason TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL DEFAULT 'admin',
            created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            expires_epoch REAL NOT NULL
        );
```

#### `alert_tickets`
```sql
CREATE TABLE alert_tickets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            fingerprint TEXT NOT NULL UNIQUE,
            alertname TEXT NOT NULL,
            severity TEXT NOT NULL DEFAULT 'warning',
            cabinet TEXT NOT NULL DEFAULT '',
            camera_name TEXT NOT NULL DEFAULT '',
            summary TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'firing',
            labels_json TEXT NOT NULL DEFAULT '{}',
            silence_id INTEGER DEFAULT NULL,
            acked_by TEXT DEFAULT NULL,
            ack_note TEXT DEFAULT '',
            acked_at TEXT DEFAULT NULL,
            resolved_at TEXT DEFAULT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
```

#### `audit_logs`
```sql
CREATE TABLE audit_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts REAL NOT NULL,
            actor TEXT NOT NULL,
            action TEXT NOT NULL,
            target TEXT NOT NULL,
            outcome TEXT NOT NULL,
            detail TEXT NOT NULL DEFAULT ''
        );
```

#### `camera_firmware_records`
```sql
CREATE TABLE camera_firmware_records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            camera_id INTEGER NOT NULL UNIQUE,
            firmware_version TEXT NOT NULL,
            target_version TEXT NOT NULL DEFAULT '',
            config_sha256 TEXT NOT NULL DEFAULT '',
            baseline_sha256 TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'compliant',
            checked_by TEXT NOT NULL DEFAULT 'operator',
            checked_at TEXT NOT NULL
        );
```

#### `camera_ledger`
```sql
CREATE TABLE camera_ledger (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            cabinet TEXT NOT NULL,
            channel_no TEXT NOT NULL,
            camera_name TEXT NOT NULL,
            ip_address TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'online',
            remark TEXT DEFAULT ''
        , custom_attrs_json TEXT DEFAULT '{}', deleted_at TEXT DEFAULT NULL);
```

#### `camera_tags`
```sql
CREATE TABLE camera_tags (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            camera_id INTEGER NOT NULL,
            tag TEXT NOT NULL,
            created_by TEXT NOT NULL DEFAULT 'operator',
            created_at TEXT NOT NULL,
            UNIQUE(camera_id, tag)
        );
```

#### `chunk_resume_states`
```sql
CREATE TABLE chunk_resume_states (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_sha256 TEXT NOT NULL,
            part_count INTEGER NOT NULL DEFAULT 0,
            missing_count INTEGER NOT NULL DEFAULT 0,
            corrupt_count INTEGER NOT NULL DEFAULT 0,
            patched_count INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'verified',
            actor TEXT NOT NULL DEFAULT 'admin',
            updated_at TEXT NOT NULL
        );
```

#### `failover_events`
```sql
CREATE TABLE failover_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            from_node TEXT NOT NULL DEFAULT '',
            to_node TEXT NOT NULL,
            reason TEXT NOT NULL,
            actor TEXT NOT NULL DEFAULT 'system',
            primary_weight REAL NOT NULL DEFAULT 0.0,
            plan_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL
        );
```

#### `federation_nodes`
```sql
CREATE TABLE federation_nodes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            node_name TEXT NOT NULL UNIQUE,
            base_url TEXT NOT NULL,
            region TEXT NOT NULL DEFAULT 'default',
            enabled INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL
        );
```

#### `federation_snapshots`
```sql
CREATE TABLE federation_snapshots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            trigger TEXT NOT NULL DEFAULT 'scheduled',
            total_nodes INTEGER NOT NULL DEFAULT 0,
            healthy_nodes INTEGER NOT NULL DEFAULT 0,
            degraded_nodes INTEGER NOT NULL DEFAULT 0,
            total_cameras INTEGER NOT NULL DEFAULT 0,
            total_offline_cameras INTEGER NOT NULL DEFAULT 0,
            total_ir_alerts INTEGER NOT NULL DEFAULT 0,
            elapsed_ms REAL NOT NULL DEFAULT 0,
            summary_json TEXT NOT NULL DEFAULT '{}',
            synced_at TEXT NOT NULL
        );
```

#### `ir_hotspots`
```sql
CREATE TABLE ir_hotspots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            camera_name TEXT NOT NULL,
            cabinet TEXT NOT NULL,
            max_temp_c REAL NOT NULL,
            threshold_c REAL NOT NULL DEFAULT 75.0,
            sampled_at TEXT NOT NULL
        );
```

#### `ir_thresholds`
```sql
CREATE TABLE ir_thresholds (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            cabinet TEXT NOT NULL,
            camera_name TEXT NOT NULL UNIQUE,
            threshold_c REAL NOT NULL DEFAULT 75.0,
            updated_at TEXT NOT NULL
        );
```

#### `kb_articles`
```sql
CREATE TABLE kb_articles (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            symptom TEXT NOT NULL,
            solution TEXT NOT NULL,
            category TEXT NOT NULL DEFAULT 'camera'
        , archived_at TEXT DEFAULT NULL);
```

#### `ledger_field_rules`
```sql
CREATE TABLE ledger_field_rules (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            field_name TEXT NOT NULL UNIQUE,
            rule_type TEXT NOT NULL,
            pattern_or_values TEXT NOT NULL DEFAULT '',
            severity TEXT NOT NULL DEFAULT 'warning',
            enabled INTEGER NOT NULL DEFAULT 1,
            updated_by TEXT NOT NULL DEFAULT 'admin',
            updated_at TEXT NOT NULL
        );
```

#### `ledger_revisions`
```sql
CREATE TABLE ledger_revisions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            camera_id INTEGER NOT NULL,
            op TEXT NOT NULL,
            actor TEXT NOT NULL DEFAULT 'admin',
            snapshot_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL
        );
```

#### `maintenance_windows`
```sql
CREATE TABLE maintenance_windows (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            cabinet TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            start_at TEXT NOT NULL,
            end_at TEXT NOT NULL,
            duration_minutes INTEGER NOT NULL DEFAULT 60,
            auto_silence INTEGER NOT NULL DEFAULT 1,
            silence_id INTEGER DEFAULT NULL,
            note TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL DEFAULT 'operator',
            completed_by TEXT DEFAULT NULL,
            completed_at TEXT DEFAULT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
```

#### `notification_channels`
```sql
CREATE TABLE notification_channels (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            channel_type TEXT NOT NULL DEFAULT 'generic',
            webhook_url TEXT NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 1,
            rate_limit_per_min INTEGER NOT NULL DEFAULT 10,
            min_severity TEXT NOT NULL DEFAULT 'warning',
            created_at TEXT NOT NULL
        );
```

#### `notification_outbox`
```sql
CREATE TABLE notification_outbox (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            channel_id INTEGER NOT NULL,
            channel_name TEXT NOT NULL,
            status TEXT NOT NULL,
            attempts INTEGER NOT NULL DEFAULT 0,
            payload_json TEXT NOT NULL DEFAULT '{}',
            last_error TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
```

#### `oncall_shifts`
```sql
CREATE TABLE oncall_shifts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            shift_name TEXT NOT NULL UNIQUE,
            oncall_actor TEXT NOT NULL,
            channel_name TEXT NOT NULL DEFAULT '',
            start_hour INTEGER NOT NULL DEFAULT 8,
            end_hour INTEGER NOT NULL DEFAULT 20,
            enabled INTEGER NOT NULL DEFAULT 1,
            note TEXT NOT NULL DEFAULT '',
            updated_by TEXT NOT NULL DEFAULT 'system',
            updated_at TEXT NOT NULL
        );
```

#### `ops_report_archives`
```sql
CREATE TABLE ops_report_archives (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            report_type TEXT NOT NULL,
            title TEXT NOT NULL,
            period_label TEXT NOT NULL DEFAULT '',
            content_md TEXT NOT NULL,
            size_bytes INTEGER NOT NULL DEFAULT 0,
            sha256 TEXT NOT NULL,
            archived_by TEXT NOT NULL DEFAULT 'operator',
            archived_at TEXT NOT NULL
        );
```

#### `patrol_runs`
```sql
CREATE TABLE patrol_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            trigger TEXT NOT NULL,
            status TEXT NOT NULL,
            total_cameras INTEGER NOT NULL DEFAULT 0,
            online_cameras INTEGER NOT NULL DEFAULT 0,
            capture_ok INTEGER NOT NULL DEFAULT 0,
            capture_failed INTEGER NOT NULL DEFAULT 0,
            ir_alert_count INTEGER NOT NULL DEFAULT 0,
            open_tickets INTEGER NOT NULL DEFAULT 0,
            elapsed_ms REAL NOT NULL DEFAULT 0,
            summary_json TEXT NOT NULL DEFAULT '{}',
            report_md TEXT NOT NULL DEFAULT '',
            report_html TEXT NOT NULL DEFAULT '',
            finished_at TEXT NOT NULL
        );
```

#### `rbac_users`
```sql
CREATE TABLE rbac_users (
            username TEXT PRIMARY KEY,
            salt_hex TEXT NOT NULL,
            dk_hex TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'viewer',
            updated_at TEXT NOT NULL
        );
```

#### `runbook_auto_executions`
```sql
CREATE TABLE runbook_auto_executions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            rule_id INTEGER NOT NULL,
            ticket_id INTEGER NOT NULL,
            execution_id INTEGER NOT NULL,
            triggered_by TEXT NOT NULL DEFAULT 'operator',
            triggered_at TEXT NOT NULL,
            UNIQUE(rule_id, ticket_id)
        );
```

#### `runbook_auto_triggers`
```sql
CREATE TABLE runbook_auto_triggers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            rule_name TEXT NOT NULL UNIQUE,
            alertname_pattern TEXT NOT NULL,
            severity TEXT NOT NULL DEFAULT 'any',
            run_capture_verify INTEGER NOT NULL DEFAULT 1,
            enabled INTEGER NOT NULL DEFAULT 1,
            updated_by TEXT NOT NULL DEFAULT 'system',
            updated_at TEXT NOT NULL
        );
```

#### `runbook_executions`
```sql
CREATE TABLE runbook_executions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            trigger_type TEXT NOT NULL,
            target_ref TEXT NOT NULL,
            actor TEXT NOT NULL DEFAULT 'admin',
            verdict TEXT NOT NULL,
            elapsed_ms REAL NOT NULL DEFAULT 0,
            steps_json TEXT NOT NULL DEFAULT '[]',
            matched_kb_json TEXT NOT NULL DEFAULT '[]',
            draft_md TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
```

#### `schema_migrations`
```sql
CREATE TABLE schema_migrations (
            version INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            applied_at TEXT NOT NULL
        );
```

#### `shift_handovers`
```sql
CREATE TABLE shift_handovers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            shift_name TEXT NOT NULL,
            outgoing_actor TEXT NOT NULL,
            incoming_actor TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending_ack',
            summary_note TEXT NOT NULL DEFAULT '',
            carried_tickets_count INTEGER NOT NULL DEFAULT 0,
            carried_windows_count INTEGER NOT NULL DEFAULT 0,
            carried_alerts_count INTEGER NOT NULL DEFAULT 0,
            snapshot_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL,
            acknowledged_by TEXT DEFAULT NULL,
            acknowledged_at TEXT DEFAULT NULL
        );
```

#### `sync_preview_sessions`
```sql
CREATE TABLE sync_preview_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            envelope_sha256 TEXT NOT NULL,
            source_node TEXT NOT NULL DEFAULT '',
            has_conflicts INTEGER NOT NULL DEFAULT 0,
            inserts_count INTEGER NOT NULL DEFAULT 0,
            updates_count INTEGER NOT NULL DEFAULT 0,
            conflicts_count INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'pending',
            diff_json TEXT NOT NULL DEFAULT '{}',
            created_by TEXT NOT NULL DEFAULT 'admin',
            created_at TEXT NOT NULL,
            applied_at TEXT DEFAULT NULL,
            receipt_sha256 TEXT DEFAULT NULL
        );
```

#### `thermal_cabinet_overrides`
```sql
CREATE TABLE thermal_cabinet_overrides (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            cabinet TEXT NOT NULL UNIQUE,
            threshold_c REAL NOT NULL,
            reason TEXT NOT NULL DEFAULT '',
            updated_by TEXT NOT NULL DEFAULT 'admin',
            updated_at TEXT NOT NULL
        );
```

#### `thermal_profile_state`
```sql
CREATE TABLE thermal_profile_state (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            profile_key TEXT NOT NULL,
            applied_threshold_c REAL NOT NULL,
            applied_by TEXT NOT NULL,
            applied_at TEXT NOT NULL,
            updated_cameras INTEGER NOT NULL DEFAULT 0
        );
```

#### `thermal_profiles`
```sql
CREATE TABLE thermal_profiles (
            profile_key TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            default_threshold_c REAL NOT NULL DEFAULT 75.0,
            critical_delta_c REAL NOT NULL DEFAULT 10.0,
            description TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL
        );
```

## 5. 全部 200 个 REST API 端点契约总表 (`governance_catalog.py`)

> 机器可读的完整 OpenAPI 3.1.0 规范已同步导出至 `docs/openapi_v5_7_0.json`。

| 序号 | ID | Method | Path | Domain | ReadOnly | Auth | Phase | Summary |
| ---: | :--- | :---: | :--- | :--- | :---: | :--- | :---: | :--- |
| 1 | `PRB-01` | `GET` | `/api/v1/healthz` | `probe` | Yes | `lan_only` | `P200` | 进程存活探针 |
| 2 | `PRB-02` | `GET` | `/api/v1/readyz` | `probe` | Yes | `lan_only` | `P200` | SQLite 与 MCP 就绪探针 |
| 3 | `PRB-03` | `GET` | `/api/v1/livez` | `probe` | Yes | `lan_only` | `P206` | 事件循环与工作线程活性检查 |
| 4 | `PRB-04` | `GET` | `/api/v1/version` | `probe` | Yes | `lan_only` | `P206` | 构建版本与里程碑元信息 |
| 5 | `PRB-05` | `GET` | `/metrics` | `observability` | Yes | `lan_only` | `P207` | Prometheus 指标暴露端点 |
| 6 | `GOV-01` | `GET` | `/api/v1/governance/routes` | `governance` | Yes | `lan_only` | `P203` | 查询全量 200 端点治理目录 |
| 7 | `GOV-02` | `GET` | `/api/v1/governance/openapi.json` | `governance` | Yes | `lan_only` | `P206` | 导出 OpenAPI 3.1.0 规范 |
| 8 | `GOV-03` | `GET` | `/api/v1/governance/policy` | `governance` | Yes | `lan_only` | `P206` | 查看当前安全策略与只读开关 |
| 9 | `GOV-04` | `GET` | `/api/v1/governance/audit-logs` | `governance` | Yes | `lan_only` | `P206` | 分页查询审计日志 |
| 10 | `GOV-05` | `GET` | `/api/v1/governance/smoke-status` | `governance` | Yes | `lan_only` | `P206` | 获取最近一次冒烟门禁结果 |
| 11 | `GOV-06` | `POST` | `/api/v1/governance/smoke-run` | `governance` | No | `bearer_admin` | `P206` | 手动触发内部冒烟巡检 |
| 12 | `GOV-07` | `GET` | `/api/v1/governance/summary` | `governance` | Yes | `lan_only` | `P206` | 治理大盘汇总指标 |
| 13 | `CAM-01` | `GET` | `/api/v1/cameras` | `ledger` | Yes | `lan_only` | `P203` | 按汇集屏柜/状态查询摄像头台账 |
| 14 | `CAM-02` | `GET` | `/api/v1/cameras/{id}` | `ledger` | Yes | `lan_only` | `P206` | 查询单个摄像头详情 |
| 15 | `CAM-03` | `POST` | `/api/v1/cameras` | `ledger` | No | `bearer_admin` | `P206` | 新增摄像头台账记录 |
| 16 | `CAM-04` | `PUT` | `/api/v1/cameras/{id}` | `ledger` | No | `bearer_admin` | `P206` | 更新摄像头台账与备注 |
| 17 | `CAM-05` | `DELETE` | `/api/v1/cameras/{id}` | `ledger` | No | `bearer_admin` | `P206` | 软删除摄像头记录 |
| 18 | `CAM-06` | `GET` | `/api/v1/cameras/cabinets` | `ledger` | Yes | `lan_only` | `P206` | 按汇集屏柜分组统计摄像头数量 |
| 19 | `CAM-07` | `GET` | `/api/v1/cameras/offline` | `ledger` | Yes | `lan_only` | `P206` | 快捷获取离线摄像头清单 |
| 20 | `CAM-08` | `GET` | `/api/v1/cameras/export/template` | `ledger` | Yes | `lan_only` | `P206` | 下载台账标准 Excel/CSV 导入模板 |
| 21 | `CAM-09` | `POST` | `/api/v1/cameras/import/preview` | `ledger` | No | `bearer_admin` | `P206` | 台账批量导入前预校验 |
| 22 | `CAM-10` | `POST` | `/api/v1/cameras/import/commit` | `ledger` | No | `bearer_admin` | `P206` | 提交台账批量导入事务 |
| 23 | `IR-01` | `GET` | `/api/v1/ir/hotspots` | `telemetry` | Yes | `lan_only` | `P203` | 获取红外测温 Top-N 热点 |
| 24 | `IR-02` | `GET` | `/api/v1/ir/hotspots/alerts` | `telemetry` | Yes | `lan_only` | `P207` | 获取越限红外告警列表 |
| 25 | `IR-03` | `GET` | `/api/v1/ir/cameras/{id}/history` | `telemetry` | Yes | `lan_only` | `P207` | 查询指定通道红外温度曲线 |
| 26 | `IR-04` | `POST` | `/api/v1/ir/samples` | `telemetry` | No | `bearer_operator` | `P207` | 上报红外测温采样点 |
| 27 | `IR-05` | `GET` | `/api/v1/ir/thresholds` | `telemetry` | Yes | `lan_only` | `P207` | 查询各屏柜测温阈值配置 |
| 28 | `IR-06` | `PUT` | `/api/v1/ir/thresholds/{id}` | `telemetry` | No | `bearer_admin` | `P207` | 修改测温告警阈值 |
| 29 | `IR-07` | `GET` | `/api/v1/ir/alertmanager-rules` | `observability` | Yes | `lan_only` | `P207` | 生成 Alertmanager 红外告警规则 YAML |
| 30 | `IR-08` | `GET` | `/api/v1/ir/grafana-dashboard` | `observability` | Yes | `lan_only` | `P207` | 生成 Grafana 红外监控看板 JSON |
| 31 | `IR-09` | `GET` | `/api/v1/ir/capture-diagnostics` | `telemetry` | Yes | `lan_only` | `P207` | 红外抓图故障排查诊断报告 |
| 32 | `KB-01` | `GET` | `/api/v1/kb/articles` | `knowledge_base` | Yes | `lan_only` | `P206` | 检索运维问题与解决方案知识库 |
| 33 | `KB-02` | `GET` | `/api/v1/kb/articles/{id}` | `knowledge_base` | Yes | `lan_only` | `P206` | 查看单条运维排障方案 |
| 34 | `KB-03` | `POST` | `/api/v1/kb/articles` | `knowledge_base` | No | `bearer_admin` | `P206` | 新增运维排障知识条目 |
| 35 | `KB-04` | `PUT` | `/api/v1/kb/articles/{id}` | `knowledge_base` | No | `bearer_admin` | `P206` | 更新运维知识条目 |
| 36 | `KB-05` | `DELETE` | `/api/v1/kb/articles/{id}` | `knowledge_base` | No | `bearer_admin` | `P206` | 归档或删除知识条目 |
| 37 | `KB-06` | `GET` | `/api/v1/kb/categories` | `knowledge_base` | Yes | `lan_only` | `P206` | 获取知识库分类统计 |
| 38 | `MCP-01` | `POST` | `/mcp` | `mcp` | Yes | `lan_session` | `P202` | Streamable HTTP MCP JSON-RPC 2.0 入口（支持 JSON/SSE） |
| 39 | `MCP-02` | `DELETE` | `/mcp` | `mcp` | Yes | `lan_session` | `P202` | 显式销毁 MCP Session |
| 40 | `MCP-03` | `GET` | `/api/v1/mcp/sessions` | `mcp` | Yes | `lan_only` | `P206` | 查询活跃 MCP 会话统计 |
| 41 | `MCP-04` | `GET` | `/api/v1/mcp/tools` | `mcp` | Yes | `lan_only` | `P206` | 列出已注册只读 MCP 工具契约 |
| 42 | `ADM-01` | `POST` | `/api/v1/auth/login` | `auth` | No | `lan_only` | `P206` | 管理员凭据校验并签发短期 Token |
| 43 | `ADM-02` | `POST` | `/api/v1/auth/logout` | `auth` | No | `bearer_admin` | `P206` | 注销当前管理员会话 |
| 44 | `ADM-03` | `GET` | `/api/v1/backup/sqlite-meta` | `backup` | Yes | `lan_only` | `P206` | 查看 SQLite WAL 状态与快照校验和 |
| 45 | `ADM-04` | `POST` | `/api/v1/backup/export` | `backup` | No | `bearer_admin` | `P206` | 导出只读 SQLite 脱敏备份包 |
| 46 | `IR-10` | `POST` | `/api/v1/ir/capture/run` | `telemetry` | No | `bearer_operator` | `P249` | 触发工业红外相机抓图/测温采集（带熔断保护） |
| 47 | `EVT-01` | `GET` | `/api/v1/events/stream` | `realtime` | Yes | `lan_only` | `P250` | SSE 实时告警推送流（支持 Last-Event-ID 续传） |
| 48 | `EVT-02` | `GET` | `/api/v1/events/recent` | `realtime` | Yes | `lan_only` | `P250` | 查询近期实时告警环形缓冲事件 |
| 49 | `FED-01` | `GET` | `/api/v1/federation/nodes` | `federation` | Yes | `lan_only` | `P251` | 列出已登记局域网多节点运维工作台 |
| 50 | `FED-02` | `POST` | `/api/v1/federation/nodes` | `federation` | No | `bearer_admin` | `P251` | 登记或更新局域网巡检对端节点（防 SSRF） |
| 51 | `FED-03` | `GET` | `/api/v1/federation/summary` | `federation` | Yes | `lan_only` | `P251` | 并发扇出聚合多节点在线率与跨站红外告警 |
| 52 | `FED-04` | `DELETE` | `/api/v1/federation/nodes/{id}` | `federation` | No | `bearer_admin` | `P251` | 移除已登记多节点巡检目标 |
| 53 | `PAT-01` | `POST` | `/api/v1/patrol/run` | `patrol` | No | `bearer_operator` | `P256` | 手动触发单次全量巡检并生成 Markdown/HTML 日报 |
| 54 | `PAT-02` | `GET` | `/api/v1/patrol/runs` | `patrol` | Yes | `lan_only` | `P256` | 分页查询历史定时巡检记录与调度器状态 |
| 55 | `PAT-03` | `GET` | `/api/v1/patrol/runs/{id}/report` | `patrol` | Yes | `lan_only` | `P256` | 导出指定巡检日报（支持 markdown / html / json） |
| 56 | `ALT-01` | `POST` | `/api/v1/webhooks/alertmanager` | `alerting` | Yes | `lan_only` | `P257` | 接收 Alertmanager Webhook 告警并幂等创建/关闭工单 |
| 57 | `ALT-02` | `GET` | `/api/v1/alerts/tickets` | `alerting` | Yes | `lan_only` | `P257` | 按状态查询告警工单列表 |
| 58 | `ALT-03` | `POST` | `/api/v1/alerts/tickets/{id}/ack` | `alerting` | No | `bearer_operator` | `P257` | 值班员确认或解决告警工单 |
| 59 | `ALT-04` | `GET` | `/api/v1/alerts/silences` | `alerting` | Yes | `lan_only` | `P257` | 查询当前生效告警静默窗口 |
| 60 | `ALT-05` | `POST` | `/api/v1/alerts/silences` | `alerting` | No | `bearer_operator` | `P257` | 新增检修期临时告警静默窗口 |
| 61 | `RET-01` | `GET` | `/api/v1/storage/retention/status` | `storage` | Yes | `lan_only` | `P261` | 查看抓图快照磁盘占用与巡检留存配额状态 |
| 62 | `RET-02` | `POST` | `/api/v1/storage/retention/cleanup` | `storage` | No | `bearer_admin` | `P261` | 执行快照与历史巡检滚动清理（支持 dry_run 预检） |
| 63 | `PAT-04` | `GET` | `/api/v1/patrol/latest/report` | `patrol` | Yes | `lan_only` | `P263` | 快捷获取最近一次巡检日报（markdown / html / json） |
| 64 | `ALT-06` | `DELETE` | `/api/v1/alerts/silences/{id}` | `alerting` | No | `bearer_operator` | `P263` | 提前撤销指定告警静默窗口 |
| 65 | `RUN-01` | `POST` | `/api/v1/runbooks/execute` | `runbook` | No | `bearer_operator` | `P266` | 触发自动化排障 Runbook 工作流并生成处置单草稿 |
| 66 | `RUN-02` | `GET` | `/api/v1/runbooks/executions` | `runbook` | Yes | `lan_only` | `P266` | 分页查询历史 Runbook 执行记录 |
| 67 | `RUN-03` | `GET` | `/api/v1/runbooks/executions/{id}` | `runbook` | Yes | `lan_only` | `P266` | 查看单条 Runbook 执行步骤与 Markdown 处置单 |
| 68 | `SYN-01` | `POST` | `/api/v1/sync/export` | `sync` | No | `bearer_admin` | `P267` | 导出离线跨机房认证加密同步摆渡包 |
| 69 | `SYN-02` | `POST` | `/api/v1/sync/import` | `sync` | No | `bearer_admin` | `P267` | 解密验签并幂等合并离线同步摆渡包（支持 dry_run） |
| 70 | `WEB-01` | `GET` | `/dashboard` | `web_ui` | Yes | `lan_only` | `P268` | 局域网零安装轻量只读 Web 运维大盘 |
| 71 | `ADM-05` | `GET` | `/api/v1/auth/me` | `auth` | Yes | `bearer_any` | `P271` | 查询当前 Bearer Token 归属账号与 RBAC 角色 |
| 72 | `ADM-06` | `GET` | `/api/v1/auth/users` | `auth` | Yes | `bearer_admin` | `P271` | 列出系统内 RBAC 账号与角色清单（脱敏无哈希） |
| 73 | `ADM-07` | `POST` | `/api/v1/auth/users` | `auth` | No | `bearer_admin` | `P271` | 创建或更新 RBAC 账号密码与角色 |
| 74 | `SEC-01` | `GET` | `/api/v1/security/tls-status` | `security` | Yes | `lan_only` | `P272` | 查询当前局域网 HTTPS/TLS 状态与证书 SHA-256 指纹 |
| 75 | `DIA-01` | `GET` | `/api/v1/diagnostics/health-check` | `diagnostics` | Yes | `lan_only` | `P273` | 执行 8 维度全站健康体检并输出 0-100 健康分 |
| 76 | `DIA-02` | `POST` | `/api/v1/diagnostics/support-bundle` | `diagnostics` | No | `bearer_admin` | `P273` | 导出诊断包 v2，包含体检、脱敏样本、周期摘要、屏柜 SLA、调度器和端点统计 |
| 77 | `ADM-08` | `POST` | `/api/v1/auth/unlock` | `auth` | No | `bearer_admin` | `P276` | 管理员提前解除因多次登录失败触发防爆破锁定的 RBAC 账号 |
| 78 | `MCP-05` | `GET` | `/api/v1/mcp/capabilities` | `mcp` | Yes | `lan_only` | `P277` | 查询 MCP Server 完整 Tools、Resources 与 Prompts 能力目录 |
| 79 | `GOV-08` | `GET` | `/api/v1/governance/audit-logs/export` | `governance` | Yes | `bearer_admin` | `P281` | 按条件筛选并导出 UTF-8 BOM 持久化安全审计日志 CSV |
| 80 | `PAT-05` | `GET` | `/api/v1/patrol/scheduler` | `patrol` | Yes | `lan_only` | `P282` | 查询后台定时巡检调度器实时运行态与间隔参数 |
| 81 | `PAT-06` | `POST` | `/api/v1/patrol/scheduler` | `patrol` | No | `bearer_operator` | `P282` | 运行期热配置并动态启停定时巡检守护线程 |
| 82 | `NTF-01` | `GET` | `/api/v1/notifications/channels` | `notifications` | Yes | `lan_only` | `P286` | 查询已配置的企业微信/钉钉/飞书告警外发通道 |
| 83 | `NTF-02` | `POST` | `/api/v1/notifications/channels` | `notifications` | No | `bearer_admin` | `P286` | 新增或更新告警外发 Webhook 通道（防 SSRF + 限流配置） |
| 84 | `NTF-03` | `DELETE` | `/api/v1/notifications/channels/{id}` | `notifications` | No | `bearer_admin` | `P286` | 删除指定告警外发通道 |
| 85 | `NTF-04` | `POST` | `/api/v1/notifications/test` | `notifications` | No | `bearer_operator` | `P286` | 触发告警外发测试或重放待重试队列 |
| 86 | `NTF-05` | `GET` | `/api/v1/notifications/outbox` | `notifications` | Yes | `lan_only` | `P286` | 查询外发投递记录、限流丢弃与待重试/死信队列 |
| 87 | `BAK-01` | `GET` | `/api/v1/backup/scheduler` | `backup` | Yes | `lan_only` | `P287` | 查询定时自动脱敏热备调度状态与本地留存备份清单 |
| 88 | `BAK-02` | `POST` | `/api/v1/backup/scheduler` | `backup` | No | `bearer_admin` | `P287` | 热配置定时热备间隔/留存份数、启停守护线程或立即执行一次 |
| 89 | `NTF-06` | `GET` | `/api/v1/notifications/bridge` | `notifications` | Yes | `lan_only` | `P291` | 查询告警总线至企业 IM 外发通道自动异步桥接状态 |
| 90 | `NTF-07` | `POST` | `/api/v1/notifications/bridge` | `notifications` | No | `bearer_operator` | `P291` | 运行期启停告警自动外发桥接或调整最低推送告警级别 |
| 91 | `CAM-11` | `GET` | `/api/v1/cameras/export/csv` | `ledger` | Yes | `lan_only` | `P292` | 批量导出全量摄像头台账 UTF-8 BOM CSV（自定义列保留且备注置尾） |
| 92 | `IR-11` | `GET` | `/api/v1/ir/hotspots/export/csv` | `telemetry` | Yes | `lan_only` | `P292` | 批量导出红外测温热点与越限状态 UTF-8 BOM CSV |
| 93 | `RPT-01` | `GET` | `/api/v1/reports/cabinet-summary` | `reporting` | Yes | `lan_only` | `P292` | 按汇集屏柜联合统计台账在线率、最高红外温与工单报表（json/csv/markdown） |
| 94 | `IR-12` | `GET` | `/api/v1/ir/trends` | `telemetry` | Yes | `lan_only` | `P296` | 分析各摄像头红外温升斜率、单步跳变与风险等级 |
| 95 | `IR-13` | `GET` | `/api/v1/ir/trends/anomalies` | `telemetry` | Yes | `lan_only` | `P296` | 快捷获取温升异常或越限高风险摄像头清单 |
| 96 | `PAT-07` | `GET` | `/api/v1/patrol/compare` | `patrol` | Yes | `lan_only` | `P296` | 对比两次巡检的在线率、抓图失败、越限与工单变化 |
| 97 | `SYS-01` | `GET` | `/api/v1/system/config` | `system` | Yes | `bearer_admin` | `P297` | 查看脱敏后的当前服务运行时配置快照 |
| 98 | `SYS-02` | `GET` | `/api/v1/system/upgrade-preflight` | `system` | Yes | `lan_only` | `P297` | 执行 6 项离线版本升级前环境与数据完整性预检 |
| 99 | `SYS-03` | `GET` | `/api/v1/system/overview` | `system` | Yes | `lan_only` | `P297` | 一次拉取全站 200 端点、MCP、在线率与调度器全景运行态 |
| 100 | `MCP-06` | `POST` | `/api/v1/mcp/sessions/prune` | `mcp` | No | `bearer_admin` | `P298` | 管理员手动清理过期或空闲 MCP 会话并返回剩余活跃数 |
| 101 | `KB-07` | `GET` | `/api/v1/kb/search/ranked` | `knowledge_base` | Yes | `lan_only` | `P301` | 多关键词相关性排序检索运维知识库并返回高亮片段 |
| 102 | `MNT-01` | `GET` | `/api/v1/maintenance/windows` | `maintenance` | Yes | `lan_only` | `P302` | 查询计划检修维护窗口日历列表 |
| 103 | `MNT-02` | `POST` | `/api/v1/maintenance/windows` | `maintenance` | No | `bearer_operator` | `P302` | 创建计划检修维护窗口并自动联动告警静默 |
| 104 | `MNT-03` | `POST` | `/api/v1/maintenance/windows/{id}/complete` | `maintenance` | No | `bearer_operator` | `P302` | 结束计划检修窗口并自动撤销关联告警静默 |
| 105 | `SHF-01` | `GET` | `/api/v1/handovers` | `handover` | Yes | `lan_only` | `P306` | 查询值班员交接班日志与未闭环继承清单 |
| 106 | `SHF-02` | `POST` | `/api/v1/handovers` | `handover` | No | `bearer_operator` | `P306` | 创建交接班日志并自动快照继承未闭环工单/检修窗口/红外告警 |
| 107 | `SHF-03` | `POST` | `/api/v1/handovers/{id}/ack` | `handover` | No | `bearer_operator` | `P306` | 接班人确认交接班日志并闭环留痕 |
| 108 | `CAM-12` | `POST` | `/api/v1/cameras/probe-batch` | `ledger` | No | `bearer_operator` | `P307` | 批量并发探测摄像头 TCP 连通性并可选回写在线/离线状态 |
| 109 | `SYS-04` | `POST` | `/api/v1/system/ui-preferences` | `system` | No | `bearer_admin` | `P308` | 更新并持久化桌面端语言 (zh-CN/en-US) 与主题 (light/dark) 配置 |
| 110 | `FED-05` | `GET` | `/api/v1/federation/sync` | `federation` | Yes | `lan_only` | `P311` | 查询多节点联邦周期同步状态与历史快照 |
| 111 | `FED-06` | `POST` | `/api/v1/federation/sync` | `federation` | No | `bearer_operator` | `P311` | 热配置联邦周期同步启停/间隔或立即执行一次同步 |
| 112 | `BAK-03` | `POST` | `/api/v1/backup/export-chunked` | `backup` | No | `bearer_admin` | `P312` | 导出带分片 SHA-256 校验的离线分卷备份归档 ZIP |
| 113 | `BAK-04` | `POST` | `/api/v1/backup/verify-chunked` | `backup` | No | `bearer_admin` | `P312` | 校验并无损重组分卷备份归档 ZIP |
| 114 | `SYN-03` | `POST` | `/api/v1/sync/diff-preview` | `sync` | No | `bearer_admin` | `P316` | 解密验签离线同步包并预览台账新增/更新/冲突、知识库与阈值差异 |
| 115 | `IR-14` | `GET` | `/api/v1/ir/profiles` | `telemetry` | Yes | `lan_only` | `P317` | 查询内置红外测温阈值模板库与当前生效基线状态 |
| 116 | `IR-15` | `POST` | `/api/v1/ir/profiles/apply` | `telemetry` | No | `bearer_admin` | `P317` | 将指定季节/负荷阈值模板批量应用至摄像头阈值与热点告警 |
| 117 | `RPT-02` | `GET` | `/api/v1/reports/ops-digest` | `reporting` | Yes | `lan_only` | `P318` | 一键生成全量运维合集报告（Markdown 汇总巡检、屏柜、交接班、体检与趋势） |
| 118 | `RPT-03` | `POST` | `/api/v1/reports/ops-digest/export` | `reporting` | No | `bearer_admin` | `P318` | 管理员导出全量运维合集报告文件并写入审计留痕 |
| 119 | `CAM-13` | `GET` | `/api/v1/cameras/revisions` | `ledger` | Yes | `lan_only` | `P321` | 查询摄像头台账变更历史版本快照清单 |
| 120 | `CAM-14` | `POST` | `/api/v1/cameras/revisions/{id}/rollback` | `ledger` | No | `bearer_admin` | `P321` | 按指定快照版本一键原子回滚摄像头台账记录 |
| 121 | `SYN-04` | `POST` | `/api/v1/sync/merge` | `sync` | No | `bearer_admin` | `P322` | 按冲突策略 (local_wins/remote_wins/merge_prefer_online) 合并加密包并生成回执 |
| 122 | `RPT-04` | `GET` | `/api/v1/reports/ops-digest/summary` | `reporting` | Yes | `lan_only` | `P318` | 获取全量运维合集报告元数据摘要（不含长正文） |
| 123 | `SYN-05` | `POST` | `/api/v1/sync/preview-sessions` | `sync` | No | `bearer_admin` | `P326` | 创建并持久化离线同步差异预览会话 |
| 124 | `SYN-06` | `GET` | `/api/v1/sync/preview-sessions` | `sync` | Yes | `lan_only` | `P326` | 查询历史离线同步差异预览会话清单 |
| 125 | `SYN-07` | `POST` | `/api/v1/sync/preview-sessions/{id}/apply` | `sync` | No | `bearer_admin` | `P326` | 按已核准的差异预览会话校验哈希并执行合并 |
| 126 | `IR-16` | `GET` | `/api/v1/ir/profiles/cabinet-overrides` | `telemetry` | Yes | `lan_only` | `P327` | 查询按汇集屏柜差异化覆写的红外阈值列表 |
| 127 | `IR-17` | `POST` | `/api/v1/ir/profiles/cabinet-overrides` | `telemetry` | No | `bearer_admin` | `P327` | 设置或撤销指定汇集屏柜的红外测温阈值覆写 |
| 128 | `BAK-05` | `POST` | `/api/v1/backup/resume-chunked` | `backup` | No | `bearer_admin` | `P328` | 检查分卷归档缺失/损坏分片并支持补传分片无损重组 |
| 129 | `FED-07` | `GET` | `/api/v1/federation/failover-plan` | `federation` | Yes | `lan_only` | `P331` | 计算多节点联邦健康权重评分与自动故障转移主备路由 |
| 130 | `CAM-15` | `GET` | `/api/v1/cameras/quality-audit` | `ledger` | Yes | `lan_only` | `P332` | 执行台账与红外热点跨表质量审计（重复IP/通道冲突/孤立测温源） |
| 131 | `SYS-05` | `GET` | `/api/v1/system/tray-actions` | `system` | Yes | `lan_only` | `P333` | 查询桌面系统托盘与快捷治理操作清单 |
| 132 | `CAM-16` | `GET` | `/api/v1/cameras/quality-remediation` | `ledger` | Yes | `lan_only` | `P336` | 生成台账质量问题修复建议清单（支持 json / csv） |
| 133 | `FED-08` | `GET` | `/api/v1/federation/failover-events` | `federation` | Yes | `lan_only` | `P337` | 查询主备故障转移切换历史记录与当前冷却状态 |
| 134 | `FED-09` | `POST` | `/api/v1/federation/failover-evaluate` | `federation` | No | `bearer_admin` | `P337` | 触发主备节点权重评估、冷却防抖判定或强制切主 |
| 135 | `SYS-06` | `GET` | `/api/v1/system/migrations` | `system` | Yes | `lan_only` | `P339` | 查询 SQLite Schema 迁移历史与当前版本状态 |
| 136 | `CAM-17` | `POST` | `/api/v1/cameras/quality-remediation/apply` | `ledger` | No | `bearer_admin` | `P341` | 一键批量补录孤立红外测温源至摄像头台账（支持 dry_run） |
| 137 | `FED-10` | `GET` | `/api/v1/federation/sync/trends` | `federation` | Yes | `lan_only` | `P342` | 聚合多节点联邦同步快照的健康率、延迟与稳定性趋势 |
| 138 | `BAK-06` | `GET` | `/api/v1/backup/resume-states` | `backup` | Yes | `lan_only` | `P343` | 查询离线备份分卷校验与断点续传历史状态 |
| 139 | `SYS-07` | `GET` | `/api/v1/system/capabilities-matrix` | `system` | Yes | `lan_only` | `P344` | 汇总端点总数、MCP 能力、Schema 版本与迁移完整性 |
| 140 | `CAM-18` | `GET` | `/api/v1/cameras/field-rules` | `ledger` | Yes | `lan_only` | `P346` | 查询台账自定义扩展字段校验规则清单 |
| 141 | `CAM-19` | `POST` | `/api/v1/cameras/field-rules` | `ledger` | No | `bearer_admin` | `P346` | 新增或更新台账自定义扩展字段校验规则（required/regex/enum） |
| 142 | `CAM-20` | `GET` | `/api/v1/cameras/field-rules/validate` | `ledger` | Yes | `lan_only` | `P346` | 按已启用规则批量校验当前摄像头台账合规性 |
| 143 | `FED-11` | `GET` | `/api/v1/federation/sync/diff` | `federation` | Yes | `lan_only` | `P347` | 对比相邻两次联邦同步快照的节点状态与告警漂移明细 |
| 144 | `CAM-21` | `POST` | `/api/v1/cameras/field-rules/remediate` | `ledger` | No | `bearer_admin` | `P351` | 按已启用扩展字段规则一键批量补默认值（支持 dry_run） |
| 145 | `FED-12` | `GET` | `/api/v1/federation/sync/diff/report` | `federation` | Yes | `lan_only` | `P352` | 导出联邦同步快照差异对比 Markdown 简报 |
| 146 | `SYS-08` | `GET` | `/api/v1/system/compliance-summary` | `system` | Yes | `lan_only` | `P353` | 汇总台账质量分、扩展字段合规率与迁移状态 |
| 147 | `CAM-22` | `DELETE` | `/api/v1/cameras/field-rules/{id}` | `ledger` | No | `bearer_admin` | `P356` | 删除指定台账自定义扩展字段校验规则 |
| 148 | `SYS-09` | `GET` | `/api/v1/system/governance-snapshot` | `system` | Yes | `lan_only` | `P357` | 导出全站健康体检、台账合规与联邦主备全景治理快照 |
| 149 | `SYS-10` | `GET` | `/api/v1/system/milestones` | `system` | Yes | `lan_only` | `P357` | 查询 P201-P360 整阶段 200 端点里程碑与全端统计摘要 |
| 150 | `MCP-07` | `GET` | `/api/v1/mcp/health` | `mcp` | Yes | `lan_only` | `P357` | 探测 Streamable HTTP MCP 服务端工具/资源/Prompt 与活跃会话健康态 |
| 151 | `OBS-06` | `GET` | `/api/v1/observability/grafana/dashboard-v4` | `observability` | Yes | `lan_only` | `P361` | 导出 Grafana v4 全景运维仪表盘 JSON（含质量分/违规/SLA升级面板） |
| 152 | `ALT-07` | `GET` | `/api/v1/alerts/escalation/rules` | `alerting` | Yes | `lan_only` | `P362` | 查询告警工单按级别配置的 SLA 超时升级规则 |
| 153 | `ALT-08` | `POST` | `/api/v1/alerts/escalation/rules` | `alerting` | No | `bearer_admin` | `P362` | 新增或更新告警工单 SLA 超时升级规则 |
| 154 | `ALT-09` | `POST` | `/api/v1/alerts/escalation/evaluate` | `alerting` | No | `bearer_operator` | `P362` | 扫描未确认告警工单并触发超时 SLA 自动升级（支持 dry_run） |
| 155 | `ALT-10` | `GET` | `/api/v1/alerts/escalation/logs` | `alerting` | Yes | `lan_only` | `P362` | 查询告警工单 SLA 超时升级历史记录 |
| 156 | `ALT-11` | `GET` | `/api/v1/alerts/escalation/scheduler` | `alerting` | Yes | `lan_only` | `P366` | 查询告警 SLA 升级后台守护调度器运行状态 |
| 157 | `ALT-12` | `POST` | `/api/v1/alerts/escalation/scheduler` | `alerting` | No | `bearer_operator` | `P366` | 热配置告警 SLA 升级守护线程启停/间隔或立即执行扫描 |
| 158 | `OBS-07` | `GET` | `/api/v1/observability/alertmanager/rules-v4` | `observability` | Yes | `lan_only` | `P367` | 导出涵盖红外/台账质量/字段违规/SLA升级的 Alertmanager v4 规则 YAML |
| 159 | `OBS-08` | `GET` | `/api/v1/observability/stack-bundle` | `observability` | Yes | `lan_only` | `P371` | 一键导出 Prometheus + Alertmanager + Grafana v4 + Docker Compose 全量部署 ZIP 包 |
| 160 | `CAM-23` | `GET` | `/api/v1/cameras/{id}/timeline` | `ledger` | Yes | `lan_only` | `P372` | 反查指定摄像头的测温采样、告警工单、SLA升级、检修与台账修订全生命周期时间线 |
| 161 | `ONC-01` | `GET` | `/api/v1/oncall/shifts` | `oncall` | Yes | `lan_only` | `P376` | 查询值班排班表与当前生效值班人/外发通道（支持 ?hour=0..23 模拟） |
| 162 | `ONC-02` | `POST` | `/api/v1/oncall/shifts` | `oncall` | No | `bearer_admin` | `P376` | 新增或更新值班排班班次及绑定企业 IM 外发通道 |
| 163 | `ONC-03` | `DELETE` | `/api/v1/oncall/shifts/{id}` | `oncall` | No | `bearer_admin` | `P376` | 删除指定值班排班班次 |
| 164 | `FW-01` | `GET` | `/api/v1/cameras/firmware-audit` | `ledger` | Yes | `lan_only` | `P377` | 汇总摄像头固件版本与配置基线偏差审计报告 |
| 165 | `FW-02` | `POST` | `/api/v1/cameras/firmware-audit` | `ledger` | No | `bearer_operator` | `P377` | 批量上报或登记摄像头固件版本与配置校验和 |
| 166 | `FW-03` | `GET` | `/api/v1/cameras/firmware-audit/export/csv` | `ledger` | Yes | `lan_only` | `P377` | 导出摄像头固件与配置基线审计 UTF-8 BOM CSV |
| 167 | `ONC-04` | `GET` | `/api/v1/oncall/route-preview` | `oncall` | Yes | `lan_only` | `P381` | 预览当前/指定时段生效值班排班对应的外发通道与 @值班人 路由 |
| 168 | `ONC-05` | `POST` | `/api/v1/oncall/dispatch` | `oncall` | No | `bearer_operator` | `P381` | 按生效值班排班自动路由外发告警并附带 @值班人 提醒（支持 dry_run） |
| 169 | `FW-04` | `POST` | `/api/v1/cameras/firmware-audit/tickets` | `ledger` | No | `bearer_operator` | `P382` | 将固件过期与配置漂移点位批量生成幂等告警工单（支持 dry_run） |
| 170 | `FW-05` | `GET` | `/api/v1/cameras/firmware-audit/upgrade-plan` | `ledger` | Yes | `lan_only` | `P382` | 按汇集屏柜与目标基线生成摄像头固件升级整改计划（json/markdown） |
| 171 | `FW-06` | `POST` | `/api/v1/cameras/firmware-audit/schedule-maintenance` | `ledger` | No | `bearer_operator` | `P386` | 将固件升级计划一键转为按屏柜分组的计划检修窗口并自动联动告警静默 |
| 172 | `ONC-06` | `GET` | `/api/v1/oncall/summary` | `oncall` | Yes | `lan_only` | `P387` | 汇总当前值班排班、命中的外发通道与待整改固件批次数 |
| 173 | `SYS-11` | `GET` | `/api/v1/system/desktop-tabs` | `system` | Yes | `lan_only` | `P387` | 查询 PySide6 Windows 桌面工作台 10 个功能标签页元数据清单 |
| 174 | `RPT-05` | `GET` | `/api/v1/reports/archives` | `reporting` | Yes | `lan_only` | `P391` | 按报告类型与关键词检索历史归档运维报告清单 |
| 175 | `RPT-06` | `POST` | `/api/v1/reports/archives` | `reporting` | No | `bearer_operator` | `P391` | 将当前运维合集/巡检/固件整改计划一键快照归档至 SQLite |
| 176 | `RPT-07` | `GET` | `/api/v1/reports/archives/{id}` | `reporting` | Yes | `lan_only` | `P391` | 查询指定历史归档运维报告详情与完整 Markdown 正文 |
| 177 | `TAG-01` | `GET` | `/api/v1/cameras/tags` | `ledger` | Yes | `lan_only` | `P392` | 查询摄像头台账标签汇总与按标签筛选的点位清单 |
| 178 | `TAG-02` | `POST` | `/api/v1/cameras/tags/batch` | `ledger` | No | `bearer_operator` | `P392` | 批量为摄像头台账增删或替换标签（add/remove/replace） |
| 179 | `TAG-03` | `POST` | `/api/v1/cameras/tags/{tag}/probe` | `ledger` | No | `bearer_operator` | `P392` | 按标签筛选摄像头执行批量并发 TCP 测活并可选回写状态 |
| 180 | `TAG-04` | `GET` | `/api/v1/cameras/tags/{tag}/export/csv` | `ledger` | Yes | `lan_only` | `P392` | 按标签导出摄像头台账 UTF-8 BOM CSV 清单 |
| 181 | `RPT-08` | `GET` | `/api/v1/reports/archives/scheduler` | `reporting` | Yes | `lan_only` | `P396` | 查询运维报告周期自动归档与滚动清理调度器状态 |
| 182 | `RPT-09` | `POST` | `/api/v1/reports/archives/scheduler` | `reporting` | No | `bearer_operator` | `P396` | 热配置报告周期自动归档启停/间隔/类型/保留数或立即归档一次 |
| 183 | `RPT-10` | `DELETE` | `/api/v1/reports/archives/{id}` | `reporting` | No | `bearer_admin` | `P396` | 管理员删除指定历史归档运维报告记录 |
| 184 | `SYS-12` | `GET` | `/api/v1/system/p400-signoff` | `system` | Yes | `lan_only` | `P399` | 导出 P1-P400 400阶段全周期终验封版指标与五调度器运行总览 |
| 185 | `RBK-05` | `GET` | `/api/v1/runbooks/auto-triggers` | `runbooks` | Yes | `lan_only` | `P401` | 查询告警工单自动触发排障 Runbook 绑定规则清单 |
| 186 | `RBK-06` | `POST` | `/api/v1/runbooks/auto-triggers` | `runbooks` | No | `bearer_admin` | `P401` | 新增或更新告警自动触发排障 Runbook 规则 |
| 187 | `RBK-07` | `DELETE` | `/api/v1/runbooks/auto-triggers/{id}` | `runbooks` | No | `bearer_admin` | `P401` | 删除指定告警自动触发排障 Runbook 规则 |
| 188 | `RBK-08` | `POST` | `/api/v1/runbooks/auto-triggers/evaluate` | `runbooks` | No | `bearer_operator` | `P401` | 扫描活跃告警工单并幂等触发匹配排障 Runbook（支持 dry_run） |
| 189 | `RPT-11` | `GET` | `/api/v1/reports/cabinet-sla` | `reporting` | Yes | `lan_only` | `P402` | 按汇集屏柜统计在线 SLA 可用率与工单 MTTR（支持 json/markdown/csv） |
| 190 | `SYS-13` | `GET` | `/api/v1/system/schedulers` | `system` | Yes | `lan_only` | `P403` | 统一汇总五大后台守护调度器实时运行态与累计指标 |
| 191 | `SCH-01` | `GET` | `/api/v1/system/schedulers/profiles` | `system` | Yes | `lan_only` | `P406` | 查询五大后台调度器预设运行模式清单（day_ops/night_watch/maintenance_quiet/all_paused） |
| 192 | `SCH-02` | `POST` | `/api/v1/system/schedulers/apply-profile` | `system` | No | `bearer_operator` | `P406` | 一键按预设运行模式批量启停并配置五大后台调度器（支持 dry_run） |
| 193 | `SCH-03` | `POST` | `/api/v1/system/schedulers/batch` | `system` | No | `bearer_admin` | `P406` | 管理员按自定义映射批量启停或调整多个后台调度器参数 |
| 194 | `RPT-12` | `GET` | `/api/v1/reports/periodic` | `reporting` | Yes | `lan_only` | `P407` | 生成全站运维周报或月报聚合报表（period=weekly|monthly, format=json|markdown） |
| 195 | `RPT-13` | `POST` | `/api/v1/reports/periodic/archive` | `reporting` | No | `bearer_operator` | `P407` | 一键生成全站周报或月报并持久化归档至 ops_report_archives |
| 196 | `RPT-14` | `GET` | `/api/v1/reports/periodic/summary` | `reporting` | Yes | `lan_only` | `P407` | 获取周期运维核心 KPI 轻量摘要（不含长 Markdown 正文） |
| 197 | `OBS-09` | `GET` | `/api/v1/observability/metrics/cabinet-summary` | `observability` | Yes | `lan_only` | `P408` | 查询各汇集屏柜 Prometheus 可用率、MTTR 与调度器运行计数指标快照 |
| 198 | `SYS-14` | `GET` | `/api/v1/system/200-endpoints-signoff` | `system` | Yes | `lan_only` | `P409` | 导出 200 端点整百里程碑全仓能力、分组分布与五调度器签收报告 |
| 199 | `SYS-15` | `GET` | `/api/v1/system/endpoints/stats` | `system` | Yes | `lan_only` | `P409` | 按功能域、只读/写操作属性与鉴权模式统计全部 200 个治理端点分布 |
| 200 | `MCP-08` | `GET` | `/api/v1/mcp/tools/catalog` | `mcp` | Yes | `lan_only` | `P409` | 结构化输出全部只读 MCP 工具名称、描述与输入 Schema 目录 |

## 6. Streamable HTTP MCP 协议能力清单 (`POST/DELETE /mcp`, `2025-03-26`)

### 6.1 全部 38 个只读 MCP Tools

| 序号 | Tool 名称 | 说明 | Input Schema |
| ---: | :--- | :--- | :--- |
| 1 | `query_camera_ledger` | 按汇集屏柜或在线状态检索摄像头台账（只读） | `{"type": "object", "properties": {"cabinet": {"type": "string", "description": "汇集屏柜关键字"}, "status": {"type": "string", "enum": ["online", "offline"]}}}` |
| 2 | `get_top_ir_hotspots` | 获取红外测温 Top-N 热点与越限告警状态（只读） | `{"type": "object", "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 20, "default": 5}, "alerts_only": {"type": "boolean", "default": false}}}` |
| 3 | `search_ops_kb` | 检索本地运维问题与解决方案知识库（只读） | `{"type": "object", "properties": {"keyword": {"type": "string"}}, "required": ["keyword"]}` |
| 4 | `get_governance_summary` | 获取 45 端点治理契约校验结果与各汇集屏柜在线汇总（只读） | `{"type": "object", "properties": {}}` |
| 5 | `diagnose_ir_capture` | 运行红外相机抓图失败自动诊断并关联运维知识库（只读） | `{"type": "object", "properties": {"active_probe": {"type": "boolean", "default": false}}}` |
| 6 | `get_recent_alerts` | 获取实时告警广播中心最近推送的超温/离线/抓图失败事件（只读） | `{"type": "object", "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20}}}` |
| 7 | `get_federation_summary` | 获取局域网多节点运维工作台联邦巡检汇总与跨站红外告警（只读） | `{"type": "object", "properties": {}}` |
| 8 | `get_latest_patrol_report` | 获取最近一次定时巡检的汇总数据与 Markdown 巡检日报（只读） | `{"type": "object", "properties": {}}` |
| 9 | `list_alert_tickets` | 查询 Alertmanager 闭环告警工单列表（只读） | `{"type": "object", "properties": {"status": {"type": "string", "enum": ["firing", "acked", "silenced", "resolved"]}, "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20}}}` |
| 10 | `get_storage_retention_status` | 获取抓图快照磁盘占用与巡检留存配额状态（只读） | `{"type": "object", "properties": {}}` |
| 11 | `list_runbook_executions` | 查询自动化排障 Runbook 执行历史记录（只读） | `{"type": "object", "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20}}}` |
| 12 | `get_site_health_check` | 执行 8 维度全站健康体检并获取 0-100 健康分与等级（只读） | `{"type": "object", "properties": {}}` |
| 13 | `get_patrol_scheduler_status` | 查询后台定时巡检调度器启停状态、间隔秒数与累计运行次数（只读） | `{"type": "object", "properties": {}}` |
| 14 | `get_backup_scheduler_status` | 查询后台定时脱敏热备调度状态、保留份数与外发通道概况（只读） | `{"type": "object", "properties": {}}` |
| 15 | `get_cabinet_summary_report` | 按汇集屏柜联合统计摄像头在线率、最高红外温度、越限点数与未闭环工单报表（只读） | `{"type": "object", "properties": {}}` |
| 16 | `analyze_ir_temperature_trends` | 分析红外测温温升斜率、单步跳变与高风险异常摄像头清单（只读） | `{"type": "object", "properties": {"rapid_rise_delta_c": {"type": "number", "default": 5.0}}}` |
| 17 | `list_maintenance_windows` | 查询计划检修维护窗口日历及关联告警静默状态（只读） | `{"type": "object", "properties": {"status": {"type": "string", "enum": ["active", "completed"]}, "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20}}}` |
| 18 | `get_latest_shift_handover` | 获取最近一次值班员交接班日志及继承的未闭环工单/检修窗口快照（只读） | `{"type": "object", "properties": {}}` |
| 19 | `get_federation_sync_status` | 查询多节点联邦周期同步调度器状态与最近同步快照（只读） | `{"type": "object", "properties": {}}` |
| 20 | `get_thermal_profiles_status` | 查询红外测温阈值模板库与当前生效基线状态（只读） | `{"type": "object", "properties": {}}` |
| 21 | `get_ledger_revision_history` | 查询摄像头台账变更历史版本快照清单（只读） | `{"type": "object", "properties": {"camera_id": {"type": "integer"}, "limit": {"type": "integer", "default": 20}}}` |
| 22 | `get_cabinet_threshold_overrides` | 查询按汇集屏柜差异化覆写的红外测温阈值列表（只读） | `{"type": "object", "properties": {}}` |
| 23 | `run_ledger_quality_audit` | 执行摄像头台账与红外热点跨表质量审计（重复IP/通道冲突/孤立测温源）（只读） | `{"type": "object", "properties": {}}` |
| 24 | `get_failover_history` | 查询多节点联邦主备故障转移历史记录与冷却防抖状态（只读） | `{"type": "object", "properties": {"limit": {"type": "integer", "default": 20}}}` |
| 25 | `get_federation_sync_trends` | 分析多节点联邦周期同步快照的健康率、延迟与稳定性趋势（只读） | `{"type": "object", "properties": {"limit": {"type": "integer", "default": 30}}}` |
| 26 | `validate_ledger_field_rules` | 按已启用的自定义扩展字段规则批量校验摄像头台账合规性（只读） | `{"type": "object", "properties": {}}` |
| 27 | `get_compliance_summary` | 汇总摄像头台账质量分、扩展字段合规率与 Schema 迁移状态（只读） | `{"type": "object", "properties": {}}` |
| 28 | `get_milestone_release_summary` | 查询 P201-P360 整阶段 150 端点里程碑与全端统计摘要（只读） | `{"type": "object", "properties": {}}` |
| 29 | `get_alert_escalation_status` | 查询告警工单 SLA 超时升级规则与最近升级日志（只读） | `{"type": "object", "properties": {"limit": {"type": "integer", "default": 20}}}` |
| 30 | `get_escalation_scheduler_status` | 查询告警工单 SLA 升级后台守护调度器启停态、间隔与累计升级数（只读） | `{"type": "object", "properties": {}}` |
| 31 | `get_camera_lifecycle_timeline` | 按摄像头 ID 聚合红外测温、告警工单、SLA升级、检修与台账修订全生命周期时间线（只读） | `{"type": "object", "properties": {"camera_id": {"type": "integer", "minimum": 1}, "limit": {"type": "integer", "default": 30}}, "required": ["camera_id"]}` |
| 32 | `get_oncall_and_firmware_overview` | 汇总当前生效值班排班/外发路由及摄像头固件与配置基线合规概览（只读） | `{"type": "object", "properties": {"hour": {"type": "integer", "minimum": 0, "maximum": 23}}}` |
| 33 | `get_firmware_upgrade_plan` | 按汇集屏柜与目标固件基线生成摄像头升级整改计划草稿（只读） | `{"type": "object", "properties": {}}` |
| 34 | `get_oncall_routing_summary` | 汇总当前值班排班、命中的外发通道与待整改固件批次数（只读） | `{"type": "object", "properties": {"hour": {"type": "integer", "minimum": 0, "maximum": 23}}}` |
| 35 | `get_tags_and_archives_summary` | 汇总摄像头台账标签分布与最近归档的运维报告清单（只读） | `{"type": "object", "properties": {}}` |
| 36 | `get_p400_milestone_signoff` | 导出 P1-P400 400阶段全周期终验封版指标与五大后台调度器状态（只读） | `{"type": "object", "properties": {}}` |
| 37 | `get_cabinet_sla_mttr_report` | 按汇集屏柜统计摄像头在线 SLA 可用率、红外越限与工单 MTTR 平均修复时间（只读） | `{"type": "object", "properties": {}}` |
| 38 | `get_periodic_ops_report_summary` | 汇总全站周期运维周报/月报核心 KPI、屏柜 SLA/MTTR 与五大调度器状态（只读） | `{"type": "object", "properties": {"period": {"type": "string", "enum": ["weekly", "monthly"], "default": "weekly"}}}` |

### 6.2 全部 5 个只读 MCP Resources (`mcp_resources_prompts.py`)

| URI | 名称 | MIME 类型 | 说明 |
| :--- | :--- | :--- | :--- |
| `ops://ledger/cameras` | Camera Ledger Snapshot | `application/json` | 当前未删除摄像头台账完整列表（含汇集屏柜、通道号、IP、在线状态与备注） |
| `ops://ir/hotspots/top5` | Infrared Top-5 Hotspots | `application/json` | 当前红外测温最高温 Top-5 热点及越限告警状态 |
| `ops://metrics/prometheus` | Prometheus Metrics Exposition | `text/plain` | 标准 Prometheus 0.0.4 格式实时监控指标（在线率、温度、工单积压、巡检与存储） |
| `ops://diagnostics/health-check` | Site 8-Dimension Health Check | `application/json` | 8 维度全站健康体检评分（0-100 / A-D 等级） |
| `ops://patrol/latest-report` | Latest Patrol Daily Report | `text/markdown` | 最近一次定时巡检生成的 Markdown 巡检日报正文 |

### 6.3 全部 3 个运维排障 MCP Prompts (`mcp_resources_prompts.py`)

| Prompt 名称 | 说明 | 参数 |
| :--- | :--- | :--- |
| `ir_hotspot_triage` | 基于当前红外测温 Top-5 热点与知识库生成标准化超温排障指导 Prompt | `cabinet` |
| `daily_patrol_briefing` | 汇总最新巡检日报、未闭环告警工单与全站健康分，生成值班交接简报 Prompt | 无 |
| `camera_offline_recovery` | 针对当前离线摄像头清单与知识库方案生成现场恢复操作清单 Prompt | `cabinet` |

## 7. 五大后台守护调度器与预设编排模式 (`scheduler_orchestrator.py`)

| 调度器 Key | 类名与文件 | 职责 | 热配置端点 |
| :--- | :--- | :--- | :--- |
| `patrol` | `PatrolScheduler` (`patrol_scheduler.py`) | 定时巡检抓图与 MD/HTML 日报生成 | `GET/POST /api/v1/patrol/scheduler` |
| `backup` | `AutoBackupScheduler` (`backup_scheduler.py`) | 周期生成脱敏热备 ZIP 并滚动保留最近 N 份 | `GET/POST /api/v1/backup/scheduler` |
| `federation_sync` | `FederationSyncScheduler` (`federation_sync_scheduler.py`) | 多节点联邦扇出汇总、快照留存与降级告警 | `GET/POST /api/v1/federation/sync/scheduler` |
| `alert_escalation` | `AlertEscalationScheduler` (`escalation_scheduler.py`) | 扫描未确认 `firing` 工单并执行 SLA 超时升级 | `GET/POST /api/v1/alerts/escalation/scheduler` |
| `report_archive` | `ReportArchiveScheduler` (`report_archive_scheduler.py`) | 周期自动归档合集/固件计划/巡检报告并滚动裁剪 | `GET/POST /api/v1/reports/archives/scheduler` |

内置一键编排模式（`POST /api/v1/system/schedulers/apply-profile`）：
- **`day_ops`（白班常态运维模式）**：启用高频巡检、SLA超时升级与联邦同步，自动热备与报告归档按小时/日运行
- **`night_watch`（夜间值守节能模式）**：保持告警SLA升级与低频巡检，放宽联邦同步间隔并按计划执行夜间热备与归档
- **`maintenance_quiet`（计划检修静默模式）**：暂停巡检抓图与告警SLA升级防误报，保留自动热备与联邦状态同步
- **`all_paused`（全量暂停维护模式）**：暂停全部五大后台守护线程，便于离线冷备、数据库迁移或硬件割接

## 8. 安全基线、鉴权体系与关键防坑指南

- **三级 RBAC 账号（持久化于 `rbac_users`，PBKDF2-HMAC-SHA256 加盐存储，连续输错自动锁定）**：
- 首次在桌面端设置管理员密码，或运行 `python -m desktop.main_app --init-admin`。其他账号由管理员创建。测试账号仅在隔离的测试数据库中随机生成。
- **网络与协议防线 (`security_headers.py`)**：默认仅允许局域网 CIDR（`127.0.0.0/8`、`10.0.0.0/8`、`172.16.0.0/12`、`192.168.0.0/16`、`::1`）；强制 `Origin`/`Host` 校验防 DNS Rebinding；所有响应注入 `X-Content-Type-Options`、`X-Frame-Options`、`Cache-Control`、`X-Request-Id`；外部 Webhook 与联邦节点注册均执行 SSRF 校验。
- **加密摆渡同步 (`sync_bundle_service.py`)**：纯 Python 标准库实现的 Encrypt-then-MAC 离线同步包，配套 `sync_diff_service.py`、`sync_preview_session.py`（绑定 `envelope_sha256` 防篡改/防重放）与 `federation_merge_service.py`（策略合并 + 哈希回执）。
- **关键并发约束**：`OpsRepository._lock` 为非重入 `threading.Lock()`，严禁持锁期间嵌套调用其他持锁方法（尤其是 `notifier.list_channels()`、`runbook_engine.execute()`、`generate_ops_digest_markdown()`）。
- **关键校验链**：每次修改代码后必须依次执行 `python scripts/generate_release_manifest.py` 与 `python scripts/run_all_tests_offline.py`，确保 `558/558` 回归矩阵 + `154/154` 冒烟门禁（含 SHA-256 发行清单验签）全绿。

## 9. 既有测试套件分布与交接给 Codex 的下一阶段路线图 (`v5.8.0` / P411+)

仓库 `tests/` 下共包含 **40 个阶段回归测试文件**（`test_p206_p210_*.py` 至 `test_p406_p410_*.py`），其中 `tests/test_p241_p248_244_milestone_matrix.py` 驱动 558 组参数化集成矩阵，`smoke_gatekeeper.py` 驱动 154 项自托管冒烟门禁。

### 推荐交给 Codex 立即推进的后续任务（按优先级排序）

1. **P411 · 离线诊断支持包 v2（源码已实现）**：见 README 和 P411 测试；保留 Windows 打包与桌面验证作为发布门禁。
   原始任务：**离线诊断支持包 v2（`support_bundle.py` 增强）**：将周报/月报摘要、汇集屏柜 SLA/MTTR CSV、五大调度器实时状态与 200 端点统计快照纳入 `POST /api/v1/diagnostics/support-bundle` 导出的 ZIP 诊断包，并同步更新内部校验清单。
2. **P412 · Web 大盘模式编排状态条与周报预览抽屉（源码已实现，Windows CI #4 已通过）**：复用只读状态与周期报告接口，已新增 Python/Node 回归。
   原始任务：**Web 大盘 v5.8 模式编排状态条与周报预览抽屉（`web_dashboard.py`）**：在 `/dashboard` 顶栏新增「周报/月报预览」只读抽屉与五大调度器运行态徽章（只读展示运行数 `X/5` 与各线程最后执行时间）。
3. **P413 · 桌面端与鸿蒙端联动（源码已实现；Windows CI #5 已通过；历史鸿蒙源码冻结，不属于 Windows 验收）**：在 PySide6 Tab 6/Tab 10 增加「一键切换调度器模式（`day_ops`/`night_watch`/`maintenance_quiet`/`all_paused`）」与「导出周报/月报 Markdown」按钮；在鸿蒙 `MainTabsPage.ets` 增加周报 KPI 卡片与屏柜 SLA 跳转。
4. **P414 · `mcp_http_server.py` 模块化路由拆分重构（源码已实现，Windows CI #6 已通过）**：已按功能域拆分为 `routes/` 子包（ledger、telemetry、federation、reporting、system、operations）；HTTP 安全入口与 MCP 传输仍由主模块管理。新增 200 端点唯一映射和权限/404 测试。
5. **P415 · 红外相机驱动适配（源码与模拟设备测试已实现，Windows CI #7 已通过，待实体设备验收）**：海康 ISAPI Digest 抓图/可选测温、大华 CGI Digest 抓图、两种厂商 RTSP 路径及有限重试。见 `docs/CAMERA_INTEGRATION.md`。

6. **P416 · 真实相机图形化接入（Windows CI #8 已通过）**：Tab 4 增加本机认证、台账选择、驱动参数、确认与后台抓图，结果字段按白名单呈现；持久化数据库旁保存 JPEG 并与发行清单隔离，拒绝无效温度写入。新增工作台专项测试和桌面 Digest 模拟联调门禁。

7. **P417 · Windows v5.8.0 发行候选（Windows CI #10 已通过）**：统一版本标识、文件属性及接口版本，增加独立 EXE / 绿色 ZIP 的校验和与启动门禁；稳定数据目录、旧库冲突保护、开机自启路径及空生产台账。保留旧签收码，未合并或发布。

8. **P418 · 本地完整备份与隔离恢复（Windows CI #11 已通过）**：SQLite WAL 一致性备份、配置及默认抓图归档、SHA-256 与 SQLite 校验、新目录恢复、独立窗口和绿色版启动脚本；替换迁移前直接复制主库的实现。完整包为敏感未加密数据，不通过 HTTP 暴露。

9. **P419 · Windows 安装、升级与安全卸载（Windows CI #12 已通过）**：每用户 Inno Setup 安装、运行中互斥标记、绿色目录保护、同目录升级、保留业务数据、自启所有权与恢复快捷方式；CI 实编译并验证安装生命周期。

10. **P420 · Windows 桌面响应式布局与高 DPI（Windows CI #14 已通过）**：操作栏自动换行、十页滚动及标签导航、表格字号适配、抓图表单滚动、窗口位置/最大化记忆与失效屏幕恢复、无托盘退出保护；新增 Qt 多缩放系数矩阵。

11. **P421 · Windows 台账分页与关键词检索（Windows CI #15 已通过）**：迁移 #25 追加活跃记录/状态游标索引；GET /api/v1/cameras 可选 limit=1..500、after_id、q，不带分页参数保持全量兼容；关键词按屏柜、通道、名称、IP 字面匹配，total 为实时筛选总数；桌面每页 50/100/200/500、前后翻页、刷新重置游标。全量 CSV 导出不受影响。分页不是跨请求快照，数据变化后可重新查询。

12. **P422 · Windows 台账批量编辑与安全撤销（Windows CI #16 已通过）**：本页 Ctrl/Shift 多选 1–50 条，支持状态、备注替换或清空；管理员预览差异并确认，预览摘要绑定操作者、选中记录全快照与修订号，提交事务同时保存修订。撤销最近一次批次时校验最新修订及完整记录摘要，一项冲突整批拒绝；不会复活软删除记录。沿用 POST /api/v1/cameras 的 batch_action=preview/commit/undo 扩展，不增加端点或迁移，不破坏原新增接口。GUI 撤销按钮仅保留当前窗口最后一次批次 ID；服务端修订持久化，原单条回滚接口不允许直接回滚批次修订。

13. **P423 · Windows 台账 Excel 导入与导出（Windows CI #17 已通过）**：桌面生成 .xlsx 模板及全量台账，按文本保存字段，保留扩展列和备注置尾。导入第一张工作表，校验表头、列数与单元格类型，沿用原管理员 CSV 预检和原子提交。用户确认时提交已预检的同一份内容。

14. **P424 · 大规模红外监控查询优化（Windows CI #18 已通过）**：迁移 #26 为温度排行和越限排行分别建索引，同时按摄像头和采样写入顺序流式统计温升。趋势查询达到摄像头数量上限后停止读取后续设备。保留原有排序、返回字段和采样。

15. **P425 · Windows 启动与升级稳定性（Windows CI #20 已通过）**：启动失败时释放已打开的数据库及监听资源，并在桌面明确提示端口冲突。SQLite 每步迁移及版本登记在同一事务中提交，失败可重试。Windows 安装门禁通过打包后的 EXE 打开 #25 旧库，校验迁移后的索引和历史采样以及升级前备份。

16. **P426 · Windows 台账点位测温历史（Windows CI #21 已通过）**：台账选中单条记录后可后台读取最近 30、100 或 200 条采样，查看温度和历史采样阈值曲线、越限明细，并导出带点位信息的 CSV。历史按屏柜和相机名称匹配。沿用现有历史接口及 26 步数据库迁移。

17. **P427 · Windows 点位生命周期（Windows CI #22 已通过）**：台账单选后后台读取测温、工单、SLA 升级、检修、修订，在界面按类型和条数筛选，查看事件详情并导出当前结果 CSV。API 增加可选 event_type，limit 限制 1–200，修复跨屏柜同名串查与旧工单新升级被截断。采样、工单以精确屏柜和相机名称关联，屏柜级工单/检修按精确屏柜，修订按点位 ID。无新端点或迁移。


18. **P428 · 点位工单联动**：台账单选跳转工单标签，精确屏柜、点位及同屏柜级工单；支持状态、关键词查询，确认/解决需用户填写备注并确认。
19. **P429 · 工单统计及分析导出**：筛选范围内按状态统计完整匹配记录，最多显示 100 条；CSV 导出本次查询的显示记录，文本防公式注入。
20. **P430 · 巡检工作台**：最近 20 条巡检历史可选并导出对应 HTML；明确标记手动模拟巡检，后台执行，防重复点击；周期巡检启停保留原配置并需确认。
21. **P431 · 工单可靠性**：工单版本摘要作为条件写入参数，在仓库锁中检验整条快照；若状态变化返回 409，阻止过期处置与重新确认已关闭工单；查询失效时清除旧表及导出资格。
22. **P432 · Windows v5.8.0 交付门禁**：保持既有 200 REST / 38 MCP / 26 迁移；全量离线门禁、pytest、Qt 多 DPI、独立 EXE、绿色版、备份恢复、安装升级卸载，以及本次新功能专项验证。用户选择不合并 Draft PR，交付通过验证的私有下载包，不创建正式 GitHub Release。真实现场设备联调及代码签名仍未完成。
