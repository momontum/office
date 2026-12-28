# momontum/office — Windows 10/11 x64 运维工作台 (v5.8.0 候选版)

面向工业红外测温监控、摄像头台账治理与本地运维知识库的离线一体化工具集：
- **Windows 10/11 x64 桌面端（PySide6 + SQLite WAL）**：内嵌局域网治理与 MCP 服务，支持单文件 `.exe` 打包。
- **200 端点局域网治理 API & OpenAPI 3.1.0**：默认只读防线、CIDR 白名单、防 DNS Rebinding、安全响应头与审计日志。
- **Streamable HTTP MCP Server (`/mcp`)**：遵循 `2025-03-26` 协议，支持 JSON 与 `text/event-stream` SSE 双模式与 `Mcp-Session-Id` 生命周期管理，内置 38 个只读运维工具。
- **红外测温可观测性**：原生暴露 Prometheus `/metrics`，一键导出 Alertmanager 规则 YAML 与 Grafana Top-5 热点看板 JSON。
- 本项目仅交付 Windows 桌面软件；保留原有鸿蒙目录作为历史兼容源码，不再开发、构建或将其作为发布门禁。

## v5.8.0 Windows 候选发行（P417–P432）

CI 同时构建独立 EXE 和 `Office-v5.8.0-Windows-x64.zip`，校验 Windows 文件属性、运行时、OpenAPI、MCP 版本及绿色版解压启动。绿色版完整解压至可写目录，双击 EXE，数据保存在同目录 `data/`；独立 EXE 默认使用 `%LOCALAPPDATA%\MomontumOpsWorkbench`。保留已识别的旧库；若同时发现多个数据目录，停止启动并要求明确指定 `--config` 和 `--db`，不自动合并或覆盖。

新建生产库不再自动填入演示相机及假温度；请导入真实台账。需要隔离演示时，明确执行 `MomontumOpsWorkbench.exe --demo --db demo-new.sqlite3`，该路径必须不存在。升级前彻底关闭程序并备份完整数据库、配置和快照，替换程序文件，不覆盖数据目录。本轮候选构建不等于已正式发行或签名。P418 新增独立完整备份/校验/恢复工具：关闭 Office 后双击绿色版 `Open-Office-Recovery.cmd` 或传入 `--recovery`，恢复仅写入新目录；完整包未加密且未脱敏，须妥善保护。详见 [Windows 运维手册](docs/WINDOWS_OPS_MANUAL.md)。

### Windows 安装版（P419）

CI 新增 Inno Setup 每用户安装包 `MomontumOpsWorkbench-Setup-v5.8.0-win64.exe`。默认程序目录为 `%LOCALAPPDATA%\Programs\MomontumOpsWorkbench`，与业务数据目录分离。安装和升级不打包、不迁移、不删除用户数据库；升级前请使用 P418 完整备份并退出 Office（包括托盘）。安装包不主动启用自启，应用内设置仍可使用。卸载仅清理安装文件与属于该安装路径的自启项，保留数据。P419 安装包必须通过真实安装、升级、卸载门禁方可交付，未作代码签名。

### P420 桌面布局和高 DPI

十个桌面页的操作栏按可用宽度自动换行，页面和真实抓图长表单可滚动；保留原有操作与表格字段。窗口按 Qt 逻辑像素适配当前显示器工作区，保存窗口位置/大小及最大化状态，拔除外接显示器后自动回到主屏。表格列宽按当前字号初始化，支持手动调节和横向滚动。针对 100%、125%、150%、200% Qt 缩放及 640×480、1024×640、1520×900 逻辑窗口配置持续自动化布局检查；现场多显示器和实际 Windows 显示设置仍需要人工验收。

### P421–P432 交付增强

台账分页、关键词查找、批量编辑与安全撤销、Excel 导入导出、点位温度历史和生命周期、关联工单统计及条件处置、巡检历史日报与模拟巡检后台运行。所有功能以 Windows CI 验收和安装包 SHA-256 为交付条件。当前保留 Draft PR，安装包交付不等于公开 GitHub Release。

## 快速开始

使用 Python 3.10 或更高版本，在项目根目录执行。桌面端首次启动时会提示为本机 `admin` 设置密码。没有预设的登录密码，旧库已有账号会保留。升级已有部署时请先在本机更换旧版演示账号的密码，再启用局域网监听。

```powershell
python -m pip install PySide6 "openpyxl>=3.1,<4" "defusedxml>=0.7,<1"
python -m desktop.main_app
```

无界面模式可以在空账号库中单独初始化管理员，然后启动服务。

```powershell
python -m desktop.main_app --init-admin
python -m desktop.main_app --headless --host 127.0.0.1 --port 8765
```

访问 [本地看板](http://127.0.0.1:8765/dashboard)。工作台默认使用本地 SQLite 数据库。需要自定义配置时，复制 `ops_workbench_config.example.json` 为 `ops_workbench_config.json`。请勿提交数据库、运行配置、证书和诊断包。

## 离线诊断包 v2

登录管理员账号后，可点击桌面端顶部工具栏的「一键诊断支持包」导出，也可以调用 `POST /api/v1/diagnostics/support-bundle`。客户端在写入文件前比对响应头 `X-Support-Bundle-SHA256`。

- `diagnostics/weekly.json` 和 `monthly.json` 按 UTC 本周一或本月一日零时起算，分别统计巡检完成、工单创建和解决次数。每份报告的 `current` 是导出时的即时指标。
- `diagnostics/cabinet_sla.csv` 包含屏柜可用率和平均修复时间（分钟）。`schedulers.json` 和 `endpoints.json` 记录五个调度器的状态、最近运行时间与接口分类汇总。
- `manifest.json` 记录 13 个文件的字节数和 SHA-256。校验函数 `verify_support_bundle_zip` 也能读取旧版 v1。内嵌 SQLite 仅保留脱敏台账样本，恢复数据请使用备份功能。包内仍有屏柜名称、网段和审计账号，分享前请复核。

## 真实相机桌面工作流（P416）

在 Windows「抓图故障诊断」标签页选择真实台账相机，设置海康/大华 HTTP 或 RTSP 参数，并在确认后通过后台任务执行抓图；结果区显示测温/快照/错误状态，不显示原始设备错误或凭据。真实抓图凭据仅提交本机回环服务。持久化桌面服务默认将 JPEG 保存到数据库同目录的 `snapshots/<数据库文件名>/`，不纳入发行清单。仍需使用现场相机验证。

## 红外相机接入（P415）

- 支持海康 ISAPI Digest HTTP 抓图及可选 XML 测温；支持大华常见 CGI Digest HTTP 抓图及海康/大华 RTSP 路径。
- RTSP 通过本机 FFmpeg 抓图，超时或连接故障最多额外重试两次，认证错误不重试；拒绝非法 IP、端口、重定向和无效图像。
- 接入参数、凭据处理、现场验收和已知限制详见 [相机接入手册](docs/CAMERA_INTEGRATION.md)。当前已有模拟设备协议及 HTTP 接口测试，未完成真实型号兼容认证。

## 后端路由模块化（P414）

`mcp_http_server.py` 保留 SQLite 仓库、MCP 协议、HTTP 请求安全入口和响应封装；`routes/` 按台账/知识库、遥测、联邦同步、报告巡检、系统治理、运维操作六个领域拆分 REST 业务。原有 200 个端点、鉴权规则、请求参数和响应契约保持不变。新增路由清单与权限回归检查；Windows 冻结打包显式包含各路由模块。

## Windows 周期运维（P413）

- Windows 第 6/10 个标签页提供五个调度器的实际运行数、四种模式预检与二次确认（管理员/运维员）、周报/月报 Markdown 原子导出。
- 周报以 UTC 周一开始、月报以 UTC 当月第一天开始统计巡检结束、新建和解决工单；SLA、健康分和调度状态仍为当前快照，不是历史可用率。
- 保持 200 个端点和既有接口权限不变。历史移动端兼容代码不纳入 Windows 发行范围。

## Web 大盘周期报告与调度器状态（P412）

访问 `/dashboard` 后可查看五大后台调度器运行数、各自最近执行记录，以及本周/本月周期报告预览（UTC 周期）。该页面只读取现有 LAN GET 端点，不在浏览器中启停调度器或归档报告；状态查询失败会明确提示不可用。报告正文以纯文本显示。

独立回归检查：

```bash
python -m unittest tests.test_p412_dashboard_readiness -v
node scripts/verify_web_dashboard.mjs
```

## 验证

TLS 检查需要 OpenSSL。Windows 也可使用 Git for Windows 自带的版本。离线检查在临时数据库中生成随机测试账号。

```powershell
python scripts/verify_headless_launch.py
python scripts/run_all_tests_offline.py
python -m pip install pytest
python -m pytest -q
```

详细安装、安全配置、PyInstaller 打包与鸿蒙端联调步骤见 [`docs/WINDOWS_OPS_MANUAL.md`](docs/WINDOWS_OPS_MANUAL.md)。
