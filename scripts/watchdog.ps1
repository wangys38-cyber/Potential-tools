# Potential-tools 守护脚本：由计划任务在用户登录时启动，与豆包客户端完全解耦。
# 每 30 秒检查一次 5000 端口；不在监听就拉起 app.py，并记录结果。
$ErrorActionPreference = 'SilentlyContinue'
$root = 'D:\Potential-tools'
$py = Join-Path $root 'venv\Scripts\pythonw.exe'
$logDir = Join-Path $root 'logs'
$log = Join-Path $logDir 'watchdog.log'
if (-not (Test-Path $logDir)) { New-Item -ItemType Directory -Path $logDir | Out-Null }

function Write-Log([string]$msg) {
    try { "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') $msg" | Add-Content -LiteralPath $log -Encoding utf8 } catch {}
}

Write-Log "watchdog started (pid=$PID)"

while ($true) {
    $listen = Get-NetTCPConnection -LocalPort 5000 -State Listen -ErrorAction SilentlyContinue
    if (-not $listen) {
        Write-Log 'port 5000 not listening, starting server'
        if (Test-Path -LiteralPath $py) {
            Start-Process -FilePath $py -ArgumentList 'app.py' -WorkingDirectory $root -WindowStyle Hidden
        } else {
            Write-Log "pythonw missing: $py"
        }
        Start-Sleep -Seconds 20
        try {
            $code = (Invoke-WebRequest -Uri 'http://127.0.0.1:5000/health' -TimeoutSec 10 -UseBasicParsing).StatusCode
            Write-Log "restart ok, health=$code"
        } catch {
            Write-Log "restart check failed: $($_.Exception.Message)"
        }
    }
    Start-Sleep -Seconds 30
}
