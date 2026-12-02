@echo off
chcp 936 >nul 2>&1
title Potential Tools - 本地服务
cd /d "%~dp0"

echo ============================================
echo   Potential Tools 本地服务
echo   访问地址: http://127.0.0.1:5000
echo ============================================
echo.
echo 正在启动，加载约需 30-60 秒...
echo.

if not exist "venv\Scripts\python.exe" (
    echo [错误] 未找到虚拟环境 venv
    pause
    exit /b 1
)

start "" /b "%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -Command "Start-Sleep -Seconds 12; Start-Process 'http://127.0.0.1:5000'"

venv\Scripts\python.exe app.py

echo.
echo [已退出] 服务已停止。
pause
