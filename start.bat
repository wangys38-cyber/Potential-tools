@echo off
chcp 936 >nul 2>&1
cd /d "%~dp0"

"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -Command "if (Get-NetTCPConnection -LocalPort 5000 -State Listen -ErrorAction SilentlyContinue) { Start-Process 'http://127.0.0.1:5000' } else { Start-Process -FilePath 'D:\Potential-tools\venv\Scripts\pythonw.exe' -ArgumentList 'app.py' -WorkingDirectory 'D:\Potential-tools' -WindowStyle Hidden; Start-Sleep -Seconds 10; Start-Process 'http://127.0.0.1:5000' }"
exit /b 0
