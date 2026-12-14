# Potential-tools local deploy with rollback.
# Usage:
#   .\scripts\deploy_local.ps1 -Source D:\builds\Potential-tools-11.1.0.zip -Version 11.1.0
#   .\scripts\deploy_local.ps1 -Source D:\builds\11.1.0 -DryRun
# Never touches data/, logs/, uploads/, venv/.
param(
    [Parameter(Mandatory = $true)][string]$Source,
    [string]$Version = '',
    [string]$ExpectedTag = '',
    [switch]$DryRun,
    [switch]$SkipRestart
)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
$Python = Join-Path $Root 'venv\Scripts\python.exe'
$PythonW = Join-Path $Root 'venv\Scripts\pythonw.exe'
$Health = 'http://127.0.0.1:5000/health'
$ExcludeDirs = @('venv', 'data', 'logs', 'uploads', 'backups', 'releases', '.git', '__pycache__', '.pytest_cache', '.jinja_cache')
$ExcludeFiles = @('*.pyc', '*.log', '*.db', '*.db-wal', '*.db-shm')

function Get-AppVersion([string]$dir) {
    $file = Join-Path $dir 'version.py'
    if (-not (Test-Path $file)) { throw "version.py not found in $dir" }
    $line = Select-String -Path $file -Pattern "^APP_VERSION\s*=\s*'([^']+)'" | Select-Object -First 1
    if (-not $line) { throw "APP_VERSION not found in $file" }
    return $line.Matches[0].Groups[1].Value
}

function Stop-App {
    $listeners = Get-NetTCPConnection -LocalPort 5000 -State Listen -ErrorAction SilentlyContinue
    foreach ($item in $listeners) {
        Stop-Process -Id $item.OwningProcess -Force -ErrorAction SilentlyContinue
    }
    Start-Sleep -Seconds 2
}

function Start-App {
    Start-Process -FilePath $PythonW -ArgumentList 'app.py' -WorkingDirectory $Root -WindowStyle Hidden
}

function Wait-Healthy([string]$expectVersion, [int]$seconds = 60) {
    $deadline = (Get-Date).AddSeconds($seconds)
    while ((Get-Date) -lt $deadline) {
        try {
            $res = Invoke-RestMethod -Uri $Health -TimeoutSec 3
            if ($res.status -eq 'ok' -and $res.version -eq $expectVersion) {
                return $res
            }
        } catch {
            Start-Sleep -Seconds 2
        }
    }
    return $null
}

Write-Output "[deploy] root=$Root"

$temp = $null
if (Test-Path $Source -PathType Container) {
    $sourceDir = (Resolve-Path $Source).Path
} elseif (Test-Path $Source -PathType Leaf) {
    $temp = Join-Path $env:TEMP ("pt_deploy_" + [Guid]::NewGuid().ToString('N'))
    Expand-Archive -Path $Source -DestinationPath $temp -Force
    # release.ps1 生成的包带 Potential-tools-<version>/ 前缀，解压后向下钻一层
    if (-not (Test-Path (Join-Path $temp 'version.py'))) {
        $entries = @(Get-ChildItem -LiteralPath $temp)
        if ($entries.Count -eq 1 -and $entries[0].PSIsContainer) {
            $sourceDir = $entries[0].FullName
        } else {
            $sourceDir = $temp
        }
    } else {
        $sourceDir = $temp
    }
} else {
    throw "source not found: $Source"
}

$newVersion = if ($Version) { $Version } else { Get-AppVersion $sourceDir }
if ($ExpectedTag) {
    $tagVersion = $ExpectedTag.TrimStart('v', 'V')
    if ($tagVersion -ne $newVersion) {
        throw "ExpectedTag $ExpectedTag 与源包版本 $newVersion 不一致，中止部署"
    }
    Write-Output "[deploy] tag check passed: $ExpectedTag"
}
$oldVersion = Get-AppVersion $Root
Write-Output "[deploy] $oldVersion -> $newVersion  source=$sourceDir"

if ($DryRun) {
    Write-Output '[deploy] dry-run: version check passed, no files changed'
    if ($temp) { Remove-Item $temp -Recurse -Force -ErrorAction SilentlyContinue }
    exit 0
}

$stamp = Get-Date -Format 'yyyyMMdd_HHmmss'
$deployBackup = Join-Path $Root ("backups\deploy-" + $stamp)
New-Item -ItemType Directory -Force -Path $deployBackup | Out-Null
foreach ($item in @('data\users.db', 'data\scheduler\tasks.json', 'data\scheduler\logs.json')) {
    $full = Join-Path $Root $item
    if (Test-Path $full) {
        $dest = Join-Path $deployBackup (Split-Path $item -Leaf)
        Copy-Item -LiteralPath $full -Destination $dest -Force
    }
}
Write-Output "[deploy] data backup: $deployBackup"

$snapshot = Join-Path $Root ("releases\" + $oldVersion + "_" + $stamp)
New-Item -ItemType Directory -Force -Path $snapshot | Out-Null
$rcArgs = @($Root, $snapshot, '/E', '/NFL', '/NDL', '/NJH', '/NJS', '/NP', '/XD')
$rcArgs += $ExcludeDirs
$rcArgs += @('/XF')
$rcArgs += $ExcludeFiles
& robocopy @rcArgs | Out-Null
Write-Output "[deploy] code snapshot: $snapshot"

$applyArgs = @($sourceDir, $Root, '/E', '/NFL', '/NDL', '/NJH', '/NJS', '/NP', '/XD')
$applyArgs += $ExcludeDirs
$applyArgs += @('/XF')
$applyArgs += $ExcludeFiles
& robocopy @applyArgs | Out-Null
$copyCode = $LASTEXITCODE
if ($copyCode -ge 8) {
    throw "robocopy failed with code $copyCode"
}
Write-Output '[deploy] files applied'

if (-not $SkipRestart) {
    Stop-App
    Start-App
    $health = Wait-Healthy -expectVersion $newVersion -seconds 60
    if ($null -eq $health) {
        Write-Output "[deploy] health check failed, rolling back to $oldVersion"
        $rollbackArgs = @($snapshot, $Root, '/E', '/NFL', '/NDL', '/NJH', '/NJS', '/NP', '/XD')
        $rollbackArgs += $ExcludeDirs
        $rollbackArgs += @('/XF')
        $rollbackArgs += $ExcludeFiles
        & robocopy @rollbackArgs | Out-Null
        Stop-App
        Start-App
        $oldHealth = Wait-Healthy -expectVersion $oldVersion -seconds 60
        if ($null -eq $oldHealth) {
            throw "rollback started but old version is not healthy; check logs/server_stderr.log"
        }
        throw "deploy failed: $newVersion did not become healthy in 60s, rolled back to $oldVersion"
    }
    Write-Output ("[deploy] healthy: version=" + $health.version + " boot_seconds=" + $health.boot_seconds)
}

if ($temp) { Remove-Item $temp -Recurse -Force -ErrorAction SilentlyContinue }
Write-Output "[deploy] done: $newVersion"
