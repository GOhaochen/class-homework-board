# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 BD1BWG
"""Filesystem layout and writable-directory resolution."""

from __future__ import annotations

import os
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from .constants import APP_ID


@dataclass(frozen=True)
class DataPaths:
    """All locations the app writes to. Everything lives under one backup-able folder."""

    root: Path
    uploads: Path
    logs: Path
    db: Path
    settings: Path

    def ensure(self) -> "DataPaths":
        self.root.mkdir(parents=True, exist_ok=True)
        self.uploads.mkdir(parents=True, exist_ok=True)
        self.logs.mkdir(parents=True, exist_ok=True)
        return self


def app_base_dir() -> Path:
    """Directory containing app.py (source checkout or portable release)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def _is_writable(directory: Path) -> bool:
    try:
        directory.mkdir(parents=True, exist_ok=True)
        probe = directory / f".write-test-{os.getpid()}"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def _portable_sibling_layout() -> list[Path]:
    """Possible data folders, most portable first."""
    candidates = [app_base_dir() / "data"]
    if os.name == "nt":
        local = os.environ.get("LOCALAPPDATA")
        if local:
            candidates.append(Path(local) / APP_ID)
        candidates.append(Path.home() / "AppData" / "Local" / APP_ID)
    else:
        xdg = os.environ.get("XDG_DATA_HOME")
        if xdg:
            candidates.append(Path(xdg) / "class-homework-board")
        candidates.append(Path.home() / ".local" / "share" / "class-homework-board")
    candidates.append(Path(tempfile.gettempdir()) / APP_ID)
    return candidates


def resolve_data_dir(explicit: str | os.PathLike[str] | None = None) -> DataPaths:
    """Pick a writable data folder.

    Priority: explicit argument → HOMEWORK_BOARD_DATA env → ``data`` next to the
    app → per-user app-data folder → temp. Portable releases therefore keep their
    database and attachments in the same folder and are easy to back up by
    copying that folder.
    """
    requested: list[Path] = []
    if explicit:
        requested.append(Path(explicit).expanduser())
    env = os.environ.get("HOMEWORK_BOARD_DATA")
    if env:
        requested.append(Path(env).expanduser())
    for candidate in requested:
        candidate = candidate.resolve()
        if _is_writable(candidate):
            return build_paths(candidate)
        raise RuntimeError(f"数据文件夹不可写：{candidate}")

    for candidate in _portable_sibling_layout():
        candidate = candidate.resolve()
        if _is_writable(candidate):
            return build_paths(candidate)

    raise RuntimeError("找不到可写的数据文件夹。")


def build_paths(root: Path) -> DataPaths:
    return DataPaths(
        root=root,
        uploads=root / "uploads",
        logs=root / "logs",
        db=root / "homework.db",
        settings=root / "settings.json",
    ).ensure()
