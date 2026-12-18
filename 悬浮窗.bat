@echo off
chcp 936 >nul 2>&1
cd /d "%~dp0"
start "" "D:\Potential-tools\venv\Scripts\pythonw.exe" "D:\Potential-tools\desktop_assistant.py"
exit /b 0