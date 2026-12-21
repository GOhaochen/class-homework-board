#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 BD1BWG
# Rebuild the small Windows launcher. Requires Go and, for a fresh resource
# file, MinGW windres. The checked-in rsrc_windows_amd64.syso already contains
# the icon and version resource.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
GO_BIN="${GO_BIN:-go}"
cd "$ROOT/scripts/launcher"
GO111MODULE=off GOOS=windows GOARCH=amd64 CGO_ENABLED=0 "$GO_BIN" build \
  -trimpath -ldflags '-H=windowsgui -s -w' \
  -o "$ROOT/班级作业板.exe" .
echo "已生成：$ROOT/班级作业板.exe"
