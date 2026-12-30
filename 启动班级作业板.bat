@echo off
setlocal EnableExtensions
chcp 65001 >nul
cd /d "%~dp0"
title 班级作业板
set "PYTHONUTF8=1"

rem v1.5.1：同目录存在启动器 班级作业板.exe 时，优先交给它处理。
rem 启动器由用户点击启动、仍持有前台权限，会先枚举并唤起已运行的大屏/便签窗口，
rem 成功则直接退出（不会再开第二个实例）；只有找不到已有窗口时才拉起 pythonw app.pyc。
rem 这样桌面快捷方式、开始菜单以及 大屏模式.bat/普通窗口模式.bat 都走同一条可靠路径。
if exist "%~dp0班级作业板.exe" (
  start "" "%~dp0班级作业板.exe" %*
  exit /b 0
)

rem 回退：没有启动器 exe 的旧压缩包或源码树，直接用 pythonw 启动。
set "PYW=%~dp0runtime\pythonw.exe"
set "APP=%~dp0app.pyc"
if not exist "%APP%" set "APP=%~dp0app.py"
if not exist "%PYW%" if exist "%~dp0.venv\Scripts\pythonw.exe" set "PYW=%~dp0.venv\Scripts\pythonw.exe"

if not exist "%PYW%" (
  echo.
  echo 【班级作业板】找不到运行环境 runtime\pythonw.exe。
  echo 请把压缩包完整解压，并保留 runtime 文件夹，不要单独移动程序文件。
  echo.
  pause
  exit /b 1
)
if not exist "%APP%" (
  echo.
  echo 【班级作业板】找不到 app.pyc 或 app.py，请重新解压完整压缩包。
  echo.
  pause
  exit /b 1
)

start "" "%PYW%" "%APP%" %*
exit /b 0
