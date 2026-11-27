@echo off
chcp 936 >nul 2>&1
set "STARTUP=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup"
if exist "%STARTUP%\PotentialTools.bat" (
    del /f /q "%STARTUP%\PotentialTools.bat"
    echo [完成] 已取消开机自启
) else (
    echo [提示] 当前未设置开机自启
)
timeout /t 3 >nul
