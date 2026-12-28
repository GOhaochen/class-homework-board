@echo off
chcp 65001 >nul
schtasks /Delete /TN "班级作业板-作业查看页同步" /F >nul 2>&1
schtasks /Delete /TN "班级作业板-家长页同步" /F >nul 2>&1
echo 已尝试删除旧版同步计划任务（班级作业板-作业查看页同步 / 历史“班级作业板-家长页同步”）。
echo 如“任务计划程序”中仍有残留，可手动删除；之后可删除 sync_parent.py、windows 批处理与 parent-sync.json。
echo 软件内置同步（设置 → 三方共阅）不需要任何计划任务；卸载本任务不会影响内置同步。
pause
