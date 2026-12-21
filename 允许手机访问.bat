@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
title 班级作业板 - 允许手机访问
echo 即将请求管理员权限，为班级作业板放行 Windows 防火墙。
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\allow_firewall.ps1"
echo.
pause
exit /b 0
