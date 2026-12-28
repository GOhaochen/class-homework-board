@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
echo 这是旧版/备选的独立同步配置脚本。
echo 推荐直接在软件里配置：设置 → 三方共阅（无需计划任务，支持增量同步）。
echo.
if not exist "runtime\python.exe" (
  echo 请在“班级作业板”程序目录中运行。
  pause
  exit /b 1
)
set /p SYNC_URL=作业查看页地址（直接回车使用 https://homework.fire-tnt.cn ）：
if "%SYNC_URL%"=="" set "SYNC_URL=https://homework.fire-tnt.cn"
set /p SYNC_TOKEN=粘贴推送令牌 PUSH_TOKEN（不会显示）：
if "%SYNC_TOKEN%"=="" (
  echo 未输入令牌。
  pause
  exit /b 1
)
"runtime\python.exe" "sync_parent.py" --app-root "%~dp0" --data-dir "%~dp0data" --url "%SYNC_URL%" --token "%SYNC_TOKEN%" --save-config
if errorlevel 1 (
  echo 配置失败。
  pause
  exit /b 1
)
echo 配置已保存到 data\parent-sync.json。正在执行首次全量同步……
"runtime\python.exe" "sync_parent.py" --app-root "%~dp0" --data-dir "%~dp0data" --force
pause
endlocal
