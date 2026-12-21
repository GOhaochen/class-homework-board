# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 BD1BWG
"""Optional one-click Windows Firewall allowance for the LAN upload server."""

from __future__ import annotations

import ctypes
import logging
import sys
from pathlib import Path

logger = logging.getLogger(__name__)

IS_WINDOWS = sys.platform.startswith("win")
RULE_DISPLAY_NAME = "ClassHomeworkBoard LAN Upload"


def _program_path() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve()
    python = Path(sys.executable).resolve()
    if python.name.lower() == "python.exe":
        sibling = python.with_name("pythonw.exe")
        if sibling.exists():
            python = sibling
    return python


def build_script(program: Path) -> str:
    escaped = str(program).replace("'", "''")
    return (
        "$ErrorActionPreference = 'Stop'\n"
        f"$ruleName = '{RULE_DISPLAY_NAME}'\n"
        f"$program = '{escaped}'\n"
        "Get-NetFirewallRule -DisplayName $ruleName -ErrorAction SilentlyContinue | "
        "Remove-NetFirewallRule -ErrorAction SilentlyContinue\n"
        "New-NetFirewallRule -DisplayName $ruleName -Direction Inbound "
        "-Program $program -Action Allow -Profile Any -Enabled True | Out-Null\n"
    )


def launch_firewall_setup(data_dir: Path) -> dict[str, object]:
    """Write a small PowerShell helper and ask Windows for elevation.

    This is deliberately user-triggered: it pops a UAC confirmation, then adds
    one inbound rule for this app's Python executable. The server stays bound to
    the LAN; no router or external service is configured.
    """
    if not IS_WINDOWS:
        raise RuntimeError("防火墙修复仅支持 Windows。")
    program = _program_path()
    script_path = Path(data_dir) / "allow_lan_firewall.ps1"
    script_path.parent.mkdir(parents=True, exist_ok=True)
    # utf-8-sig keeps Windows PowerShell 5.1 happy with non-ASCII paths.
    script_path.write_text(build_script(program), encoding="utf-8-sig")
    parameters = (
        f'-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "{script_path}"'
    )
    result = ctypes.windll.shell32.ShellExecuteW(
        None, "runas", "powershell.exe", parameters, None, 0
    )
    if int(result) <= 32:
        raise RuntimeError(
            "未能启动管理员权限的防火墙设置。请右键选择“以管理员身份运行”"
            "软件目录中的“允许手机访问.bat”。"
        )
    logger.info("已请求管理员权限添加防火墙规则：%s", rule_path_log(program))
    return {"started": True, "program": str(program), "script": str(script_path)}


def rule_path_log(program: Path) -> str:
    return str(program)
