@echo off
setlocal
set "APP_DIR=D:\Potential-tools"
set "PYTHONW=%APP_DIR%\venv\Scripts\pythonw.exe"

"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -Command "if (-not (Get-NetTCPConnection -LocalPort 5000 -State Listen -ErrorAction SilentlyContinue)) { Start-Sleep -Seconds 10; Start-Process -FilePath '%PYTHONW%' -ArgumentList 'app.py' -WorkingDirectory '%APP_DIR%' -WindowStyle Hidden }"

endlocal
exit /b 0
