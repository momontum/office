## v5.8.0 Windows 交付候选 · P418–P432

- 完整本地备份与隔离恢复、安装升级卸载保护、响应式高 DPI、分页、批量编辑及冲突安全撤销、Excel 导入导出。
- 红外查询性能优化、旧库事务迁移、温度历史曲线与生命周期查询。
- 点位工单联动、条件处置、状态统计与 CSV、历史巡检日报选择及模拟巡检后台运行。
- 以 Windows 自动化门禁和安装包校验为交付条件；保留 Draft PR；未签名、未进行现场实体设备验证。

## v5.8.0 Windows 发行候选 · P411–P417（未正式发布）

- P411–P416：诊断包、周期报表、Windows 调度模式、路由拆分、红外相机驱动与桌面抓图界面。
- P417：统一 Windows 版本标识；EXE 与绿色 ZIP 双产物及文件校验；明确数据目录、旧库冲突保护和自启路径；生产库禁止自动填充演示数据。
- Windows 为唯一交付平台，历史鸿蒙兼容源码保留，不续建；真实设备兼容性仍需现场验收。

## P412 · Web 周报/月报预览及桌面构建修复（未发布）

- 修复「实时告警与多节点联邦」页错误连接其他标签页的三个未定义按钮，解决 Windows CI 在主窗口初始化时出现的 `NameError`。
- Web 只读大盘新增五个后台调度器运行状态及最近执行记录，以及本周/本月 Markdown 报告预览，复用已有 GET 接口；断线与异常响应显示不可用，不假报停机。
- 切换报告周期、关闭抽屉或连续刷新时取消旧请求并忽略迟到结果；报告以纯文本显示。新增 Python 真实 HTTP、桌面信号作用域检查和 Node 前端回放。
- 仍需 Windows PySide6 界面验证、PyInstaller 打包与可执行文件实机验证；200 REST 端点与 38 个只读 MCP 工具保持不变。

## P411 · 诊断支持包 v2（未发布）

- 管理员可导出每周、每月活动统计，屏柜 SLA 与 MTTR、五个调度器和端点分类快照。校验器兼容 v1。
- 诊断样本只保留必要台账列。客户端在写入前核对下载摘要。
- 首次使用需在本机初始化管理员。已部署的旧账号请手动更换密码。
- 更新 Windows 验证脚本，核对全部 200 条路由和 MCP 会话关闭结果。

# Changelog — momontum/office & CamLedger Pro / NetOps Desk

## [5.7.0] - 2026-12-20 (P406–P410 · 200-Endpoint Century-Double Milestone)

### 五大后台调度器模式编排引擎（P406）
- 新增 `scheduler_orchestrator.py`（`GET /api/v1/system/schedulers/profiles`、`POST /api/v1/system/schedulers/apply-profile`、`POST /api/v1/system/schedulers/batch`），内置 `day_ops`、`night_watch`、`maintenance_quiet`、`all_paused` 四套运行模式，支持 `dry_run` 预检与审计留痕。

### 全站周期运维周报/月报聚合与自动归档（P407）
- 新增 `periodic_ops_report.py`（`GET /api/v1/reports/periodic`、`GET /api/v1/reports/periodic/summary`、`POST /api/v1/reports/periodic/archive`），整合体检评分、汇集屏柜 SLA/MTTR、台账质量分、扩展字段违规、固件合规率与五调度器状态。

### Prometheus 屏柜 SLA/MTTR 指标与 200 端点整百封版（P408–P410）
- 扩展 `ir_observability.py` 新增 `ops_cabinet_availability_percent`、`ops_cabinet_mttr_minutes`、`ops_schedulers_running_total` 三项指标及 `GET /api/v1/observability/metrics/cabinet-summary`。
- 新增 `GET /api/v1/system/200-endpoints-signoff`、`GET /api/v1/system/endpoints/stats`、`GET /api/v1/mcp/tools/catalog` 与 `docs/V5_7_0_200_ENDPOINTS_SIGNOFF.md`。
- 治理目录正式达成 **200/200 整百端点**，注册第 **38 个只读 MCP 工具** `get_periodic_ops_report_summary`；冒烟门禁升级至 **154/154 项**，参数化回归矩阵扩容至 **558 组（合计 712 项离线一键实时校验）**。

## [5.6.0] - 2026-12-20 (P401–P405 · 190-Endpoint & 150-Check Gate Milestone)

### 告警工单自动触发排障 Runbook 联动引擎（P401）
- 新增 `runbook_auto_trigger.py` 与 SQLite Migration #24（`runbook_auto_triggers`、`runbook_auto_executions` 表，预置红外严重超温与摄像头离线自动诊断规则），提供 `GET/POST/DELETE /api/v1/runbooks/auto-triggers` 与 `POST /api/v1/runbooks/auto-triggers/evaluate`（支持 `dry_run` 预检、锁外诊断执行与幂等防重）。

### 汇集屏柜 SLA 可用率与 MTTR 报表 & 统一五调度器总览（P402–P404）
- 新增 `cabinet_sla_report.py`（`GET /api/v1/reports/cabinet-sla?format=json|markdown|csv`）与 `GET /api/v1/system/schedulers`。
- 局域网只读 Web 大盘 `/dashboard` 新增「屏柜 SLA/MTTR」侧边抽屉；治理目录正式达成 **190/190 整十端点**，注册第 **37 个只读 MCP 工具** `get_cabinet_sla_mttr_report`。

### 150 项冒烟门禁达成（P405）
- 冒烟门禁正式突破 **150/150 项**，参数化回归矩阵扩容至 **538 组（合计 688 项离线一键实时校验）**。

## [5.5.0] - 2026-12-20 (P396–P400 · 400-Phase Grand Milestone)

### 报告归档周期自动调度器与滚动清理（P396）
- 新增 `report_archive_scheduler.py` 与 `ops_report_archive.py` 删除/裁剪能力：支持 `GET/POST /api/v1/reports/archives/scheduler` 与 `DELETE /api/v1/reports/archives/{id}`，按周期自动归档 `ops_digest`/`firmware_plan`/`patrol` 并按 `keep_archives` 滚动清理旧归档。

### 局域网 Web 大盘 v5.5 与 P1–P400 终验封版（P397–P400）
- 局域网只读 Web 大盘 `/dashboard` 新增「历史归档检索」侧边抽屉（支持类型/关键词检索与 Markdown 正文预览）及摄像头台账「按标签过滤」下拉联动。
- 新增 `GET /api/v1/system/p400-signoff` 与 `docs/P400_GRAND_MILESTONE_SIGNOFF.md`；治理目录扩容至 **184/184 端点**，注册第 **36 个只读 MCP 工具** `get_p400_milestone_signoff`。
- 冒烟门禁升级至 **146/146 项**，参数化回归矩阵扩容至 **526 组（合计 672 项离线一键实时校验）**。

## [5.4.0] - 2026-12-20 (P391–P395 · 180-Endpoint Milestone)

### 巡检与运维合集报告归档及历史检索（P391）
- 新增 `ops_report_archive.py` 与 SQLite Migration #23（`ops_report_archives` 表）：支持将 `ops_digest`、`patrol`、`firmware_plan` 或 `custom` 报告一键快照归档并计算 SHA-256，提供按类型与关键词检索（`GET/POST /api/v1/reports/archives`、`GET /api/v1/reports/archives/{id}`）。

### 摄像头台账批量标签管理与按标签测活/导出（P392）
- 新增 `camera_tag_service.py` 与 `camera_tags` 表：支持 `add`/`remove`/`replace` 三种批量打标模式（`POST /api/v1/cameras/tags/batch`）、标签分布与点位筛选（`GET /api/v1/cameras/tags`）、按标签批量并发 TCP 测活（`POST /api/v1/cameras/tags/{tag}/probe`）与 UTF-8 BOM CSV 导出（`GET /api/v1/cameras/tags/{tag}/export/csv`）。

### 鸿蒙检修页联动与 180 端点整十收官（P393–P395）
- 鸿蒙 `MaintenanceCalendarPage.ets` 新增「固件转检修」一键按钮，`OpsGovernanceClient.ets` 补齐归档与标签查询接口。
- 治理目录正式达成 **180/180 端点**，注册第 **35 个只读 MCP 工具** `get_tags_and_archives_summary`；冒烟门禁升级至 **142/142 项**，参数化回归矩阵扩容至 **518 组（合计 660 项离线一键实时校验）**。

## [5.3.0] - 2026-12-20 (P386–P390 · 10 Desktop Tabs & 173 Endpoints)

### 固件升级计划一键转计划检修窗口（P386）
- 新增 `firmware_maintenance_bridge.py`（`POST /api/v1/cameras/firmware-audit/schedule-maintenance`）：按汇集屏柜升级批次批量生成 `maintenance_windows` 并自动联动 Alertmanager 告警静默，支持 `dry_run` 预检、屏柜过滤与同名活跃窗口幂等跳过。

### 桌面端第 10 标签页与 Web 固件整改计划抽屉（P387–P389）
- PySide6 桌面端新增 **Tab 10「值班排班与固件基线」**（`OncallAndFirmwareWidget`），提供当班路由预览、固件漂移一键建单、转计划检修窗口与整改计划导出；新增 `GET /api/v1/oncall/summary` 与 `GET /api/v1/system/desktop-tabs`。
- 局域网只读 Web 大盘 `/dashboard` 新增「固件整改计划」侧边抽屉。
- 治理目录扩容至 **173/173 端点**，注册第 **34 个只读 MCP 工具** `get_oncall_routing_summary`。

### 138 项冒烟门禁扩容（P390）
- 冒烟门禁升级至 **138/138 项**，参数化回归矩阵扩容至 **504 组（合计 642 项离线一键实时校验）**。

## [5.2.0] - 2026-12-20 (P381–P385 · 170 Endpoints)

### 值班排班动态外发告警路由（P381）
- 新增 `oncall_alert_router.py`（`GET /api/v1/oncall/route-preview`、`POST /api/v1/oncall/dispatch`）：按生效班次自动筛选匹配的企业 IM 外发通道并附带 `[@值班人 | 班次]` 提醒前缀，无匹配通道时优雅降级至全部启用通道。

### 固件/配置漂移一键建单与升级整改计划（P382–P384）
- 新增 `firmware_remediation_service.py`（`POST /api/v1/cameras/firmware-audit/tickets`、`GET /api/v1/cameras/firmware-audit/upgrade-plan?format=json|markdown`），支持 `dry_run` 预检、指纹幂等建单与按汇集屏柜分级排期。
- 鸿蒙 `MainTabsPage.ets` 新增「当班与固件合规」状态条；治理目录正式达成 **170/170 整十端点**，注册第 **33 个只读 MCP 工具** `get_firmware_upgrade_plan`。

### 134 项冒烟门禁扩容（P385）
- 冒烟门禁升级至 **134/134 项**，参数化回归矩阵扩容至 **498 组（合计 632 项离线一键实时校验）**。

## [5.1.0] - 2026-12-20 (P376–P380)

### 告警值班排班表与按班次外发路由（P376）
- 新增 `oncall_roster_service.py` 与 SQLite Migration #22（`oncall_shifts` 表，预置 `白班值守 08:00-20:00` 与 `夜班值守 20:00-08:00` 跨零点班次），提供 `GET/POST/DELETE /api/v1/oncall/shifts` 与按小时动态解析生效值班人/外发通道。

### 摄像头批量固件版本与配置基线巡检审计（P377–P379）
- 新增 `firmware_audit_service.py` 与 `camera_firmware_records` 表：提供 `GET/POST /api/v1/cameras/firmware-audit` 与 `GET /api/v1/cameras/firmware-audit/export/csv`，自动判定 `compliant` / `outdated` / `config_drift` / `outdated_and_drift` 状态并输出合规率。
- 局域网只读 Web 大盘 `/dashboard` 新增「当前值班 / 固件合规率」KPI 卡片；治理目录扩容至 **166/166 端点**，注册第 **32 个只读 MCP 工具** `get_oncall_and_firmware_overview`。

### 130 项冒烟门禁扩容（P380）
- 冒烟门禁升级至 **130/130 项**，参数化回归矩阵扩容至 **490 组（合计 620 项离线一键实时校验）**。

## [5.0.0] - 2026-12-20 (P371–P375 · 160-Endpoint Major Release)

### 一键可观测性部署包导出（P371）
- 新增 `observability_stack_bundle.py`（`GET /api/v1/observability/stack-bundle`）：单接口导出带 `SHA256SUMS.txt` 校验的 `momontum_observability_stack_v5.zip`，内置 `prometheus.yml`、`alertmanager.yml`、`alertmanager_rules_v4.yml`、`grafana_dashboard_v4.json`、`docker-compose.observability.yml` 与部署说明。

### 摄像头全生命周期关联时间线图谱（P372–P374）
- 新增 `camera_lifecycle_timeline.py`（`GET /api/v1/cameras/{id}/timeline`）：按点位 ID 聚合红外测温、Alertmanager 工单、SLA 超时升级、计划检修窗口与台账修订快照，统一按时间倒序呈现。
- 治理目录正式达成 **160/160 整十端点**，注册第 **31 个只读 MCP 工具** `get_camera_lifecycle_timeline`；同步更新 Inno Setup 安装脚本至 `5.0.0` 并新增 `docs/V5_0_0_RELEASE_OVERVIEW.md`。

### 126 项大版本冒烟门禁（P375）
- 冒烟门禁升级至 **126/126 项**，参数化回归矩阵扩容至 **478 组（合计 604 项离线一键实时校验）**。

## [4.9.0] - 2026-12-20 (P366–P370)

### 告警 SLA 超时升级后台守护调度器（P366）
- 新增 `escalation_scheduler.py` 与 `GET/POST /api/v1/alerts/escalation/scheduler`（`operator` 及以上可运行期热启停与调整扫描间隔，`server_close()` 自动优雅停机）。

### Alertmanager v4 全景规则 YAML 与 Web 大盘 v4.9（P367–P370）
- 新增 `alertmanager_rules_v4.py`（`GET /api/v1/observability/alertmanager/rules-v4?format=yaml|json`），覆盖红外预警/严重超温、离线点位、台账质量分降级、扩展字段违规、SLA 升级激增与快照配额 7 类核心规则。
- 局域网只读 Web 大盘 `/dashboard` 新增「SLA 升级记录」侧边抽屉与「下载 Grafana v4」一键导出按钮。
- 治理目录扩容至 **158/158 端点**，注册第 **30 个只读 MCP 工具** `get_escalation_scheduler_status`；冒烟门禁升级至 **122/122 项**，回归矩阵扩容至 **474 组（合计 596 项实时校验）**。

## [4.8.0] - 2026-12-20 (P361–P365)

### Grafana v4 全景运维仪表盘与 Prometheus 新指标（P361）
- 新增 `grafana_dashboard_v4.py`（`GET /api/v1/observability/grafana/dashboard-v4`），输出 9 面板 Grafana v4 JSON（含汇集屏柜变量、质量分仪表盘、字段违规、工单升级与 Top 热点趋势）。
- 扩展 `ir_observability.py` 新增 `ops_ledger_quality_score`、`ops_field_rule_violations_total`、`ops_alert_escalations_total` 三项指标。

### 告警工单 SLA 超时自动升级策略引擎（P362–P365）
- 新增 `alert_escalation_policy.py` 与 SQLite Migration #21（`alert_escalation_rules`、`alert_escalation_logs` 表，预置 `critical=15m` / `warning=60m` 规则）：支持按级别配置超时分钟数、幂等防重复升级、`dry_run` 预检并自动联动 SSE/企业 IM 外发通道。
- 治理目录扩容至 **155/155 端点**，注册第 **29 个只读 MCP 工具** `get_alert_escalation_status`；冒烟门禁升级至 **118/118 项**，回归矩阵扩容至 **468 组（合计 586 项实时校验）**。

## [4.7.0] - 2026-12-20 (P356–P360 · 150-Endpoint Milestone)

### 桌面端第 9 标签页「合规与字段规则」及规则删除（P356）
- 新增 `DELETE /api/v1/cameras/field-rules/{id}` 与 PySide6 **Tab 9 `ComplianceAndRulesWidget`**，支持可视化增删扩展字段校验规则并一键预检/回填默认值。

### 150 端点全景治理快照、Web 合规/主备卡片与 114 项门禁（P357–P360）
- 新增 `milestone_signoff.py`（`GET /api/v1/system/governance-snapshot`、`GET /api/v1/system/milestones`、`GET /api/v1/mcp/health`）与 `docs/P360_150_ENDPOINTS_SIGNOFF.md`。
- 局域网只读 Web 大盘 `/dashboard` 新增「合规总览 / 字段违规」与「联邦主备首选节点」实时 KPI 卡片。
- 治理目录正式达成 **150/150 端点**，注册第 **28 个只读 MCP 工具** `get_milestone_release_summary`；冒烟门禁升级至 **114/114 项**，回归矩阵扩容至 **458 组（合计 572 项实时校验）**。

## [4.6.0] - 2026-12-20 (P351–P355)

### 自定义扩展字段违规一键补默认值（P351）
- 新增 `field_rules_remediation.py`（`POST /api/v1/cameras/field-rules/remediate`）：支持 `dry_run` 预检与原子事务回填 `required`/`enum` 缺省值，正则违规保留人工复核。

### 联邦快照差异对比简报与合规总览（P352–P354）
- 新增 `federation_diff_report.py`（`GET /api/v1/federation/sync/diff/report`）与 `GET /api/v1/system/compliance-summary`（单锁原子采集，无嵌套重入死锁）；托盘动作新增 `field_compliance`。
- 治理目录扩容至 **146/146 端点**，注册第 **27 个只读 MCP 工具** `get_compliance_summary`。

### 冒烟门禁全量对齐 110 项（P355）
- 修复 `smoke_gatekeeper.py` 尾部注册锚点，将 `v3.9–v4.5` 已定义但漏挂载的 28 项校验与 `v4.6.0` 新增 4 项全部激活，实跑 **110/110 项全量冒烟门禁** + **450 组参数化回归矩阵**。

## [4.5.0] - 2026-12-20 (P346–P350)

### 台账自定义扩展字段校验规则与合规体检（P346）
- 新增 `ledger_field_rules.py` 与 SQLite Migration #20（`ledger_field_rules` 表）：支持 `required`/`regex`/`enum` 规则配置（`GET/POST /api/v1/cameras/field-rules`）与批量台账合规检查（`GET /api/v1/cameras/field-rules/validate`）。

### 联邦同步快照差异对比与鸿蒙总览联动（P347–P349）
- 新增 `federation_diff_service.py`（`GET /api/v1/federation/sync/diff`），对比相邻快照的节点上下线与告警漂移。
- 鸿蒙 `MainTabsPage.ets` 接入质量体检分与联邦趋势摘要；治理目录扩容至 **143/143 端点**，注册第 **26 个只读 MCP 工具** `validate_ledger_field_rules`；冒烟门禁升级至 **106 项**，回归矩阵扩容至 **442 组**。

## [4.4.0] - 2026-12-20 (P341–P345)

### 台账质量补录一键批量入库（P341）
- 新增 `qa_batch_apply_service.py`（`POST /api/v1/cameras/quality-remediation/apply`）：支持 `dry_run` 预检与原子事务批量补录孤立红外测温源，自动跳过非法 IP 与已入账点位。

### 联邦同步趋势与分卷续传状态持久化（P342–P344）
- 新增 `federation_trend_service.py`（`GET /api/v1/federation/sync/trends`）与 `chunked_state_store.py`（SQLite Migration #19 `chunk_resume_states` 表、`GET /api/v1/backup/resume-states`）。
- 新增 `GET /api/v1/system/capabilities-matrix`；治理目录扩容至 **139/139 端点**，注册第 **25 个只读 MCP 工具** `get_federation_sync_trends`；冒烟门禁升级至 **102 项**，回归矩阵扩容至 **434 组**。

## [4.3.0] - 2026-12-20 (P336–P340)

### 台账质量问题自动修复建议与 CSV 导出（P336）
- 新增 `ledger_qa_remediation.py`（`GET /api/v1/cameras/quality-remediation?format=json|csv`），针对非法 IP、重复 IP、通道冲突与孤立测温源生成分级修复建议与补录草稿。

### 联邦故障转移冷却防抖与切换历史（P337–P339）
- 新增 `failover_history_service.py` 与 SQLite Migration #18（`failover_events` 表）：支持冷却防抖抑制瞬时抖动、强制切主与历史查询（`GET /api/v1/federation/failover-events`、`POST /api/v1/federation/failover-evaluate`）。
- 新增 `GET /api/v1/system/migrations`；鸿蒙 `NetOpsDeskDiagnosticsPage.ets` 接入质量体检分与主备节点显示。
- 治理目录扩容至 **135/135 端点**，注册第 **24 个只读 MCP 工具** `get_failover_history`；冒烟门禁升级至 **98 项**，回归矩阵扩容至 **424 组**。

## [4.2.0] - 2026-12-20 (P331–P335)

### 多节点联邦健康权重评分与自动故障转移（P331）
- 新增 `federation_failover_service.py`（`GET /api/v1/federation/failover-plan`）：结合可达性、就绪状态、延迟、离线占比与越限数计算 0–100 健康权重分并自动选出主备故障转移节点。

### 台账与红外热点跨表质量审计 & 托盘动作清单（P332–P335）
- 新增 `ledger_quality_audit.py`（`GET /api/v1/cameras/quality-audit`）与 `GET /api/v1/system/tray-actions`。
- 治理目录扩容至 **131/131 端点**，注册第 **23 个只读 MCP 工具** `run_ledger_quality_audit`；冒烟门禁升级至 **94 项**，回归矩阵扩容至 **418 组**。

## [4.1.0] - 2026-12-20 (P326–P330)

### 离线同步差异预览会话与防重放合并（P326）
- 新增 `sync_preview_session.py` 与 SQLite Migration #17（`sync_preview_sessions`、`thermal_cabinet_overrides` 表）：校验 `envelope_sha256` 一致性并阻断重复合并。

### 红外阈值按汇集屏柜差异化覆写与分卷断点续传（P327–P328）
- 新增 `thermal_cabinet_overrides.py`（`GET/POST /api/v1/ir/profiles/cabinet-overrides`）与 `chunked_resume_service.py`（`POST /api/v1/backup/resume-chunked`）。

### 128 端点扩容与 90 项门禁（P329–P330）
- 治理目录扩容至 **128/128 端点**，注册第 **22 个只读 MCP 工具** `get_cabinet_threshold_overrides`；冒烟门禁升级至 **90 项**，回归矩阵扩容至 **412 组**。

## [4.0.0] - 2026-12-20 (P321–P325)

### 台账变更历史版本快照与一键回滚（P321）
- 新增 `ledger_history_service.py` 与 SQLite Migration #16（`ledger_revisions` 表）：修改或软删除台账前自动留存快照，支持 `GET /api/v1/cameras/revisions` 与 `POST /api/v1/cameras/revisions/{id}/rollback` 原子回滚（回滚前亦自动保存快照防误操作）。

### 多节点联邦冲突合并策略与增量同步回执（P322）
- 新增 `federation_merge_service.py`（`POST /api/v1/sync/merge`）：支持 `local_wins`、`remote_wins`、`merge_prefer_online` 三种策略合并加密包，并生成 SHA-256 同步回执。

### 122 端点扩容与 86 项门禁（P323–P325）
- 治理目录扩容至 **122/122 端点**，注册第 **21 个只读 MCP 工具** `get_ledger_revision_history`；冒烟门禁升级至 **86 项**，回归矩阵扩容至 **402 组**。

## [3.9.0] - 2026-12-20 (P316–P320)

### 离线同步包差异预览与冲突检测（P316）
- 新增 `sync_diff_service.py`（`POST /api/v1/sync/diff-preview`）：解密验签后不落库写入，逐条对比台账新增/更新/IP或状态冲突、知识库变更与阈值漂移。

### 红外测温多阈值模板库与全量运维合集报告（P317–P318）
- 新增 `thermal_profiles.py` 与 SQLite Migration #15（预置 `winter_normal` / `summer_peak` / `heavy_load` 模板，支持 `GET /api/v1/ir/profiles` 与 `POST /api/v1/ir/profiles/apply` 批量联动）。
- 新增 `ops_digest_bundle.py`（`GET /api/v1/reports/ops-digest`、`POST /api/v1/reports/ops-digest/export`），一键汇总体检、屏柜、温升趋势、交接班与巡检日报。

### 118 端点扩容与 82 项门禁（P319–P320）
- 治理目录扩容至 **118/118 端点**，注册第 **20 个只读 MCP 工具** `get_thermal_profiles_status`；冒烟门禁升级至 **82 项**，回归矩阵扩容至 **392 组**。

## [3.8.0] - 2026-12-20 (P311–P315)

### 多节点联邦后台周期同步调度器（P311）
- 新增 `federation_sync_scheduler.py` 与 SQLite Migration #14（`federation_snapshots` 表）：支持后台周期扇出聚合多节点在线率与告警、滚动留存快照及降级自动广播（`GET/POST /api/v1/federation/sync`）。

### 离线数据包分卷导出与无损重组校验（P312）
- 新增 `chunked_backup_service.py`（`POST /api/v1/backup/export-chunked`、`POST /api/v1/backup/verify-chunked`），按 KB 拆分为带分片 SHA-256 校验的归档 ZIP，支持篡改定位与无损重组。

### 桌面端第 8 标签页与 113 端点扩容（P313–P315）
- PySide6 桌面端新增 **Tab 8「交接班与联邦同步」**（`ShiftHandoverWidget`）；治理目录扩容至 **113/113 端点**，注册第 **19 个只读 MCP 工具** `get_federation_sync_status`；冒烟门禁升级至 **78 项**，回归矩阵扩容至 **384 组**。

## [3.7.0] - 2026-12-20 (P306–P310)

### 多值班员交接班日志与未闭环事项自动继承（P306）
- 新增 `shift_handover.py` 与 SQLite Migration #13（`shift_handovers` 表）：创建交接班时自动快照继承未闭环工单、活跃检修窗口与红外越限点位，支持接班人确认留痕（`GET/POST /api/v1/handovers`、`POST /api/v1/handovers/{id}/ack`）。

### 摄像头台账批量并发测活与双语/主题持久化（P307–P309）
- 新增 `camera_probe_service.py`（`POST /api/v1/cameras/probe-batch`），支持并发 TCP 探测与原子回写在线/离线状态。
- 扩展 `desktop/app_config.py` 与 `POST /api/v1/system/ui-preferences` 持久化双语（`zh-CN/en-US`）与主题（`light/dark`）。
- 治理目录扩容至 **109/109 端点**，注册第 **18 个只读 MCP 工具** `get_latest_shift_handover`；冒烟门禁升级至 **74 项**，回归矩阵扩容至 **376 组**。

## [3.6.0] - 2026-12-20 (P301–P305)

### 运维知识库多关键词相关性排序检索（P301）
- 新增 `kb_fts_search.py` 与 `GET /api/v1/kb/search/ranked`，支持 SQLite FTS5 检测与加权相关性评分（现象权重 3.0 / 方案权重 1.5 / 全词命中加分），自动返回带 `【关键词】` 高亮的排障片段。

### 计划检修维护窗口日历与自动告警静默联动（P302–P304）
- 新增 `maintenance_window.py` 与 SQLite Migration #12（`maintenance_windows` 表）：创建检修窗口时自动生成对应汇集屏柜的 Alertmanager 静默规则；检修结束调用 `POST /api/v1/maintenance/windows/{id}/complete` 自动撤销关联静默并恢复告警。
- 鸿蒙端新增 `MaintenanceCalendarPage.ets`；治理目录扩容至 **104/104 端点**，注册第 **17 个只读 MCP 工具** `list_maintenance_windows`；冒烟门禁升级至 **70 项**，回归矩阵扩容至 **366 组**。

## [3.5.0] - 2026-12-20 (P296–P300 · Century 100-Endpoint Release)

### 红外温升趋势异常检测与双次巡检对比（P296）
- 新增 `ir_trend_analyzer.py`：`GET /api/v1/ir/trends`、`GET /api/v1/ir/trends/anomalies` 自动计算各点位起止温升幅度、最大单步跳变与距阈值余量，输出 `over_threshold/rapid_rise/rising/stable/cooling` 趋势分级；`GET /api/v1/patrol/compare` 对比历次巡检在线率、抓图失败与告警变化。

### 系统配置查验与离线升级预检引擎（P297–P298）
- 新增 `upgrade_preflight.py`：`GET /api/v1/system/config`（脱敏运行态配置）、`GET /api/v1/system/upgrade-preflight`（6 项离线升级预检）与 `GET /api/v1/system/overview`（全景运行态一次拉取）；新增 `POST /api/v1/mcp/sessions/prune` 手动清理 MCP 会话。
- 治理契约正式达成 **100 / 100 整百端点**，注册第 **16 个只读 MCP 工具** `analyze_ir_temperature_trends`。

### 鸿蒙主导航框架、Windows 安装向导与 66 项整百门禁（P299–P300）
- 鸿蒙端新增 `MainTabsPage.ets` 四标签统一导航框架；新增 Windows Inno Setup 安装脚本 `packaging/momontum_office_setup.iss` 与 `docs/P300_CENTURY_RELEASE_SUMMARY.md`。
- 冒烟门禁升级至 **66 项**，参数化回归矩阵扩容至 **358 组（合计 424 项离线一键实时校验）**。

## [3.4.0] - 2026-12-20 (P291–P295)

### 告警总线与企业 IM 外发通道自动异步联动（P291）
- 升级 `realtime_alert_hub.py` 新增 `AlertOutboundBridge`（有界队列 + 单工作线程非阻塞派发），`RealtimeAlertHub.publish()` 自动联动投递至所有启用的企业微信/钉钉/飞书通道。
- 新增 `GET/POST /api/v1/notifications/bridge` 支持运行期启停与最低推送级别（`info/warning/critical`）热配置。

### 台账/红外测温 CSV 批量导出与按汇集屏柜联合统计报表（P292）
- 新增 `reporting_export_service.py`：
  - `GET /api/v1/cameras/export/csv` 导出全量台账 UTF-8 BOM CSV（自动聚合自定义扩展列并强制 **`备注` 固定置尾**，可直接反向通过导入预校验）。
  - `GET /api/v1/ir/hotspots/export/csv` 导出红外测温明细与越限状态 CSV。
  - `GET /api/v1/reports/cabinet-summary?format=json|csv|markdown` 按汇集屏柜联合统计在线率、最高红外温、越限点数与未闭环工单数。

### PySide6 第 7 标签页与 93 端点扩容（P293–P295）
- 桌面端新增 **Tab 7「外发通道与自动热备」**（`NotificationAndBackupWidget`），支持一键启停自动外发、重放队列、立即热备与导出台账/屏柜报表。
- 治理目录扩容至 **93/93 端点**，注册第 **15 个只读 MCP 工具** `get_cabinet_summary_report`；冒烟门禁升级至 **62 项**，回归矩阵扩容至 **344 组**。

## [3.3.0] - 2026-12-20 (P286–P290)

### 企业微信 / 钉钉 / 飞书局域网告警外发通道（P286）
- 新增 `outbound_notifier.py` 与 SQLite Migration #11（`notification_channels`、`notification_outbox` 表），支持 `wecom`、`dingtalk`、`feishu`、`generic` 模板渲染、局域网/受信任企业 IM 官方 HTTPS 域名白名单防 SSRF、每分钟滑动窗口限流防告警风暴及失败队列重放/死信转储。

### 定时自动脱敏热备策略（P287）
- 新增 `backup_scheduler.py` 与 `GET/POST /api/v1/backup/scheduler`，支持后台按周期自动生成带 SHA-256 的脱敏热备 ZIP 并按 `keep_last` 自动滚动清理旧备份，注册第 **14 个只读 MCP 工具** `get_backup_scheduler_status`。

### 局域网只读 Web 大盘 v3.3 与 88 端点扩容（P288–P290）
- 升级 `web_dashboard.py`（`GET /dashboard`）：新增「最新巡检日报在线阅读」与「持久化安全审计日志只读摘要」侧边抽屉面板，首页 KPI 新增外发通道数与自动热备留存份数实时显示。
- 治理目录扩容至 **88/88 端点**，冒烟门禁升级至 **58 项全量校验**，回归矩阵扩容至 **334 组**。

## [3.2.0] - 2026-12-20 (P281–P285)

### SQLite 持久化安全审计日志与 CSV 导出（P281）
- 新增 SQLite Migration #10（`audit_logs` 表及复合索引，自动滚动留存最近 5,000 条防止磁盘膨胀），重启后完整保留历史登录、台账变更、RBAC 解锁与导出审计记录。
- 升级 `GET /api/v1/governance/audit-logs` 支持 `actor`/`action`/`outcome`/`since_ts`/`offset` 过滤分页；新增 `GET /api/v1/governance/audit-logs/export` 供管理员导出 UTF-8 BOM CSV（兼容 Windows Excel）。

### 定时巡检调度器动态启停与运行期热配置（P282）
- 新增 `GET/POST /api/v1/patrol/scheduler`（`operator` 及以上可运行期热配置 `enabled`、`interval_sec` 与 `default_driver`），`OpsGovernanceHttpServer.server_close()` 自动优雅停止后台巡检线程。
- 新增第 **13 个只读 MCP 工具** `get_patrol_scheduler_status`；桌面端 Tab 6 新增「启停周期巡检」与「导出审计 CSV」快捷按钮。

### 鸿蒙 Next MCP 排障助手页与 81 端点扩容（P283–P285）
- 鸿蒙端新增 `McpAssistantPage.ets`（直连 `getMcpCapabilities`、`mcpGetPrompt`、`mcpReadResource`，一键渲染 3 个标准化运维排障 Prompt 与速览 5 个只读资源 URI）。
- 治理目录扩容至 **81/81 端点**，冒烟门禁升级至 **54 项全量校验**，回归矩阵扩容至 **320 组**。

## [3.1.0] - 2026-12-20 (P276–P280)

### SQLite RBAC 用户持久化与登录防爆破锁定（P276）
- 新增 SQLite Migration #9（`rbac_users` 表），`AdminAuthManager` 自动加载并落盘 PBKDF2-HMAC-SHA256 盐、哈希与角色，服务重启后自定义账号及改密结果不丢失。
- 新增登录防爆破保护：连续 5 次密码错误自动触发账户锁定，返回 `429 ACCOUNT_LOCKED` 及 `Retry-After` 响应头；新增 `POST /api/v1/auth/unlock` 供管理员提前解锁并审计留痕。

### MCP Resources & Prompts 协议完整补齐（P277）
- 新增 `mcp_resources_prompts.py`，在 Streamable HTTP MCP 服务端补齐 `resources/list`、`resources/read`（暴露 5 个只读 URI：台账、Top-5 热点、Prometheus 指标、全站体检、最新巡检日报）及 `prompts/list`、`prompts/get`（3 个实时数据注入的红外排障/交接简报/离线恢复 Prompt 模板）。
- 新增 `GET /api/v1/mcp/capabilities`，治理契约正式达成 **78/78 全量端点**。

### 局域网只读 Web 大盘 v3.1 与 50 项冒烟门禁（P278–P280）
- 升级 `web_dashboard.py`（`GET /dashboard`）：新增全站健康评分卡片与徽章、TLS/HTTP 协议徽章、摄像头台账即时搜索与在线/离线筛选栏，以及 MCP 能力（12 Tools / 5 Resources / 3 Prompts）状态条。
- 冒烟门禁扩容至 **50 项全量校验**，回归矩阵扩容至 **314 组**。

## [3.0.0] - 2026-12-20 (P271–P275)

### RBAC 三级角色细粒度权限体系（P271）
- 升级 `admin_auth.py` 支持 **`viewer` / `operator` / `admin`** 三级角色隔离：
  - `viewer` 仅允许只读与身份自检（`GET /api/v1/auth/me`）；
  - `operator` 可执行抓图采集、定时巡检、Runbook 排障、工单确认/解决及检修静默窗口管理；
  - `admin` 独占台账/知识库变更、脱敏热备、加密同步、存储清理、联邦节点、RBAC 用户管理（`GET/POST /api/v1/auth/users`）与一键支持包导出。
- 越权调用统一返回 `403 INSUFFICIENT_ROLE` 并写入安全审计日志。

### 局域网 TLS 自签名证书与 HTTPS 加密传输（P272）
- 新增 `tls_manager.py`，支持仅限局域网 SAN 的自签名 RSA 2048 证书生成（拦截公网 IP）、指纹查验与 `TLSv1.2+` 服务端包装；桌面端入口新增 `--tls-cert` / `--tls-key` 开关与 `GET /api/v1/security/tls-status`。

### 全站 8 维度健康体检与一键诊断支持包 Support Bundle（P273–P275）
- 新增 `support_bundle.py`，提供 `GET /api/v1/diagnostics/health-check`（0–100 分 / A–D 等级）与 `POST /api/v1/diagnostics/support-bundle`（汇总体检、策略、TLS、抓图诊断、留存状态、审计日志与脱敏热备 ZIP + 每文件 SHA-256 清单）。
- 治理目录扩容至 **76/76 端点**，注册第 **12 个只读 MCP 工具** `get_site_health_check`；桌面端顶部新增「一键诊断支持包」按钮；冒烟门禁升级至 **46 项**，回归矩阵扩容至 **310 组**。

## [2.9.0] - 2026-12-20 (P266–P270)

### 运维排障 Runbook 自动化工作流引擎（P266）
- 新增 `runbook_engine.py` 与 SQLite Migration #8（`runbook_executions` 表），支持按 Alertmanager 工单或摄像头点位一键触发「上下文定位 -> 抓图静态诊断 -> 现场抓图测温复核 -> 知识库排障匹配 -> 生成 Markdown 处置单草稿」自动化流水线。

### 离线跨机房双向认证加密同步包（P267）
- 新增 `sync_bundle_service.py`（纯标准库 Encrypt-then-MAC：`PBKDF2-HMAC-SHA256` 120,000 轮密钥派生 + `SHA256-CTR` + `HMAC-SHA256` 认证），支持台账、知识库与红外阈值跨机房离线摆渡、`dry_run` 预检、幂等 Upsert 合并及错误口令/字节篡改 403 阻断。

### 局域网零安装轻量只读 Web 大盘与 70 端点扩容（P268–P270）
- 新增 `web_dashboard.py`（`GET /dashboard`），局域网任意浏览器零安装直连查看 70 端点状态、红外 Top-5 热点、台账、工单与实时 SSE 告警推送流；桌面端顶部新增「打开 Web 只读大盘」快捷按钮。
- 治理目录扩容至 **70/70 端点**，新增第 11 个只读 MCP 工具 `list_runbook_executions`；冒烟门禁升级至 **42 项全量校验**，回归矩阵扩容至 **298 组**。

## [2.8.0] - 2026-12-20 (P261–P265)

### 快照与巡检留存滚动清理防爆盘（P261）
- 新增 `retention_policy.py`、`GET /api/v1/storage/retention/status` 与 `POST /api/v1/storage/retention/cleanup`（支持 `dry_run` 预检、留存天数 + MB 配额双淘汰、巡检历史裁减及 `realpath` 路径越权防护）。

### 全链路 Prometheus / Alertmanager / Grafana v3 联动（P262–P263）
- `/metrics` 新增 `ops_alert_tickets_total`、`ops_alert_silences_active`、`ops_patrol_last_healthy`、`ops_patrol_last_capture_ok/failed` 与 `ops_snapshot_storage_bytes` 指标族。
- Alertmanager 规则扩展至 5 条（新增工单积压 `AlertTicketBacklogHigh` 与巡检抓图失败 `PatrolCaptureFailureDetected`）；Grafana 看板升级至 v3 6 面板（保持稳定 `uid` 兼容既有书签）。
- 治理目录扩容至 **64/64 端点**，新增第 10 个只读 MCP 工具 `get_storage_retention_status`。

### 鸿蒙 Next 工单处置与日报预览页 & 38 项门禁（P264–P265）
- 鸿蒙端新增 `PatrolReportTicketPage.ets`（最新巡检日报 Markdown 预览、快照存储状态条、内存态局域网管理员认证与一键工单 `ACK/RESOLVE`）；桌面端 Tab 6 新增「快照清理预检」按钮。
- 冒烟门禁升级至 **38 项全量校验**，回归矩阵扩容至 **286 组**。

## [2.7.0] - 2026-12-20 (P256–P260)

### 定时巡检调度器与自动化巡检日报（P256）
- 新增 `patrol_scheduler.py` 与 SQLite Migration #7（`patrol_runs` 表），支持后台周期/手动单次全量巡检（自动抓图测温、故障诊断与知识库排障建议关联）。
- 支持按运行 ID 导出 **Markdown** 与 **防 XSS 转义 HTML** 巡检日报（`GET /api/v1/patrol/runs/{id}/report`）。

### Alertmanager Webhook 双向闭环、工单流转与静默窗口（P257–P258）
- 新增 `alert_ticket_service.py` 与 `alert_tickets` / `alert_silences` 表，接收标准 Alertmanager v4 Webhook（支持共享密钥、指纹幂等去重、自动静默抑制与 `resolved` 自动闭环）。
- 治理目录扩容至 **60/60 端点**（OpenAPI 3.1.0 同步），新增 2 个只读 MCP 工具（`get_latest_patrol_report`、`list_alert_tickets`，总计 9 个 MCP 工具）。

### Windows 后台服务管理与桌面第 6 标签页（P259–P260）
- 新增 `scripts/manage_windows_service.ps1`（支持原生 `TaskScheduler` 与 `NSSM` 双引擎一键安装/巡检/卸载，强制局域网绑定防线）。
- PySide6 桌面端新增 **第 6 标签页「定时巡检与告警工单」**（`PatrolAndTicketsWidget`）；冒烟门禁升级至 **34 项全量校验**。

## [2.6.0] - 2026-12-20 (P249–P255)

### 工业红外相机抓图适配器与熔断保护（P249）
- 新增 `ir_camera_adapter.py`，支持 **Hikvision ISAPI**、**通用 RTSP-FFmpeg（无 shell 防注入）** 与 **可控热成像仿真器** 三类插件驱动。
- 内置单相机熔断器（连续失败达阈值自动熔断返回 `CAPTURE_CIRCUIT_OPEN`）及自动故障分类，抓图测温自动落库并触发越限告警。

### SSE 实时告警广播中心与鸿蒙端流式推送（P250, P253）
- 新增 `realtime_alert_hub.py` 与 `GET /api/v1/events/stream`、`GET /api/v1/events/recent`，支持单调事件 ID、`Last-Event-ID` 断点续传与心跳保活。
- 超温采样、相机离线切换、抓图失败、多节点降级自动实时推送至桌面端与鸿蒙 `OpsAlertStreamClient.ets`（基于 `@kit.NetworkKit` `requestInStream` 指数退避重连）。

### 局域网多节点联邦巡检聚合（P251, P252, P254, P255）
- 新增 `multi_node_aggregator.py` 与 SQLite Migration #6（`federation_nodes` 表），强制局域网 CIDR 白名单阻断 SSRF，支持多站并行扇出汇总跨站在线率与 Top-5 超温告警。
- 治理目录扩展至 **52/52 全量端点**（OpenAPI 3.1.0 同步），新增 2 个只读 MCP 工具（共 7 个）；PySide6 桌面端新增「实时告警与多节点联邦」第 5 标签页；冒烟门禁升级至 **30 项全量校验**。

## [2.5.0] - 2026-12-20 (GA, P201–P240)

### 安全与治理（P201–P206, P212, P221–P223）
- 落地局域网 CIDR 白名单、防 DNS Rebinding Origin 守卫、1 MiB 载荷限制、默认只读防线与 8 项安全响应头。
- 完成 **45/45 全部治理端点**契约注册、OpenAPI 3.1.0 导出及实时 HTTP 2xx 路由矩阵覆盖。
- 落地 `PBKDF2-HMAC-SHA256`（120,000 轮）管理员鉴权、短期 Bearer Token 与安全审计日志。

### Streamable HTTP MCP 与红外测温可观测性（P202, P207–P208, P217–P218, P237）
- 实现 MCP `2025-03-26` Streamable HTTP Server（JSON / `text/event-stream` SSE 双模式、`Mcp-Session-Id` 生命周期与 TTL 自动回收）。
- 内置 5 个只读运维 MCP 工具：`query_camera_ledger`、`get_top_ir_hotspots`、`search_ops_kb`、`get_governance_summary`、`diagnose_ir_capture`。
- 暴露标准 Prometheus `/metrics`，支持一键导出 Alertmanager 3 级告警规则 YAML 与 Grafana 4 面板看板 JSON。
- 落地红外抓图失败自动诊断引擎（`IR-09`），支持被动扫描与主动 TCP/RTSP 端口探测。

### 台账治理、SQLite 迁移与热备（P211, P216, P228, P236）
- 台账 CSV 模板强制 UTF-8 BOM 编码与 **`备注` 固定置尾**，支持任意自定义扩展字段及原子事务批量导入。
- 支持从旧版 `v4.2` 台账 SQLite 数据库原地幂等无损升迁（迁移前自动 `.bak` 备份 + WAL 性能索引）。
- 基于 SQLite Online Backup API 实现脱敏热备 ZIP 导出（IP 与敏感凭据脱敏 + `manifest.json` SHA-256 校验）。

### Windows 10 x64 桌面端与 CI 打包（P213, P219, P226–P227, P231–P234, P239）
- PySide6 4 标签页桌面工作台（红外 Top-5 热点 / 台账 CRUD / 运维知识库 / 抓图诊断），支持系统托盘驻留、免 UAC 开机自启与原子配置文件。
- GitHub Actions `windows-latest` 全自动流水线：全量 `pytest` -> 24 项冒烟门禁 -> PyInstaller 出 `.exe` -> PowerShell 真实 `--headless` 启动验包 -> 生成 `SHA256SUMS.txt` 与 `release_manifest.json`。

### 鸿蒙 Next 客户端（P209, P214, P224, P233, P238）
- 提供 `OpsGovernanceClient.ets`（强校验局域网段）、`OpsHostStore.ets`（多主机持久化 + 离线快照缓存）。
- 提供 `CamLedgerDashboardPage.ets` 与 `NetOpsDeskDiagnosticsPage.ets` 双端巡检与诊断页面，弱网/断网自动降级展示本地快照。
