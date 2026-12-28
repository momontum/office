# Windows 10/11 x64 部署、打包与运维手册 (v5.8.0 候选版)

## 1. Windows 使用与升级

- 普通用户直接运行 EXE，无需安装 Python。绿色版完整解压，保留 `portable.flag`，不要从压缩包内直接启动。
- 绿色版数据默认在 EXE 同目录 `data/`；普通 EXE 默认在 `%LOCALAPPDATA%\MomontumOpsWorkbench`。兼容旧版同目录或启动目录的现有库，多个候选目录冲突时停止，不自动覆盖。
- 升级前彻底退出包括托盘中的 Office，备份 SQLite 数据库、配置、快照及任何 WAL/SHM 文件；不要覆盖 `data/`、旧数据库或配置。建议先在备份的副本测试。已有账号、数据不自动迁移到新位置。
- 显式路径示例：`MomontumOpsWorkbench.exe --config "D:\OfficeData\ops_workbench_config.json" --db "D:\OfficeData\ops_ledger.sqlite3"`。显式参数与开机自启保持实际路径；建议绝对路径。
- 新生产数据库默认无演示相机、温度及知识库记录。需要演示必须显式指定尚不存在的隔离库，例如 `MomontumOpsWorkbench.exe --demo --db demo-new.sqlite3`。
- 解压 ZIP 内 `SHA256SUMS.txt` 为内容校验清单，CI 另提供 EXE 和 ZIP 文件 SHA-256；哈希不是代码签名。

### P420 窗口和高 DPI

- 使用 Windows 自身的显示缩放；工作台不强制覆盖系统 DPI。操作栏随窗口宽度换行，十个页面可滚动，标签栏可横向切换，表格列宽可手动调节。
- 窗口关闭或隐藏到托盘时，将有效窗口位置、大小和最大化状态保存到当前配置。外接屏幕拔除或配置中的坐标无效时，将窗口限制在主屏可用区域。未启用托盘最小化时，关闭主窗口会退出服务；无可用托盘时不隐藏首次启动窗口。
- CI 使用 Qt offscreen 模式，测试多个缩放系数和逻辑窗口尺寸，不等同于真实显示器人工视觉检查。

### P419 Windows 安装版

- 运行安装包 `MomontumOpsWorkbench-Setup-v5.8.0-win64.exe`，默认当前用户安装，无需管理员提权。程序位于 `%LOCALAPPDATA%\Programs\MomontumOpsWorkbench`，数据默认仍在 `%LOCALAPPDATA%\MomontumOpsWorkbench`。
- 新版本安装程序与当前版本进程通过 Windows 会话内互斥标记协调，运行中拒绝升级/卸载；较旧版本没有此标记，仍须手动完全退出，安装器使用 Windows Restart Manager 检测占用文件，不强制终止。
- 升级前使用 P418 创建完整备份。保持原安装目录，不覆盖绿色版、不要选择业务数据目录。安装器不会自动启动 Office 或注册开机自启；自启由软件内设置管理。
- 在开始菜单可打开主程序、独立恢复工具或卸载器。卸载保留标准数据目录和安装目录中的非安装文件（旧版数据库、配置等），不删除其他位置的备份。旧安装器可能留下历史自启删除记录，卸载旧版前请记录其自启配置。
- 安装包为未签名候选版本，CI 使用隔离 Windows runner 验证安装、运行中拦截、同目录升级、卸载和数据保留。未对现场 Windows 10 硬件或旧版各版本安装器做完整升级矩阵。

### P418 本地完整备份与恢复（先彻底退出 Office）

绿色版双击 `Open-Office-Recovery.cmd`，也可在 PowerShell 执行 `Start-Process .\MomontumOpsWorkbench.exe -ArgumentList '--recovery'` 打开独立工具。选择真实数据库、配置、ZIP 保存位置。若没有配置，可明确使用默认配置。

- 完整 ZIP 包保留 SQLite 已提交数据（含 WAL）、原始配置、数据库对应的 `snapshots/<数据库文件名>/cam_*.jpg` 抓图。不是脱敏热备或诊断支持包；**未加密，包含敏感信息**，不得上传到公共站点。
- 校验检查文件白名单、SHA-256、SQLite quick_check 和配置格式；校验和不是签名，不能证明来源可信。只恢复本人可信的备份。
- 恢复始终创建独立新目录，拒绝覆盖已有目录；配置改为新库绝对路径、关闭配置中的自启标志、绑定本机环回地址。已有 Windows 自启注册项不修改，测试副本时请使用明确的路径和空闲端口。现场数据库、抓图与原始配置不会被替换。
- 恢复副本启动前确保生产应用已退出，按工具显示的 `--config`、`--db` 路径启动；验证数据后再手动切换。TLS 私钥、外部证书及非默认抓图目录需另外安全备份。
- 迁移前的 `.pre_migrate_*.bak` 现在使用 SQLite Online Backup API，而非直接复制主数据库文件。

命令行模式（窗口版 EXE 请用 PowerShell 的 `Start-Process -Wait -PassThru` 检查退出码）：

```powershell
Start-Process .\MomontumOpsWorkbench.exe -Wait -PassThru -ArgumentList '--backup-local "D:\Backup\office.zip" --db "D:\OfficeData\ops_ledger.sqlite3" --config "D:\OfficeData\ops_workbench_config.json"'
Start-Process .\MomontumOpsWorkbench.exe -Wait -PassThru -ArgumentList '--verify-local-backup "D:\Backup\office.zip"'
Start-Process .\MomontumOpsWorkbench.exe -Wait -PassThru -ArgumentList '--restore-local "D:\Backup\office.zip" --restore-dir "D:\OfficeRestored"'
```

`--backup-local` 不指定配置时会尝试数据库同目录配置，若不存在则使用默认设置。恢复目标目录必须不存在、父目录已存在。完整备份应留出足够磁盘空间用于 ZIP 与临时校验副本。

### 源码开发环境

- 操作系统：Windows 10 x64（或 Linux 仅运行 `--headless` 服务模式）
- Python 版本：3.10 或 3.11（推荐 3.11）
- 安装依赖：

```powershell
python -m pip install --upgrade pip
pip install PySide6 pytest pyinstaller "openpyxl>=3.1,<4" "defusedxml>=0.7,<1"
```

## 2. 安全防线与管理员凭据

- **默认只读防线**：服务启动后默认开启 `read_only_mode=True`，仅允许局域网段（`127.0.0.0/8`、`10.0.0.0/8`、`172.16.0.0/12`、`192.168.0.0/16`、`::1/128`）访问，所有写端点未携带管理员 Bearer Token 均返回 `405`。
- 首次在桌面端设置管理员密码，或运行 `python -m desktop.main_app --init-admin`。其他账号由管理员创建。测试账号仅在隔离的测试数据库中随机生成。
- **审计追踪**：所有登录、台账增删改/批量导入、红外阈值变更、脱敏热备导出均写入 `GET /api/v1/governance/audit-logs`。

### 启动失败与旧库升级

桌面启动提示端口被占用时，检查系统托盘是否已有 Office 实例，或使用 `--port` 指定空闲端口。遇到配置格式错误时，先检查现有配置文件。旧库首次升级会在原库旁生成 `*.pre_migrate_*.bak`，失败的迁移步骤会回滚，修正失败原因后可重新启动。完整恢复仍使用独立恢复工具并写入新目录。

## 3. 摄像头台账模板与导入规范

1. 在「摄像头台账管理」点击 **导出模板(备注置尾)**。在「实时告警与多节点联邦」点击 **导出全量台账**。两处都可保存为 Excel（.xlsx）或 UTF-8 BOM CSV。
2. 首行依次填写汇集屏柜、通道号、摄像头名称、IP地址、在线状态及自定义列，最后一列为备注。在线状态接受 online 或 offline。通道号如有前导零，请在 Excel 中以文本填写。
3. 管理员点击 **导入 Excel / CSV** 并选择文件。Excel 读取第一张工作表，单次最多 10,000 个数据行、128 列，转成 CSV 后不能超过 1 MiB。含公式、错误值或日期格式数值的单元格需要先转为文本。
4. 查看通过预检的样例和总数，再确认提交。屏柜与通道组合重复、IP 无效或列数不一致时，预检会标明问题。提交时重新校验，同一批记录在一个事务里写入。

### 查看点位测温历史

在台账选中一条记录，点击 **测温历史**。可查询最近 30、100 或 200 条采样，查看每条记录的最高温、当时阈值和越限状态，也可导出当前结果为 CSV。曲线横轴按采样顺序排列。历史按屏柜和相机名称归集，同一屏柜中同名点位共享历史。

### 查看点位生命周期

在台账单选记录后点击 **生命周期**，后台加载最多 30、100 或 200 条关联事件。选择类型可单独查看红外采样、告警工单、SLA 升级、台账修订、计划检修；选中事件查看详情，导出 CSV 保存本次查询结果。采样和工单按精确屏柜与相机名称关联，屏柜级工单及检修按精确屏柜，修订按点位 ID。结果不是全量历史；同屏柜同名点位仍共享采样与告警归集。

### 点位关联工单及巡检

选中台账点位，点击 **关联工单** 跳转至工单页。按状态或关键词筛选，统计为当前点位和关键词范围内全部工单；表格最多显示 100 条，CSV 只导出当前表格。确认和解决需输入处置备注；若其他操作已修改该工单，拒绝过期操作并刷新。清除点位筛选可查询全站。

在巡检页选择最近 20 条历史记录中的任一条并导出对应 HTML。手动**执行模拟巡检**明确使用模拟驱动，不代表真实抓图。启停周期巡检不会覆盖原采样间隔与驱动配置。

## 4. 红外测温 Prometheus / Alertmanager / Grafana 接入

- **Prometheus 抓取配置**（`prometheus.yml`）：

```yaml
scrape_configs:
  - job_name: 'momontum_ops_ir'
    scrape_interval: 15s
    static_configs:
      - targets: ['192.168.10.100:8765']
```

- 在桌面端「红外测温 Top-5 热点」点击 **导出 Grafana / Alertmanager**，即可直接导出：
  - `ir_alertmanager_rules.yml`（含预警、严重超温 +10°C、摄像头离线 3 条规则）
  - `ir_grafana_dashboard.json`（含在线率、越限点数、Top-5 排行与温度趋势 4 个面板）

## 5. 红外抓图失败排查 (IR-09)

- 在桌面端「抓图故障诊断」中运行诊断：
  - **被动诊断**：秒级扫描离线点位、非法 IP、重复通道号映射及未入账的孤立测温源，并关联运维知识库排障条目。
  - **主动探口**：对在线点位发起 TCP 轻量握手探测（默认 RTSP `554`、SDK `8000`），快速定位防火墙或相机服务端口故障。

## 6. Windows 单文件 `.exe` 打包与 CI 门禁

```powershell
# 打包前强制通过全量测试与 712 项离线回归门禁
pytest
python scripts/run_all_tests_offline.py

# 使用 PyInstaller 生成单文件可执行程序
pyinstaller --clean --noconfirm packaging/momontum_office.spec
# 输出产物：dist/MomontumOpsWorkbench.exe
python scripts/build_portable_windows.py
# 输出绿色版 ZIP：dist/Office-v5.8.0-Windows-x64.zip
```

## 7. Windows 局域网共享

默认仅监听本机。确需供其他授权 Windows 主机或浏览器访问时，可在受控内网启动服务：`MomontumOpsWorkbench.exe --headless --host 0.0.0.0 --port 8765`。仅允许必要的局域网入站连接，按现场要求设置 TLS 和账号权限。真实相机图形化凭据操作仅允许本机回环服务。