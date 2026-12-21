# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 BD1BWG
$ErrorActionPreference = 'Stop'

# Elevate ourselves when needed. Passing the script path as one quoted string
# keeps spaces in the folder name intact when Windows starts the elevated copy.
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    $arguments = "-NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`""
    Start-Process powershell.exe -Verb RunAs -ArgumentList $arguments
    exit 0
}

$root = Split-Path -Parent $PSScriptRoot
$candidates = @(
    (Join-Path $root 'runtime\pythonw.exe'),
    (Join-Path $root 'runtime\python.exe'),
    (Join-Path $root '.venv\Scripts\pythonw.exe'),
    (Join-Path $root '.venv\Scripts\python.exe')
)
$program = $null
foreach ($candidate in $candidates) {
    if (Test-Path -LiteralPath $candidate) { $program = $candidate; break }
}
if (-not $program) {
    $found = Get-Command pythonw.exe -ErrorAction SilentlyContinue
    if (-not $found) { $found = Get-Command python.exe -ErrorAction SilentlyContinue }
    if ($found) { $program = $found.Source }
}
if (-not $program) {
    Write-Host '找不到班级作业板的运行程序，请先把压缩包完整解压。'
    Start-Sleep -Seconds 8
    exit 1
}
$ruleName = 'ClassHomeworkBoard LAN Upload'
Write-Host "正在为以下程序放行 Windows 防火墙：$program"
Get-NetFirewallRule -DisplayName $ruleName -ErrorAction SilentlyContinue | Remove-NetFirewallRule -ErrorAction SilentlyContinue
New-NetFirewallRule -DisplayName $ruleName -Direction Inbound -Program $program -Action Allow -Profile Any -Enabled True | Out-Null
Write-Host '设置完成。现在手机应该可以访问白板上的上传地址了。'
Write-Host '如果仍然打不开，请确认手机和电脑连接在同一个 Wi-Fi / 局域网。'
Start-Sleep -Seconds 8
