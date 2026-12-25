<#
.SYNOPSIS
    P231: Windows 10 x64 PyInstaller 产物 (.exe) 真实启动自检脚本
.DESCRIPTION
    以 --headless 模式拉起 MomontumOpsWorkbench.exe，轮询 /api/v1/readyz、验证 /metrics 与 MCP initialize/DELETE，
    并在 finally 中强制终止进程与清理临时 SQLite 文件。退出码 0 表示通过，非 0 阻断 CI 发布。
#>
param(
    [string]$ExePath = "dist\MomontumOpsWorkbench.exe",
    [int]$Port = 18765,
    [int]$TimeoutSec = 25,
    [string]$ExpectedVersion = "",
    [switch]$Portable
)

$ErrorActionPreference = "Stop"

if (-not (Test-Path $ExePath)) {
    Write-Error "Executable not found: $ExePath"
    exit 1
}

$ExePath = (Resolve-Path -LiteralPath $ExePath).Path
if ($ExpectedVersion) {
    $Info = (Get-Item -LiteralPath $ExePath).VersionInfo
    if ($Info.ProductVersion -cne $ExpectedVersion -or $Info.FileVersion -cne "$ExpectedVersion.0") {
        throw "Windows file version mismatch: product=$($Info.ProductVersion), file=$($Info.FileVersion), expected=$ExpectedVersion"
    }
}
$TempDir = Join-Path $env:TEMP ("momontum_exe_verify_" + [Guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $TempDir | Out-Null
$TempDb = Join-Path $TempDir "verify_ops.sqlite3"
$BaseUrl = "http://127.0.0.1:$Port"

$Proc = $null
try {
    $LaunchArgs = @("--headless", "--host", "127.0.0.1", "--port", "$Port")
    if ($Portable) {
        $ExeDir = Split-Path -Parent $ExePath
        if (-not (Test-Path -LiteralPath (Join-Path $ExeDir "portable.flag"))) {
            throw "Portable marker missing"
        }
        $TempDb = Join-Path $ExeDir "data\ops_ledger.sqlite3"
        if (Test-Path -LiteralPath $TempDb) { throw "Portable test requires an empty extracted folder" }
    } else {
        $TempConfig = Join-Path $TempDir "verify_config.json"
        $LaunchArgs += @("--db", ('"' + $TempDb + '"'), "--config", ('"' + $TempConfig + '"'))
    }
    Write-Host "[P231] Starting $ExePath with isolated test state"
    $Proc = Start-Process -FilePath $ExePath -ArgumentList $LaunchArgs -WorkingDirectory $TempDir -PassThru -WindowStyle Hidden
    $Ready = $false
    $Deadline = (Get-Date).AddSeconds($TimeoutSec)
    while ((Get-Date) -lt $Deadline) {
        if ($Proc.HasExited) {
            throw "Process exited prematurely with code $($Proc.ExitCode)"
        }
        try {
            $Resp = Invoke-WebRequest -Uri "$BaseUrl/api/v1/readyz" -UseBasicParsing -TimeoutSec 2
            if ($Resp.StatusCode -eq 200) {
                $Json = $Resp.Content | ConvertFrom-Json
                if ($Json.ok -eq $true) {
                    $Ready = $true
                    Write-Host "[P231] /api/v1/readyz OK (records=$($Json.checks.camera_records))"
                    break
                }
            }
        } catch {
            Start-Sleep -Milliseconds 400
        }
    }

    if (-not $Ready) {
        throw "Timed out waiting for $BaseUrl/api/v1/readyz after ${TimeoutSec}s"
    }

    if (-not (Test-Path -LiteralPath $TempDb)) { throw "Expected database was not created: $TempDb" }
    if ($Json.checks.camera_records -ne 0) { throw "New production database must not contain demo cameras" }
    if ($ExpectedVersion) {
        $VersionReply = Invoke-RestMethod -Uri "$BaseUrl/api/v1/version" -TimeoutSec 5
        $OpenApi = Invoke-RestMethod -Uri "$BaseUrl/api/v1/governance/openapi.json" -TimeoutSec 5
        if ($VersionReply.version -cne $ExpectedVersion -or $OpenApi.info.version -cne $ExpectedVersion) {
            throw "Runtime or OpenAPI version mismatch"
        }
    }
    # 校验安全响应头
    $HdrResp = Invoke-WebRequest -Uri "$BaseUrl/api/v1/readyz" -UseBasicParsing -TimeoutSec 5
    foreach ($h in @("X-Content-Type-Options", "X-Frame-Options", "Content-Security-Policy", "X-Request-Id")) {
        if (-not $HdrResp.Headers[$h]) {
            throw "Missing required security header: $h"
        }
    }

    # 校验实际注册的端点目录
    $Routes = (Invoke-RestMethod -Uri "$BaseUrl/api/v1/governance/routes" -TimeoutSec 5)
    if ($Routes.count -ne 200 -or @($Routes.routes).Count -ne 200) {
        throw "Expected 200 governance routes, got $($Routes.count)"
    }
    Write-Host "[P231] Governance catalog verified: $($Routes.count) endpoints"

    # 校验 Prometheus /metrics
    $Metrics = (Invoke-WebRequest -Uri "$BaseUrl/metrics" -UseBasicParsing -TimeoutSec 5).Content
    if ($Metrics -notmatch "ops_ir_max_temperature_celsius") {
        throw "Prometheus /metrics missing ops_ir_max_temperature_celsius"
    }
    Write-Host "[P231] Prometheus /metrics verified"

    # 校验 Streamable HTTP MCP initialize + DELETE
    $InitBody = '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"clientInfo":{"name":"ps1-verify","version":"2.5"}}}'
    $McpResp = Invoke-WebRequest -Uri "$BaseUrl/mcp" -Method Post -ContentType "application/json" -Body $InitBody -UseBasicParsing -TimeoutSec 5
    if ($ExpectedVersion -and ($McpResp.Content | ConvertFrom-Json).result.serverInfo.version -cne $ExpectedVersion) {
        throw "MCP server version mismatch"
    }
    # PowerShell 7 returns a collection. Sending the collection itself can stringify
    # it as a type name instead of the session ID.
    $Ids = @($McpResp.Headers["Mcp-Session-Id"])
    if ($Ids.Count -ne 1 -or [string]::IsNullOrWhiteSpace($Ids[0])) {
        throw "MCP initialize did not return Mcp-Session-Id header"
    }
    $Sid = ([string]$Ids[0]).Trim()
    $DelResp = Invoke-WebRequest -Uri "$BaseUrl/mcp" -Method Delete -Headers @{ "Mcp-Session-Id" = $Sid } -UseBasicParsing -TimeoutSec 5
    if ($DelResp.StatusCode -ne 200 -or ($DelResp.Content | ConvertFrom-Json).terminated -cne $Sid) {
        throw "MCP session teardown failed with $($DelResp.StatusCode)"
    }
    Write-Host "[P231] MCP session lifecycle verified"
    Write-Host "[P231] ALL WINDOWS EXE LAUNCH CHECKS PASSED"
}
finally {
    if ($Proc -and -not $Proc.HasExited) {
        Write-Host "[P231] Stopping process PID=$($Proc.Id)"
        if ($PSVersionTable.PSVersion.Major -ge 7) {
            $Proc.Kill($true) # Includes the PyInstaller child that holds the database open.
        } else {
            Stop-Process -Id $Proc.Id -Force -ErrorAction SilentlyContinue
        }
        $Proc.WaitForExit(3000) | Out-Null
    }
    if (Test-Path -LiteralPath $TempDir) {
        $ResolvedTemp = (Resolve-Path -LiteralPath $TempDir).Path
        if ((Split-Path $ResolvedTemp -Parent) -eq (Resolve-Path -LiteralPath $env:TEMP).Path -and
            (Split-Path $ResolvedTemp -Leaf) -match '^momontum_exe_verify_[a-f0-9]{32}$') {
            Remove-Item -LiteralPath $ResolvedTemp -Recurse -Force -ErrorAction SilentlyContinue
        }
    }
}
