@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
title 班级作业板 - 创建桌面快捷方式
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\create_shortcut.ps1"
echo.
pause
exit /b 0
