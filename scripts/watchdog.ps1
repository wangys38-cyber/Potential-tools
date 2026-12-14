# Potential-tools watchdog.
# Started by scheduled task "PotentialToolsServer" at logon; the task also repeats every 5 minutes,
# so this script is restarted automatically if it gets killed.
# - port 5000 not listening: start app.py, but never spawn while a young app.py is still booting
# - port 5000 listening but /health fails 3 times in a row: kill and restart app.py
$ErrorActionPreference = 'SilentlyContinue'

$root = 'D:\Potential-tools'
# 固定会话密钥：不设置时 auth.py 每次启动都会生成随机值，重启即把所有用户踢下线。
$secretFile = Join-Path $root 'data\session_secret.txt'
if (Test-Path -LiteralPath $secretFile) {
    $env:SESSION_SECRET = (Get-Content -LiteralPath $secretFile -Raw).Trim()
}
$py = Join-Path $root 'venv\Scripts\pythonw.exe'
$logDir = Join-Path $root 'logs'
$log = Join-Path $logDir 'watchdog.log'
$maxLogBytes = 5MB

if (-not (Test-Path $logDir)) { New-Item -ItemType Directory -Path $logDir | Out-Null }

function Write-Log([string]$msg) {
    try {
        if ((Test-Path -LiteralPath $log) -and ((Get-Item -LiteralPath $log).Length -gt $maxLogBytes)) {
            Move-Item -LiteralPath $log -Destination ($log + '.1') -Force
        }
        "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') $msg" | Add-Content -LiteralPath $log -Encoding utf8
    } catch {}
}

function Get-AppProcesses {
    @(Get-CimInstance Win32_Process -Filter "Name='pythonw.exe' OR Name='python.exe'" -ErrorAction SilentlyContinue |
      Where-Object { $_.CommandLine -like '*app.py*' })
}

Write-Log "watchdog started (pid=$PID)"

$healthFailures = 0
$lastStart = [datetime]::MinValue

while ($true) {
    $listen = Get-NetTCPConnection -LocalPort 5000 -State Listen -ErrorAction SilentlyContinue
    $procs = Get-AppProcesses

    if ($listen) {
        $healthOk = $false
        try {
            $resp = Invoke-WebRequest -Uri 'http://127.0.0.1:5000/health' -UseBasicParsing -TimeoutSec 8
            $healthOk = ($resp.StatusCode -eq 200)
        } catch { $healthOk = $false }

        if ($healthOk) {
            if ($healthFailures -gt 0) { Write-Log 'health recovered' }
            $healthFailures = 0
        } else {
            $healthFailures++
            Write-Log "health check failed ($healthFailures/3)"
            if ($healthFailures -ge 3) {
                foreach ($p in $procs) {
                    Write-Log ("health failed 3 times, killing pid={0}" -f $p.ProcessId)
                    Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue
                }
                $healthFailures = 0
            }
        }
    } else {
        $healthFailures = 0
        $stale = $false
        foreach ($p in $procs) {
            $age = ((Get-Date) - [datetime]$p.CreationDate).TotalSeconds
            if ($age -gt 300) {
                $stale = $true
                Write-Log ("app.py startup timeout, killing pid={0} after {1}s" -f $p.ProcessId, [int]$age)
                Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue
            }
        }

        if (-not $procs -or $stale) {
            # guard against a restart storm while the port is binding
            if (((Get-Date) - $lastStart).TotalSeconds -ge 20) {
                Write-Log 'port 5000 not listening, starting server'
                if (Test-Path -LiteralPath $py) {
                    Start-Process -FilePath $py -ArgumentList 'app.py' -WorkingDirectory $root -WindowStyle Hidden `
                        -RedirectStandardOutput (Join-Path $logDir 'server_stdout.log') `
                        -RedirectStandardError (Join-Path $logDir 'server_stderr.log')
                    $lastStart = Get-Date
                } else {
                    Write-Log "pythonw missing: $py"
                }
            }
        }
    }

    Start-Sleep -Seconds 30
}
