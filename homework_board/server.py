# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 BD1BWG
"""Flask application: board API, LAN upload API, attachments and native helpers."""

from __future__ import annotations

import json
import logging
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import threading
from datetime import date, datetime, timedelta
from functools import wraps
from pathlib import Path
from typing import Any, Callable, Iterable
from urllib.parse import quote
from uuid import uuid4

from flask import (
    Flask,
    Response,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    url_for,
)

from . import APP_NAME, AUTHOR, LICENSE_NAME, VERSION
from . import almanac, autostart, exporter, firewall, network
from .weather import WeatherService
from .config import (
    DUE_TIME_RE,
    SettingsStore,
    sanitize_classic_sidebar_hidden,
    sanitize_export_dir,
    sanitize_note_height_tier,
    sanitize_parent_sync_hourly_full,
    sanitize_parent_sync_token,
    sanitize_due_time,
    validate_classic_sidebar_hidden,
    validate_export_dir,
    validate_note_height_tier,
    validate_parent_sync_url,
)
from .constants import (
    ALLOWED_EXTENSIONS,
    CLASS_NAME_MAX_LENGTH,
    CONTENT_MAX_LENGTH,
    COUNTDOWN_TITLE_MAX_LENGTH,
    DEFAULT_DUE_TIME,
    DEFAULT_PARENT_SYNC_URL,
    DESCRIPTION,
    FONT_SCALE_MAX,
    FONT_SCALE_MIN,
    IMAGE_EXTENSIONS,
    LEVEL_KEYS,
    LEVEL_SUBJECTS,
    LEVELS,
    MAX_FILE_SIZE,
    MAX_FILES_PER_ASSIGNMENT,
    MAX_REQUEST_BYTES,
    PARENT_SYNC_TOKEN_MAX_LENGTH,
    PARENT_SYNC_TOKEN_MIN_LENGTH,
    PRESET_NAME_MAX_LENGTH,
    SUBJECT_BY_KEY,
    SUBJECTS,
    THUMBNAIL_IMAGE_EXTENSIONS,
    TITLE_MAX_LENGTH,
    WEATHER_CITY_MAX_LENGTH,
)
from .db import Database, now_iso
from .holidays import next_workday
from .parent_sync import ParentSyncService
from .paths import DataPaths, resolve_data_dir
from .qr import qr_svg

logger = logging.getLogger(__name__)

IS_WINDOWS = sys.platform.startswith("win")
LOCAL_ADDRESSES = frozenset({"127.0.0.1", "::1", "::ffff:127.0.0.1"})
UPLOAD_HEADER = "X-Homework-Board"
UPLOAD_HEADER_VALUE = "1"

# Extensions browsers can show inline safely. Everything else is opened by the
# OS from the local-only /open endpoint.
INLINE_EXTENSIONS = IMAGE_EXTENSIONS | frozenset(
    {".pdf", ".txt", ".mp3", ".m4a", ".wav", ".mp4", ".mov"}
)

# Deadline input validation: dates are strict four-digit-year ISO dates within
# a sane range; times accept legacy single-digit input and normalize to HH:MM.
STRICT_DATE_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
# Assignment deadlines accept the legacy single-digit hour (e.g. "7:50") and
# normalize it to "07:50"; minutes must still be two digits.
LOOSE_TIME_RE = re.compile(r"^([0-9]{1,2}):([0-9]{2})$")
DATE_YEAR_MIN = 2000
DATE_YEAR_MAX = 2100

# ---------------------------------------------------------------------------
# Changelog (About → 更新日志)
# ---------------------------------------------------------------------------
#: Application-root CHANGELOG.md (present in the source tree and release root).
CHANGELOG_PATH = Path(__file__).resolve().parent.parent / "CHANGELOG.md"
#: At most this many newest versions are returned by ``/api/changelog``.
CHANGELOG_MAX_VERSIONS = 10

_CHANGELOG_VERSION_RE = re.compile(
    r"^##\s+[vV]?(?P<version>\d+(?:\.\d+)+)"
    r"\s*(?:[—–\-]+\s*)?(?P<date>\d{4}-\d{2}-\d{2})?(?P<tail>.*)$"
)
_CHANGELOG_HEADING_RE = re.compile(r"^#{3,6}\s+(?P<text>.+?)\s*#*\s*$")
_CHANGELOG_BULLET_RE = re.compile(r"^(?P<indent>\s*)[-*+]\s+(?P<text>.*)$")
_MARKDOWN_IMAGE_RE = re.compile(r"!\[([^\]]*)\]\([^)]*\)")
_MARKDOWN_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]*\)")
_MARKDOWN_AUTOLINK_RE = re.compile(r"<((?:https?|mailto):[^>\s]+)>")
_MARKDOWN_BOLD_RE = re.compile(r"\*\*(.+?)\*\*")
_MARKDOWN_UNDERSCORE_RE = re.compile(r"__(.+?)__")
_MARKDOWN_CODE_RE = re.compile(r"`([^`]+)`")
_MARKDOWN_ESCAPE_RE = re.compile(r"\\([\\`*_{}\[\]()#+\-.!>])")
_CHANGELOG_HR_RE = re.compile(r"^(?:-{3,}|\*{3,}|_{3,})$")


def _strip_markdown(text: Any) -> str:
    """Turn simple Markdown into readable plain text for the changelog UI.

    Bold markers and backticks are removed while their content is kept, links
    become their label text and ``<https://…>`` autolinks lose the angle
    brackets.  Non-link angle brackets (for example ``<title>``) are kept as
    plain text; the frontend escapes everything before rendering.
    """
    value = str(text or "")
    # Protect inline code first so identifiers such as ``__init__`` or
    # ``*.pyc`` inside backticks are never mistaken for emphasis syntax.
    code_spans: list[str] = []

    def protect_code(match: re.Match[str]) -> str:
        code_spans.append(match.group(1))
        return f"\x00{len(code_spans) - 1}\x00"

    value = _MARKDOWN_CODE_RE.sub(protect_code, value)
    value = _MARKDOWN_IMAGE_RE.sub(r"\1", value)
    value = _MARKDOWN_LINK_RE.sub(r"\1", value)
    value = _MARKDOWN_AUTOLINK_RE.sub(r"\1", value)
    value = _MARKDOWN_BOLD_RE.sub(r"\1", value)
    value = _MARKDOWN_UNDERSCORE_RE.sub(r"\1", value)
    value = value.replace("`", "")
    value = _MARKDOWN_ESCAPE_RE.sub(r"\1", value)
    value = value.replace("\u00a0", " ")
    value = re.sub(r"[ \t]+", " ", value)
    value = re.sub(
        r"\x00(\d+)\x00", lambda match: code_spans[int(match.group(1))], value
    )
    return value.strip()


def _changelog_quote_paragraphs(quote_lines: Iterable[str]) -> list[str]:
    """Join consecutive ``>`` lines into Markdown-stripped paragraphs."""
    paragraphs: list[str] = []
    current: list[str] = []
    for raw_line in quote_lines:
        line = raw_line.strip()
        value = line[1:].strip() if line.startswith(">") else line
        if value:
            current.append(value)
        elif current:
            paragraph = _strip_markdown(" ".join(current))
            if paragraph:
                paragraphs.append(paragraph)
            current = []
    if current:
        paragraph = _strip_markdown(" ".join(current))
        if paragraph:
            paragraphs.append(paragraph)
    return paragraphs


def _split_changelog_versions(text: str) -> list[tuple[str, str, list[str]]]:
    """Split Markdown into ``(version, date, body_lines)`` blocks, file order."""
    blocks: list[tuple[str, str, list[str]]] = []
    current: tuple[str, str, list[str]] | None = None
    for raw_line in text.splitlines():
        heading = _CHANGELOG_VERSION_RE.match(raw_line.strip())
        if heading is not None:
            current = (
                heading.group("version"),
                heading.group("date") or "",
                [],
            )
            blocks.append(current)
            continue
        if raw_line.startswith("## "):
            # Any other H2 heading ends the current version block.
            current = None
            continue
        if current is not None:
            current[2].append(raw_line)
    return blocks


def _split_table_row(line: str) -> list[str]:
    value = line.strip()
    if value.startswith("|"):
        value = value[1:]
    if value.endswith("|"):
        value = value[:-1]
    return [cell.strip() for cell in value.split("|")]


def _is_table_separator(cells: list[str]) -> bool:
    if not cells:
        return False
    return all(
        bool(re.fullmatch(r":?-{2,}:?", cell.replace(" ", ""))) for cell in cells
    )


def _parse_changelog_block(
    version: str, date_text: str, lines: list[str]
) -> dict[str, Any]:
    summary_paragraphs: list[str] = []
    sections: list[dict[str, Any]] = []
    current_section: dict[str, Any] | None = None
    current_item: list[str] | None = None
    saw_content = False

    def ensure_section() -> dict[str, Any]:
        nonlocal current_section
        if current_section is None:
            current_section = {"heading": "更新内容", "items": []}
            sections.append(current_section)
        return current_section

    def flush_item() -> None:
        nonlocal current_item
        if current_item is None:
            return
        parts = [part.strip() for part in current_item if part.strip()]
        current_item = None
        item_text = _strip_markdown(" ".join(parts))
        if item_text:
            ensure_section()["items"].append(item_text)

    def add_paragraph(paragraph: str) -> None:
        nonlocal saw_content
        if not paragraph:
            return
        if not saw_content and not summary_paragraphs and current_section is None:
            summary_paragraphs.append(paragraph)
        else:
            ensure_section()["items"].append(paragraph)
        saw_content = True

    index = 0
    total = len(lines)
    while index < total:
        raw_line = lines[index]
        line = raw_line.strip()
        if not line:
            flush_item()
            index += 1
            continue
        if _CHANGELOG_HR_RE.match(line):
            # Horizontal rule: purely visual, never a changelog item.
            flush_item()
            index += 1
            continue

        if line.startswith("|"):
            # Markdown table: convert each data row into one readable item.
            flush_item()
            rows: list[list[str]] = []
            while index < total and lines[index].strip().startswith("|"):
                cells = _split_table_row(lines[index])
                if cells:
                    rows.append(cells)
                index += 1
            header: list[str] = []
            data_rows: list[list[str]] = []
            for row in rows:
                if _is_table_separator(row):
                    continue
                if not header:
                    header = row
                else:
                    data_rows.append(row)
            for row in data_rows:
                values = [_strip_markdown(cell) for cell in row]
                if not any(values):
                    continue
                if header and len(header) == len(row):
                    keys = [_strip_markdown(cell) for cell in header]
                    parts = [
                        f"{key}：{value}" if key else value
                        for key, value in zip(keys, values)
                        if key or value
                    ]
                    item_text = "；".join(part for part in parts if part)
                else:
                    item_text = "；".join(value for value in values if value)
                if item_text:
                    ensure_section()["items"].append(item_text)
            saw_content = True
            continue

        heading_match = _CHANGELOG_HEADING_RE.match(line)
        if heading_match is not None:
            flush_item()
            heading_text = _strip_markdown(heading_match.group("text"))
            current_section = {"heading": heading_text or "其他", "items": []}
            sections.append(current_section)
            saw_content = True
            index += 1
            continue

        bullet_match = _CHANGELOG_BULLET_RE.match(raw_line)
        if bullet_match is not None:
            flush_item()
            current_item = [bullet_match.group("text")]
            saw_content = True
            index += 1
            continue

        if line.startswith(">"):
            flush_item()
            quote_lines: list[str] = []
            while index < total and lines[index].strip().startswith(">"):
                quote_lines.append(lines[index])
                index += 1
            paragraphs = _changelog_quote_paragraphs(quote_lines)
            if paragraphs:
                if (
                    not saw_content
                    and not summary_paragraphs
                    and current_section is None
                ):
                    summary_paragraphs.extend(paragraphs)
                else:
                    section = ensure_section()
                    section["items"].extend(paragraphs)
                saw_content = True
            continue

        if current_item is not None:
            # Continuation line of the previous bullet (merged with a space).
            current_item.append(line)
            index += 1
            continue

        # Plain paragraph: gather consecutive plain lines before deciding
        # whether it is the version summary or a section item.
        paragraph_parts = [line]
        index += 1
        while index < total:
            next_line = lines[index].strip()
            if (
                not next_line
                or next_line.startswith(("#", ">", "|"))
                or _CHANGELOG_BULLET_RE.match(lines[index]) is not None
            ):
                break
            paragraph_parts.append(next_line)
            index += 1
        add_paragraph(_strip_markdown(" ".join(paragraph_parts)))

    flush_item()
    return {
        "version": version,
        "date": date_text,
        "summary": "\n".join(part for part in summary_paragraphs if part),
        "sections": [
            {"heading": section["heading"], "items": section["items"]}
            for section in sections
            if section["heading"] or section["items"]
        ],
    }


def _changelog_sort_key(entry: dict[str, Any]) -> tuple[tuple[int, ...], str]:
    parts: list[int] = []
    for piece in str(entry.get("version") or "").split("."):
        try:
            parts.append(int(piece))
        except ValueError:
            parts.append(0)
    return (tuple(parts), str(entry.get("date") or ""))


def parse_changelog_markdown(
    text: str, *, limit: int = CHANGELOG_MAX_VERSIONS
) -> list[dict[str, Any]]:
    """Parse ``CHANGELOG.md`` into the ``/api/changelog`` version list.

    Supports the project's Markdown format::

        ## 1.4.0 — 2026-12-29

        > Optional summary (may span multiple ``>`` paragraphs)

        ### Section heading

        - Bullet item (continuation lines are merged)

    Output entries are ``{version, date, summary, sections:[{heading, items}]}``
    sorted newest first and capped at *limit*.  Malformed input degrades
    gracefully (unknown headings are ignored, empty input yields ``[]``).
    """
    if not isinstance(text, str) or not text.strip():
        return []
    try:
        max_versions = int(limit)
    except (TypeError, ValueError):
        max_versions = CHANGELOG_MAX_VERSIONS
    if max_versions <= 0:
        return []
    try:
        versions = [
            _parse_changelog_block(version, date_text, lines)
            for version, date_text, lines in _split_changelog_versions(text)
        ]
    except Exception:  # pragma: no cover - parser is defensive
        logger.debug("解析更新日志失败", exc_info=True)
        return []
    versions = [entry for entry in versions if entry["version"]]
    versions.sort(key=_changelog_sort_key, reverse=True)
    return versions[:max_versions]


def load_changelog(
    path: Path | None = None, *, limit: int = CHANGELOG_MAX_VERSIONS
) -> list[dict[str, Any]]:
    """Read and parse ``CHANGELOG.md``; missing/broken files yield ``[]``."""
    target = Path(path) if path is not None else CHANGELOG_PATH
    try:
        text = target.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        logger.debug("读取更新日志失败：%s", target, exc_info=True)
        return []
    return parse_changelog_markdown(text, limit=limit)


class ApiError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message = message
        self.status = status


def _open_folder(path: Path) -> None:
    """Open *path* in the operating system's file manager.

    Shared by the data-folder and export-folder buttons.  Raises :class:`OSError`
    when the OS refuses to launch the file manager and :class:`ApiError` when
    the platform has no supported opener at all.
    """
    if IS_WINDOWS:
        os.startfile(str(path))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    elif shutil.which("xdg-open"):
        subprocess.Popen(["xdg-open", str(path)])
    else:
        raise ApiError("当前系统没有可用的文件管理器。")


# ---------------------------------------------------------------------------
# Validation helpers
# ---------------------------------------------------------------------------
def _text(
    value: Any,
    label: str,
    max_length: int,
    *,
    required: bool = False,
    multiline: bool = False,
    default: str = "",
) -> str:
    if value is None:
        value = default
    if not isinstance(value, str):
        raise ApiError(f"{label}格式不正确。")
    if multiline:
        value = value.replace("\r\n", "\n").replace("\r", "\n")
        value = "".join(
            char for char in value if char in "\n\t" or (ord(char) >= 32 and ord(char) != 127)
        )
    else:
        value = value.replace("\r", " ").replace("\n", " ")
        value = "".join(char for char in value if ord(char) >= 32 and ord(char) != 127)
    value = value.strip()
    if len(value) > max_length:
        raise ApiError(f"{label}不能超过 {max_length} 个字符。")
    if required and not value:
        raise ApiError(f"请填写{label}。")
    return value


def _bool(value: Any, label: str) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.strip().lower() in {"true", "1", "yes", "on"}:
        return True
    if isinstance(value, str) and value.strip().lower() in {"false", "0", "no", "off", ""}:
        return False
    raise ApiError(f"{label}格式不正确。")


def _strict_bool(value: Any, label: str) -> bool:
    """Accept only real JSON booleans (no truthy strings or numbers)."""
    if not isinstance(value, bool):
        raise ApiError(f"{label}格式不正确。")
    return value


def _parse_date(value: Any, label: str, *, required: bool = False) -> date | None:
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise ApiError(f"{label}格式不正确。")
    value = value.strip()
    if not value:
        if required:
            raise ApiError(f"{label}格式不正确，请填写 HH:MM（00:00–23:59）。")
        return None
    if not STRICT_DATE_RE.fullmatch(value):
        raise ApiError(f"{label}格式不正确，应为 YYYY-MM-DD。")
    try:
        parsed = date.fromisoformat(value)
    except ValueError as exc:
        raise ApiError(f"{label}格式不正确，不是有效日期。") from exc
    if not DATE_YEAR_MIN <= parsed.year <= DATE_YEAR_MAX:
        raise ApiError(
            f"{label}格式不正确，年份需在 {DATE_YEAR_MIN}–{DATE_YEAR_MAX} 之间。"
        )
    return parsed


def _parse_time(
    value: Any, label: str, *, required: bool = False, strict: bool = False
) -> str | None:
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise ApiError(f"{label}格式不正确。")
    value = value.strip()
    if not value:
        if required:
            raise ApiError(f"{label}格式不正确，请填写 HH:MM（00:00–23:59）。")
        return None
    if DUE_TIME_RE.fullmatch(value):
        return value
    if strict:
        raise ApiError(f"{label}格式不正确，应为 HH:MM（00:00–23:59）。")
    match = LOOSE_TIME_RE.fullmatch(value)
    if match is None:
        raise ApiError(f"{label}格式不正确，应为 HH:MM（00:00–23:59）。")
    hour, minute = int(match.group(1)), int(match.group(2))
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ApiError(f"{label}格式不正确，应为 HH:MM（00:00–23:59）。")
    return f"{hour:02d}:{minute:02d}"


def _default_due_date(today: date | None = None) -> date:
    """Next official working day after today (weekends/holidays skipped).

    Adjusted weekend workdays in the State Council schedule are respected.
    """
    candidate = (today or date.today()) + timedelta(days=1)
    return next_workday(candidate)


def _int_list(value: Any, label: str) -> list[int]:
    if value is None or value == "":
        return []
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return []
        try:
            value = json.loads(text)
        except ValueError:
            value = [part.strip() for part in text.split(",") if part.strip()]
    if not isinstance(value, (list, tuple)):
        raise ApiError(f"{label}格式不正确。")
    ids: list[int] = []
    for item in value:
        if isinstance(item, bool):
            raise ApiError(f"{label}格式不正确。")
        try:
            number = int(item)
        except (TypeError, ValueError) as exc:
            raise ApiError(f"{label}格式不正确。") from exc
        if number > 0 and number not in ids:
            ids.append(number)
    return ids


def _original_filename(filename: str | None) -> str:
    name = (filename or "").replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(char for char in name if ord(char) >= 32 and ord(char) != 127).strip()
    if not name:
        name = "附件"
    if len(name) > 180:
        stem, suffix = os.path.splitext(name)
        name = stem[: 180 - len(suffix)] + suffix
    return name


def _extension(filename: str) -> str:
    return Path(filename).suffix.lower()


def _clean_level_subject(
    subject: str, level: Any, label: str, *, allow_default: bool = False
) -> str | None:
    if subject in LEVEL_SUBJECTS:
        if level is None or (isinstance(level, str) and not level.strip()):
            if allow_default:
                return "AB"
            raise ApiError(f"请选择{label}的 A 层、B 层或 A/B 通用。")
        if not isinstance(level, str) or level.strip().upper() not in LEVEL_KEYS:
            raise ApiError(f"{label}的层级只能是 A 层、B 层或 A/B 通用。")
        return level.strip().upper()
    return None


def validate_scope(
    data: dict[str, Any],
    existing: dict[str, Any] | None,
    *,
    allow_default_level: bool = False,
) -> tuple[str, str | None, str | None]:
    def pick(key: str) -> Any:
        if key in data and data[key] is not None:
            return data[key]
        if existing is not None:
            return existing.get(key)
        return None

    raw_scope = pick("scope")
    if raw_scope is None:
        raise ApiError("请选择发布范围（单科或全科）。")
    scope = str(raw_scope).strip().lower()
    if scope not in {"subject", "all"}:
        raise ApiError("发布范围只能是单科或全科。")
    if scope == "all":
        return "all", None, None
    subject = pick("subject")
    if subject is None:
        raise ApiError("请选择科目。")
    subject = str(subject).strip().lower()
    if subject not in SUBJECT_BY_KEY:
        raise ApiError("科目不在可选列表中。")
    level = _clean_level_subject(
        subject,
        pick("level"),
        "数学 / 英语",
        allow_default=allow_default_level,
    )
    return "subject", subject, level


def _assignment_fields(
    data: dict[str, Any],
    existing: dict[str, Any] | None = None,
) -> dict[str, Any]:
    def pick(key: str, default: Any = "") -> Any:
        if key in data:
            return data[key]
        if existing is not None:
            return existing.get(key, default)
        return default

    title = _text(pick("title", ""), "作业标题", TITLE_MAX_LENGTH, required=True)
    content = _text(
        pick("content", ""),
        "作业内容",
        CONTENT_MAX_LENGTH,
        multiline=True,
    )
    scope, subject, level = validate_scope(data, existing)
    due = _parse_date(pick("due_date", ""), "截止日期")
    parsed_due_time = _parse_time(pick("due_time", ""), "截止时间")
    due_time = parsed_due_time if due else None
    # The uploader / author field was removed from the product.  Keep the
    # legacy database column populated with a neutral value for old clients.
    return {
        "title": title,
        "content": content,
        "scope": scope,
        "subject": subject,
        "level": level,
        "due_date": due.isoformat() if due else None,
        "due_time": due_time,
        "author": "老师",
    }


def _preset_fields(
    data: dict[str, Any],
    existing: dict[str, Any] | None = None,
) -> dict[str, Any]:
    def pick(key: str, default: Any = None) -> Any:
        if key in data and data[key] is not None:
            return data[key]
        if existing is not None:
            return existing.get(key, default)
        return default

    name = _text(pick("name", ""), "预设名称", PRESET_NAME_MAX_LENGTH, required=True)
    scope, subject, level = validate_scope(
        {"scope": pick("scope"), "subject": pick("subject"), "level": pick("level")},
        None,
        allow_default_level=True,
    )
    return {"name": name, "scope": scope, "subject": subject, "level": level}


def _countdown_fields(
    data: dict[str, Any],
    existing: dict[str, Any] | None = None,
) -> dict[str, Any]:
    def pick(key: str, default: Any = None) -> Any:
        if key in data:
            return data[key]
        if existing is not None:
            return existing.get(key, default)
        return default

    title = _text(
        pick("title", ""),
        "倒计日名称",
        COUNTDOWN_TITLE_MAX_LENGTH,
        required=True,
    )
    target = _parse_date(pick("target_date", ""), "目标日期", required=True)
    assert target is not None
    return {"title": title, "target_date": target}


# ---------------------------------------------------------------------------
# App factory
# ---------------------------------------------------------------------------
def create_app(
    data_dir: DataPaths | str | os.PathLike[str] | None = None,
    *,
    port: int = 5080,
    settings_store: SettingsStore | None = None,
    database: Database | None = None,
    ips_provider: Callable[[], Iterable[str]] | None = None,
    shutdown_callback: Callable[[], None] | None = None,
    weather_service: WeatherService | None = None,
    parent_sync_service: ParentSyncService | None = None,
) -> Flask:
    """Build the Flask app.

    ``ips_provider`` exists so tests can simulate an offline classroom without
    touching the network stack. In production the automatically detected LAN
    address is used, unless the teacher explicitly picked one in Settings.
    """
    if isinstance(data_dir, DataPaths):
        paths = data_dir.ensure()
    else:
        paths = resolve_data_dir(data_dir)
    store = settings_store or SettingsStore(paths.settings)
    db = database or Database(paths.db)
    db.initialize()
    weather_service = weather_service or WeatherService(paths.root / "weather-cache.json")

    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = MAX_REQUEST_BYTES
    app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 0
    app.config["JSON_AS_ASCII"] = False
    app.json.ensure_ascii = False
    app.extensions["homework_board"] = {
        "paths": paths,
        "settings": store,
        "db": db,
        "port": port,
    }

    def import_legacy_parent_sync_config() -> None:
        """Import URL/token from an old standalone sync kit (never enables it).

        The legacy kit stored ``parent-sync.json`` in the app folder or data
        folder.  Upgrading should not require retyping the token, but it must
        not start uploading without the teacher explicitly enabling sync.
        """
        if str(store.snapshot().get("parent_sync_token") or "").strip():
            return
        for candidate in (
            paths.root / "parent-sync.json",
            paths.root.parent / "parent-sync.json",
        ):
            if not candidate.is_file():
                continue
            try:
                raw = json.loads(candidate.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(raw, dict):
                continue
            token = sanitize_parent_sync_token(
                raw.get("push_token") or raw.get("token")
            )
            if not token:
                continue
            url = store.snapshot().get("parent_sync_url") or DEFAULT_PARENT_SYNC_URL
            raw_url = raw.get("url")
            if isinstance(raw_url, str) and raw_url.strip():
                try:
                    url = validate_parent_sync_url(raw_url)
                except ValueError:
                    continue
            store.update({"parent_sync_url": url, "parent_sync_token": token})
            logger.info(
                "已从旧版同步配置导入三方共阅地址与令牌（未自动启用）：%s",
                candidate.name,
            )
            return

    import_legacy_parent_sync_config()
    parent_sync = parent_sync_service or ParentSyncService(
        paths, store, db, logger=logger
    )
    app.extensions["homework_board"]["parent_sync"] = parent_sync

    def notify_parent_sync(force: bool = False) -> None:
        """Wake the background sync thread without blocking the request."""
        try:
            parent_sync.notify(force=force)
        except Exception:
            logger.debug("通知三方共阅同步线程失败", exc_info=True)

    # -- request context helpers ----------------------------------------
    def _local_network_ips() -> list[str]:
        try:
            if ips_provider is not None:
                return list(ips_provider())
            return network.get_lan_ips()
        except Exception:  # pragma: no cover - defensive
            return []

    def is_local_request() -> bool:
        address = request.remote_addr or ""
        if address in LOCAL_ADDRESSES:
            return True
        if address.startswith("127."):
            return True
        return address in _local_network_ips()

    def network_payload() -> dict[str, Any]:
        settings = store.snapshot()
        return network.network_info(
            str(settings.get("lan_ip") or ""),
            port,
            resolver=ips_provider,
        )

    def local_only(view: Callable[..., Response]):
        @wraps(view)
        def wrapper(*args: Any, **kwargs: Any):
            if not is_local_request():
                return (
                    jsonify(
                        {
                            "error": "这项操作只能在教室白板的本机软件中进行。",
                            "code": "local_only",
                        }
                    ),
                    403,
                )
            return view(*args, **kwargs)

        return wrapper

    def app_info() -> dict[str, str]:
        return {
            "name": APP_NAME,
            "version": VERSION,
            "author": AUTHOR,
            "license": LICENSE_NAME,
            "description": DESCRIPTION,
        }

    def settings_payload() -> dict[str, Any]:
        settings = store.snapshot()
        auto = autostart.status()
        # Read last-sync status through the service so any accidentally stored
        # token text is scrubbed before it can reach the local UI or API.
        parent_sync_last = parent_sync.status().get("last")
        if not isinstance(parent_sync_last, dict):
            parent_sync_last = {}
        return {
            "font_scale": settings.get("font_scale", 1.0),
            "class_name": settings.get("class_name", ""),
            "weather_city": settings.get("weather_city", ""),
            "lan_ip": settings.get("lan_ip", ""),
            "on_top": bool(settings.get("on_top", False)),
            "window_mode": settings.get("window_mode", "desktop"),
            # Large-screen mode: hide the left sidebar, persisted per install.
            "classic_sidebar_hidden": sanitize_classic_sidebar_hidden(
                settings.get("classic_sidebar_hidden", False)
            ),
            "onboarding_seen": bool(settings.get("onboarding_seen", False)),
            "default_due_time": sanitize_due_time(
                settings.get("default_due_time"), DEFAULT_DUE_TIME
            ),
            "autostart": bool(auto.get("enabled", False)),
            "autostart_supported": bool(auto.get("supported", False)),
            "window": settings.get("window", {"width": 1440, "height": 900}),
            "note_window": settings.get("note_window", {"width": 620, "height": 740}),
            "parent_sync_enabled": bool(settings.get("parent_sync_enabled", False)),
            "parent_sync_url": settings.get("parent_sync_url") or DEFAULT_PARENT_SYNC_URL,
            "parent_sync_configured": bool(
                str(settings.get("parent_sync_token") or "").strip()
            ),
            "parent_sync_last": parent_sync_last,
            "parent_sync_hourly_full": sanitize_parent_sync_hourly_full(
                settings.get("parent_sync_hourly_full")
            ),
            "export_dir": sanitize_export_dir(settings.get("export_dir")),
            "export_default_dir": str(exporter.default_export_dir()),
            "note_height_tier": sanitize_note_height_tier(
                settings.get("note_height_tier")
            ),
            "port": port,
        }

    def attachment_public(attachment: dict[str, Any]) -> dict[str, Any]:
        original = str(attachment.get("original_name") or "附件")
        extension = _extension(original)
        thumb_name = attachment.get("thumb_name")
        return {
            "id": attachment["id"],
            "name": original,
            "size": int(attachment.get("size") or 0),
            "mime": attachment.get("mime") or "application/octet-stream",
            "is_image": extension in IMAGE_EXTENSIONS,
            "is_video": extension in {".mp4", ".mov"},
            "is_audio": extension in {".mp3", ".m4a", ".wav"},
            "previewable": bool(thumb_name),
            "url": url_for("get_attachment", attachment_id=attachment["id"]),
            "thumb_url": (
                url_for("get_attachment_thumb", attachment_id=attachment["id"])
                if thumb_name
                else None
            ),
        }

    def assignment_public(assignment: dict[str, Any]) -> dict[str, Any]:
        subject = assignment.get("subject")
        subject_meta = SUBJECT_BY_KEY.get(subject) if subject else None
        level = assignment.get("level")
        level_name = next(
            (item["name"] for item in LEVELS if item["key"] == level), None
        )
        return {
            "id": assignment["id"],
            "title": assignment["title"],
            "content": assignment.get("content", ""),
            "scope": assignment["scope"],
            "subject": subject,
            "subject_name": subject_meta["name"] if subject_meta else "全科",
            "subject_short": subject_meta["short"] if subject_meta else "全",
            "subject_color": subject_meta["color"] if subject_meta else "#9b7a36",
            "level": level,
            "level_name": level_name,
            "due_date": assignment.get("due_date"),
            "due_time": assignment.get("due_time") or "",
            "locked": bool(assignment.get("locked", False)),
            "created_at": assignment["created_at"],
            "updated_at": assignment["updated_at"],
            "attachments": [
                attachment_public(item) for item in assignment.get("attachments", [])
            ],
        }

    def preset_public(preset: dict[str, Any]) -> dict[str, Any]:
        subject = preset.get("subject")
        level = preset.get("level")
        subject_meta = SUBJECT_BY_KEY.get(subject) if subject else None
        level_name = next(
            (item["name"] for item in LEVELS if item["key"] == level), None
        )
        return {
            "id": preset["id"],
            "name": preset["name"],
            "scope": preset["scope"],
            "subject": subject,
            "subject_name": subject_meta["name"] if subject_meta else "全科",
            "level": level,
            "level_name": level_name,
            "sort_order": preset.get("sort_order", 0),
        }

    def upload_info_public() -> dict[str, Any]:
        settings = store.snapshot()
        return {
            "class_name": settings.get("class_name", ""),
            "presets": [preset_public(item) for item in db.list_presets()],
            "subjects": SUBJECTS,
            "levels": LEVELS,
            "today": date.today().isoformat(),
            "default_due_date": _default_due_date().isoformat(),
            "default_due_time": sanitize_due_time(
                settings.get("default_due_time"), DEFAULT_DUE_TIME
            ),
        }

    def _load_payload() -> dict[str, Any]:
        if request.is_json:
            payload = request.get_json(silent=True)
            if not isinstance(payload, dict):
                raise ApiError("请求内容格式不正确。")
            return payload
        if request.mimetype in {
            "application/x-www-form-urlencoded",
            "multipart/form-data",
        }:
            return request.form.to_dict(flat=True)
        if not request.data:
            return {}
        raise ApiError("请使用表单或 JSON 提交。")

    def _selected_files() -> list[tuple[Any, str, str]]:
        files = []
        for storage in request.files.getlist("files"):
            if storage and storage.filename:
                files.append(storage)
        if not files:
            for storage in request.files.getlist("file"):
                if storage and storage.filename:
                    files.append(storage)
        return _validate_file_storages(files)

    def _validate_file_storages(files: list[Any]) -> list[tuple[Any, str, str]]:
        if len(files) > MAX_FILES_PER_ASSIGNMENT:
            raise ApiError(
                f"每次最多上传 {MAX_FILES_PER_ASSIGNMENT} 个文件。",
                400,
            )
        cleaned: list[tuple[Any, str, str]] = []
        for storage in files:
            original = _original_filename(storage.filename)
            extension = _extension(original)
            if extension not in ALLOWED_EXTENSIONS:
                raise ApiError(
                    f"「{original}」的类型不支持。可上传图片、PDF、Office/WPS 文档、"
                    "压缩包或音视频文件。"
                )
            length = getattr(storage, "content_length", None)
            if length is not None and int(length) > MAX_FILE_SIZE:
                raise ApiError(
                    f"「{original}」超过单个文件 {MAX_FILE_SIZE // (1024 * 1024)} MB 的限制。"
                )
            cleaned.append((storage, original, extension))
        return cleaned

    def _after_upload_cleanup(records: Iterable[dict[str, Any]]) -> None:
        for record in records:
            _unlink_file_record(record)

    def _unlink_file_record(record: dict[str, Any]) -> None:
        for key in ("stored_name", "thumb_name"):
            name = record.get(key)
            if not name:
                continue
            try:
                (paths.uploads / Path(str(name)).name).unlink(missing_ok=True)
            except OSError:
                logger.warning("清理附件文件失败：%s", name, exc_info=True)

    def _unlink_refs(records: Iterable[dict[str, Any]]) -> None:
        _after_upload_cleanup(records)

    def _store_upload_files(
        assignment_id: int, selected: Iterable[tuple[Any, str, str]]
    ) -> list[dict[str, Any]]:
        added: list[dict[str, Any]] = []
        try:
            for storage, original, extension in selected:
                stored_name = f"{uuid4().hex}{extension}"
                destination = paths.uploads / stored_name
                thumb_path: Path | None = None
                try:
                    storage.save(str(destination))
                    size = destination.stat().st_size
                    if size <= 0:
                        raise ApiError(f"「{original}」是空文件，已取消上传。")
                    if size > MAX_FILE_SIZE:
                        raise ApiError(
                            f"「{original}」超过单个文件 "
                            f"{MAX_FILE_SIZE // (1024 * 1024)} MB 的限制。"
                        )
                    thumb_name: str | None = None
                    if extension in THUMBNAIL_IMAGE_EXTENSIONS:
                        thumb_name = f"{Path(stored_name).stem}.thumb.jpg"
                        thumb_path = paths.uploads / thumb_name
                        if not _make_thumbnail(destination, thumb_path):
                            thumb_name = None
                            thumb_path = None
                    mime = mimetypes.guess_type(original)[0] or "application/octet-stream"
                    try:
                        record = db.add_attachment(
                            assignment_id,
                            stored_name=stored_name,
                            original_name=original,
                            mime=mime,
                            size=size,
                            thumb_name=thumb_name,
                        )
                    except Exception:
                        destination.unlink(missing_ok=True)
                        if thumb_path is not None:
                            thumb_path.unlink(missing_ok=True)
                        raise
                    added.append(record)
                except ApiError:
                    destination.unlink(missing_ok=True)
                    if thumb_path is not None:
                        thumb_path.unlink(missing_ok=True)
                    raise
                except OSError as exc:
                    logger.exception("保存附件失败：%s", original)
                    destination.unlink(missing_ok=True)
                    if thumb_path is not None:
                        thumb_path.unlink(missing_ok=True)
                    raise ApiError(f"保存附件「{original}」失败，请检查磁盘空间后重试。") from exc
        except Exception:
            if added:
                removed = db.delete_attachments(assignment_id, [r["id"] for r in added])
                _unlink_refs(removed)
            raise
        return added

    def _make_thumbnail(source: Path, target: Path) -> bool:
        """Best-effort JPEG thumbnail. HEIC etc. fall back to a file chip."""
        try:
            from PIL import Image, ImageOps
        except Exception:  # pragma: no cover - Pillow is a declared dependency
            logger.debug("Pillow 不可用，跳过缩略图。")
            return False
        try:
            with Image.open(source) as image:
                image = ImageOps.exif_transpose(image)
                image.seek(0)
                if image.mode in {"RGBA", "LA"} or (
                    image.mode == "P" and "transparency" in image.info
                ):
                    rgba = image.convert("RGBA")
                    background = Image.new("RGB", rgba.size, (255, 255, 255))
                    background.paste(rgba, mask=rgba.getchannel("A"))
                    converted = background
                else:
                    converted = image.convert("RGB")
                converted.thumbnail((640, 640), Image.Resampling.LANCZOS)
                converted.save(
                    target,
                    "JPEG",
                    quality=84,
                    optimize=True,
                    progressive=True,
                )
            return True
        except Exception:
            logger.debug("生成图片缩略图失败：%s", source, exc_info=True)
            try:
                target.unlink(missing_ok=True)
            except OSError:
                pass
            return False

    def _thumbnail_exists(attachment: dict[str, Any]) -> Path | None:
        name = attachment.get("thumb_name")
        if not name:
            return None
        path = paths.uploads / Path(str(name)).name
        return path if path.is_file() else None

    def _attachment_path(attachment: dict[str, Any]) -> Path | None:
        path = paths.uploads / Path(str(attachment.get("stored_name") or "")).name
        return path if path.is_file() else None

    def _assignment_files_count(assignment: dict[str, Any]) -> int:
        return len(assignment.get("attachments", []))

    # -- before request: remote writes require our upload header ---------
    @app.before_request
    def _write_guard():
        # The custom header cannot be added by a plain cross-site HTML form or
        # by a page on another origin (it would trigger a CORS preflight that we
        # never approve). This protects localhost management APIs from drive-by
        # requests while keeping same-origin fetch from the board/upload pages
        # simple.
        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            if request.headers.get(UPLOAD_HEADER) != UPLOAD_HEADER_VALUE:
                return (
                    jsonify(
                        {
                            "error": "请求缺少安全标记，请从班级作业板页面中操作。",
                            "code": "upload_header_required",
                        }
                    ),
                    403,
                )
        return None

    # -- pages ------------------------------------------------------------
    @app.get("/")
    def board_page():
        if not is_local_request():
            return redirect(url_for("upload_page"))
        boot = {
            "version": VERSION,
            "font_scale": store.snapshot().get("font_scale", 1.0),
            "platform": sys.platform,
            "desktop": False,
        }
        return render_template("board.html", boot=boot)

    @app.get("/desktop")
    def desktop_page():
        if not is_local_request():
            return redirect(url_for("upload_page"))
        boot = {
            "version": VERSION,
            "font_scale": store.snapshot().get("font_scale", 1.0),
            "platform": sys.platform,
            "desktop": True,
            "class_name": store.snapshot().get("class_name", ""),
        }
        return render_template("board.html", boot=boot)

    @app.get("/upload")
    def upload_page():
        boot = {
            "version": VERSION,
            "font_scale": 1.0,
            "platform": sys.platform,
        }
        return render_template("upload.html", boot=boot)

    @app.get("/license")
    def license_page():
        license_file = Path(__file__).resolve().parent.parent / "LICENSE"
        text = ""
        try:
            text = license_file.read_text(encoding="utf-8")
        except OSError:
            text = "本项目以 GNU General Public License v3.0 或更高版本发布。"
        return render_template("license.html", license_text=text, app=app_info())

    @app.get("/healthz")
    def healthz():
        return jsonify({"ok": True, "app": APP_NAME, "version": VERSION})

    # -- public API -------------------------------------------------------
    @app.get("/api/public")
    def api_public():
        return jsonify(
            {
                "app": app_info(),
                **upload_info_public(),
                "max_file_size": MAX_FILE_SIZE,
                "max_files": MAX_FILES_PER_ASSIGNMENT,
                "allowed_extensions": sorted(ALLOWED_EXTENSIONS),
            }
        )

    # -- optional weather API -------------------------------------------
    @app.get("/api/weather")
    @local_only
    def api_weather():
        city = str(store.snapshot().get("weather_city") or "")
        force = request.args.get("refresh") == "1"
        try:
            payload = weather_service.get(city, force=force)
        except Exception:
            logger.exception("读取天气失败")
            payload = {
                "available": False,
                "reason": "天气暂时不可用。",
                "forecast": [],
            }
        response = jsonify(payload)
        response.headers["Cache-Control"] = "no-store, max-age=0"
        return response

    # -- changelog (About → 更新日志) --------------------------------------
    @app.get("/api/changelog")
    @local_only
    def api_changelog():
        response = jsonify({"ok": True, "versions": load_changelog()})
        response.headers["Cache-Control"] = "no-store, max-age=0"
        return response

    # -- offline almanac (date knowledge card) ----------------------------
    @app.get("/api/almanac")
    @local_only
    def api_almanac():
        raw_date = (request.args.get("date") or "").strip()
        day: date | None = None
        if raw_date:
            if not STRICT_DATE_RE.fullmatch(raw_date):
                raise ApiError("日期格式不正确，请使用 YYYY-MM-DD 格式。")
            try:
                day = date.fromisoformat(raw_date)
            except ValueError as exc:
                raise ApiError("日期不是有效的日期，请检查年月日。") from exc
        raw_lat = (request.args.get("lat") or "").strip()
        raw_lon = (request.args.get("lon") or "").strip()
        raw_place = request.args.get("place")
        try:
            payload = almanac.build_almanac(
                day=day,
                lat=raw_lat or None,
                lon=raw_lon or None,
                place=raw_place,
            )
        except ValueError as exc:
            raise ApiError(str(exc)) from exc
        response = jsonify(payload)
        response.headers["Cache-Control"] = "no-store"
        return response

    # -- board API --------------------------------------------------------
    @app.get("/api/board")
    @local_only
    def api_board():
        settings = settings_payload()
        payload = {
            "app": app_info(),
            "settings": settings,
            "subjects": SUBJECTS,
            "levels": LEVELS,
            "assignments": [
                assignment_public(item) for item in db.list_assignments()
            ],
            "presets": [preset_public(item) for item in db.list_presets()],
            "countdowns": db.list_countdowns(),
            "network": network_payload(),
            "today": date.today().isoformat(),
            "default_due_date": _default_due_date().isoformat(),
            "default_due_time": settings["default_due_time"],
            "server_time": now_iso(),
            "platform": sys.platform,
            "storage_path": str(paths.root),
            "features": {
                "autostart": IS_WINDOWS,
                "firewall_setup": IS_WINDOWS,
                "open_data_folder": True,
            },
            "files": {
                "max_file_size": MAX_FILE_SIZE,
                "max_files": MAX_FILES_PER_ASSIGNMENT,
                "allowed_extensions": sorted(ALLOWED_EXTENSIONS),
            },
        }
        return jsonify(payload)

    @app.get("/api/qr.svg")
    @local_only
    def api_qr():
        info = network_payload()
        upload_url = info.get("upload_url")
        if not upload_url:
            return (
                jsonify({"error": "未检测到局域网地址。请确认已连接 Wi-Fi 或网线。"}),
                404,
            )
        response = Response(qr_svg(upload_url), mimetype="image/svg+xml")
        response.headers["Cache-Control"] = "no-store, max-age=0"
        return response

    # -- image export -----------------------------------------------------
    @app.get("/api/export/image")
    @local_only
    def api_export_image():
        raw_scope = request.args.get("scope")
        try:
            scope = exporter.normalize_scope(raw_scope)
        except ValueError as exc:
            raise ApiError(
                "导出范围格式不正确，只能是 all（全部）或 history（已截止历史）。"
            ) from exc
        now = datetime.now().astimezone()
        assignments = [assignment_public(item) for item in db.list_assignments()]
        try:
            image_bytes = exporter.render_overview_png(
                assignments,
                class_name=str(store.snapshot().get("class_name") or ""),
                scope=scope,
                now=now,
            )
        except Exception as exc:  # pragma: no cover - defensive fallback
            logger.exception("导出作业总览图片失败")
            raise ApiError("导出图片失败，请稍后重试。", 500) from exc
        filename = exporter.suggested_filename(scope=scope, now=now)
        ascii_name = f"homework-board-{scope}-{now:%Y%m%d-%H%M}.png"
        response = Response(image_bytes, mimetype="image/png")
        response.headers["Content-Disposition"] = (
            f'attachment; filename="{ascii_name}"; '
            f"filename*=UTF-8''{quote(filename, safe='')}"
        )
        response.headers["Cache-Control"] = "no-store, max-age=0"
        logger.info("导出作业总览图片（%s，%s 项）", scope, len(assignments))
        return response

    @app.post("/api/export/image")
    @local_only
    def api_export_image_save():
        raw_scope = request.args.get("scope")
        try:
            scope = exporter.normalize_scope(raw_scope)
        except ValueError as exc:
            raise ApiError(
                "导出范围格式不正确，只能是 all（全部）或 history（已截止历史）。"
            ) from exc
        now = datetime.now().astimezone()
        assignments = [assignment_public(item) for item in db.list_assignments()]
        settings = store.snapshot()
        try:
            result = exporter.save_export_png(
                scope,
                str(settings.get("export_dir") or ""),
                now,
                assignments=assignments,
                class_name=str(settings.get("class_name") or ""),
            )
        except Exception as exc:
            logger.exception("保存导出图片失败")
            raise ApiError("保存导出图片失败，请检查导出文件夹是否可写。", 500) from exc
        logger.info(
            "保存导出图片：%s（%s，%s 项）",
            result.get("path"),
            scope,
            len(assignments),
        )
        return jsonify(result)

    @app.post("/api/export/open")
    @local_only
    def api_export_open():
        settings = store.snapshot()
        directory = Path(
            os.path.abspath(
                str(exporter.resolve_export_dir(str(settings.get("export_dir") or "")))
            )
        )
        try:
            directory.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            logger.exception("创建导出文件夹失败：%s", directory)
            raise ApiError("无法创建导出文件夹，请检查导出路径是否正确。") from exc
        if not directory.is_dir():
            raise ApiError("导出路径不是文件夹，请重新设置导出路径。")
        try:
            _open_folder(directory)
        except ApiError:
            raise
        except OSError as exc:
            raise ApiError("无法打开导出文件夹。") from exc
        return jsonify({"ok": True, "path": str(directory)})

    @app.post("/api/network/refresh")
    @local_only
    def api_network_refresh():
        if ips_provider is None:
            try:
                network.refresh_lan_ips_sync()
            except Exception:
                logger.exception("刷新局域网地址失败")
        return jsonify(network_payload())

    # -- assignments ------------------------------------------------------
    @app.post("/api/assignments")
    def api_create_assignment():
        payload = _load_payload()
        fields = _assignment_fields(payload)
        selected_files = _selected_files()
        created = db.create_assignment(**fields)
        try:
            _store_upload_files(created["id"], selected_files)
        except Exception:
            removed = db.delete_assignment(created["id"])
            if removed:
                _unlink_refs(removed)
            raise
        fresh = db.get_assignment(created["id"])
        assert fresh is not None
        creator_address = request.remote_addr or ""
        logger.info(
            "新增作业 #%s《%s》（%s%s），来源 %s",
            fresh["id"],
            fresh["title"],
            "全科" if fresh["scope"] == "all" else fresh["subject"],
            f" {fresh['level']}" if fresh["level"] else "",
            creator_address,
        )
        notify_parent_sync()
        return jsonify(assignment_public(fresh)), 201

    @app.put("/api/assignments/<int:assignment_id>")
    @local_only
    def api_update_assignment(assignment_id: int):
        existing = db.get_assignment(assignment_id)
        if existing is None:
            raise ApiError("这项作业不存在或已被删除。", 404)
        if existing.get("locked"):
            raise ApiError("该作业已锁定，请先解锁后再修改/删除。", 409)
        payload = _load_payload()
        selected_files = _selected_files()
        remove_ids = _int_list(payload.get("remove_attachment_ids"), "要删除的附件")
        existing_ids = {item["id"] for item in existing.get("attachments", [])}
        effective_removals = [value for value in remove_ids if value in existing_ids]
        remaining = _assignment_files_count(existing) - len(effective_removals)
        if remaining + len(selected_files) > MAX_FILES_PER_ASSIGNMENT:
            raise ApiError(
                f"每项作业最多保留 {MAX_FILES_PER_ASSIGNMENT} 个附件，"
                "请先删除旧附件或减少新文件。"
            )
        fields = _assignment_fields(payload, existing)
        updated = db.update_assignment(assignment_id, **fields)
        if updated is None:
            raise ApiError("这项作业不存在或已被删除。", 404)
        if effective_removals:
            removed = db.delete_attachments(assignment_id, effective_removals)
            _unlink_refs(removed)
        if selected_files:
            _store_upload_files(assignment_id, selected_files)
        fresh = db.get_assignment(assignment_id)
        assert fresh is not None
        logger.info("修改作业 #%s《%s》", assignment_id, fresh["title"])
        notify_parent_sync()
        return jsonify(assignment_public(fresh))

    @app.delete("/api/assignments/<int:assignment_id>")
    @local_only
    def api_delete_assignment(assignment_id: int):
        existing = db.get_assignment(assignment_id)
        if existing is None:
            raise ApiError("这项作业不存在或已被删除。", 404)
        if existing.get("locked"):
            raise ApiError("该作业已锁定，请先解锁后再修改/删除。", 409)
        removed = db.delete_assignment(assignment_id)
        if removed is None:
            raise ApiError("这项作业不存在或已被删除。", 404)
        _unlink_refs(removed)
        logger.info("删除作业 #%s", assignment_id)
        notify_parent_sync()
        return jsonify({"ok": True})

    @app.post("/api/assignments/<int:assignment_id>/lock")
    @local_only
    def api_set_assignment_lock(assignment_id: int):
        existing = db.get_assignment(assignment_id)
        if existing is None:
            raise ApiError("这项作业不存在或已被删除。", 404)
        payload = _load_payload()
        locked = _strict_bool(payload.get("locked"), "锁定状态")
        updated = db.set_assignment_locked(assignment_id, locked)
        if updated is None:
            raise ApiError("这项作业不存在或已被删除。", 404)
        logger.info("%s作业 #%s", "锁定" if locked else "解锁", assignment_id)
        notify_parent_sync()
        return jsonify(assignment_public(updated))

    # -- attachments ------------------------------------------------------
    @app.get("/api/attachments/<int:attachment_id>")
    @local_only
    def get_attachment(attachment_id: int):
        attachment = db.get_attachment(attachment_id)
        if attachment is None:
            raise ApiError("附件不存在。", 404)
        path = _attachment_path(attachment)
        if path is None:
            raise ApiError("附件文件已被移动或删除。", 404)
        extension = _extension(str(attachment.get("original_name") or ""))
        force_download = request.args.get("download") == "1"
        inline = not force_download and extension in INLINE_EXTENSIONS
        response = send_file(
            path,
            mimetype=attachment.get("mime") or "application/octet-stream",
            as_attachment=not inline,
            download_name=str(attachment.get("original_name") or "附件"),
            conditional=True,
            max_age=3600,
        )
        response.headers["Cache-Control"] = "private, max-age=3600"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.get("/api/attachments/<int:attachment_id>/thumb")
    @local_only
    def get_attachment_thumb(attachment_id: int):
        attachment = db.get_attachment(attachment_id)
        if attachment is None:
            raise ApiError("附件不存在。", 404)
        path = _thumbnail_exists(attachment)
        if path is None:
            raise ApiError("这张图片没有可用的缩略图。", 404)
        response = send_file(
            path,
            mimetype="image/jpeg",
            as_attachment=False,
            download_name="thumbnail.jpg",
            conditional=True,
            max_age=86400,
        )
        response.headers["Cache-Control"] = "private, max-age=86400"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.post("/api/attachments/<int:attachment_id>/open")
    @local_only
    def open_attachment(attachment_id: int):
        attachment = db.get_attachment(attachment_id)
        if attachment is None:
            raise ApiError("附件不存在。", 404)
        path = _attachment_path(attachment)
        if path is None:
            raise ApiError("附件文件已被移动或删除。", 404)
        try:
            if IS_WINDOWS:
                os.startfile(str(path))  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(path)])
            else:
                if shutil.which("xdg-open"):
                    subprocess.Popen(["xdg-open", str(path)])
                else:
                    raise ApiError("当前系统无法直接打开附件，请在数据文件夹中查看。")
        except OSError as exc:
            raise ApiError("无法调用系统程序打开这个附件。") from exc
        return jsonify({"ok": True})

    # -- presets ----------------------------------------------------------
    @app.get("/api/presets")
    @local_only
    def api_list_presets():
        return jsonify(
            {"presets": [preset_public(item) for item in db.list_presets()]}
        )

    @app.post("/api/presets")
    @local_only
    def api_create_preset():
        fields = _preset_fields(_load_payload())
        created = db.create_preset(**fields)
        return jsonify(preset_public(created)), 201

    @app.put("/api/presets/<int:preset_id>")
    @local_only
    def api_update_preset(preset_id: int):
        existing = db.get_preset(preset_id)
        if existing is None:
            raise ApiError("这个预设不存在或已被删除。", 404)
        fields = _preset_fields(_load_payload(), existing)
        updated = db.update_preset(preset_id, **fields)
        if updated is None:
            raise ApiError("这个预设不存在或已被删除。", 404)
        return jsonify(preset_public(updated))

    @app.delete("/api/presets/<int:preset_id>")
    @local_only
    def api_delete_preset(preset_id: int):
        if not db.delete_preset(preset_id):
            raise ApiError("这个预设不存在或已被删除。", 404)
        return jsonify({"ok": True})

    # -- countdowns -------------------------------------------------------
    @app.get("/api/countdowns")
    @local_only
    def api_list_countdowns():
        return jsonify({"countdowns": db.list_countdowns()})

    @app.post("/api/countdowns")
    @local_only
    def api_create_countdown():
        fields = _countdown_fields(_load_payload())
        created = db.create_countdown(**fields)
        return jsonify(created), 201

    @app.put("/api/countdowns/<int:countdown_id>")
    @local_only
    def api_update_countdown(countdown_id: int):
        existing = db.get_countdown(countdown_id)
        if existing is None:
            raise ApiError("这个倒计日不存在或已被删除。", 404)
        fields = _countdown_fields(_load_payload(), existing)
        updated = db.update_countdown(countdown_id, **fields)
        if updated is None:
            raise ApiError("这个倒计日不存在或已被删除。", 404)
        return jsonify(updated)

    @app.delete("/api/countdowns/<int:countdown_id>")
    @local_only
    def api_delete_countdown(countdown_id: int):
        if not db.delete_countdown(countdown_id):
            raise ApiError("这个倒计日不存在或已被删除。", 404)
        return jsonify({"ok": True})

    # -- settings ---------------------------------------------------------
    @app.get("/api/settings")
    @local_only
    def api_get_settings():
        return jsonify(settings_payload())

    @app.put("/api/settings")
    @local_only
    def api_update_settings():
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            raise ApiError("设置内容格式不正确。")
        updates: dict[str, Any] = {}
        if "font_scale" in payload:
            try:
                scale = float(payload["font_scale"])
            except (TypeError, ValueError) as exc:
                raise ApiError("字体大小格式不正确。") from exc
            if not FONT_SCALE_MIN <= scale <= FONT_SCALE_MAX:
                raise ApiError(
                    f"字体大小需在 {int(FONT_SCALE_MIN * 100)}% 至 "
                    f"{int(FONT_SCALE_MAX * 100)}% 之间。"
                )
            updates["font_scale"] = round(scale, 2)
        if "class_name" in payload:
            updates["class_name"] = _text(
                payload["class_name"],
                "班级名称",
                CLASS_NAME_MAX_LENGTH,
            )
        if "weather_city" in payload:
            updates["weather_city"] = _text(
                payload["weather_city"],
                "天气城市",
                WEATHER_CITY_MAX_LENGTH,
            )
        if "lan_ip" in payload:
            raw = payload["lan_ip"]
            if not isinstance(raw, str):
                raise ApiError("网络地址格式不正确。")
            raw = raw.strip()
            if raw and not network.is_usable_ipv4(raw):
                raise ApiError("网络地址不是有效的局域网 IPv4 地址。")
            updates["lan_ip"] = raw
            network.clear_cache()
        if "window_mode" in payload:
            mode = payload["window_mode"]
            if mode not in {"desktop", "classic"}:
                raise ApiError("显示方式只能是大屏模式或桌面便签。")
            updates["window_mode"] = mode
        if "autostart" in payload:
            enabled = _bool(payload["autostart"], "开机自启")
            if enabled and not autostart.IS_WINDOWS:
                raise ApiError("开机自动启动目前只支持 Windows。")
            if autostart.IS_WINDOWS:
                enabled = autostart.set_enabled(enabled)
            updates["autostart"] = enabled
        if "onboarding_seen" in payload:
            updates["onboarding_seen"] = _strict_bool(
                payload["onboarding_seen"], "新手引导状态"
            )
        if "classic_sidebar_hidden" in payload:
            try:
                updates["classic_sidebar_hidden"] = validate_classic_sidebar_hidden(
                    payload["classic_sidebar_hidden"]
                )
            except ValueError as exc:
                raise ApiError(str(exc)) from exc
        if "export_dir" in payload:
            try:
                updates["export_dir"] = validate_export_dir(payload["export_dir"])
            except ValueError as exc:
                raise ApiError(str(exc)) from exc
        if "note_height_tier" in payload:
            try:
                updates["note_height_tier"] = validate_note_height_tier(
                    payload["note_height_tier"]
                )
            except ValueError as exc:
                raise ApiError(str(exc)) from exc
        if "default_due_time" in payload:
            default_due_time = _parse_time(
                payload["default_due_time"],
                "默认截止时间",
                required=True,
                strict=True,
            )
            assert default_due_time is not None
            updates["default_due_time"] = default_due_time
        parent_config_changed = False
        if "parent_sync_enabled" in payload:
            updates["parent_sync_enabled"] = _strict_bool(
                payload["parent_sync_enabled"], "三方共阅同步开关"
            )
            parent_config_changed = True
        if "parent_sync_url" in payload:
            raw_url = payload["parent_sync_url"]
            if not isinstance(raw_url, str):
                raise ApiError("三方共阅地址格式不正确。")
            if raw_url.strip():
                try:
                    updates["parent_sync_url"] = validate_parent_sync_url(raw_url)
                except ValueError as exc:
                    raise ApiError(str(exc)) from exc
            else:
                updates["parent_sync_url"] = DEFAULT_PARENT_SYNC_URL
            parent_config_changed = True
        if "parent_sync_token" in payload:
            raw_token = payload["parent_sync_token"]
            if not isinstance(raw_token, str):
                raise ApiError("推送令牌格式不正确。")
            token = raw_token.strip()
            # Empty means "keep the existing token"; the UI never receives it.
            if token:
                if (
                    len(token) < PARENT_SYNC_TOKEN_MIN_LENGTH
                    or len(token) > PARENT_SYNC_TOKEN_MAX_LENGTH
                    or any(character.isspace() for character in token)
                ):
                    raise ApiError("推送令牌格式不正确，请检查是否完整复制。")
                updates["parent_sync_token"] = token
                parent_config_changed = True
        if "parent_sync_hourly_full" in payload:
            updates["parent_sync_hourly_full"] = _strict_bool(
                payload["parent_sync_hourly_full"], "每小时全量同步开关"
            )
        current_settings = store.snapshot()
        effective_enabled = updates.get(
            "parent_sync_enabled", current_settings.get("parent_sync_enabled", False)
        )
        effective_token = updates.get(
            "parent_sync_token", current_settings.get("parent_sync_token", "")
        )
        if effective_enabled and not str(effective_token or "").strip():
            raise ApiError("请先填写并保存推送令牌，再启用三方共阅同步。")
        if updates:
            store.update(updates)
        if parent_config_changed:
            if effective_enabled:
                parent_sync.start()
                notify_parent_sync(force=True)
            else:
                notify_parent_sync()
        elif "class_name" in updates and effective_enabled:
            notify_parent_sync()
        return jsonify(settings_payload())

    @app.get("/api/parent-sync/status")
    @local_only
    def api_parent_sync_status():
        return jsonify(parent_sync.status())

    @app.post("/api/parent-sync/run")
    @local_only
    def api_parent_sync_run():
        settings = store.snapshot()
        if not settings.get("parent_sync_enabled"):
            raise ApiError("三方共阅同步尚未启用，请先在“设置 → 三方共阅”中开启。")
        if not str(settings.get("parent_sync_token") or "").strip():
            raise ApiError("请先填写并保存推送令牌。")
        return jsonify(parent_sync.sync_now(force=True))

    # -- local system helpers --------------------------------------------
    @app.post("/api/system/open-data")
    @local_only
    def api_open_data_folder():
        try:
            _open_folder(paths.root)
        except ApiError:
            raise
        except OSError as exc:
            raise ApiError("无法打开数据文件夹。") from exc
        return jsonify({"ok": True, "path": str(paths.root)})

    @app.post("/api/system/shutdown")
    @local_only
    def api_shutdown():
        if shutdown_callback is None:
            raise ApiError("当前运行方式不支持从这里退出，请关闭程序窗口。")
        timer = threading.Timer(0.2, shutdown_callback)
        timer.daemon = True
        timer.start()
        return jsonify({"ok": True})

    @app.post("/api/system/firewall")
    @local_only
    def api_allow_firewall():
        if not firewall.IS_WINDOWS:
            raise ApiError("防火墙修复只适用于 Windows。")
        try:
            result = firewall.launch_firewall_setup(paths.root)
        except RuntimeError as exc:
            raise ApiError(str(exc)) from exc
        return jsonify(result)

    # -- error handling ---------------------------------------------------
    @app.errorhandler(ApiError)
    def handle_api_error(error: ApiError):
        return jsonify({"error": error.message}), error.status

    @app.errorhandler(404)
    def handle_not_found(error):  # noqa: ANN001
        if request.path.startswith("/api/"):
            return jsonify({"error": "接口不存在。"}), 404
        return Response(
            "页面不存在。<a href='/'>返回班级作业板</a>",
            status=404,
            mimetype="text/html",
        )

    @app.errorhandler(405)
    def handle_method_not_allowed(error):  # noqa: ANN001
        if request.path.startswith("/api/"):
            return jsonify({"error": "不支持这种请求方式。"}), 405
        return Response("不支持这种请求方式。", status=405, mimetype="text/html")

    @app.errorhandler(413)
    def handle_too_large(error):  # noqa: ANN001
        return (
            jsonify(
                {
                    "error": "上传内容过大。每项作业最多上传 8 个文件，"
                    f"单个文件不超过 {MAX_FILE_SIZE // (1024 * 1024)} MB。"
                }
            ),
            413,
        )

    @app.errorhandler(Exception)
    def handle_unexpected(error):  # noqa: ANN001
        # Let Flask/werkzeug HTTP errors pass through normally where possible.
        from werkzeug.exceptions import HTTPException

        if isinstance(error, HTTPException):
            return error.get_response()
        logger.exception("未处理的服务器错误")
        if request.path.startswith("/api/"):
            return jsonify({"error": "软件内部出错了，请稍后重试。"}), 500
        return Response(
            "软件内部出错了，请稍后重试。",
            status=500,
            mimetype="text/html",
        )

    @app.after_request
    def add_response_headers(response):  # noqa: ANN001
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        if request.path.startswith("/static/"):
            response.headers.setdefault("Cache-Control", "public, max-age=3600")
        elif request.path.startswith("/api/attachments/"):
            pass
        else:
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    return app
