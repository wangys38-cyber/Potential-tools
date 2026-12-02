@echo off
setlocal
set "DB_DIR=D:\app\data"
rem 本地已缓存 bge 模型，禁用联网校验可显著缩短冷启动加载时间
set "HF_HUB_OFFLINE=1"
set "TRANSFORMERS_OFFLINE=1"
set "HF_HUB_DISABLE_TELEMETRY=1"
cd /d "D:\Potential-tools"
if not exist "logs" mkdir "logs"

rem Rotate runtime logs at 2MB, keep one .1 backup.
if exist "logs\app_runtime.out.log" (
  for %%A in ("logs\app_runtime.out.log") do if %%~zA GTR 2097152 (
    if exist "logs\app_runtime.out.1.log" del /q "logs\app_runtime.out.1.log"
    move /y "logs\app_runtime.out.log" "logs\app_runtime.out.1.log" >nul
  )
)
if exist "logs\app_runtime.err.log" (
  for %%A in ("logs\app_runtime.err.log") do if %%~zA GTR 2097152 (
    if exist "logs\app_runtime.err.1.log" del /q "logs\app_runtime.err.1.log"
    move /y "logs\app_runtime.err.log" "logs\app_runtime.err.1.log" >nul
  )
)

"D:\Potential-tools\.venv\Scripts\pythonw.exe" "D:\Potential-tools\app.py" >> "D:\Potential-tools\logs\app_runtime.out.log" 2>> "D:\Potential-tools\logs\app_runtime.err.log"
