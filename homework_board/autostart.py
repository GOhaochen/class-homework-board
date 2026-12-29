# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 BD1BWG
"""Windows login auto-start via the per-user Run registry key."""

from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import Any

from .config import SettingsStore

logger = logging.getLogger(__name__)

IS_WINDOWS = sys.platform.startswith("win")
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "ClassHomeworkBoard"


def _app_entry(root: Path | None = None) -> Path:
    """Entry point for source checkouts and the source-free classroom build.

    Prefer the compiled ``app.pyc`` whenever it exists, matching the Windows
    launcher: a stale ``app.py`` left in an installed folder must not shadow
    the current bytecode.  Source checkouts normally have no ``app.pyc`` and
    keep running ``app.py``.
    """
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve()
    project_root = root or Path(__file__).resolve().parent.parent
    compiled = project_root / "app.pyc"
    if compiled.exists():
        return compiled
    source = project_root / "app.py"
    if source.exists():
        return source
    return source


def current_command() -> str:
    """Command Windows should run at login for this exact installation."""
    if getattr(sys, "frozen", False):
        return f'"{Path(sys.executable).resolve()}"'
    python = Path(sys.executable).resolve()
    if python.name.lower() == "python.exe":
        sibling = python.with_name("pythonw.exe")
        if sibling.exists():
            python = sibling
    entry = _app_entry()
    return f'"{python}" "{entry}"'


def _registry():
    import winreg  # type: ignore[import-not-found]

    return winreg


def is_enabled() -> bool:
    if not IS_WINDOWS:
        return False
    try:
        winreg = _registry()
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_READ) as key:
            value, _kind = winreg.QueryValueEx(key, VALUE_NAME)
            return bool(str(value).strip())
    except FileNotFoundError:
        return False
    except OSError as exc:
        logger.debug("读取开机自启设置失败：%s", exc)
        return False


def set_enabled(enabled: bool) -> bool:
    """Enable/disable login start and return the resulting registry state."""
    if not IS_WINDOWS:
        raise RuntimeError("开机自启仅支持 Windows。")
    winreg = _registry()
    with winreg.CreateKeyEx(
        winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE
    ) as key:
        if enabled:
            winreg.SetValueEx(key, VALUE_NAME, 0, winreg.REG_SZ, current_command())
        else:
            try:
                winreg.DeleteValue(key, VALUE_NAME)
            except FileNotFoundError:
                pass
    return is_enabled()


def reconcile(store: SettingsStore) -> dict[str, Any]:
    """Synchronise settings with the real registry value on startup.

    If the app folder was moved, the Run entry is refreshed to the current
    executable. This makes auto-start self-healing after the portable folder is
    copied to another location.
    """
    if not IS_WINDOWS:
        return {"supported": False, "enabled": False}
    try:
        enabled = is_enabled()
        if enabled:
            # Refresh to the current installation path so moving the portable
            # folder doesn't leave a dangling Run entry.
            set_enabled(True)
        store.update({"autostart": enabled})
        return {"supported": True, "enabled": enabled}
    except Exception:
        logger.exception("同步开机自启状态失败")
        return {"supported": True, "enabled": is_enabled()}


def status() -> dict[str, Any]:
    if not IS_WINDOWS:
        return {"supported": False, "enabled": False, "command": ""}
    return {"supported": True, "enabled": is_enabled(), "command": current_command()}
