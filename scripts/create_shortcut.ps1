# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 BD1BWG
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$exe = Join-Path $root '班级作业板.exe'
$bat = Join-Path $root '启动班级作业板.bat'
$target = $null
if (Test-Path -LiteralPath $exe) { $target = $exe }
elseif (Test-Path -LiteralPath $bat) { $target = $bat }
else { throw '找不到启动文件。请确认压缩包已经完整解压。' }

$desktop = [Environment]::GetFolderPath('Desktop')
$shortcutPath = Join-Path $desktop '班级作业板.lnk'
$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($shortcutPath)
$shortcut.TargetPath = $target
$shortcut.WorkingDirectory = $root
$shortcut.Description = '班级作业板 —— 教室白板作业看板'
$icon = Join-Path $root 'assets\app.ico'
if (Test-Path -LiteralPath $icon) { $shortcut.IconLocation = "$icon,0" }
$shortcut.Save()
Write-Host "桌面快捷方式已创建：$shortcutPath"
Write-Host '以后双击桌面上的“班级作业板”图标即可打开。'
