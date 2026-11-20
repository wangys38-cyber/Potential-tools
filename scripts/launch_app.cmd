@echo off
setlocal
set "DB_DIR=D:\app\data"
cd /d "D:\Potential-tools"
if not exist "logs" mkdir "logs"
".venv\Scripts\pythonw.exe" app.py >> "logs\app_runtime.out.log" 2>> "logs\app_runtime.err.log"
