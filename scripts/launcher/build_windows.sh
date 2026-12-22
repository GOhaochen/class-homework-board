#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 BD1BWG
#
# Rebuild the Windows launcher, including its embedded manifest:
#   - icon + version resource from app.rc
#   - RT_MANIFEST from app.manifest (PerMonitorV2 DPI awareness, Win10/11 supportedOS)
#
# Requirements:
#   - Go >= 1.23 (GO_BIN)
#   - MinGW windres (WINDRES) only when app.rc / app.manifest / assets/app.ico changed.
#     Without windres the checked-in rsrc_windows_amd64.syso is reused.
#
# Usage:
#   scripts/launcher/build_windows.sh
#   GO_BIN=/path/to/go WINDRES=/path/to/x86_64-w64-mingw32-windres scripts/launcher/build_windows.sh
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
LAUNCHER="$ROOT/scripts/launcher"
GO_BIN="${GO_BIN:-go}"
WINDRES="${WINDRES:-}"

if [ -z "$WINDRES" ]; then
  for candidate in x86_64-w64-mingw32-windres windres; do
    if command -v "$candidate" >/dev/null 2>&1; then
      WINDRES="$candidate"
      break
    fi
  done
fi

if [ -n "$WINDRES" ] && command -v "$WINDRES" >/dev/null 2>&1; then
  "$WINDRES" --codepage=65001 -O coff -F pe-x86-64 \
    -i "$LAUNCHER/app.rc" -o "$LAUNCHER/rsrc_windows_amd64.syso"
  echo "已重新生成资源：scripts/launcher/rsrc_windows_amd64.syso"
else
  echo "未找到 windres，沿用已提交的 rsrc_windows_amd64.syso（已含图标、版本和 PerMonitorV2 manifest）。" >&2
fi

cd "$LAUNCHER"
GO111MODULE=off GOOS=windows GOARCH=amd64 CGO_ENABLED=0 "$GO_BIN" build \
  -trimpath -ldflags '-H=windowsgui -s -w' \
  -o "$ROOT/班级作业板.exe" .

if grep -aq 'PerMonitorV2' "$ROOT/班级作业板.exe"; then
  echo "PerMonitorV2 manifest 已写入：$ROOT/班级作业板.exe"
else
  echo "错误：生成的 exe 中未找到 PerMonitorV2 manifest（请检查 app.rc / app.manifest / windres）。" >&2
  exit 1
fi
echo "已生成：$ROOT/班级作业板.exe"
