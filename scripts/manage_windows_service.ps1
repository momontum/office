<#
.SYNOPSIS
    P259: Windows 10 x64 后台服务一键安装、状态巡检与卸载脚本（支持原生 TaskScheduler 与 NSSM 双引擎）
.EXAMPLE
    .\scripts\manage_windows_service.ps1 -Action Install -ExePath "C:\Ops\MomontumOpsWorkbench.exe" -HostAddr "0.0.0.0" -Port 8765
    .\scripts\manage_windows_service.ps1 -Action Status
    .\scripts\manage_windows_service.ps1 -Action Uninstall
#>
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("Install", "Uninstall", "Status")]
    [string]$Action,

    [ValidateSet("TaskScheduler", "NSSM")]
    [string]$Engine = "TaskScheduler",

    [string]$ServiceName = "MomontumOpsGovernanceSvc",
    [string]$ExePath = "dist\MomontumOpsWorkbench.exe",
    [string]$HostAddr = "0.0.0.0",
    [int]$Port = 8765,
    [string]$DbPath = "ops_ledger.sqlite3",
    [string]$NssmPath = "nssm.exe"
)

$ErrorActionPreference = "Stop"

function Test-SafeLanBind {
    param([string]$Addr)
    if ($Addr -in @("127.0.0.1", "0.0.0.0", "localhost")) { return $true }
    if ($Addr -match "^(10\.|192\.168\.|172\.(1[6-9]|2\d|3[0-1])\.)") { return $true }
    return $false
}

if (-not (Test-SafeLanBind -Addr $HostAddr)) {
    Write-Error "Security policy blocked non-LAN bind address: $HostAddr"
    exit 1
}

$FullExe = (Resolve-Path -Path $ExePath -ErrorAction SilentlyContinue)
$ArgsLine = "--headless --host $HostAddr --port $Port --db `"$DbPath`""

if ($Engine -eq "TaskScheduler") {
    switch ($Action) {
        "Install" {
            if (-not $FullExe) {
                throw "Executable not found: $ExePath"
            }
            $TaskAction = New-ScheduledTaskAction -Execute $FullExe.Path -Argument $ArgsLine -WorkingDirectory (Split-Path $FullExe.Path)
            $TaskTrigger = New-ScheduledTaskTrigger -AtStartup
            $TaskSettings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
            Register-ScheduledTask -TaskName $ServiceName -Action $TaskAction -Trigger $TaskTrigger -Settings $TaskSettings -Description "momontum/office 局域网只读治理与 Streamable HTTP MCP 后台服务" -Force | Out-Null
            Start-ScheduledTask -TaskName $ServiceName
            Write-Host "[P259] Installed & started ScheduledTask '$ServiceName' ($HostAddr`:$Port)"
        }
        "Status" {
            $Task = Get-ScheduledTask -TaskName $ServiceName -ErrorAction SilentlyContinue
            if (-not $Task) {
                Write-Host "[P259] Service '$ServiceName' is NOT installed."
                exit 0
            }
            $Info = Get-ScheduledTaskInfo -TaskName $ServiceName
            Write-Host "[P259] Task='$ServiceName' State=$($Task.State) LastRun=$($Info.LastRunTime) LastResult=$($Info.LastTaskResult)"
            try {
                $Probe = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/api/v1/readyz" -TimeoutSec 3
                Write-Host "[P259] Live /readyz: ok=$($Probe.ok) records=$($Probe.checks.camera_records)"
            } catch {
                Write-Warning "[P259] /api/v1/readyz unreachable on port $Port"
            }
        }
        "Uninstall" {
            Stop-ScheduledTask -TaskName $ServiceName -ErrorAction SilentlyContinue
            Unregister-ScheduledTask -TaskName $ServiceName -Confirm:$false -ErrorAction SilentlyContinue
            Write-Host "[P259] Uninstalled ScheduledTask '$ServiceName'"
        }
    }
}
elseif ($Engine -eq "NSSM") {
    switch ($Action) {
        "Install" {
            if (-not $FullExe) { throw "Executable not found: $ExePath" }
            & $NssmPath install $ServiceName $FullExe.Path $ArgsLine
            & $NssmPath set $ServiceName AppDirectory (Split-Path $FullExe.Path)
            & $NssmPath set $ServiceName Start SERVICE_AUTO_START
            & $NssmPath start $ServiceName
            Write-Host "[P259] Installed & started NSSM service '$ServiceName'"
        }
        "Status" {
            & $NssmPath status $ServiceName
        }
        "Uninstall" {
            & $NssmPath stop $ServiceName
            & $NssmPath remove $ServiceName confirm
            Write-Host "[P259] Removed NSSM service '$ServiceName'"
        }
    }
}
