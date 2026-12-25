# P415 相机接入与现场验收

## 适用范围

使用既有 `POST /api/v1/ir/capture/run`，需要运维员或管理员会话。相机 ID 对应已有台账记录，地址来自台账，不由抓图请求任意指定。无需新增数据库字段、API 端点或第三方 Python 依赖。

| 驱动 | 接入方式 | 能否生成测温采样 |
|---|---|---|
| simulated | 离线仿真（现有桌面自检按钮） | 模拟值，不代表真实设备 |
| hikvision_isapi | ISAPI HTTP JPEG + 可选 thermometry XML | 仅在实际解析到有效温度时 |
| dahua_http | 大华常见 CGI JPEG 接口 | 否，仅抓图 |
| rtsp_ffmpeg | FFmpeg、本机 PATH、RTSP TCP | 否，仅抓图 |

实际模型、固件与授权方式存在差异。本阶段通过了本地模拟 Digest 设备与 API 测试，不等于厂商兼容性认证。大华测温接口尚未实现。定时巡检不会保存或自动加载本地真实相机密码，现场需要经过验证的安全凭据管理后再启用真实驱动的调度。

## 请求参数模板

将 camera_id 修改为现有台账 ID。下面是不含真实密码的参数样例；密码和用户名仅在立即执行时填入，不要提交到 GitHub、文档或日志。

海康 HTTP：
```json
{
  "camera_id": 1,
  "driver": "hikvision_isapi",
  "auth_mode": "digest",
  "http_port": 80,
  "timeout_sec": 3,
  "thermal_channel": 2
}
```

大华 HTTP：
```json
{
  "camera_id": 1,
  "driver": "dahua_http",
  "auth_mode": "digest",
  "http_port": 80,
  "timeout_sec": 3
}
```

大华 RTSP（海康改为 hikvision；旧版直通通道路径为 legacy）：
```json
{
  "camera_id": 1,
  "driver": "rtsp_ffmpeg",
  "rtsp_profile": "dahua",
  "rtsp_port": 554,
  "rtsp_stream": 0,
  "timeout_sec": 3,
  "max_retries": 1,
  "retry_delay_sec": 0.25
}
```

- `username`、`password`：请求级凭据，仅现场提供。默认 Digest；老设备需要明确选择 `auth_mode: "basic"`，**Basic HTTP 无传输加密**。
- `timeout_sec`：0.2–10 秒；HTTP 为每次连接/读取超时，不是整体任务绝对期限，RTSP 为每个 FFmpeg 子进程单次超时。
- `max_retries`：仅 RTSP，0–2 次额外尝试；`retry_delay_sec`：0–1 秒。仅连接故障和超时重试，401/403、错误图像及缺少 FFmpeg 不重试。整次调用失败计一次熔断失败。
- `rtsp_stream`：0 主码流、1 子码流。台账 CH-01 对应海康 101/102、大华 channel=1；海康已编码通道 101 取物理通道 1。
- `thermal_channel`：海康测温通道 1–999，默认 2。测温 XML 不存在或不可解析时返回空温度；不产生测温历史。
- HTTP 抓图限制 16 MiB、热测温 XML 限制 256 KiB；仅接受 JPEG 首尾标记。未执行完整图像解码校验。

## Windows 本地接口操作示例

启动本机 Office 工作台后，使用其本地服务端真实端口（默认 8765）。示例只使用回环地址，避免将登录和相机密码经明文网络发往远端。PowerShell 不把密码写入命令历史；请勿启用 transcript 或调试请求正文。

```powershell
$base = 'http://127.0.0.1:8765'
$operator = Get-Credential -Message 'Office 运维员账号'
$device = Get-Credential -Message '相机账号'
try {
  $session = Invoke-RestMethod -Uri "$base/api/v1/auth/login" -Method Post -ContentType 'application/json' -Body (@{
    username = $operator.UserName
    password = $operator.GetNetworkCredential().Password
  } | ConvertTo-Json)
  $headers = @{ Authorization = "Bearer $($session.access_token)" }
  $body = @{
    camera_id = 1
    driver = 'hikvision_isapi'
    auth_mode = 'digest'
    username = $device.UserName
    password = $device.GetNetworkCredential().Password
    http_port = 80
    thermal_channel = 2
    timeout_sec = 3
  }
  Invoke-RestMethod -Uri "$base/api/v1/ir/capture/run" -Method Post -Headers $headers -ContentType 'application/json' -Body ($body | ConvertTo-Json) -TimeoutSec 60
} finally {
  if ($headers) {
    try { Invoke-RestMethod -Uri "$base/api/v1/auth/logout" -Method Post -Headers $headers | Out-Null } catch {}
  }
  Remove-Variable operator,device,session,headers,body -ErrorAction SilentlyContinue
}
```

RTSP 需要现场管理员合法安装 FFmpeg，并确认服务进程 PATH 可找到它（目前不随 EXE 内置）。FFmpeg 命令行包含 RTSP 凭据，本机有足够权限的进程可能看到它；不得在共享、不可信机器上使用。使用独立只读设备账户及隔离的相机 VLAN，禁止不必要的出站访问。HTTP 不使用代理，不跟随重定向，只允许默认局域网 IP；RTSP 不应视为完整网络隔离边界。

## 现场验收清单

1. 确认授权及实际型号、固件、台账 IP、端口、物理通道，准备最小权限抓图账号。
2. 先执行正常抓图，核对 JPEG 实际内容、`snapshot_bytes`、`elapsed_ms`。
3. 海康机型逐个核对实际测温端点和读数；测温为空时不得当成 0°C。
4. RTSP 核对主/子码流，验证短时网络故障时的有限重试；在授权的测试账号上验证一次认证错误，避免账户锁定。
5. 核对错误响应、告警流、熔断状态和审计记录无凭据；确认真实采样与仿真数据能够按现场流程隔离。
6. 完成实体设备与 Windows 实机验证后，再决定开通生产定时巡检。鸿蒙真机构建仍独立验收。
