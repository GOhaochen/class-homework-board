@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
if not exist "runtime\pythonw.exe" exit /b 1
if not exist "sync_parent.py" exit /b 1
if not exist "data\logs" mkdir "data\logs"
"runtime\pythonw.exe" "sync_parent.py" --app-root "%~dp0" --data-dir "%~dp0data" --quiet >> "data\logs\parent-sync.log" 2>&1
endlocal
