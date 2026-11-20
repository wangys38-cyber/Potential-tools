# -*- coding: utf-8 -*-
# Potential Tools 应用 watchdog：每 5 分钟由计划任务调用一次。
# 端口已监听则直接退出；进程已存在但还没监听时等待启动；确认无进程且无端口才拉起。

$ErrorActionPreference = 'Stop'
$root = 'D:\Potential-tools'
$log = Join-Path $root 'logs\watchdog.log'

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

$mutex = New-Object System.Threading.Mutex($false, 'Global\PotentialToolsAppWatchdog')
$hasLock = $false
try {
    $hasLock = $mutex.WaitOne(0)
    if (-not $hasLock) { exit 0 }

    if (Test-AppPort) { exit 0 }

    $procs = @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -like 'pythonw*.exe' -and $_.CommandLine -like '*Potential-tools*app.py*' })

    if ($procs.Count -gt 0) {
        # 进程已在，可能正在启动；给 20 秒再确认，不重复拉起。
        Start-Sleep -Seconds 20
        if (Test-AppPort) {
            Write-Log ("already-starting; now listening; pid={0}" -f ($procs[0].ProcessId))
        } else {
            Write-Log ("process exists but port not listening; pid={0}; no duplicate start" -f ($procs[0].ProcessId))
        }
        exit 0
    }

    Write-Log 'service down; starting app'
    $cmd = 'cmd.exe /c "D:\Potential-tools\scripts\launch_app.cmd"'
    $result = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{ CommandLine = $cmd }
    Write-Log ("start request pid={0} return={1}" -f $result.ProcessId, $result.ReturnValue)

    $ok = $false
    for ($i = 0; $i -lt 12; $i++) {
        Start-Sleep -Seconds 5
        if (Test-AppPort) { $ok = $true; break }
    }
    if ($ok) {
        Write-Log 'service is listening on port 5000'
    } else {
        Write-Log 'service did not open port 5000 within 60s'
    }
} catch {
    try { Write-Log ("watchdog error: {0}" -f $_.Exception.Message) } catch { }
} finally {
    if ($hasLock) { $mutex.ReleaseMutex() }
    $mutex.Dispose()
}
