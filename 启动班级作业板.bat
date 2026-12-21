@echo off
setlocal EnableExtensions
chcp 65001 >nul
cd /d "%~dp0"
title 班级作业板
set "PYTHONUTF8=1"

set "PYW=%~dp0runtime\pythonw.exe"
set "APP=%~dp0app.py"
if not exist "%APP%" if exist "%~dp0app.pyc" set "APP=%~dp0app.pyc"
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
  echo 【班级作业板】找不到 app.py 或 app.pyc，请重新解压完整压缩包。
  echo.
  pause
  exit /b 1
)

start "" "%PYW%" "%APP%" %*
exit /b 0
