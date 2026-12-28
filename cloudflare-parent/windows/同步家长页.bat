@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
if not exist "runtime\python.exe" (
  echo 请在“班级作业板”程序目录中运行：本批处理需与 app.pyc、runtime、data 在同一目录。
  pause
  exit /b 1
)
if not exist "sync_parent.py" (
  echo 找不到 sync_parent.py，请把作业查看页同步脚本复制到程序目录。
  pause
  exit /b 1
)
"runtime\python.exe" "sync_parent.py" --app-root "%~dp0" --data-dir "%~dp0data" %*
if errorlevel 1 (
  echo.
  echo 同步失败，请查看上面的错误信息。
  pause
)
endlocal
