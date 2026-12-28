@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
echo 这是旧版/备选的“每 2 分钟计划任务”安装脚本。
echo v1.3.0 起软件已内置同步（设置 → 三方共阅），通常无需再安装本任务；
echo 仅当你要继续使用独立同步脚本 sync_parent.py 时使用。
echo.
if not exist "sync_parent.py" (
  echo 请先把 sync_parent.py 和本批处理复制到“班级作业板”程序目录。
  pause
  exit /b 1
)
schtasks /Create /TN "班级作业板-作业查看页同步" /TR "\"%~dp0家长页后台同步.bat\"" /SC MINUTE /MO 2 /F
if errorlevel 1 (
  echo 创建计划任务失败；可在“任务计划程序”中手动创建，每 2 分钟运行“家长页后台同步.bat”。
) else (
  echo 已创建计划任务：班级作业板-作业查看页同步（每 2 分钟，当前用户登录时运行）。
  echo 电脑 20:30 关机前请确认至少成功同步过一次；作业查看页将保留最后一次同步内容。
  echo 若改用内置同步，请先卸载本计划任务，避免重复推送。
)
pause
endlocal
