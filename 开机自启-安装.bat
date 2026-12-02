@echo off
chcp 936 >nul 2>&1
set "STARTUP=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup"
copy /y "%~dp0静默启动.bat" "%STARTUP%\PotentialTools.bat" >nul
if errorlevel 1 (
    echo [失败] 无法写入开机启动目录
) else (
    echo [完成] 已设置开机自启：%STARTUP%\PotentialTools.bat
    echo 下次开机后访问 http://127.0.0.1:5000
)
timeout /t 3 >nul
