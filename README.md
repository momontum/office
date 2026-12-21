# momontum/office — 运维工作台 & 鸿蒙 CamLedger Pro / NetOps Desk 共用治理后台 (v5.7.0 · 200-Endpoint Milestone)

面向工业红外测温监控、摄像头台账治理与本地运维知识库的离线一体化工具集：
- **Windows 10 x64 桌面端（PySide6 + SQLite WAL）**：内嵌局域网治理与 MCP 服务，支持单文件 `.exe` 打包。
- **200 端点局域网治理 API & OpenAPI 3.1.0**：默认只读防线、CIDR 白名单、防 DNS Rebinding、安全响应头与审计日志。
- **Streamable HTTP MCP Server (`/mcp`)**：遵循 `2025-03-26` 协议，支持 JSON 与 `text/event-stream` SSE 双模式与 `Mcp-Session-Id` 生命周期管理，内置 38 个只读运维工具。
- **红外测温可观测性**：原生暴露 Prometheus `/metrics`，一键导出 Alertmanager 规则 YAML 与 Grafana Top-5 热点看板 JSON。
- **鸿蒙 Next 客户端（ArkTS / ArkUI）**：提供 `OpsGovernanceClient.ets`、`CamLedgerDashboardPage.ets`（台账与热点）与 `NetOpsDeskDiagnosticsPage.ets`（策略、WAL 摘要与抓图故障诊断）。

## 快速开始

使用 Python 3.10 或更高版本，在项目根目录执行。桌面端首次启动时会提示为本机 `admin` 设置密码。没有预设的登录密码，旧库已有账号会保留。升级已有部署时请先在本机更换旧版演示账号的密码，再启用局域网监听。

```powershell
python -m pip install PySide6
python -m desktop.main_app
```

无界面模式可以在空账号库中单独初始化管理员，然后启动服务。

```powershell
python -m desktop.main_app --init-admin
python -m desktop.main_app --headless --host 127.0.0.1 --port 8765
```

访问 [本地看板](http://127.0.0.1:8765/dashboard)。工作台默认使用本地 SQLite 数据库。需要自定义配置时，复制 `ops_workbench_config.example.json` 为 `ops_workbench_config.json`。请勿提交数据库、运行配置、证书和诊断包。

## 验证

TLS 检查需要 OpenSSL。Windows 也可使用 Git for Windows 自带的版本。离线检查在临时数据库中生成随机测试账号。

```powershell
python scripts/verify_headless_launch.py
python scripts/run_all_tests_offline.py
python -m pip install pytest
python -m pytest -q
```

详细安装、安全配置、PyInstaller 打包与鸿蒙端联调步骤见 [`docs/WINDOWS_OPS_MANUAL.md`](docs/WINDOWS_OPS_MANUAL.md)。
