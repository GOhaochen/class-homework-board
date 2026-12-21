# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 BD1BWG
# Best-effort stop of the classroom homework board belonging to one install.
# Only python/pythonw processes whose command line contains this installation
# directory and app.py or app.pyc are stopped. Used by the update package.
param([string]$Root = '')
$ErrorActionPreference = 'SilentlyContinue'

$processes = Get-CimInstance Win32_Process | Where-Object {
    ($_.Name -ieq 'pythonw.exe' -or $_.Name -ieq 'python.exe') -and
    $_.CommandLine -and
    $_.CommandLine -match '(?i)(^|[\\/])app\.pyc?([" ]|$)' -and
    ($Root -eq '' -or $_.CommandLine -like "*$Root*")
}
foreach ($process in $processes) {
    Stop-Process -Id $process.ProcessId -Force -ErrorAction SilentlyContinue
}
Start-Sleep -Milliseconds 800
