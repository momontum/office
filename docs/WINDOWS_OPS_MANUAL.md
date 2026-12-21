# Windows 10 x64 部署、打包与鸿蒙联调运维手册 (v2.5.0 GA)

## 1. 环境准备

- 操作系统：Windows 10 x64（或 Linux 仅运行 `--headless` 服务模式）
- Python 版本：3.10 或 3.11（推荐 3.11）
- 安装依赖：

```powershell
python -m pip install --upgrade pip
pip install PySide6 pytest pyinstaller
```

## 2. 安全防线与管理员凭据

- **默认只读防线**：服务启动后默认开启 `read_only_mode=True`，仅允许局域网段（`127.0.0.0/8`、`10.0.0.0/8`、`172.16.0.0/12`、`192.168.0.0/16`、`::1/128`）访问，所有写端点未携带管理员 Bearer Token 均返回 `405`。
- 首次在桌面端设置管理员密码，或运行 `python -m desktop.main_app --init-admin`。其他账号由管理员创建。测试账号仅在隔离的测试数据库中随机生成。
- **审计追踪**：所有登录、台账增删改/批量导入、红外阈值变更、脱敏热备导出均写入 `GET /api/v1/governance/audit-logs`。

## 3. 摄像头台账模板与导入规范

1. 在桌面端「摄像头台账管理」标签页点击 **导出模板(备注置尾)**，或调用 `GET /api/v1/cameras/export/template?custom_fields=安装高度,供电方式`。
2. 导出文件采用 **UTF-8 BOM** 编码，Windows Excel 双击直接打开无中文乱码。
3. **强制列序**：`汇集屏柜, 通道号, 摄像头名称, IP地址, 在线状态, [自定义扩展列...], 备注` —— **`备注` 必须位于最后一列**，否则预校验接口返回 `422 REMARK_NOT_LAST`。
4. 导入采用 `BEGIN IMMEDIATE` 原子事务，任何一行 IP 非法或汇集屏柜通道重复均整批回滚。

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

- 在桌面端「抓图故障诊断」或鸿蒙 **NetOps Desk** 中运行诊断：
  - **被动诊断**：秒级扫描离线点位、非法 IP、重复通道号映射及未入账的孤立测温源，并关联运维知识库排障条目。
  - **主动探口**：对在线点位发起 TCP 轻量握手探测（默认 RTSP `554`、SDK `8000`），快速定位防火墙或相机服务端口故障。

## 6. Windows 单文件 `.exe` 打包与 CI 门禁

```powershell
# 打包前强制通过全量测试与 24 项 GA 自动化冒烟门禁
pytest
python smoke_gatekeeper.py

# 使用 PyInstaller 生成单文件可执行程序
pyinstaller --clean --noconfirm packaging/momontum_office.spec
# 输出产物：dist/MomontumOpsWorkbench.exe
```

## 7. 鸿蒙 Next（CamLedger Pro / NetOps Desk）局域网联调

1. 在 Windows 运维主机以局域网监听模式启动：
   `MomontumOpsWorkbench.exe --headless --host 0.0.0.0 --port 8765`
2. 放行 Windows 防火墙入站 TCP `8765` 端口（仅限专用/局域网配置文件）。
3. 在鸿蒙工程中配置 `lanBaseUrl` 为运维主机内网地址（如 `http://192.168.10.100:8765`），`OpsGovernanceClient.ets` 会自动拦截非局域网地址并在页面销毁时释放 `Mcp-Session-Id`。
