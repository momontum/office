"""P206: 200 端点治理 API 契约注册中心、一致性校验与 OpenAPI 3.1.0 导出器"""
from __future__ import annotations

from app_version import APP_VERSION

from dataclasses import asdict, dataclass
from typing import Any, Dict, List, Tuple


@dataclass(frozen=True)
class EndpointContract:
    id: str
    method: str
    path: str
    domain: str
    summary: str
    read_only: bool = True
    auth: str = "lan_only"  # lan_only | bearer_admin | lan_session
    implemented_phase: str = "P206"


GOVERNANCE_ENDPOINTS: Tuple[EndpointContract, ...] = (
    # 1. Probe & Health (5)
    EndpointContract("PRB-01", "GET", "/api/v1/healthz", "probe", "进程存活探针", True, "lan_only", "P200"),
    EndpointContract("PRB-02", "GET", "/api/v1/readyz", "probe", "SQLite 与 MCP 就绪探针", True, "lan_only", "P200"),
    EndpointContract("PRB-03", "GET", "/api/v1/livez", "probe", "事件循环与工作线程活性检查", True, "lan_only", "P206"),
    EndpointContract("PRB-04", "GET", "/api/v1/version", "probe", "构建版本与里程碑元信息", True, "lan_only", "P206"),
    EndpointContract("PRB-05", "GET", "/metrics", "observability", "Prometheus 指标暴露端点", True, "lan_only", "P207"),

    # 2. Governance & Security Audit (7)
    EndpointContract("GOV-01", "GET", "/api/v1/governance/routes", "governance", "查询全量 200 端点治理目录", True, "lan_only", "P203"),
    EndpointContract("GOV-02", "GET", "/api/v1/governance/openapi.json", "governance", "导出 OpenAPI 3.1.0 规范", True, "lan_only", "P206"),
    EndpointContract("GOV-03", "GET", "/api/v1/governance/policy", "governance", "查看当前安全策略与只读开关", True, "lan_only", "P206"),
    EndpointContract("GOV-04", "GET", "/api/v1/governance/audit-logs", "governance", "分页查询审计日志", True, "lan_only", "P206"),
    EndpointContract("GOV-05", "GET", "/api/v1/governance/smoke-status", "governance", "获取最近一次冒烟门禁结果", True, "lan_only", "P206"),
    EndpointContract("GOV-06", "POST", "/api/v1/governance/smoke-run", "governance", "手动触发内部冒烟巡检", False, "bearer_admin", "P206"),
    EndpointContract("GOV-07", "GET", "/api/v1/governance/summary", "governance", "治理大盘汇总指标", True, "lan_only", "P206"),

    # 3. Camera Ledger & Cabinet Mapping (10)
    EndpointContract("CAM-01", "GET", "/api/v1/cameras", "ledger", "按汇集屏柜/状态查询摄像头台账（支持游标分页和关键词）", True, "lan_only", "P203"),
    EndpointContract("CAM-02", "GET", "/api/v1/cameras/{id}", "ledger", "查询单个摄像头详情", True, "lan_only", "P206"),
    EndpointContract("CAM-03", "POST", "/api/v1/cameras", "ledger", "新增摄像头台账记录 / 批量编辑预览、提交与撤销", False, "bearer_admin", "P206"),
    EndpointContract("CAM-04", "PUT", "/api/v1/cameras/{id}", "ledger", "更新摄像头台账与备注", False, "bearer_admin", "P206"),
    EndpointContract("CAM-05", "DELETE", "/api/v1/cameras/{id}", "ledger", "软删除摄像头记录", False, "bearer_admin", "P206"),
    EndpointContract("CAM-06", "GET", "/api/v1/cameras/cabinets", "ledger", "按汇集屏柜分组统计摄像头数量", True, "lan_only", "P206"),
    EndpointContract("CAM-07", "GET", "/api/v1/cameras/offline", "ledger", "快捷获取离线摄像头清单", True, "lan_only", "P206"),
    EndpointContract("CAM-08", "GET", "/api/v1/cameras/export/template", "ledger", "下载台账标准 Excel/CSV 导入模板", True, "lan_only", "P206"),
    EndpointContract("CAM-09", "POST", "/api/v1/cameras/import/preview", "ledger", "台账批量导入前预校验", False, "bearer_admin", "P206"),
    EndpointContract("CAM-10", "POST", "/api/v1/cameras/import/commit", "ledger", "提交台账批量导入事务", False, "bearer_admin", "P206"),

    # 4. IR Thermometry & Observability (9)
    EndpointContract("IR-01", "GET", "/api/v1/ir/hotspots", "telemetry", "获取红外测温 Top-N 热点", True, "lan_only", "P203"),
    EndpointContract("IR-02", "GET", "/api/v1/ir/hotspots/alerts", "telemetry", "获取越限红外告警列表", True, "lan_only", "P207"),
    EndpointContract("IR-03", "GET", "/api/v1/ir/cameras/{id}/history", "telemetry", "查询指定通道红外温度曲线", True, "lan_only", "P207"),
    EndpointContract("IR-04", "POST", "/api/v1/ir/samples", "telemetry", "上报红外测温采样点", False, "bearer_operator", "P207"),
    EndpointContract("IR-05", "GET", "/api/v1/ir/thresholds", "telemetry", "查询各屏柜测温阈值配置", True, "lan_only", "P207"),
    EndpointContract("IR-06", "PUT", "/api/v1/ir/thresholds/{id}", "telemetry", "修改测温告警阈值", False, "bearer_admin", "P207"),
    EndpointContract("IR-07", "GET", "/api/v1/ir/alertmanager-rules", "observability", "生成 Alertmanager 红外告警规则 YAML", True, "lan_only", "P207"),
    EndpointContract("IR-08", "GET", "/api/v1/ir/grafana-dashboard", "observability", "生成 Grafana 红外监控看板 JSON", True, "lan_only", "P207"),
    EndpointContract("IR-09", "GET", "/api/v1/ir/capture-diagnostics", "telemetry", "红外抓图故障排查诊断报告", True, "lan_only", "P207"),

    # 5. Ops Knowledge Base (6)
    EndpointContract("KB-01", "GET", "/api/v1/kb/articles", "knowledge_base", "检索运维问题与解决方案知识库", True, "lan_only", "P206"),
    EndpointContract("KB-02", "GET", "/api/v1/kb/articles/{id}", "knowledge_base", "查看单条运维排障方案", True, "lan_only", "P206"),
    EndpointContract("KB-03", "POST", "/api/v1/kb/articles", "knowledge_base", "新增运维排障知识条目", False, "bearer_admin", "P206"),
    EndpointContract("KB-04", "PUT", "/api/v1/kb/articles/{id}", "knowledge_base", "更新运维知识条目", False, "bearer_admin", "P206"),
    EndpointContract("KB-05", "DELETE", "/api/v1/kb/articles/{id}", "knowledge_base", "归档或删除知识条目", False, "bearer_admin", "P206"),
    EndpointContract("KB-06", "GET", "/api/v1/kb/categories", "knowledge_base", "获取知识库分类统计", True, "lan_only", "P206"),

    # 6. Streamable HTTP MCP & Sessions (4)
    EndpointContract("MCP-01", "POST", "/mcp", "mcp", "Streamable HTTP MCP JSON-RPC 2.0 入口（支持 JSON/SSE）", True, "lan_session", "P202"),
    EndpointContract("MCP-02", "DELETE", "/mcp", "mcp", "显式销毁 MCP Session", True, "lan_session", "P202"),
    EndpointContract("MCP-03", "GET", "/api/v1/mcp/sessions", "mcp", "查询活跃 MCP 会话统计", True, "lan_only", "P206"),
    EndpointContract("MCP-04", "GET", "/api/v1/mcp/tools", "mcp", "列出已注册只读 MCP 工具契约", True, "lan_only", "P206"),

    # 7. Admin Auth & Backup/Sync (4)
    EndpointContract("ADM-01", "POST", "/api/v1/auth/login", "auth", "管理员凭据校验并签发短期 Token", False, "lan_only", "P206"),
    EndpointContract("ADM-02", "POST", "/api/v1/auth/logout", "auth", "注销当前管理员会话", False, "bearer_admin", "P206"),
    EndpointContract("ADM-03", "GET", "/api/v1/backup/sqlite-meta", "backup", "查看 SQLite WAL 状态与快照校验和", True, "lan_only", "P206"),
    EndpointContract("ADM-04", "POST", "/api/v1/backup/export", "backup", "导出只读 SQLite 脱敏备份包", False, "bearer_admin", "P206"),

    # 8. v2.6.0 Industrial Capture Adapter, SSE Alert Hub & Multi-Node Federation (7)
    EndpointContract("IR-10", "POST", "/api/v1/ir/capture/run", "telemetry", "触发工业红外相机抓图/测温采集（带熔断保护）", False, "bearer_operator", "P249"),
    EndpointContract("EVT-01", "GET", "/api/v1/events/stream", "realtime", "SSE 实时告警推送流（支持 Last-Event-ID 续传）", True, "lan_only", "P250"),
    EndpointContract("EVT-02", "GET", "/api/v1/events/recent", "realtime", "查询近期实时告警环形缓冲事件", True, "lan_only", "P250"),
    EndpointContract("FED-01", "GET", "/api/v1/federation/nodes", "federation", "列出已登记局域网多节点运维工作台", True, "lan_only", "P251"),
    EndpointContract("FED-02", "POST", "/api/v1/federation/nodes", "federation", "登记或更新局域网巡检对端节点（防 SSRF）", False, "bearer_admin", "P251"),
    EndpointContract("FED-03", "GET", "/api/v1/federation/summary", "federation", "并发扇出聚合多节点在线率与跨站红外告警", True, "lan_only", "P251"),
    EndpointContract("FED-04", "DELETE", "/api/v1/federation/nodes/{id}", "federation", "移除已登记多节点巡检目标", False, "bearer_admin", "P251"),

    # 9. v2.7.0 Patrol Scheduler, Daily Reports & Alertmanager Webhook Ticketing (8)
    EndpointContract("PAT-01", "POST", "/api/v1/patrol/run", "patrol", "手动触发单次全量巡检并生成 Markdown/HTML 日报", False, "bearer_operator", "P256"),
    EndpointContract("PAT-02", "GET", "/api/v1/patrol/runs", "patrol", "分页查询历史定时巡检记录与调度器状态", True, "lan_only", "P256"),
    EndpointContract("PAT-03", "GET", "/api/v1/patrol/runs/{id}/report", "patrol", "导出指定巡检日报（支持 markdown / html / json）", True, "lan_only", "P256"),
    EndpointContract("ALT-01", "POST", "/api/v1/webhooks/alertmanager", "alerting", "接收 Alertmanager Webhook 告警并幂等创建/关闭工单", True, "lan_only", "P257"),
    EndpointContract("ALT-02", "GET", "/api/v1/alerts/tickets", "alerting", "按状态查询告警工单列表", True, "lan_only", "P257"),
    EndpointContract("ALT-03", "POST", "/api/v1/alerts/tickets/{id}/ack", "alerting", "值班员确认或解决告警工单", False, "bearer_operator", "P257"),
    EndpointContract("ALT-04", "GET", "/api/v1/alerts/silences", "alerting", "查询当前生效告警静默窗口", True, "lan_only", "P257"),
    EndpointContract("ALT-05", "POST", "/api/v1/alerts/silences", "alerting", "新增检修期临时告警静默窗口", False, "bearer_operator", "P257"),

    # 10. v2.8.0 Storage Retention Cleanup, Latest Report Shortcut & Silence Revocation (4)
    EndpointContract("RET-01", "GET", "/api/v1/storage/retention/status", "storage", "查看抓图快照磁盘占用与巡检留存配额状态", True, "lan_only", "P261"),
    EndpointContract("RET-02", "POST", "/api/v1/storage/retention/cleanup", "storage", "执行快照与历史巡检滚动清理（支持 dry_run 预检）", False, "bearer_admin", "P261"),
    EndpointContract("PAT-04", "GET", "/api/v1/patrol/latest/report", "patrol", "快捷获取最近一次巡检日报（markdown / html / json）", True, "lan_only", "P263"),
    EndpointContract("ALT-06", "DELETE", "/api/v1/alerts/silences/{id}", "alerting", "提前撤销指定告警静默窗口", False, "bearer_operator", "P263"),

    # 11. v2.9.0 Runbook Automation, Encrypted Offline Sync & Local Web Dashboard (6)
    EndpointContract("RUN-01", "POST", "/api/v1/runbooks/execute", "runbook", "触发自动化排障 Runbook 工作流并生成处置单草稿", False, "bearer_operator", "P266"),
    EndpointContract("RUN-02", "GET", "/api/v1/runbooks/executions", "runbook", "分页查询历史 Runbook 执行记录", True, "lan_only", "P266"),
    EndpointContract("RUN-03", "GET", "/api/v1/runbooks/executions/{id}", "runbook", "查看单条 Runbook 执行步骤与 Markdown 处置单", True, "lan_only", "P266"),
    EndpointContract("SYN-01", "POST", "/api/v1/sync/export", "sync", "导出离线跨机房认证加密同步摆渡包", False, "bearer_admin", "P267"),
    EndpointContract("SYN-02", "POST", "/api/v1/sync/import", "sync", "解密验签并幂等合并离线同步摆渡包（支持 dry_run）", False, "bearer_admin", "P267"),
    EndpointContract("WEB-01", "GET", "/dashboard", "web_ui", "局域网零安装轻量只读 Web 运维大盘", True, "lan_only", "P268"),

    # 12. v3.0.0 RBAC Identity Management, TLS Security & Full-Site Support Bundle (6)
    EndpointContract("ADM-05", "GET", "/api/v1/auth/me", "auth", "查询当前 Bearer Token 归属账号与 RBAC 角色", True, "bearer_any", "P271"),
    EndpointContract("ADM-06", "GET", "/api/v1/auth/users", "auth", "列出系统内 RBAC 账号与角色清单（脱敏无哈希）", True, "bearer_admin", "P271"),
    EndpointContract("ADM-07", "POST", "/api/v1/auth/users", "auth", "创建或更新 RBAC 账号密码与角色", False, "bearer_admin", "P271"),
    EndpointContract("SEC-01", "GET", "/api/v1/security/tls-status", "security", "查询当前局域网 HTTPS/TLS 状态与证书 SHA-256 指纹", True, "lan_only", "P272"),
    EndpointContract("DIA-01", "GET", "/api/v1/diagnostics/health-check", "diagnostics", "执行 8 维度全站健康体检并输出 0-100 健康分", True, "lan_only", "P273"),
    EndpointContract("DIA-02", "POST", "/api/v1/diagnostics/support-bundle", "diagnostics", "导出诊断包 v2，包含体检、脱敏样本、周期摘要、屏柜 SLA、调度器和端点统计", False, "bearer_admin", "P273"),

    # 13. v3.1.0 RBAC Lockout Recovery & MCP Resources/Prompts Capabilities (2 -> Total 78 Endpoints)
    EndpointContract("ADM-08", "POST", "/api/v1/auth/unlock", "auth", "管理员提前解除因多次登录失败触发防爆破锁定的 RBAC 账号", False, "bearer_admin", "P276"),
    EndpointContract("MCP-05", "GET", "/api/v1/mcp/capabilities", "mcp", "查询 MCP Server 完整 Tools、Resources 与 Prompts 能力目录", True, "lan_only", "P277"),

    # 14. v3.2.0 Persistent Audit CSV Export & Live Patrol Scheduler Control (3 -> Total 81 Endpoints)
    EndpointContract("GOV-08", "GET", "/api/v1/governance/audit-logs/export", "governance", "按条件筛选并导出 UTF-8 BOM 持久化安全审计日志 CSV", True, "bearer_admin", "P281"),
    EndpointContract("PAT-05", "GET", "/api/v1/patrol/scheduler", "patrol", "查询后台定时巡检调度器实时运行态与间隔参数", True, "lan_only", "P282"),
    EndpointContract("PAT-06", "POST", "/api/v1/patrol/scheduler", "patrol", "运行期热配置并动态启停定时巡检守护线程", False, "bearer_operator", "P282"),

    # 15. v3.3.0 Outbound IM Webhooks (WeCom/DingTalk/Feishu) & Automated Rolling Backup Scheduler (7 -> Total 88 Endpoints)
    EndpointContract("NTF-01", "GET", "/api/v1/notifications/channels", "notifications", "查询已配置的企业微信/钉钉/飞书告警外发通道", True, "lan_only", "P286"),
    EndpointContract("NTF-02", "POST", "/api/v1/notifications/channels", "notifications", "新增或更新告警外发 Webhook 通道（防 SSRF + 限流配置）", False, "bearer_admin", "P286"),
    EndpointContract("NTF-03", "DELETE", "/api/v1/notifications/channels/{id}", "notifications", "删除指定告警外发通道", False, "bearer_admin", "P286"),
    EndpointContract("NTF-04", "POST", "/api/v1/notifications/test", "notifications", "触发告警外发测试或重放待重试队列", False, "bearer_operator", "P286"),
    EndpointContract("NTF-05", "GET", "/api/v1/notifications/outbox", "notifications", "查询外发投递记录、限流丢弃与待重试/死信队列", True, "lan_only", "P286"),
    EndpointContract("BAK-01", "GET", "/api/v1/backup/scheduler", "backup", "查询定时自动脱敏热备调度状态与本地留存备份清单", True, "lan_only", "P287"),
    EndpointContract("BAK-02", "POST", "/api/v1/backup/scheduler", "backup", "热配置定时热备间隔/留存份数、启停守护线程或立即执行一次", False, "bearer_admin", "P287"),

    # 16. v3.4.0 Alert-to-IM Auto Dispatch Bridge & Excel/CSV Cabinet Reporting (5 -> Total 93 Endpoints)
    EndpointContract("NTF-06", "GET", "/api/v1/notifications/bridge", "notifications", "查询告警总线至企业 IM 外发通道自动异步桥接状态", True, "lan_only", "P291"),
    EndpointContract("NTF-07", "POST", "/api/v1/notifications/bridge", "notifications", "运行期启停告警自动外发桥接或调整最低推送告警级别", False, "bearer_operator", "P291"),
    EndpointContract("CAM-11", "GET", "/api/v1/cameras/export/csv", "ledger", "批量导出全量摄像头台账 UTF-8 BOM CSV（自定义列保留且备注置尾）", True, "lan_only", "P292"),
    EndpointContract("IR-11", "GET", "/api/v1/ir/hotspots/export/csv", "telemetry", "批量导出红外测温热点与越限状态 UTF-8 BOM CSV", True, "lan_only", "P292"),
    EndpointContract("RPT-01", "GET", "/api/v1/reports/cabinet-summary", "reporting", "按汇集屏柜联合统计台账在线率、最高红外温与工单报表（json/csv/markdown）", True, "lan_only", "P292"),

    # 17. v3.5.0 Century Release: IR Trends, Patrol Diff, System Preflight & MCP Session Prune (7 -> Total 100 Endpoints)
    EndpointContract("IR-12", "GET", "/api/v1/ir/trends", "telemetry", "分析各摄像头红外温升斜率、单步跳变与风险等级", True, "lan_only", "P296"),
    EndpointContract("IR-13", "GET", "/api/v1/ir/trends/anomalies", "telemetry", "快捷获取温升异常或越限高风险摄像头清单", True, "lan_only", "P296"),
    EndpointContract("PAT-07", "GET", "/api/v1/patrol/compare", "patrol", "对比两次巡检的在线率、抓图失败、越限与工单变化", True, "lan_only", "P296"),
    EndpointContract("SYS-01", "GET", "/api/v1/system/config", "system", "查看脱敏后的当前服务运行时配置快照", True, "bearer_admin", "P297"),
    EndpointContract("SYS-02", "GET", "/api/v1/system/upgrade-preflight", "system", "执行 6 项离线版本升级前环境与数据完整性预检", True, "lan_only", "P297"),
    EndpointContract("SYS-03", "GET", "/api/v1/system/overview", "system", "一次拉取全站 200 端点、MCP、在线率与调度器全景运行态", True, "lan_only", "P297"),
    EndpointContract("MCP-06", "POST", "/api/v1/mcp/sessions/prune", "mcp", "管理员手动清理过期或空闲 MCP 会话并返回剩余活跃数", False, "bearer_admin", "P298"),

    # 18. v3.6.0 Ranked KB Search & Scheduled Maintenance Windows (4 -> Total 104 Endpoints)
    EndpointContract("KB-07", "GET", "/api/v1/kb/search/ranked", "knowledge_base", "多关键词相关性排序检索运维知识库并返回高亮片段", True, "lan_only", "P301"),
    EndpointContract("MNT-01", "GET", "/api/v1/maintenance/windows", "maintenance", "查询计划检修维护窗口日历列表", True, "lan_only", "P302"),
    EndpointContract("MNT-02", "POST", "/api/v1/maintenance/windows", "maintenance", "创建计划检修维护窗口并自动联动告警静默", False, "bearer_operator", "P302"),
    EndpointContract("MNT-03", "POST", "/api/v1/maintenance/windows/{id}/complete", "maintenance", "结束计划检修窗口并自动撤销关联告警静默", False, "bearer_operator", "P302"),

    # 19. v3.7.0 Shift Handover, Batch Camera Probe & UI Preferences Persistence (5 -> Total 109 Endpoints)
    EndpointContract("SHF-01", "GET", "/api/v1/handovers", "handover", "查询值班员交接班日志与未闭环继承清单", True, "lan_only", "P306"),
    EndpointContract("SHF-02", "POST", "/api/v1/handovers", "handover", "创建交接班日志并自动快照继承未闭环工单/检修窗口/红外告警", False, "bearer_operator", "P306"),
    EndpointContract("SHF-03", "POST", "/api/v1/handovers/{id}/ack", "handover", "接班人确认交接班日志并闭环留痕", False, "bearer_operator", "P306"),
    EndpointContract("CAM-12", "POST", "/api/v1/cameras/probe-batch", "ledger", "批量并发探测摄像头 TCP 连通性并可选回写在线/离线状态", False, "bearer_operator", "P307"),
    EndpointContract("SYS-04", "POST", "/api/v1/system/ui-preferences", "system", "更新并持久化桌面端语言 (zh-CN/en-US) 与主题 (light/dark) 配置", False, "bearer_admin", "P308"),

    # 20. v3.8.0 Automated Federation Sync Scheduler & Chunked Offline Backups (4 -> Total 113 Endpoints)
    EndpointContract("FED-05", "GET", "/api/v1/federation/sync", "federation", "查询多节点联邦周期同步状态与历史快照", True, "lan_only", "P311"),
    EndpointContract("FED-06", "POST", "/api/v1/federation/sync", "federation", "热配置联邦周期同步启停/间隔或立即执行一次同步", False, "bearer_operator", "P311"),
    EndpointContract("BAK-03", "POST", "/api/v1/backup/export-chunked", "backup", "导出带分片 SHA-256 校验的离线分卷备份归档 ZIP", False, "bearer_admin", "P312"),
    EndpointContract("BAK-04", "POST", "/api/v1/backup/verify-chunked", "backup", "校验并无损重组分卷备份归档 ZIP", False, "bearer_admin", "P312"),

    # 21. v3.9.0 Sync Diff Preview, Thermal Profile Templates & Full Ops Digest Report (5 -> Total 118 Endpoints)
    EndpointContract("SYN-03", "POST", "/api/v1/sync/diff-preview", "sync", "解密验签离线同步包并预览台账新增/更新/冲突、知识库与阈值差异", False, "bearer_admin", "P316"),
    EndpointContract("IR-14", "GET", "/api/v1/ir/profiles", "telemetry", "查询内置红外测温阈值模板库与当前生效基线状态", True, "lan_only", "P317"),
    EndpointContract("IR-15", "POST", "/api/v1/ir/profiles/apply", "telemetry", "将指定季节/负荷阈值模板批量应用至摄像头阈值与热点告警", False, "bearer_admin", "P317"),
    EndpointContract("RPT-02", "GET", "/api/v1/reports/ops-digest", "reporting", "一键生成全量运维合集报告（Markdown 汇总巡检、屏柜、交接班、体检与趋势）", True, "lan_only", "P318"),
    EndpointContract("RPT-03", "POST", "/api/v1/reports/ops-digest/export", "reporting", "管理员导出全量运维合集报告文件并写入审计留痕", False, "bearer_admin", "P318"),

    # 22. v4.0.0 Ledger Revision History & Rollback + Federation Conflict Merge Receipt (4 -> Total 122 Endpoints)
    EndpointContract("CAM-13", "GET", "/api/v1/cameras/revisions", "ledger", "查询摄像头台账变更历史版本快照清单", True, "lan_only", "P321"),
    EndpointContract("CAM-14", "POST", "/api/v1/cameras/revisions/{id}/rollback", "ledger", "按指定快照版本一键原子回滚摄像头台账记录", False, "bearer_admin", "P321"),
    EndpointContract("SYN-04", "POST", "/api/v1/sync/merge", "sync", "按冲突策略 (local_wins/remote_wins/merge_prefer_online) 合并加密包并生成回执", False, "bearer_admin", "P322"),
    EndpointContract("RPT-04", "GET", "/api/v1/reports/ops-digest/summary", "reporting", "获取全量运维合集报告元数据摘要（不含长正文）", True, "lan_only", "P318"),

    # 23. v4.1.0 Sync Preview Sessions, Cabinet Thermal Overrides & Chunked Resume (6 -> Total 128 Endpoints)
    EndpointContract("SYN-05", "POST", "/api/v1/sync/preview-sessions", "sync", "创建并持久化离线同步差异预览会话", False, "bearer_admin", "P326"),
    EndpointContract("SYN-06", "GET", "/api/v1/sync/preview-sessions", "sync", "查询历史离线同步差异预览会话清单", True, "lan_only", "P326"),
    EndpointContract("SYN-07", "POST", "/api/v1/sync/preview-sessions/{id}/apply", "sync", "按已核准的差异预览会话校验哈希并执行合并", False, "bearer_admin", "P326"),
    EndpointContract("IR-16", "GET", "/api/v1/ir/profiles/cabinet-overrides", "telemetry", "查询按汇集屏柜差异化覆写的红外阈值列表", True, "lan_only", "P327"),
    EndpointContract("IR-17", "POST", "/api/v1/ir/profiles/cabinet-overrides", "telemetry", "设置或撤销指定汇集屏柜的红外测温阈值覆写", False, "bearer_admin", "P327"),
    EndpointContract("BAK-05", "POST", "/api/v1/backup/resume-chunked", "backup", "检查分卷归档缺失/损坏分片并支持补传分片无损重组", False, "bearer_admin", "P328"),

    # 24. v4.2.0 Federation Failover Scoring & Cross-Table Ledger Quality Audit (3 -> Total 131 Endpoints)
    EndpointContract("FED-07", "GET", "/api/v1/federation/failover-plan", "federation", "计算多节点联邦健康权重评分与自动故障转移主备路由", True, "lan_only", "P331"),
    EndpointContract("CAM-15", "GET", "/api/v1/cameras/quality-audit", "ledger", "执行台账与红外热点跨表质量审计（重复IP/通道冲突/孤立测温源）", True, "lan_only", "P332"),
    EndpointContract("SYS-05", "GET", "/api/v1/system/tray-actions", "system", "查询桌面系统托盘与快捷治理操作清单", True, "lan_only", "P333"),

    # 25. v4.3.0 Ledger QA Remediation Export & Failover History/Cooldown (4 -> Total 135 Endpoints)
    EndpointContract("CAM-16", "GET", "/api/v1/cameras/quality-remediation", "ledger", "生成台账质量问题修复建议清单（支持 json / csv）", True, "lan_only", "P336"),
    EndpointContract("FED-08", "GET", "/api/v1/federation/failover-events", "federation", "查询主备故障转移切换历史记录与当前冷却状态", True, "lan_only", "P337"),
    EndpointContract("FED-09", "POST", "/api/v1/federation/failover-evaluate", "federation", "触发主备节点权重评估、冷却防抖判定或强制切主", False, "bearer_admin", "P337"),
    EndpointContract("SYS-06", "GET", "/api/v1/system/migrations", "system", "查询 SQLite Schema 迁移历史与当前版本状态", True, "lan_only", "P339"),

    # 26. v4.4.0 QA Batch Apply, Federation Sync Trends & Chunked Resume State (4 -> Total 139 Endpoints)
    EndpointContract("CAM-17", "POST", "/api/v1/cameras/quality-remediation/apply", "ledger", "一键批量补录孤立红外测温源至摄像头台账（支持 dry_run）", False, "bearer_admin", "P341"),
    EndpointContract("FED-10", "GET", "/api/v1/federation/sync/trends", "federation", "聚合多节点联邦同步快照的健康率、延迟与稳定性趋势", True, "lan_only", "P342"),
    EndpointContract("BAK-06", "GET", "/api/v1/backup/resume-states", "backup", "查询离线备份分卷校验与断点续传历史状态", True, "lan_only", "P343"),
    EndpointContract("SYS-07", "GET", "/api/v1/system/capabilities-matrix", "system", "汇总端点总数、MCP 能力、Schema 版本与迁移完整性", True, "lan_only", "P344"),

    # 27. v4.5.0 Custom Field Validation Rules & Federation Snapshot Diff (4 -> Total 143 Endpoints)
    EndpointContract("CAM-18", "GET", "/api/v1/cameras/field-rules", "ledger", "查询台账自定义扩展字段校验规则清单", True, "lan_only", "P346"),
    EndpointContract("CAM-19", "POST", "/api/v1/cameras/field-rules", "ledger", "新增或更新台账自定义扩展字段校验规则（required/regex/enum）", False, "bearer_admin", "P346"),
    EndpointContract("CAM-20", "GET", "/api/v1/cameras/field-rules/validate", "ledger", "按已启用规则批量校验当前摄像头台账合规性", True, "lan_only", "P346"),
    EndpointContract("FED-11", "GET", "/api/v1/federation/sync/diff", "federation", "对比相邻两次联邦同步快照的节点状态与告警漂移明细", True, "lan_only", "P347"),

    # 28. v4.6.0 Field Rules Remediation, Federation Diff Report & Tray Compliance Action (3 -> Total 146 Endpoints)
    EndpointContract("CAM-21", "POST", "/api/v1/cameras/field-rules/remediate", "ledger", "按已启用扩展字段规则一键批量补默认值（支持 dry_run）", False, "bearer_admin", "P351"),
    EndpointContract("FED-12", "GET", "/api/v1/federation/sync/diff/report", "federation", "导出联邦同步快照差异对比 Markdown 简报", True, "lan_only", "P352"),
    EndpointContract("SYS-08", "GET", "/api/v1/system/compliance-summary", "system", "汇总台账质量分、扩展字段合规率与迁移状态", True, "lan_only", "P353"),

    # 29. v4.7.0 150-Endpoint Milestone: Rule Deletion, Governance Snapshot, Milestone Summary & MCP Health (4 -> Total 150 Endpoints)
    EndpointContract("CAM-22", "DELETE", "/api/v1/cameras/field-rules/{id}", "ledger", "删除指定台账自定义扩展字段校验规则", False, "bearer_admin", "P356"),
    EndpointContract("SYS-09", "GET", "/api/v1/system/governance-snapshot", "system", "导出全站健康体检、台账合规与联邦主备全景治理快照", True, "lan_only", "P357"),
    EndpointContract("SYS-10", "GET", "/api/v1/system/milestones", "system", "查询 P201-P360 整阶段 200 端点里程碑与全端统计摘要", True, "lan_only", "P357"),
    EndpointContract("MCP-07", "GET", "/api/v1/mcp/health", "mcp", "探测 Streamable HTTP MCP 服务端工具/资源/Prompt 与活跃会话健康态", True, "lan_only", "P357"),

    # 30. v4.8.0 Grafana v4 Panorama Dashboard & Alert Ticket SLA Escalation Engine (5 -> Total 155 Endpoints)
    EndpointContract("OBS-06", "GET", "/api/v1/observability/grafana/dashboard-v4", "observability", "导出 Grafana v4 全景运维仪表盘 JSON（含质量分/违规/SLA升级面板）", True, "lan_only", "P361"),
    EndpointContract("ALT-07", "GET", "/api/v1/alerts/escalation/rules", "alerting", "查询告警工单按级别配置的 SLA 超时升级规则", True, "lan_only", "P362"),
    EndpointContract("ALT-08", "POST", "/api/v1/alerts/escalation/rules", "alerting", "新增或更新告警工单 SLA 超时升级规则", False, "bearer_admin", "P362"),
    EndpointContract("ALT-09", "POST", "/api/v1/alerts/escalation/evaluate", "alerting", "扫描未确认告警工单并触发超时 SLA 自动升级（支持 dry_run）", False, "bearer_operator", "P362"),
    EndpointContract("ALT-10", "GET", "/api/v1/alerts/escalation/logs", "alerting", "查询告警工单 SLA 超时升级历史记录", True, "lan_only", "P362"),

    # 31. v4.9.0 Escalation Background Scheduler & Alertmanager v4 Rules YAML (3 -> Total 158 Endpoints)
    EndpointContract("ALT-11", "GET", "/api/v1/alerts/escalation/scheduler", "alerting", "查询告警 SLA 升级后台守护调度器运行状态", True, "lan_only", "P366"),
    EndpointContract("ALT-12", "POST", "/api/v1/alerts/escalation/scheduler", "alerting", "热配置告警 SLA 升级守护线程启停/间隔或立即执行扫描", False, "bearer_operator", "P366"),
    EndpointContract("OBS-07", "GET", "/api/v1/observability/alertmanager/rules-v4", "observability", "导出涵盖红外/台账质量/字段违规/SLA升级的 Alertmanager v4 规则 YAML", True, "lan_only", "P367"),

    # 32. v5.0.0 Major Release: One-Click Observability Stack ZIP & Camera Lifecycle Timeline (2 -> Total 160 Endpoints)
    EndpointContract("OBS-08", "GET", "/api/v1/observability/stack-bundle", "observability", "一键导出 Prometheus + Alertmanager + Grafana v4 + Docker Compose 全量部署 ZIP 包", True, "lan_only", "P371"),
    EndpointContract("CAM-23", "GET", "/api/v1/cameras/{id}/timeline", "ledger", "反查指定摄像头的测温采样、告警工单、SLA升级、检修与台账修订全生命周期时间线", True, "lan_only", "P372"),

    # 33. v5.1.0 On-Call Shift Roster Routing & Camera Firmware/Config Baseline Audit (6 -> Total 166 Endpoints)
    EndpointContract("ONC-01", "GET", "/api/v1/oncall/shifts", "oncall", "查询值班排班表与当前生效值班人/外发通道（支持 ?hour=0..23 模拟）", True, "lan_only", "P376"),
    EndpointContract("ONC-02", "POST", "/api/v1/oncall/shifts", "oncall", "新增或更新值班排班班次及绑定企业 IM 外发通道", False, "bearer_admin", "P376"),
    EndpointContract("ONC-03", "DELETE", "/api/v1/oncall/shifts/{id}", "oncall", "删除指定值班排班班次", False, "bearer_admin", "P376"),
    EndpointContract("FW-01", "GET", "/api/v1/cameras/firmware-audit", "ledger", "汇总摄像头固件版本与配置基线偏差审计报告", True, "lan_only", "P377"),
    EndpointContract("FW-02", "POST", "/api/v1/cameras/firmware-audit", "ledger", "批量上报或登记摄像头固件版本与配置校验和", False, "bearer_operator", "P377"),
    EndpointContract("FW-03", "GET", "/api/v1/cameras/firmware-audit/export/csv", "ledger", "导出摄像头固件与配置基线审计 UTF-8 BOM CSV", True, "lan_only", "P377"),

    # 34. v5.2.0 On-Call Dynamic Alert Routing & Firmware Drift Ticket/Upgrade Plan (4 -> Total 170 Endpoints)
    EndpointContract("ONC-04", "GET", "/api/v1/oncall/route-preview", "oncall", "预览当前/指定时段生效值班排班对应的外发通道与 @值班人 路由", True, "lan_only", "P381"),
    EndpointContract("ONC-05", "POST", "/api/v1/oncall/dispatch", "oncall", "按生效值班排班自动路由外发告警并附带 @值班人 提醒（支持 dry_run）", False, "bearer_operator", "P381"),
    EndpointContract("FW-04", "POST", "/api/v1/cameras/firmware-audit/tickets", "ledger", "将固件过期与配置漂移点位批量生成幂等告警工单（支持 dry_run）", False, "bearer_operator", "P382"),
    EndpointContract("FW-05", "GET", "/api/v1/cameras/firmware-audit/upgrade-plan", "ledger", "按汇集屏柜与目标基线生成摄像头固件升级整改计划（json/markdown）", True, "lan_only", "P382"),

    # 35. v5.3.0 Firmware-to-Maintenance Bridge, On-Call Summary & Desktop 10-Tab Metadata (3 -> Total 173 Endpoints)
    EndpointContract("FW-06", "POST", "/api/v1/cameras/firmware-audit/schedule-maintenance", "ledger", "将固件升级计划一键转为按屏柜分组的计划检修窗口并自动联动告警静默", False, "bearer_operator", "P386"),
    EndpointContract("ONC-06", "GET", "/api/v1/oncall/summary", "oncall", "汇总当前值班排班、命中的外发通道与待整改固件批次数", True, "lan_only", "P387"),
    EndpointContract("SYS-11", "GET", "/api/v1/system/desktop-tabs", "system", "查询 PySide6 Windows 桌面工作台 10 个功能标签页元数据清单", True, "lan_only", "P387"),

    # 36. v5.4.0 Report Archives & Camera Batch Tagging/Probe/Export (7 -> Total 180 Endpoints)
    EndpointContract("RPT-05", "GET", "/api/v1/reports/archives", "reporting", "按报告类型与关键词检索历史归档运维报告清单", True, "lan_only", "P391"),
    EndpointContract("RPT-06", "POST", "/api/v1/reports/archives", "reporting", "将当前运维合集/巡检/固件整改计划一键快照归档至 SQLite", False, "bearer_operator", "P391"),
    EndpointContract("RPT-07", "GET", "/api/v1/reports/archives/{id}", "reporting", "查询指定历史归档运维报告详情与完整 Markdown 正文", True, "lan_only", "P391"),
    EndpointContract("TAG-01", "GET", "/api/v1/cameras/tags", "ledger", "查询摄像头台账标签汇总与按标签筛选的点位清单", True, "lan_only", "P392"),
    EndpointContract("TAG-02", "POST", "/api/v1/cameras/tags/batch", "ledger", "批量为摄像头台账增删或替换标签（add/remove/replace）", False, "bearer_operator", "P392"),
    EndpointContract("TAG-03", "POST", "/api/v1/cameras/tags/{tag}/probe", "ledger", "按标签筛选摄像头执行批量并发 TCP 测活并可选回写状态", False, "bearer_operator", "P392"),
    EndpointContract("TAG-04", "GET", "/api/v1/cameras/tags/{tag}/export/csv", "ledger", "按标签导出摄像头台账 UTF-8 BOM CSV 清单", True, "lan_only", "P392"),

    # 37. v5.5.0 P400 Grand Milestone: Report Archive Scheduler, Archive Deletion & P400 Signoff (4 -> Total 184 Endpoints)
    EndpointContract("RPT-08", "GET", "/api/v1/reports/archives/scheduler", "reporting", "查询运维报告周期自动归档与滚动清理调度器状态", True, "lan_only", "P396"),
    EndpointContract("RPT-09", "POST", "/api/v1/reports/archives/scheduler", "reporting", "热配置报告周期自动归档启停/间隔/类型/保留数或立即归档一次", False, "bearer_operator", "P396"),
    EndpointContract("RPT-10", "DELETE", "/api/v1/reports/archives/{id}", "reporting", "管理员删除指定历史归档运维报告记录", False, "bearer_admin", "P396"),
    EndpointContract("SYS-12", "GET", "/api/v1/system/p400-signoff", "system", "导出 P1-P400 400阶段全周期终验封版指标与五调度器运行总览", True, "lan_only", "P399"),

    # 38. v5.6.0 Runbook Auto-Triggers, Cabinet SLA/MTTR Report & Unified Schedulers Hub (6 -> Total 190 Endpoints)
    EndpointContract("RBK-05", "GET", "/api/v1/runbooks/auto-triggers", "runbooks", "查询告警工单自动触发排障 Runbook 绑定规则清单", True, "lan_only", "P401"),
    EndpointContract("RBK-06", "POST", "/api/v1/runbooks/auto-triggers", "runbooks", "新增或更新告警自动触发排障 Runbook 规则", False, "bearer_admin", "P401"),
    EndpointContract("RBK-07", "DELETE", "/api/v1/runbooks/auto-triggers/{id}", "runbooks", "删除指定告警自动触发排障 Runbook 规则", False, "bearer_admin", "P401"),
    EndpointContract("RBK-08", "POST", "/api/v1/runbooks/auto-triggers/evaluate", "runbooks", "扫描活跃告警工单并幂等触发匹配排障 Runbook（支持 dry_run）", False, "bearer_operator", "P401"),
    EndpointContract("RPT-11", "GET", "/api/v1/reports/cabinet-sla", "reporting", "按汇集屏柜统计在线 SLA 可用率与工单 MTTR（支持 json/markdown/csv）", True, "lan_only", "P402"),
    EndpointContract("SYS-13", "GET", "/api/v1/system/schedulers", "system", "统一汇总五大后台守护调度器实时运行态与累计指标", True, "lan_only", "P403"),

    # 39. v5.7.0 200-Endpoint Century-Double Milestone: Scheduler Profiles, Periodic Reports, Cabinet Metrics & 200-EP Signoff (10 -> Total 200 Endpoints)
    EndpointContract("SCH-01", "GET", "/api/v1/system/schedulers/profiles", "system", "查询五大后台调度器预设运行模式清单（day_ops/night_watch/maintenance_quiet/all_paused）", True, "lan_only", "P406"),
    EndpointContract("SCH-02", "POST", "/api/v1/system/schedulers/apply-profile", "system", "一键按预设运行模式批量启停并配置五大后台调度器（支持 dry_run）", False, "bearer_operator", "P406"),
    EndpointContract("SCH-03", "POST", "/api/v1/system/schedulers/batch", "system", "管理员按自定义映射批量启停或调整多个后台调度器参数", False, "bearer_admin", "P406"),
    EndpointContract("RPT-12", "GET", "/api/v1/reports/periodic", "reporting", "生成全站运维周报或月报聚合报表（period=weekly|monthly, format=json|markdown）", True, "lan_only", "P407"),
    EndpointContract("RPT-13", "POST", "/api/v1/reports/periodic/archive", "reporting", "一键生成全站周报或月报并持久化归档至 ops_report_archives", False, "bearer_operator", "P407"),
    EndpointContract("RPT-14", "GET", "/api/v1/reports/periodic/summary", "reporting", "获取周期运维核心 KPI 轻量摘要（不含长 Markdown 正文）", True, "lan_only", "P407"),
    EndpointContract("OBS-09", "GET", "/api/v1/observability/metrics/cabinet-summary", "observability", "查询各汇集屏柜 Prometheus 可用率、MTTR 与调度器运行计数指标快照", True, "lan_only", "P408"),
    EndpointContract("SYS-14", "GET", "/api/v1/system/200-endpoints-signoff", "system", "导出 200 端点整百里程碑全仓能力、分组分布与五调度器签收报告", True, "lan_only", "P409"),
    EndpointContract("SYS-15", "GET", "/api/v1/system/endpoints/stats", "system", "按功能域、只读/写操作属性与鉴权模式统计全部 200 个治理端点分布", True, "lan_only", "P409"),
    EndpointContract("MCP-08", "GET", "/api/v1/mcp/tools/catalog", "mcp", "结构化输出全部只读 MCP 工具名称、描述与输入 Schema 目录", True, "lan_only", "P409"),
)


def validate_catalog(endpoints: Tuple[EndpointContract, ...] = GOVERNANCE_ENDPOINTS) -> Dict[str, Any]:
    """校验 200 端点契约无重复 ID、无重复 (method, path)、权限与只读约束一致。"""
    seen_ids = set()
    seen_routes = set()
    errors: List[str] = []
    domains: Dict[str, int] = {}

    for ep in endpoints:
        if ep.id in seen_ids:
            errors.append(f"DUPLICATE_ID:{ep.id}")
        seen_ids.add(ep.id)

        key = (ep.method.upper(), ep.path)
        if key in seen_routes:
            errors.append(f"DUPLICATE_ROUTE:{key}")
        seen_routes.add(key)

        if not ep.path.startswith("/"):
            errors.append(f"INVALID_PATH:{ep.path}")
        if not ep.read_only and ep.auth == "lan_only" and ep.path != "/api/v1/auth/login":
            errors.append(f"MUTATION_WITHOUT_AUTH:{ep.id}")

        domains[ep.domain] = domains.get(ep.domain, 0) + 1

    return {
        "valid": len(errors) == 0,
        "total": len(endpoints),
        "read_only_count": sum(1 for e in endpoints if e.read_only),
        "mutation_count": sum(1 for e in endpoints if not e.read_only),
        "domains": domains,
        "errors": errors,
    }


def list_catalog_dicts() -> List[Dict[str, Any]]:
    return [asdict(ep) for ep in GOVERNANCE_ENDPOINTS]


def export_openapi_spec(version: str = APP_VERSION) -> Dict[str, Any]:
    paths: Dict[str, Dict[str, Any]] = {}
    for ep in GOVERNANCE_ENDPOINTS:
        method_lower = ep.method.lower()
        op: Dict[str, Any] = {
            "operationId": ep.id,
            "summary": ep.summary,
            "tags": [ep.domain],
            "x-read-only": ep.read_only,
            "x-auth-mode": ep.auth,
            "x-phase": ep.implemented_phase,
            "responses": {
                "200": {"description": "OK"},
                "403": {"description": "Forbidden (LAN IP or Origin guard blocked)"},
            },
        }
        if ep.id == "CAM-01":
            op["parameters"] = [
                {"name": "cabinet", "in": "query", "schema": {"type": "string"}},
                {"name": "status", "in": "query", "schema": {"type": "string"}},
                {"name": "q", "in": "query", "description": "Literal substring in cabinet, channel, name or IP; enables pagination", "schema": {"type": "string", "maxLength": 128}},
                {"name": "limit", "in": "query", "description": "Enables bounded pagination", "schema": {"type": "integer", "minimum": 1, "maximum": 500, "default": 100}},
                {"name": "after_id", "in": "query", "description": "Exclusive cursor; use next_after_id from previous page", "schema": {"type": "integer", "minimum": 0, "maximum": 9223372036854775807, "default": 0}},
            ]
            op["responses"]["200"]["description"] = "Legacy full list without pagination parameters; otherwise returns total, items, returned, limit, after_id, has_more and next_after_id."
            op["responses"]["400"] = {"description": "Invalid camera page parameters"}
        if ep.id == "CAM-03":
            op["description"] = ("Legacy create remains unchanged. For administrator batch operations, "
                                 "use batch_action=preview with camera_ids (1–50 distinct IDs) and changes "
                                 "(status and/or remark); commit repeats these fields plus preview_token; "
                                 "undo takes batch_id and checks actor, revisions and current state.")
            op["responses"]["200"] = {"description": "Batch preview, commit or undo completed"}
            op["responses"]["201"] = {"description": "Legacy camera created"}
            op["responses"]["409"] = {"description": "Stale preview or unsafe batch undo"}
            op["responses"]["422"] = {"description": "Invalid batch or camera fields"}
        if ep.id == "CAM-23":
            op["parameters"] = [
                {"name": "id", "in": "path", "required": True, "schema": {"type": "integer", "minimum": 1}},
                {"name": "limit", "in": "query", "schema": {"type": "integer", "minimum": 1, "maximum": 200, "default": 50}},
                {"name": "event_type", "in": "query", "schema": {"type": "string", "enum": ["ir_sample", "alert_ticket", "sla_escalation", "ledger_revision", "maintenance_window"]}},
            ]
            op["responses"]["400"] = {"description": "Invalid timeline query"}
            op["responses"]["404"] = {"description": "Camera not found"}
        if ep.id == "ALT-02":
            op["description"] = "Legacy list unchanged; workbench=1 enables exact active camera_id scope, literal keyword q, bounded results and status counts before status filter."
            op["parameters"] = [
                {"name":"workbench","in":"query","schema":{"type":"integer","enum":[1]}},
                {"name":"camera_id","in":"query","schema":{"type":"integer","minimum":1}},
                {"name":"status","in":"query","schema":{"type":"string","enum":["firing","acked","silenced","resolved"]}},
                {"name":"q","in":"query","schema":{"type":"string","maxLength":128}},
                {"name":"limit","in":"query","schema":{"type":"integer","minimum":1,"maximum":200}},
            ]
            op["responses"]["400"] = {"description":"Invalid workbench query"}
            op["responses"]["404"] = {"description":"Camera no longer exists"}
        if ep.id == "ALT-03":
            op["description"] = "Optional expected_token from workbench list binds a transition to the reviewed ticket state. A changed or incompatible state returns 409."
            op["responses"]["409"] = {"description":"Ticket changed or state conflict"}
        if ep.auth.startswith("bearer_"):
            op["security"] = [{"BearerAuth": []}]
        paths.setdefault(ep.path, {})[method_lower] = op

    return {
        "openapi": "3.1.0",
        "info": {
            "title": "CamLedger Pro / momontum-office Governance & MCP API",
            "version": version,
            "description": "200-endpoint LAN read-only governance, IR observability, and Streamable HTTP MCP API.",
        },
        "components": {
            "securitySchemes": {
                "BearerAuth": {"type": "http", "scheme": "bearer"},
            }
        },
        "paths": paths,
    }
