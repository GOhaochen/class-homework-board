#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 BD1BWG
# Rebuild the small Windows launcher.
#
# Delegates to scripts/launcher/build_windows.sh:
#   - when MinGW windres is available, regenerates rsrc_windows_amd64.syso from
#     app.rc + app.manifest + assets/app.ico (version resource + PerMonitorV2
#     manifest + 11-frame icon);
#   - otherwise reuses the checked-in rsrc_windows_amd64.syso;
#   - then builds 班级作业板.exe with Go and verifies the embedded manifest.
#
# Requirements: Go >= 1.23 (GO_BIN); optionally windres (WINDRES).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
exec "$ROOT/scripts/launcher/build_windows.sh" "$@"
