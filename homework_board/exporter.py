# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 BD1BWG
"""Render a printable PNG overview of the homework board with Pillow.

The exporter is deliberately independent of Flask: callers pass the same
public assignment dictionaries that ``/api/board`` returns, plus the class name,
the export scope and the current time.  It only uses local system fonts and
never touches the network or external resources.

Font preference: Windows Microsoft YaHei (``msyh.ttc`` / ``msyhbd.ttc``) and
SimHei, then Linux Noto Sans CJK / WenQuanYi / DejaVu, then macOS PingFang.
If no font can be loaded the Pillow default font is used so exporting never
crashes just because a machine has no CJK font installed.
"""

from __future__ import annotations

import io
import math
import os
import re
from dataclasses import dataclass
from datetime import date, datetime, time
from pathlib import Path
from typing import Any, Mapping, Sequence

from PIL import Image, ImageDraw, ImageFont

from .constants import APP_NAME, LEVELS, SUBJECT_BY_KEY, VERSION

#: Supported export scopes.
VALID_SCOPES = ("all", "history")

# -- canvas / card geometry -------------------------------------------------
CANVAS_WIDTH = 1600
MARGIN_X = 64
MARGIN_TOP = 52
MARGIN_BOTTOM = 48
COLUMN_GAP = 36
CARD_GAP = 26
COLUMNS = 2
CARD_WIDTH = (CANVAS_WIDTH - 2 * MARGIN_X - COLUMN_GAP * (COLUMNS - 1)) // COLUMNS
CARD_RADIUS = 24
CARD_PAD = 24
CARD_SHADOW_OFFSET = 5
BADGE_HEIGHT = 30
TITLE_LINE_HEIGHT = 40
BODY_LINE_HEIGHT = 32
META_HEIGHT = 26
TITLE_MAX_LINES = 2
CONTENT_MAX_LINES = 3
HEADER_LINE_HEIGHT = 62
CHIP_HEIGHT = 32
EMPTY_CARD_HEIGHT = 280
MIN_CANVAS_HEIGHT = 760

# -- palette (warm paper matching the board UI) -----------------------------
PAPER_TOP = (250, 247, 240)
PAPER_BOTTOM = (239, 232, 220)
INK = (43, 40, 34)
INK_SOFT = (82, 75, 64)
MUTED = (128, 118, 103)
FAINT = (156, 146, 130)
CARD_BG = (255, 253, 248)
CARD_BORDER = (224, 214, 197)
CARD_SHADOW = (226, 217, 201)
DIVIDER = (232, 224, 210)
ACCENT = (155, 122, 54)
ACCENT_SOFT = (246, 238, 219)
GREEN = (29, 78, 66)
GREEN_SOFT = (223, 238, 232)
DANGER = (176, 62, 48)
DANGER_SOFT = (250, 230, 224)
NEUTRAL_SOFT = (240, 235, 225)
LEVEL_FG = (105, 96, 82)
DEFAULT_SUBJECT_COLOR = (155, 122, 54)

WEEKDAY_NAMES = ("星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日")
_WHITESPACE_RE = re.compile(r"\s+")
_LOOSE_TIME_RE = re.compile(r"^([0-9]{1,2}):([0-9]{2})$")

# -- font discovery ---------------------------------------------------------
# Each entry is (path, collection index).  Windows YaHei/SimHei come first, as
# requested; Linux Noto/WenQuanYi/DejaVu and macOS PingFang follow.  Existing
# files are tried in order and any load error (missing glyph table, broken TTC
# index, permission error) silently moves on to the next candidate.
_LINUX_REGULAR_CANDIDATES: tuple[tuple[str, int], ...] = (
    ("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc", 2),
    ("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc", 0),
    ("/usr/share/fonts/google-noto-cjk/NotoSansCJK-Regular.ttc", 2),
    ("/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc", 2),
    ("/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc", 2),
    ("/usr/share/fonts/opentype/noto/NotoSansCJKsc-Regular.otf", 0),
    ("/usr/share/fonts/truetype/wqy/wqy-microhei.ttc", 0),
    ("/usr/share/fonts/wenquanyi/wqy-microhei/wqy-microhei.ttc", 0),
    ("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc", 0),
    ("/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf", 0),
    ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 0),
    ("/usr/share/fonts/TTF/DejaVuSans.ttf", 0),
)
_LINUX_BOLD_CANDIDATES: tuple[tuple[str, int], ...] = (
    ("/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc", 2),
    ("/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc", 0),
    ("/usr/share/fonts/google-noto-cjk/NotoSansCJK-Bold.ttc", 2),
    ("/usr/share/fonts/noto-cjk/NotoSansCJK-Bold.ttc", 2),
    ("/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc", 2),
    ("/usr/share/fonts/opentype/noto/NotoSansCJKsc-Bold.otf", 0),
    ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 0),
)
_MACOS_REGULAR_CANDIDATES: tuple[tuple[str, int], ...] = (
    ("/System/Library/Fonts/PingFang.ttc", 0),
    ("/System/Library/Fonts/STHeiti Medium.ttc", 0),
    ("/System/Library/Fonts/Hiragino Sans GB.ttc", 0),
    ("/Library/Fonts/Arial Unicode.ttf", 0),
)
_MACOS_BOLD_CANDIDATES: tuple[tuple[str, int], ...] = (
    ("/System/Library/Fonts/PingFang.ttc", 0),
    ("/System/Library/Fonts/STHeiti Medium.ttc", 0),
)


def _windows_font_dirs() -> list[Path]:
    dirs: list[Path] = []
    for env_name in ("WINDIR", "SystemRoot"):
        value = os.environ.get(env_name)
        if value:
            candidate = Path(value) / "Fonts"
            if candidate not in dirs:
                dirs.append(candidate)
    default_dir = Path("C:/Windows/Fonts")
    if default_dir not in dirs:
        dirs.append(default_dir)
    return dirs


def build_font_candidates(bold: bool = False) -> list[tuple[str, int]]:
    """Return ordered ``(path, index)`` candidates for a CJK-capable font."""
    candidates: list[tuple[str, int]] = []
    override = os.environ.get("HOMEWORK_BOARD_EXPORT_FONT", "").strip()
    if override:
        candidates.append((override, 0))
    regular_names = ("msyh.ttc", "simhei.ttf", "simsun.ttc", "Deng.ttf")
    bold_names = ("msyhbd.ttc", "msyh.ttc", "simhei.ttf", "simsun.ttc")
    for directory in _windows_font_dirs():
        for name in bold_names if bold else regular_names:
            candidates.append((str(directory / name), 0))
    if bold:
        candidates.extend(_LINUX_BOLD_CANDIDATES)
        candidates.extend(_LINUX_REGULAR_CANDIDATES)
        candidates.extend(_MACOS_BOLD_CANDIDATES)
    else:
        candidates.extend(_LINUX_REGULAR_CANDIDATES)
        candidates.extend(_MACOS_REGULAR_CANDIDATES)
    return candidates


def load_font(
    size: int,
    *,
    bold: bool = False,
    font_candidates: Sequence[tuple[str, int]] | None = None,
) -> Any:
    """Load the best available font for *size*, falling back gracefully."""
    size = max(8, int(size))
    candidates = (
        list(font_candidates)
        if font_candidates is not None
        else build_font_candidates(bold)
    )
    for raw_path, index in candidates:
        path = os.fspath(raw_path)
        if not os.path.isfile(path):
            continue
        try:
            return ImageFont.truetype(path, size=size, index=int(index))
        except Exception:
            continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # Pillow < 10.1 has no size argument
        return ImageFont.load_default()


# -- small utilities ---------------------------------------------------------
def _mix(
    first: tuple[int, int, int], second: tuple[int, int, int], ratio: float
) -> tuple[int, int, int]:
    ratio = min(1.0, max(0.0, ratio))
    return tuple(
        int(round(first[i] * (1.0 - ratio) + second[i] * ratio)) for i in range(3)
    )  # type: ignore[return-value]


def _hex_to_rgb(value: Any, fallback: tuple[int, int, int]) -> tuple[int, int, int]:
    text = str(value or "").strip()
    if text.startswith("#"):
        text = text[1:]
    if len(text) == 3:
        text = "".join(char * 2 for char in text)
    if len(text) == 6:
        try:
            return (int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16))
        except ValueError:
            pass
    return fallback


def _normalize_text(value: Any) -> str:
    if value is None:
        return ""
    return _WHITESPACE_RE.sub(" ", str(value)).strip()


def _text_width(font: Any, text: str) -> float:
    if not text:
        return 0.0
    try:
        return float(font.getlength(text))
    except Exception:
        try:
            box = font.getbbox(text)
            return float(box[2] - box[0])
        except Exception:
            return float(len(text) * 12)


def _font_bbox(font: Any, text: str) -> tuple[float, float, float, float]:
    if not text:
        return (0.0, 0.0, 0.0, 0.0)
    try:
        box = font.getbbox(text)
        if box and len(box) == 4:
            return (float(box[0]), float(box[1]), float(box[2]), float(box[3]))
    except Exception:
        pass
    width = _text_width(font, text)
    try:
        ascent, descent = font.getmetrics()
        return (0.0, 0.0, width, float(ascent + descent))
    except Exception:
        return (0.0, 0.0, width, 16.0)


def _draw_line(
    draw: ImageDraw.ImageDraw,
    x: float,
    y_top: float,
    text: str,
    font: Any,
    fill: tuple[int, int, int],
) -> None:
    if not text:
        return
    bbox = _font_bbox(font, text)
    draw.text((x - bbox[0], y_top - bbox[1]), text, font=font, fill=fill)


def _draw_centered(
    draw: ImageDraw.ImageDraw,
    x: float,
    center_y: float,
    text: str,
    font: Any,
    fill: tuple[int, int, int],
) -> None:
    if not text:
        return
    bbox = _font_bbox(font, text)
    draw.text(
        (x - bbox[0], center_y - (bbox[1] + bbox[3]) / 2.0),
        text,
        font=font,
        fill=fill,
    )


def _wrap_text(text: str, font: Any, max_width: float, max_lines: int) -> list[str]:
    """Wrap mixed CJK/Latin text by width, appending an ellipsis if truncated."""
    text = _normalize_text(text)
    if not text or max_lines <= 0 or max_width <= 0:
        return []
    lines: list[str] = []
    current = ""
    for char in text:
        candidate = current + char
        if not current or _text_width(font, candidate) <= max_width:
            current = candidate
            continue
        lines.append(current.rstrip())
        current = "" if char.isspace() else char
    if current:
        lines.append(current.rstrip())
    lines = [line for line in lines if line]
    if len(lines) <= max_lines:
        return lines
    kept = lines[:max_lines]
    ellipsis = "…"
    last = kept[-1]
    while last and _text_width(font, last + ellipsis) > max_width:
        last = last[:-1]
    kept[-1] = last.rstrip() + ellipsis
    return kept


# -- export semantics --------------------------------------------------------
def normalize_scope(raw: Any) -> str:
    """Normalize the ``scope`` query value (defaults to ``all``)."""
    if raw is None:
        return "all"
    scope = str(raw).strip().lower()
    if not scope:
        return "all"
    if scope not in VALID_SCOPES:
        raise ValueError(f"unsupported export scope: {raw!r}")
    return scope


def _local_naive(now: datetime | None = None) -> datetime:
    current = now if now is not None else datetime.now().astimezone()
    if current.tzinfo is not None:
        current = current.astimezone().replace(tzinfo=None)
    return current


def is_overdue(assignment: Mapping[str, Any], now: datetime | None = None) -> bool:
    """Whether an assignment's deadline has already passed.

    * ``due_date`` + ``due_time``: overdue once that local date/time has been
      reached (matching the board's "已截止" label).
    * ``due_date`` only: overdue after that calendar day ends.
    * No ``due_date``: never overdue.
    """
    raw_date = str(assignment.get("due_date") or "").strip()
    if not raw_date:
        return False
    try:
        due_day = date.fromisoformat(raw_date)
    except ValueError:
        return False
    current = _local_naive(now)
    raw_time = str(assignment.get("due_time") or "").strip()
    if raw_time:
        match = _LOOSE_TIME_RE.fullmatch(raw_time)
        if match is not None:
            hour, minute = int(match.group(1)), int(match.group(2))
            if 0 <= hour <= 23 and 0 <= minute <= 59:
                return datetime.combine(due_day, time(hour, minute)) <= current
    return due_day < current.date()


def _due_sort_key(assignment: Mapping[str, Any]) -> tuple[str, str]:
    raw_date = str(assignment.get("due_date") or "").strip()
    raw_time = str(assignment.get("due_time") or "").strip()
    return (raw_date or "9999-12-31", raw_time or "99:99")


def order_assignments(
    assignments: Sequence[Mapping[str, Any]],
    *,
    scope: str = "all",
    now: datetime | None = None,
) -> list[Mapping[str, Any]]:
    """Order assignments for export.

    * ``all``: active assignments first (soonest deadline first, undated last),
      then overdue assignments (most recently due first).
    * ``history``: only overdue assignments, most recently due first.
    """
    scope = normalize_scope(scope)
    items = list(assignments)
    overdue: list[Mapping[str, Any]] = []
    active: list[Mapping[str, Any]] = []
    for item in items:
        if is_overdue(item, now):
            overdue.append(item)
        else:
            active.append(item)
    active.sort(key=_due_sort_key)
    overdue.sort(key=_due_sort_key, reverse=True)
    if scope == "history":
        return overdue
    return active + overdue


def suggested_filename(scope: str = "all", now: datetime | None = None) -> str:
    """Human-friendly Chinese download name (RFC 5987-encoded by the server)."""
    label = "历史作业" if normalize_scope(scope) == "history" else "作业总览"
    return f"{label}-{_local_naive(now):%Y%m%d-%H%M}.png"


# -- export folder helpers ---------------------------------------------------
def _home_dir() -> Path:
    """Return the user's home folder (a seam for tests)."""
    return Path.home()


def default_export_dir() -> Path:
    """Preferred export folder: ``~/Downloads``, then ``~/Pictures``, then home."""
    home = _home_dir()
    for name in ("Downloads", "Pictures"):
        candidate = home / name
        if candidate.is_dir():
            return candidate
    return home


def resolve_export_dir(configured: str | None) -> Path:
    """Resolve the configured export folder to an absolute path.

    An empty/missing value selects :func:`default_export_dir`.  Tilde and
    environment-variable references (``~``, ``$VAR``) are expanded, relative
    paths are resolved against the user's home folder, and the folder is not
    required to exist yet.
    """
    if not isinstance(configured, str) or not configured.strip():
        return default_export_dir()
    raw = configured.strip()
    expanded = os.path.expandvars(raw)
    home = _home_dir()
    if expanded == "~":
        expanded = str(home)
    elif expanded.startswith("~/") or expanded.startswith("~\\"):
        expanded = str(home / expanded[2:])
    candidate = Path(expanded)
    if not candidate.is_absolute():
        candidate = home / candidate
    return Path(os.path.normpath(str(candidate)))


def unique_export_path(directory: str | os.PathLike[str], filename: str) -> Path:
    """Return a free path for *filename* inside *directory*.

    Existing names are never overwritten: collisions get ``-2``, ``-3`` ...
    inserted before the suffix (for example ``作业总览-20261228-1730-2.png``).
    """
    folder = Path(directory)
    raw_name = str(filename or "").replace("\\", "/").rsplit("/", 1)[-1].strip()
    if not raw_name or raw_name in {".", ".."}:
        raw_name = "export.png"
    stem = Path(raw_name).stem
    suffix = Path(raw_name).suffix
    candidate = folder / raw_name
    counter = 2
    while candidate.exists():
        candidate = folder / f"{stem}-{counter}{suffix}"
        counter += 1
        if counter > 100000:  # pragma: no cover - defensive
            raise OSError("导出文件名冲突过多，无法保存。")
    return candidate


def save_export_png(
    scope: str = "all",
    export_dir: str = "",
    now: datetime | None = None,
    *,
    assignments: Sequence[Mapping[str, Any]] | None = None,
    class_name: str = "",
    image_bytes: bytes | None = None,
) -> dict[str, Any]:
    """Render the overview PNG and save it under the resolved export folder.

    ``export_dir`` is the configured setting (empty means the default folder).
    When ``image_bytes`` is omitted the PNG is rendered from ``assignments`` and
    ``class_name`` exactly like :func:`render_overview_png`.  The folder is
    created when missing and existing files are never overwritten.  Returns
    ``{ok, filename, path, directory}`` with absolute path strings.
    """
    normalized_scope = normalize_scope(scope)
    moment = now if now is not None else datetime.now().astimezone()
    directory = Path(os.path.abspath(str(resolve_export_dir(export_dir))))
    if image_bytes is None:
        image_bytes = render_overview_png(
            assignments or [],
            class_name=class_name,
            scope=normalized_scope,
            now=moment,
        )
    filename = suggested_filename(scope=normalized_scope, now=moment)
    try:
        directory.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise OSError(f"无法创建导出文件夹：{directory}") from exc
    if not directory.is_dir():
        raise OSError(f"导出路径不是文件夹：{directory}")
    candidate: Path | None = None
    for _attempt in range(8):
        try:
            candidate = unique_export_path(directory, filename)
        except OSError:
            raise
        try:
            with open(candidate, "xb") as handle:
                handle.write(image_bytes)
            break
        except FileExistsError:
            # Another writer won the race; try the next free suffix.
            candidate = None
            continue
        except OSError as exc:
            raise OSError(f"无法写入导出文件：{candidate}") from exc
    if candidate is None:  # pragma: no cover - extremely unlikely race
        raise OSError("导出文件写入失败，请稍后重试。")
    return {
        "ok": True,
        "filename": candidate.name,
        "path": str(candidate),
        "directory": str(directory),
    }


# -- drawing primitives ------------------------------------------------------
@dataclass(frozen=True)
class _Fonts:
    brand: Any
    header: Any
    header_meta: Any
    badge: Any
    title: Any
    body: Any
    meta: Any
    empty: Any
    footer: Any


def _build_fonts(
    font_candidates: Sequence[tuple[str, int]] | None = None,
) -> _Fonts:
    def font(size: int, bold: bool = False) -> Any:
        return load_font(size, bold=bold, font_candidates=font_candidates)

    return _Fonts(
        brand=font(20, bold=True),
        header=font(46, bold=True),
        header_meta=font(22),
        badge=font(19, bold=True),
        title=font(29, bold=True),
        body=font(22),
        meta=font(20),
        empty=font(32, bold=True),
        footer=font(18),
    )


PILL_PAD_X = 13
PILL_ICON_SIZE = 15
PILL_ICON_GAP = 6


def _pill_width(text: str, font: Any, *, icon: bool = False) -> int:
    width = _text_width(font, text)
    if icon:
        width += PILL_ICON_SIZE + PILL_ICON_GAP
    return int(math.ceil(width + PILL_PAD_X * 2))


def _draw_lock_glyph(
    draw: ImageDraw.ImageDraw,
    x: float,
    y: float,
    size: float,
    color: tuple[int, int, int],
    hole_color: tuple[int, int, int],
) -> None:
    unit = size
    stroke = max(2, int(round(unit * 0.15)))
    body_top = y + unit * 0.42
    draw.rounded_rectangle(
        (x + unit * 0.10, body_top, x + unit * 0.90, y + unit),
        radius=max(2, int(round(unit * 0.18))),
        fill=color,
    )
    draw.arc(
        (x + unit * 0.24, y, x + unit * 0.76, y + unit * 0.78),
        start=180,
        end=360,
        fill=color,
        width=stroke,
    )
    draw.line(
        [(x + unit * 0.24, y + unit * 0.38), (x + unit * 0.24, y + unit * 0.58)],
        fill=color,
        width=stroke,
    )
    draw.line(
        [(x + unit * 0.76, y + unit * 0.38), (x + unit * 0.76, y + unit * 0.58)],
        fill=color,
        width=stroke,
    )
    draw.ellipse(
        (
            x + unit * 0.43,
            y + unit * 0.58,
            x + unit * 0.57,
            y + unit * 0.72,
        ),
        fill=hole_color,
    )


def _draw_pill(
    draw: ImageDraw.ImageDraw,
    x: float,
    y: float,
    text: str,
    font: Any,
    foreground: tuple[int, int, int],
    background: tuple[int, int, int],
    *,
    icon: str | None = None,
    height: int = BADGE_HEIGHT,
) -> int:
    left = int(round(x))
    top = int(round(y))
    width = _pill_width(text, font, icon=icon is not None)
    draw.rounded_rectangle(
        (left, top, left + width, top + height),
        radius=height // 2,
        fill=background,
    )
    text_x = left + PILL_PAD_X
    if icon == "lock":
        _draw_lock_glyph(
            draw,
            text_x,
            top + (height - PILL_ICON_SIZE) / 2.0,
            PILL_ICON_SIZE,
            foreground,
            background,
        )
        text_x += PILL_ICON_SIZE + PILL_ICON_GAP
    _draw_centered(draw, text_x, top + height / 2.0, text, font, foreground)
    return width


# -- card layout -------------------------------------------------------------
@dataclass(frozen=True)
class _CardLayout:
    assignment: Mapping[str, Any]
    height: int
    subject_name: str
    subject_color: tuple[int, int, int]
    level_name: str | None
    locked: bool
    overdue: bool
    title_lines: tuple[str, ...]
    content_lines: tuple[str, ...]
    content_empty: bool
    due_text: str
    attachment_count: int


def _due_label(assignment: Mapping[str, Any]) -> str:
    raw_date = str(assignment.get("due_date") or "").strip()
    if not raw_date:
        return "未设置截止时间"
    raw_time = str(assignment.get("due_time") or "").strip()
    return f"截止 {raw_date}" + (f" {raw_time}" if raw_time else "")


def _measure_card(
    assignment: Mapping[str, Any], fonts: _Fonts, *, now: datetime
) -> _CardLayout:
    # Public API dictionaries carry display names/colors directly; raw DB rows
    # only have subject/level keys, so fall back to the shared metadata.
    subject_key = assignment.get("subject")
    subject_meta = SUBJECT_BY_KEY.get(subject_key) if isinstance(subject_key, str) else None
    subject_name = (
        _normalize_text(assignment.get("subject_name"))
        or (subject_meta["name"] if subject_meta else "全科")
    )
    raw_color = assignment.get("subject_color")
    if not raw_color and subject_meta:
        raw_color = subject_meta.get("color")
    subject_color = _hex_to_rgb(raw_color, DEFAULT_SUBJECT_COLOR)
    level_name = _normalize_text(assignment.get("level_name")) or None
    if level_name is None and assignment.get("level"):
        level_key = str(assignment.get("level")).strip().upper()
        level_name = next(
            (item["name"] for item in LEVELS if item["key"] == level_key), None
        )
    locked = bool(assignment.get("locked"))
    overdue = is_overdue(assignment, now)

    inner_width = CARD_WIDTH - 2 * CARD_PAD
    title_text = _normalize_text(assignment.get("title")) or "（无标题）"
    title_lines = tuple(
        _wrap_text(title_text, fonts.title, inner_width, TITLE_MAX_LINES)
    ) or ("（无标题）",)

    content_text = _normalize_text(assignment.get("content"))
    content_empty = not content_text
    if content_empty:
        content_lines: tuple[str, ...] = ("（未填写内容）",)
    else:
        wrapped = _wrap_text(content_text, fonts.body, inner_width, CONTENT_MAX_LINES)
        if wrapped:
            content_lines = tuple(wrapped)
        else:
            content_empty = True
            content_lines = ("（未填写内容）",)

    attachments = assignment.get("attachments") or []
    attachment_count = len(attachments) if isinstance(attachments, (list, tuple)) else 0

    height = (
        CARD_PAD
        + BADGE_HEIGHT
        + 16
        + len(title_lines) * TITLE_LINE_HEIGHT
        + 10
        + len(content_lines) * BODY_LINE_HEIGHT
        + 16
        + 1
        + 16
        + META_HEIGHT
        + CARD_PAD
    )
    return _CardLayout(
        assignment=assignment,
        height=height,
        subject_name=subject_name,
        subject_color=subject_color,
        level_name=level_name,
        locked=locked,
        overdue=overdue,
        title_lines=title_lines,
        content_lines=content_lines,
        content_empty=content_empty,
        due_text=_due_label(assignment),
        attachment_count=attachment_count,
    )


def _draw_card(
    draw: ImageDraw.ImageDraw, x: int, y: int, layout: _CardLayout, fonts: _Fonts
) -> None:
    height = layout.height
    draw.rounded_rectangle(
        (x, y + CARD_SHADOW_OFFSET, x + CARD_WIDTH, y + height + CARD_SHADOW_OFFSET),
        radius=CARD_RADIUS,
        fill=CARD_SHADOW,
    )
    draw.rounded_rectangle(
        (x, y, x + CARD_WIDTH, y + height),
        radius=CARD_RADIUS,
        fill=CARD_BG,
        outline=CARD_BORDER,
        width=1,
    )

    left = x + CARD_PAD
    right = x + CARD_WIDTH - CARD_PAD

    # -- badge row: subject / level on the left, status badges on the right --
    badge_y = y + CARD_PAD
    subject_soft = _mix(layout.subject_color, (255, 255, 255), 0.86)
    cursor_x = left
    cursor_x += (
        _draw_pill(
            draw,
            cursor_x,
            badge_y,
            layout.subject_name,
            fonts.badge,
            layout.subject_color,
            subject_soft,
        )
        + 8
    )
    if layout.level_name:
        _draw_pill(
            draw,
            cursor_x,
            badge_y,
            layout.level_name,
            fonts.badge,
            LEVEL_FG,
            NEUTRAL_SOFT,
        )

    right_cursor = right
    if layout.locked:
        badge_w = _pill_width("已锁定", fonts.badge, icon=True)
        _draw_pill(
            draw,
            right_cursor - badge_w,
            badge_y,
            "已锁定",
            fonts.badge,
            GREEN,
            GREEN_SOFT,
            icon="lock",
        )
        right_cursor -= badge_w + 8
    if layout.overdue:
        badge_w = _pill_width("已截止", fonts.badge)
        _draw_pill(
            draw,
            right_cursor - badge_w,
            badge_y,
            "已截止",
            fonts.badge,
            DANGER,
            DANGER_SOFT,
        )

    cursor_y = badge_y + BADGE_HEIGHT + 16
    for line in layout.title_lines:
        _draw_line(draw, left, cursor_y, line, fonts.title, INK)
        cursor_y += TITLE_LINE_HEIGHT
    cursor_y += 10
    content_color = FAINT if layout.content_empty else INK_SOFT
    for line in layout.content_lines:
        _draw_line(draw, left, cursor_y, line, fonts.body, content_color)
        cursor_y += BODY_LINE_HEIGHT
    cursor_y += 16
    draw.line([(left, cursor_y), (right, cursor_y)], fill=DIVIDER, width=1)
    cursor_y += 16

    center_y = cursor_y + META_HEIGHT / 2.0
    due_color = DANGER if layout.overdue else INK_SOFT
    _draw_centered(draw, left, center_y, layout.due_text, fonts.meta, due_color)
    attachment_text = f"附件 {layout.attachment_count}"
    attachment_width = _text_width(fonts.meta, attachment_text)
    _draw_centered(
        draw, right - attachment_width, center_y, attachment_text, fonts.meta, MUTED
    )


# -- header / empty state / footer ------------------------------------------
def _draw_header(
    draw: ImageDraw.ImageDraw,
    *,
    class_name: str,
    scope: str,
    display_now: datetime,
    items: Sequence[Mapping[str, Any]],
    fonts: _Fonts,
) -> int:
    y = MARGIN_TOP
    draw.ellipse(
        (MARGIN_X, y + 6, MARGIN_X + 12, y + 18), fill=ACCENT
    )
    _draw_line(draw, MARGIN_X + 22, y + 2, f"{APP_NAME} · 作业总览", fonts.brand, ACCENT)
    y += 34

    title_text = f"{class_name} 作业总览" if class_name else "班级作业总览"
    title_lines = _wrap_text(
        title_text, fonts.header, CANVAS_WIDTH - 2 * MARGIN_X, 2
    ) or ["班级作业总览"]
    for line in title_lines:
        _draw_line(draw, MARGIN_X, y, line, fonts.header, INK)
        y += HEADER_LINE_HEIGHT
    y += 4

    date_text = (
        f"{display_now.year}年{display_now.month}月{display_now.day}日 "
        f"{WEEKDAY_NAMES[display_now.weekday()]}"
    )
    scope_text = "历史作业（已截止）" if scope == "history" else "全部作业"
    meta_text = f"{date_text} · {scope_text} · 生成于 {display_now:%H:%M}"
    _draw_line(draw, MARGIN_X, y, meta_text, fonts.header_meta, INK_SOFT)
    y += 36

    total = len(items)
    overdue = sum(1 for item in items if is_overdue(item, display_now))
    locked = sum(1 for item in items if bool(item.get("locked")))
    active = total - overdue
    chips: list[tuple[str, tuple[int, int, int], tuple[int, int, int]]] = [
        (f"共 {total} 项", ACCENT, ACCENT_SOFT),
        (
            f"未截止 {active} 项",
            GREEN if active else MUTED,
            GREEN_SOFT if active else NEUTRAL_SOFT,
        ),
        (
            f"已截止 {overdue} 项",
            DANGER if overdue else MUTED,
            DANGER_SOFT if overdue else NEUTRAL_SOFT,
        ),
        (
            f"已锁定 {locked} 项",
            GREEN if locked else MUTED,
            GREEN_SOFT if locked else NEUTRAL_SOFT,
        ),
    ]
    chip_x = MARGIN_X
    for text, foreground, background in chips:
        chip_x += (
            _draw_pill(
                draw,
                chip_x,
                y,
                text,
                fonts.badge,
                foreground,
                background,
                height=CHIP_HEIGHT,
            )
            + 10
        )
    y += CHIP_HEIGHT + 14
    draw.line(
        [(MARGIN_X, y), (CANVAS_WIDTH - MARGIN_X, y)], fill=DIVIDER, width=2
    )
    return y + 28


def _draw_empty_state(
    draw: ImageDraw.ImageDraw,
    x: int,
    y: int,
    width: int,
    *,
    scope: str,
    fonts: _Fonts,
) -> int:
    height = EMPTY_CARD_HEIGHT
    draw.rounded_rectangle(
        (x, y + CARD_SHADOW_OFFSET, x + width, y + height + CARD_SHADOW_OFFSET),
        radius=CARD_RADIUS,
        fill=CARD_SHADOW,
    )
    draw.rounded_rectangle(
        (x, y, x + width, y + height),
        radius=CARD_RADIUS,
        fill=CARD_BG,
        outline=CARD_BORDER,
        width=1,
    )
    if scope == "history":
        title = "暂无历史作业"
        subtitle = "目前没有已截止的作业；已截止的作业会按截止时间显示在这里。"
    else:
        title = "暂无作业"
        subtitle = "还没有发布任何作业；发布后即可导出作业总览图片。"
    center_x = x + width / 2.0
    title_w = _text_width(fonts.empty, title)
    _draw_centered(draw, center_x - title_w / 2.0, y + height / 2.0 - 20, title, fonts.empty, INK)
    subtitle_w = _text_width(fonts.header_meta, subtitle)
    _draw_centered(
        draw,
        center_x - subtitle_w / 2.0,
        y + height / 2.0 + 28,
        subtitle,
        fonts.header_meta,
        MUTED,
    )
    return height


def _draw_footer(
    draw: ImageDraw.ImageDraw,
    *,
    footer_divider_y: int,
    footer_text_y: int,
    display_now: datetime,
    item_count: int,
    fonts: _Fonts,
) -> None:
    draw.line(
        [(MARGIN_X, footer_divider_y), (CANVAS_WIDTH - MARGIN_X, footer_divider_y)],
        fill=DIVIDER,
        width=1,
    )
    left_text = f"{APP_NAME} v{VERSION} · 作业总览"
    _draw_line(draw, MARGIN_X, footer_text_y, left_text, fonts.footer, MUTED)
    right_text = f"{display_now:%Y-%m-%d %H:%M} · 共 {item_count} 项"
    right_w = _text_width(fonts.footer, right_text)
    _draw_line(
        draw,
        CANVAS_WIDTH - MARGIN_X - right_w,
        footer_text_y,
        right_text,
        fonts.footer,
        MUTED,
    )


# -- public entry point ------------------------------------------------------
def render_overview_png(
    assignments: Sequence[Mapping[str, Any]],
    *,
    class_name: str = "",
    scope: str = "all",
    now: datetime | None = None,
    font_candidates: Sequence[tuple[str, int]] | None = None,
) -> bytes:
    """Render the homework overview as PNG bytes.

    ``assignments`` uses the public API shape (``title``, ``content``,
    ``subject_name``, ``subject_color``, ``level_name``, ``due_date``,
    ``due_time``, ``locked``, ``attachments`` ...).  ``scope`` is ``all`` or
    ``history``.  ``font_candidates`` is mainly for tests; by default local
    system CJK fonts are discovered automatically.
    """
    scope = normalize_scope(scope)
    display_now = _local_naive(now)
    class_name = _normalize_text(class_name)
    fonts = _build_fonts(font_candidates)
    ordered = order_assignments(assignments, scope=scope, now=display_now)

    # Measure first so the canvas can be sized to fit every card.
    scratch = Image.new("RGB", (CANVAS_WIDTH, 600))
    scratch_draw = ImageDraw.Draw(scratch)
    header_bottom = _draw_header(
        scratch_draw,
        class_name=class_name,
        scope=scope,
        display_now=display_now,
        items=ordered,
        fonts=fonts,
    )
    content_top = header_bottom

    layouts: list[_CardLayout] = []
    column_heights = [0] * COLUMNS
    columns: list[list[tuple[int, _CardLayout]]] = [[] for _ in range(COLUMNS)]
    if ordered:
        layouts = [
            _measure_card(item, fonts, now=display_now) for item in ordered
        ]
        for layout in layouts:
            column = min(range(COLUMNS), key=lambda index: column_heights[index])
            columns[column].append((column_heights[column], layout))
            column_heights[column] += layout.height + CARD_GAP
        content_height = max(column_heights) - CARD_GAP
    else:
        content_height = EMPTY_CARD_HEIGHT

    content_end = content_top + content_height
    footer_text_y = content_end + 44
    canvas_height = footer_text_y + 24 + MARGIN_BOTTOM
    if canvas_height < MIN_CANVAS_HEIGHT:
        canvas_height = MIN_CANVAS_HEIGHT
        footer_text_y = canvas_height - MARGIN_BOTTOM - 20
    footer_divider_y = footer_text_y - 22

    # Warm paper gradient background.
    gradient = Image.new("RGB", (1, canvas_height))
    gradient_pixels = gradient.load()
    for row in range(canvas_height):
        ratio = row / max(1, canvas_height - 1)
        gradient_pixels[0, row] = _mix(PAPER_TOP, PAPER_BOTTOM, ratio)
    image = gradient.resize((CANVAS_WIDTH, canvas_height))
    draw = ImageDraw.Draw(image)

    # Decorative header bar: deep green with a gold accent segment.
    draw.rectangle((0, 0, CANVAS_WIDTH, 8), fill=GREEN)
    draw.rectangle((0, 0, int(CANVAS_WIDTH * 0.32), 8), fill=ACCENT)

    header_bottom = _draw_header(
        draw,
        class_name=class_name,
        scope=scope,
        display_now=display_now,
        items=ordered,
        fonts=fonts,
    )
    content_top = header_bottom

    if ordered:
        for column_index, entries in enumerate(columns):
            x = MARGIN_X + column_index * (CARD_WIDTH + COLUMN_GAP)
            for offset, layout in entries:
                _draw_card(draw, x, content_top + offset, layout, fonts)
    else:
        _draw_empty_state(
            draw,
            MARGIN_X,
            content_top,
            CANVAS_WIDTH - 2 * MARGIN_X,
            scope=scope,
            fonts=fonts,
        )

    _draw_footer(
        draw,
        footer_divider_y=footer_divider_y,
        footer_text_y=footer_text_y,
        display_now=display_now,
        item_count=len(ordered),
        fonts=fonts,
    )

    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=False)
    return buffer.getvalue()
