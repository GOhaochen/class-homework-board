# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 BD1BWG
"""Persistent, atomically-written settings for one installation."""

from __future__ import annotations

import copy
import json
import logging
import os
import re
import tempfile
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlparse

from .constants import (
    DEFAULT_DUE_TIME,
    DEFAULT_PARENT_SYNC_URL,
    PARENT_SYNC_TOKEN_MAX_LENGTH,
    PARENT_SYNC_URL_MAX_LENGTH,
)

logger = logging.getLogger(__name__)

#: Canonical 24-hour time used for default deadlines.  Only zero-padded HH:MM
#: in 00:00-23:59 is accepted; values such as 24:00, 07:60 or 7:50 are rejected.
DUE_TIME_RE = re.compile(r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")

#: Deprecated: allowed desktop note height tiers.  v1.5 sizes every homework
#: card automatically and the new frontend no longer reads this setting; it is
#: kept in the schema/API so old settings files and API clients keep working.
NOTE_HEIGHT_TIERS = ("small", "medium", "large", "xlarge")
DEFAULT_NOTE_HEIGHT_TIER = "xlarge"
#: Maximum stored length of the optional export folder override.
EXPORT_DIR_MAX_LENGTH = 260

DEFAULT_SETTINGS: dict[str, Any] = {
    "schema": 1,
    "font_scale": 1.0,
    "on_top": False,
    "autostart": False,
    "window_mode": "desktop",
    #: Large-screen ("classic") mode: whether the left sidebar starts hidden.
    "classic_sidebar_hidden": False,
    "lan_ip": "",
    "port": 5080,
    "class_name": "",
    "weather_city": "",
    "onboarding_seen": False,
    "default_due_time": DEFAULT_DUE_TIME,
    "parent_sync_enabled": False,
    "parent_sync_url": DEFAULT_PARENT_SYNC_URL,
    "parent_sync_token": "",
    "parent_sync_last": {},
    "parent_sync_hourly_full": True,
    "export_dir": "",
    # Deprecated: kept for backward compatibility; v1.5 ignores this value and
    # sizes homework cards from their content.
    "note_height_tier": DEFAULT_NOTE_HEIGHT_TIER,
    "window": {"width": 1440, "height": 900},
    "note_window": {"width": 620, "height": 740},
}


def sanitize_due_time(value: Any, default: str = DEFAULT_DUE_TIME) -> str:
    """Return a valid canonical ``HH:MM`` string, falling back to *default*."""
    if isinstance(value, str):
        candidate = value.strip()
        if DUE_TIME_RE.fullmatch(candidate):
            return candidate
    return default


def validate_parent_sync_url(value: Any) -> str:
    """Return a normalized parent portal base URL or raise ``ValueError``.

    The URL is stored in settings and used for ``POST {url}/api/push``.  Only
    plain HTTP(S) endpoints are accepted: no embedded credentials, query or
    fragment, so a mistyped URL cannot silently leak the push token elsewhere.
    """
    if not isinstance(value, str):
        raise ValueError("三方共阅地址格式不正确。")
    raw = value.strip()
    if not raw:
        raise ValueError("请填写三方共阅地址。")
    if len(raw) > PARENT_SYNC_URL_MAX_LENGTH:
        raise ValueError("三方共阅地址过长。")
    if any(character.isspace() for character in raw):
        raise ValueError("三方共阅地址不能包含空格。")
    parsed = urlparse(raw)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.netloc
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("三方共阅地址需为 http:// 或 https:// 开头的完整地址。")
    return raw.rstrip("/")


def sanitize_parent_sync_url(value: Any, default: str = DEFAULT_PARENT_SYNC_URL) -> str:
    """Best-effort URL normalization for hand-edited settings files."""
    try:
        return validate_parent_sync_url(value)
    except ValueError:
        return default


def sanitize_parent_sync_token(value: Any) -> str:
    """Keep a local push token without ever logging or echoing it."""
    if not isinstance(value, str):
        return ""
    token = value.strip()
    if len(token) > PARENT_SYNC_TOKEN_MAX_LENGTH:
        return ""
    return token


def sanitize_parent_sync_last(value: Any) -> dict[str, Any]:
    """Normalize the non-sensitive last-sync status persisted for the UI."""
    if not isinstance(value, dict):
        return {}
    result: dict[str, Any] = {}
    at = value.get("at")
    if isinstance(at, str) and at.strip():
        result["at"] = at.strip()[:40]
    if isinstance(value.get("ok"), bool):
        result["ok"] = value["ok"]
    message = value.get("message")
    if isinstance(message, str):
        result["message"] = message.strip()[:300]
    for key in ("assignments", "images"):
        raw = value.get(key)
        if isinstance(raw, bool):
            continue
        try:
            number = int(raw)
        except (TypeError, ValueError):
            continue
        result[key] = max(0, min(100000, number))
    if isinstance(value.get("skipped"), bool):
        result["skipped"] = value["skipped"]
    return result


def sanitize_parent_sync_hourly_full(value: Any) -> bool:
    """Whether the optional hourly full recalibration is enabled (default on)."""
    return value if isinstance(value, bool) else True


def sanitize_export_dir(value: Any) -> str:
    """Best-effort cleanup for a hand-edited ``export_dir`` setting."""
    if not isinstance(value, str):
        return ""
    cleaned = value.replace("\r", "").replace("\n", "").replace("\x00", "").strip()
    if len(cleaned) > EXPORT_DIR_MAX_LENGTH:
        cleaned = cleaned[:EXPORT_DIR_MAX_LENGTH].strip()
    return cleaned


def validate_export_dir(value: Any) -> str:
    """Return a normalized export directory string or raise ``ValueError``.

    An empty string means "use the default export folder".  Surrounding
    whitespace and CR/LF/NUL characters are stripped; other control characters
    and values longer than 260 characters are rejected so the directory can be
    handed safely to the operating system.
    """
    if not isinstance(value, str):
        raise ValueError("导出路径格式不正确。")
    cleaned = value.replace("\r", "").replace("\n", "").replace("\x00", "").strip()
    if len(cleaned) > EXPORT_DIR_MAX_LENGTH:
        raise ValueError(f"导出路径过长（最多 {EXPORT_DIR_MAX_LENGTH} 个字符）。")
    if any(ord(character) < 32 or ord(character) == 127 for character in cleaned):
        raise ValueError("导出路径包含不可用的控制字符。")
    return cleaned


def sanitize_note_height_tier(value: Any) -> str:
    """Best-effort note height tier for hand-edited settings files.

    Deprecated in v1.5: retained only for backward compatibility with old
    settings files; the new frontend sizes cards from their content.
    """
    if isinstance(value, str) and value.strip() in NOTE_HEIGHT_TIERS:
        return value.strip()
    return DEFAULT_NOTE_HEIGHT_TIER


def validate_note_height_tier(value: Any) -> str:
    """Validate a PUT ``note_height_tier`` value or raise ``ValueError``.

    Deprecated in v1.5: kept so existing API clients/tests keep working.
    """
    if isinstance(value, str) and value.strip() in NOTE_HEIGHT_TIERS:
        return value.strip()
    allowed = "、".join(NOTE_HEIGHT_TIERS)
    raise ValueError(f"便签高度档位不正确，只能是 {allowed}。")


def sanitize_classic_sidebar_hidden(value: Any) -> bool:
    """Best-effort large-screen sidebar state for hand-edited settings files.

    Only real JSON booleans are accepted; anything else falls back to ``False``
    (the sidebar is visible, matching the default UI).
    """
    return value if isinstance(value, bool) else False


def validate_classic_sidebar_hidden(value: Any) -> bool:
    """Validate a PUT ``classic_sidebar_hidden`` value (strict boolean)."""
    if not isinstance(value, bool):
        raise ValueError("大屏侧边栏设置格式不正确。")
    return value


def _deep_merge(base: Mapping[str, Any], patch: Mapping[str, Any]) -> dict[str, Any]:
    merged: dict[str, Any] = copy.deepcopy(dict(base))
    for key, value in patch.items():
        if isinstance(value, Mapping) and isinstance(merged.get(key), Mapping):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


class SettingsStore:
    """Thread-safe JSON settings with atomic replace on save."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._data = self._load()

    # -- persistence -----------------------------------------------------
    def _load(self) -> dict[str, Any]:
        if not self.path.exists():
            return copy.deepcopy(DEFAULT_SETTINGS)
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("settings root is not an object")
            data = _deep_merge(DEFAULT_SETTINGS, raw)
        except (OSError, ValueError) as exc:
            backup = self.path.with_suffix(
                self.path.suffix + f".broken-{datetime.now():%Y%m%d-%H%M%S}"
            )
            logger.warning("设置文件损坏，已备份为 %s：%s", backup, exc)
            try:
                self.path.replace(backup)
            except OSError:
                pass
            data = copy.deepcopy(DEFAULT_SETTINGS)
        # Basic sanitation so hand-edited files can never crash the app.
        try:
            scale = float(data.get("font_scale", 1.0))
            data["font_scale"] = min(1.6, max(0.8, round(scale, 2)))
        except (TypeError, ValueError):
            data["font_scale"] = 1.0
        for key, width_default, height_default, width_floor, height_floor in (
            ("window", 1440, 900, 900, 620),
            ("note_window", 620, 740, 480, 300),
        ):
            geometry = data.get(key)
            if not isinstance(geometry, dict):
                geometry = {}
            for field, default, floor in (
                ("width", width_default, width_floor),
                ("height", height_default, height_floor),
            ):
                try:
                    geometry[field] = int(geometry.get(field, default))
                except (TypeError, ValueError):
                    geometry[field] = default
                geometry[field] = min(10000, max(floor, geometry[field]))
            data[key] = geometry
        try:
            port = int(data.get("port", 5080))
            data["port"] = port if 1024 <= port <= 65535 else 5080
        except (TypeError, ValueError):
            data["port"] = 5080
        if data.get("window_mode") not in {"desktop", "classic"}:
            data["window_mode"] = "desktop"
        if not isinstance(data.get("onboarding_seen"), bool):
            data["onboarding_seen"] = False
        data["classic_sidebar_hidden"] = sanitize_classic_sidebar_hidden(
            data.get("classic_sidebar_hidden")
        )
        data["default_due_time"] = sanitize_due_time(
            data.get("default_due_time"), DEFAULT_DUE_TIME
        )
        weather_city = data.get("weather_city", "")
        data["weather_city"] = (
            weather_city.strip()[:40] if isinstance(weather_city, str) else ""
        )
        data["parent_sync_enabled"] = data.get("parent_sync_enabled") is True
        data["parent_sync_url"] = sanitize_parent_sync_url(
            data.get("parent_sync_url"), DEFAULT_PARENT_SYNC_URL
        )
        data["parent_sync_token"] = sanitize_parent_sync_token(
            data.get("parent_sync_token")
        )
        data["parent_sync_last"] = sanitize_parent_sync_last(
            data.get("parent_sync_last")
        )
        data["parent_sync_hourly_full"] = sanitize_parent_sync_hourly_full(
            data.get("parent_sync_hourly_full")
        )
        data["export_dir"] = sanitize_export_dir(data.get("export_dir"))
        data["note_height_tier"] = sanitize_note_height_tier(
            data.get("note_height_tier")
        )
        # The uploader/author field was removed from the product; drop stale
        # values so the settings file reflects the new schema.
        data.pop("uploader_name", None)
        return data

    def _save_locked(self) -> None:
        payload = json.dumps(self._data, ensure_ascii=False, indent=2) + "\n"
        fd, tmp_name = tempfile.mkstemp(
            prefix="settings-", suffix=".json", dir=str(self.path.parent)
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, self.path)
        finally:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass

    # -- public API ------------------------------------------------------
    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._data)

    def update(self, patch: Mapping[str, Any]) -> dict[str, Any]:
        with self._lock:
            self._data = _deep_merge(self._data, patch)
            self._save_locked()
            return copy.deepcopy(self._data)

    def replace(self, data: Mapping[str, Any]) -> dict[str, Any]:
        with self._lock:
            self._data = _deep_merge(DEFAULT_SETTINGS, data)
            self._save_locked()
            return copy.deepcopy(self._data)
