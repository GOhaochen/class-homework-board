@echo off
chcp 65001 >nul
schtasks /Delete /TN "班级作业板-家长页同步" /F
pause
