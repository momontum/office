# P419: destructive actions are restricted to isolated GitHub-hosted CI fixtures.
param(
    [Parameter(Mandatory=$true)][string]$InstallerPath,
    [Parameter(Mandatory=$true)][string]$ExpectedVersion
)
$ErrorActionPreference = "Stop"
if ($env:GITHUB_ACTIONS -ne 'true' -or -not $env:RUNNER_TEMP) {
    throw "Installer lifecycle test is intended only for an isolated GitHub Actions runner."
}

$setup = (Resolve-Path -LiteralPath $InstallerPath).Path
$root = Join-Path $env:RUNNER_TEMP ("office_installer_ci_" + [Guid]::NewGuid().ToString("N"))
$install = Join-Path $root "Program Folder"
$portable = Join-Path $root "Portable Folder"
$data = Join-Path $env:LOCALAPPDATA "MomontumOpsWorkbench"
$runKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run"
$runName = "MomontumOpsWorkbench"
$reg = Get-ItemProperty -Path $runKey -Name $runName -ErrorAction SilentlyContinue
$previous = if ($reg) { $reg.$runName } else { $null }
$alternate = '"' + (Join-Path $portable 'MomontumOpsWorkbench.exe') + '" --start-minimized'
$proc = $null
$createdData = $false
$installed = $false

function Invoke-Setup([string]$directory, [bool]$expectSuccess) {
    $log = Join-Path $root ("setup-" + [Guid]::NewGuid().ToString("N") + ".log")
    $setupArgs = @('/VERYSILENT', '/SUPPRESSMSGBOXES', '/SP-', '/NORESTART',
              '/NOCLOSEAPPLICATIONS', '/NORESTARTAPPLICATIONS',
              ('/DIR="' + $directory + '"'), ('/LOG="' + $log + '"'))
    $result = Start-Process -FilePath $setup -ArgumentList $setupArgs -Wait -PassThru
    if (($result.ExitCode -eq 0) -ne $expectSuccess) {
        if (Test-Path -LiteralPath $log) { Get-Content -LiteralPath $log -Tail 35 }
        throw "Unexpected installer exit code: $($result.ExitCode), expected success=$expectSuccess"
    }
}
function Invoke-Uninstall([bool]$expectSuccess = $true) {
    $uninstaller = Get-ChildItem -LiteralPath $install -Filter 'unins*.exe' -File | Select-Object -First 1
    if (-not $uninstaller) { throw "Uninstaller not found" }
    $result = Start-Process -FilePath $uninstaller.FullName -ArgumentList '/VERYSILENT /SUPPRESSMSGBOXES /NORESTART' -Wait -PassThru
    if (($result.ExitCode -eq 0) -ne $expectSuccess) { throw "Unexpected uninstaller exit code ($($result.ExitCode))" }
}
function Assert-RunValue([string]$expected) {
    $value = (Get-ItemProperty -Path $runKey -Name $runName -ErrorAction SilentlyContinue).$runName
    if ($value -cne $expected) { throw "Autostart was unexpectedly modified" }
}
function Assert-Data {
    python -c "import os,sqlite3; c=sqlite3.connect(os.environ['OFFICE_INSTALLER_DB']); assert c.execute('PRAGMA quick_check').fetchone()==('ok',); assert c.execute('SELECT camera_name,ip_address FROM camera_ledger').fetchall()==[('installer-fixture','10.10.0.8')]; c.close()"
    if ($LASTEXITCODE) { throw "Retained ledger failed verification" }
    if ((Get-FileHash -LiteralPath $config).Hash -ne $configHash -or
        (Get-FileHash -LiteralPath $snapshot).Hash -ne $snapshotHash) {
        throw "Installer modified user configuration or capture"
    }
}
try {
    if (Test-Path -LiteralPath $data) { throw "Existing Office data on runner: refusing to test" }
    # Reject the portable target before touching the installed copy.
    New-Item -ItemType Directory -Path $portable -Force | Out-Null
    Set-Content -LiteralPath (Join-Path $portable 'portable.flag') -Value 'office-portable-v1'
    Invoke-Setup $portable $false
    if (Test-Path -LiteralPath (Join-Path $portable 'MomontumOpsWorkbench.exe')) {
        throw "Setup wrote into a portable folder"
    }

    New-Item -ItemType Directory -Path $data | Out-Null
    $createdData = $true
    $env:OFFICE_INSTALLER_DB = Join-Path $data 'ops_ledger.sqlite3'
    $config = Join-Path $data 'ops_workbench_config.json'
    $env:OFFICE_INSTALLER_CONFIG = $config
    @'
from contextlib import closing
import os
import sqlite3

from desktop.app_config import ConfigStore, WorkbenchConfig
from schema_migrator import MIGRATIONS

with closing(sqlite3.connect(os.environ["OFFICE_INSTALLER_DB"])) as conn, conn:
    conn.execute("CREATE TABLE schema_migrations(version INTEGER PRIMARY KEY, name TEXT, applied_at TEXT)")
    for version, name, migrate in MIGRATIONS:
        if version > 25:
            break
        migrate(conn)
        conn.execute("INSERT INTO schema_migrations VALUES (?, ?, 'fixture')", (version, name))
    conn.execute(
        "INSERT INTO camera_ledger(cabinet,channel_no,camera_name,ip_address) "
        "VALUES ('CI','CI-1','installer-fixture','10.10.0.8')"
    )
    conn.execute(
        "INSERT INTO ir_hotspots(camera_name,cabinet,max_temp_c,threshold_c,sampled_at) "
        "VALUES ('installer-fixture','CI',81,75,'2026-12-25T08:00:00Z')"
    )
ConfigStore(os.environ["OFFICE_INSTALLER_CONFIG"]).save(WorkbenchConfig(theme="dark"))
'@ | python -
    if ($LASTEXITCODE) { throw "Fixture creation failed" }
    $captureDir = Join-Path $data 'snapshots\ops_ledger.sqlite3'
    New-Item -ItemType Directory -Path $captureDir -Force | Out-Null
    $snapshot = Join-Path $captureDir 'cam_1_CI-1_123_abc.jpg'
    [IO.File]::WriteAllBytes($snapshot, [byte[]](255,216,1,2,255,217))
    $configHash = (Get-FileHash -LiteralPath $config).Hash
    $snapshotHash = (Get-FileHash -LiteralPath $snapshot).Hash

    if (-not (Test-Path -LiteralPath $runKey)) { New-Item -Path $runKey | Out-Null }
    New-ItemProperty -Path $runKey -Name $runName -Value $alternate -PropertyType String -Force | Out-Null
    Invoke-Setup $install $true
    $installed = $true
    $exe = Join-Path $install 'MomontumOpsWorkbench.exe'
    if ((Get-Item -LiteralPath $exe).VersionInfo.ProductVersion -cne $ExpectedVersion) {
        throw "Installed executable version differs"
    }
    Assert-RunValue $alternate
    Assert-Data

    # Run the installed EXE with its actual default data directory, not a fake path.
    $proc = Start-Process -FilePath $exe -WorkingDirectory $install -ArgumentList '--headless --port 18767' -PassThru
    $ready = $false
    for ($i = 0; $i -lt 50; $i++) {
        if ($proc.HasExited) { throw "Installed EXE exited early" }
        try {
            $reply = Invoke-RestMethod -Uri 'http://127.0.0.1:18767/api/v1/readyz' -TimeoutSec 1
            if ($reply.ok -and $reply.checks.camera_records -eq 1) { $ready = $true; break }
        } catch {}
        Start-Sleep -Milliseconds 400
    }
    if (-not $ready) { throw "Installed EXE did not open existing data" }
    $migration = Invoke-RestMethod -Uri 'http://127.0.0.1:18767/api/v1/system/migrations' -TimeoutSec 5
    $hotspots = Invoke-RestMethod -Uri 'http://127.0.0.1:18767/api/v1/ir/hotspots?limit=5' -TimeoutSec 5
    if (-not $migration.up_to_date -or $migration.current_version -lt 26 -or
        $hotspots.items[0].camera_name -cne 'installer-fixture' -or $hotspots.items[0].max_temp_c -ne 81) {
        throw "Installed EXE did not migrate the old ledger and retain the historical sample"
    }
    $backup = @(Get-ChildItem -LiteralPath $data -Filter 'ops_ledger.sqlite3.pre_migrate_*.bak' -File)
    if ($backup.Count -ne 1) { throw "Expected exactly one pre-migration SQLite backup" }
    $env:OFFICE_INSTALLER_MIGRATION_BACKUP = $backup[0].FullName
    @'
from contextlib import closing
import os
import sqlite3

from schema_migrator import MIGRATIONS

with closing(sqlite3.connect(os.environ["OFFICE_INSTALLER_MIGRATION_BACKUP"])) as backup:
    assert backup.execute("PRAGMA quick_check").fetchone() == ("ok",)
    assert backup.execute("SELECT MAX(version) FROM schema_migrations").fetchone() == (25,)
    assert backup.execute("SELECT camera_name, max_temp_c FROM ir_hotspots").fetchall() == [("installer-fixture", 81)]
with closing(sqlite3.connect(os.environ["OFFICE_INSTALLER_DB"])) as upgraded:
    assert upgraded.execute("SELECT MAX(version) FROM schema_migrations").fetchone() == (MIGRATIONS[-1][0],)
    assert upgraded.execute(
        "SELECT 1 FROM sqlite_master WHERE name = 'idx_ir_hotspots_alert_temperature'"
    ).fetchone() == (1,)
'@ | python -
    if ($LASTEXITCODE) { throw "Old schema or pre-migration backup failed verification" }
    $duplicate = Start-Process -FilePath $exe -WorkingDirectory $install -ArgumentList '--headless --port 18767' -PassThru
    try {
        if (-not $duplicate.WaitForExit(25000) -or $duplicate.ExitCode -ne 2) {
            throw "Second Office process did not reject the occupied port"
        }
        $stillReady = Invoke-RestMethod -Uri 'http://127.0.0.1:18767/api/v1/readyz' -TimeoutSec 5
        if ($proc.HasExited -or -not $stillReady.ok -or $stillReady.checks.camera_records -ne 1) {
            throw "The occupied-port check disrupted the original Office process"
        }
    } finally {
        if (-not $duplicate.HasExited) { $duplicate.Kill($true); $duplicate.WaitForExit(10000) | Out-Null }
    }

    $mutex = [Threading.Mutex]::OpenExisting('Local\MomontumOpsWorkbench-Application-v1')
    $mutex.Dispose()
    Invoke-Setup $install $false
    Invoke-Uninstall $false
    if ($proc.HasExited) { throw "Setup closed the active Office process" }
    $proc.Kill($true)
    $proc.WaitForExit(10000) | Out-Null
    $proc = $null

    # Reinstall into original directory and verify both standard and legacy data.
    $legacy = Join-Path $install 'legacy-user-data.txt'
    Set-Content -LiteralPath $legacy -Value 'preserve-this-file'
    $legacyDb = Join-Path $install 'ops_ledger.sqlite3'
    $env:OFFICE_LEGACY_INSTALLER_DB = $legacyDb
    python -c "import os; from mcp_http_server import OpsRepository; r=OpsRepository(os.environ['OFFICE_LEGACY_INSTALLER_DB']); r.create_camera({'cabinet':'legacy','channel_no':'L-1','camera_name':'legacy-camera','ip_address':'10.10.0.9'}); r.close()"
    if ($LASTEXITCODE) { throw "Legacy fixture creation failed" }
    $legacyHash = (Get-FileHash -LiteralPath $legacyDb).Hash
    Invoke-Setup $install $true
    Assert-RunValue $alternate
    Assert-Data
    if ((Get-Content -LiteralPath $legacy) -ne 'preserve-this-file') { throw "Legacy file lost on upgrade" }
    Invoke-Uninstall
    $installed = $false
    if (Test-Path -LiteralPath $exe) { throw "Uninstall left program executable" }
    if ((Get-Content -LiteralPath $legacy) -ne 'preserve-this-file') { throw "Uninstall deleted legacy user data" }
    Assert-Data
    Assert-RunValue $alternate
    if ((Get-FileHash -LiteralPath $legacyDb).Hash -ne $legacyHash) { throw "Legacy database was modified" }

    # Reinstall, register only this installed EXE, then verify ownership-aware cleanup.
    Invoke-Setup $install $true
    $installed = $true
    $own = '"' + $exe + '" --start-minimized'
    New-ItemProperty -Path $runKey -Name $runName -Value $own -PropertyType String -Force | Out-Null
    Invoke-Uninstall
    $installed = $false
    if ((Get-ItemProperty -Path $runKey -Name $runName -ErrorAction SilentlyContinue)) {
        throw "Uninstall left its own autostart entry"
    }
    Assert-Data
    Write-Host "P425 installer lifecycle passed: portable protection, legacy database migration and backup, occupied-port rejection, active-process block, upgrade, uninstall, retained data, autostart ownership"
} finally {
    if ($proc -and -not $proc.HasExited) { $proc.Kill($true); $proc.WaitForExit(10000) | Out-Null }
    if ($installed) { try { Invoke-Uninstall } catch { Write-Warning "CI cleanup uninstall failed: $_" } }
    if ($null -eq $previous) {
        Remove-ItemProperty -Path $runKey -Name $runName -ErrorAction SilentlyContinue
    } else {
        New-ItemProperty -Path $runKey -Name $runName -Value $previous -PropertyType String -Force | Out-Null
    }
    Remove-Item Env:OFFICE_INSTALLER_DB -ErrorAction SilentlyContinue
    Remove-Item Env:OFFICE_INSTALLER_CONFIG -ErrorAction SilentlyContinue
    Remove-Item Env:OFFICE_INSTALLER_MIGRATION_BACKUP -ErrorAction SilentlyContinue
    Remove-Item Env:OFFICE_LEGACY_INSTALLER_DB -ErrorAction SilentlyContinue
    if ($createdData) { Remove-Item -LiteralPath $data -Recurse -Force }
    if (Test-Path -LiteralPath $root) { Remove-Item -LiteralPath $root -Recurse -Force }
}
