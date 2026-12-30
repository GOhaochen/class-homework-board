@echo off
set "PATH=%SystemRoot%\system32;%SystemRoot%;%PATH%"
chcp 65001 >nul
setlocal EnableExtensions
title 班级作业板 便携升级到 1.5.1
set "SRC=%~dp0payload"
set "DST=%~1"
if "%DST%"=="" (
  echo.
  echo 本程序用于把旧版“便携版”班级作业板升级到 1.5.1。
  echo 不会修改、覆盖或删除旧目录里的 data 文件夹。
  echo 已保存的设置都在 data 中，升级后会保留；三方共阅配置请在升级后到“设置 → 三方共阅”确认或填写。
  echo 升级会清理旧版遗留的 app.py，并让启动器优先运行 app.pyc；1.5.1 还会更新快捷方式启动器（唤起已有窗口并写诊断日志）。
  echo.
  set /p "DST=请输入旧版班级作业板文件夹路径（可把文件夹拖到本窗口后按回车）: "
)
set "DST=%DST:"=%"
if "%DST%"=="" goto :usage
if not exist "%DST%\" goto :missing
if not exist "%SRC%\app.pyc" goto :bad_payload
if not exist "%DST%\data" if not exist "%DST%\app.py" if not exist "%DST%\app.pyc" if not exist "%DST%\班级作业板.exe" (
  goto :not_target
)
echo.
echo 目标目录：%DST%
rem Remove only program folders/files from the old version. data\ is never listed.
rem Also drop a legacy app.py (the launcher prefers app.pyc; a stale app.py must not shadow it).
for %%D in (homework_board runtime assets licenses scripts docs tests __pycache__) do (
  if exist "%DST%\%%D" rmdir /s /q "%DST%\%%D"
)
for %%F in (app.py app.pyc 班级作业板.exe 启动班级作业板.bat 大屏模式.bat 普通窗口模式.bat 创建桌面快捷方式.bat 允许手机访问.bat README.md CHANGELOG.md LICENSE THIRD_PARTY_NOTICES.md requirements.txt requirements-dev.txt pytest.ini .gitignore) do (
  if exist "%DST%\%%F" del /f /q "%DST%\%%F"
)
echo 正在复制 1.5.1 程序文件（不会复制 data）...
xcopy "%SRC%\*" "%DST%\" /E /I /Y /Q >nul
if errorlevel 1 goto :copy_failed
if not exist "%DST%\app.pyc" goto :copy_failed
if exist "%DST%\app.py" (
  attrib -r -h -s "%DST%\app.py" >nul 2>nul
  del /f /q "%DST%\app.py" >nul 2>nul
)
if exist "%DST%\app.py" goto :legacy_app_failed
echo.
echo [完成] 已升级到 1.5.1，data 数据文件夹未做任何修改。
echo 旧版遗留的 app.py 已清理，启动器会优先运行 app.pyc。
echo 现在可以从原快捷方式启动，或双击目标目录里的“启动班级作业板.bat”（大屏模式用“大屏模式.bat”）。
echo 升级后可在 设置 → 三方共阅 填写/确认推送令牌，并点“保存并同步”。
echo.
pause
exit /b 0

:usage
echo 未输入目标目录。
pause
exit /b 2

:missing
echo 目标目录不存在：%DST%
pause
exit /b 2

:bad_payload
echo 升级包不完整：找不到 payload\app.pyc。
echo 请重新解压完整升级包。
pause
exit /b 2

:not_target
echo 该目录看起来不是旧版班级作业板目录：%DST%
echo 请选择包含 data、班级作业板.exe、app.pyc 或 app.py 的文件夹。
pause
exit /b 2

:copy_failed
echo.
echo [失败] 复制文件失败，可能旧版仍在运行或没有写入权限。
echo 请先关闭班级作业板，检查目标目录权限后重试。
echo data 文件夹没有被本脚本删除；如已部分更新，可重新运行本程序。
pause
exit /b 1

:legacy_app_failed
echo.
echo [失败] 无法删除旧版遗留的 app.py（可能被占用或只读）。
echo 请先关闭班级作业板与占用 app.py 的编辑器，然后重新运行本程序；
echo 启动器会优先运行 app.pyc，但请务必清理旧的 app.py 以免混淆。
pause
exit /b 1
