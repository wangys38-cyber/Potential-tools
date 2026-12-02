# -*- coding: utf-8 -*-
# Potential Tools 应用 watchdog：每 5 分钟由计划任务调用一次。
# 健康判断优先看 /api/scheduler/status，其次看端口；连续 2 次失败才重启，避免误杀启动中的进程。

$ErrorActionPreference = 'Stop'
$root = 'D:\Potential-tools'
$logDir = Join-Path $root 'logs'
$log = Join-Path $logDir 'watchdog.log'
$stateFile = Join-Path $logDir 'watchdog_state.json'
$healthUrl = 'http://127.0.0.1:5000/api/scheduler/status'
$failureThreshold = 2

if (-not (Test-Path -LiteralPath $logDir)) {
    New-Item -ItemType Directory -Path $logDir -Force | Out-Null
}

# 日志轮转：超过 1MB 保留一份 .1，避免日志无限增长。
if (Test-Path -LiteralPath $log) {
    $logItem = Get-Item -LiteralPath $log
    if ($logItem.Length -gt 1MB) {
        Move-Item -LiteralPath $log -Destination ($log + '.1') -Force
    }
}

function Write-Log([string]$message) {
    $line = '{0:yyyy-MM-dd HH:mm:ss} {1}' -f (Get-Date), $message
    Add-Content -LiteralPath $log -Value $line -Encoding utf8
}

function Test-AppPort {
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $task = $client.ConnectAsync('127.0.0.1', 5000)
        if ($task.Wait(1500) -and $client.Connected) { return $true }
    } catch {
        return $false
    } finally {
        $client.Dispose()
    }
    return $false
}

function Test-AppHealth {
    if (-not (Test-AppPort)) { return $false }
    try {
        $resp = Invoke-WebRequest -Uri $healthUrl -UseBasicParsing -TimeoutSec 10
        return ($resp.StatusCode -eq 200)
    } catch {
        return $false
    }
}

function Get-AppProcesses {
    $all = @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -like 'pythonw*.exe' })
    # 直接匹配项目 venv 里的启动器；再用父进程关系补上它拉起的 pythonw3.13 子进程
    # （子进程的 ExecutablePath 在 WindowsApps，但 CommandLine 仍是 app.py）。
    $direct = @($all | Where-Object {
        $_.ExecutablePath -like "$root\*" -or $_.CommandLine -like "*$root*app.py*"
    })
    $ids = @($direct | ForEach-Object { [int]$_.ProcessId })
    $children = @($all | Where-Object {
        $ids -contains [int]$_.ParentProcessId -and $_.CommandLine -like '*app.py*'
    })
    return @($direct + $children | Sort-Object ProcessId -Unique)
}

function Read-State {
    if (Test-Path -LiteralPath $stateFile) {
        try {
            $raw = Get-Content -LiteralPath $stateFile -Raw -Encoding utf8
            if ($raw) {
                $obj = $raw | ConvertFrom-Json
                return @{
                    consecutiveFailures = [int]$obj.consecutiveFailures
                    lastStatus = [string]$obj.lastStatus
                    lastCheck = [string]$obj.lastCheck
                }
            }
        } catch { }
    }
    return @{ consecutiveFailures = 0; lastStatus = ''; lastCheck = '' }
}

function Save-State([int]$failures, [string]$status) {
    $obj = @{
        consecutiveFailures = $failures
        lastStatus = $status
        lastCheck = (Get-Date).ToString('yyyy-MM-dd HH:mm:ss')
    }
    $obj | ConvertTo-Json -Compress | Set-Content -LiteralPath $stateFile -Encoding utf8
}

function Start-App {
    Write-Log 'service down; starting app'
    $cmd = 'cmd.exe /c "D:\Potential-tools\scripts\launch_app.cmd"'
    $result = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{ CommandLine = $cmd }
    Write-Log ("start request pid={0} return={1}" -f $result.ProcessId, $result.ReturnValue)
    for ($i = 0; $i -lt 12; $i++) {
        Start-Sleep -Seconds 5
        if (Test-AppHealth) {
            Write-Log 'service is healthy on port 5000'
            Save-State 0 'healthy'
            return $true
        }
    }
    Write-Log 'service did not become healthy within 60s'
    return $false
}

function Restart-App([array]$procs, [string]$reason) {
    Write-Log ("restarting app after consecutive failures: {0}" -f $reason)
    foreach ($p in $procs) {
        try {
            Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue
            Write-Log ("stopped pid={0}" -f $p.ProcessId)
        } catch {
            Write-Log ("stop pid={0} failed: {1}" -f $p.ProcessId, $_.Exception.Message)
        }
    }
    Start-Sleep -Seconds 3
    return Start-App
}

$mutex = New-Object System.Threading.Mutex($false, 'Global\PotentialToolsAppWatchdog')
$hasLock = $false
try {
    $hasLock = $mutex.WaitOne(0)
    if (-not $hasLock) { exit 0 }

    $state = Read-State
    $failures = [int]$state.consecutiveFailures

    if (Test-AppHealth) {
        if ($failures -gt 0) { Write-Log 'service recovered; reset failure counter' }
        Save-State 0 'healthy'
        exit 0
    }

    $failures = $failures + 1
    $procs = Get-AppProcesses
    Write-Log ("health check failed ({0}/{1}); pid count={2}" -f $failures, $failureThreshold, $procs.Count)

    if ($procs.Count -gt 0) {
        # 进程在但服务不健康：先给 20 秒启动窗口；超过阈值则强制重启。
        if ($failures -lt $failureThreshold) {
            Start-Sleep -Seconds 20
            if (Test-AppHealth) {
                Write-Log ("recovered during startup window; pid={0}" -f ($procs[0].ProcessId))
                Save-State 0 'healthy'
                exit 0
            }
            Write-Log ("process exists but unhealthy; waiting for next check; pid={0}" -f ($procs[0].ProcessId))
            Save-State $failures 'unhealthy-process'
            exit 0
        }
        $ok = Restart-App $procs 'process unhealthy twice'
        if (-not $ok) { Save-State $failures 'restart-failed' }
        exit 0
    }

    if ($failures -lt $failureThreshold) {
        Write-Log 'no app process; starting immediately'
        $ok = Start-App
        if (-not $ok) { Save-State $failures 'start-failed' }
        exit 0
    }

    $ok = Start-App
    if (-not $ok) { Save-State $failures 'start-failed' }
} catch {
    try { Write-Log ("watchdog error: {0}" -f $_.Exception.Message) } catch { }
    try { Save-State ([int]$state.consecutiveFailures + 1) 'watchdog-error' } catch { }
} finally {
    if ($hasLock) { $mutex.ReleaseMutex() }
    $mutex.Dispose()
}
