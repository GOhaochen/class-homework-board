# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 BD1BWG
"""Render a printable PNG of the homework board with Pillow.

The exporter is deliberately independent of Flask: callers pass the same
public assignment dictionaries that ``/api/board`` returns, plus the class name,
the export scope and the current time.  It only uses local system fonts and
never touches the network or external resources.

The visual language follows the v1.6 board/H5 theme: a deep-green header band
(the page's single strong anchor) on a neutral light gray-green canvas, white
cards with a hairline border and a soft shadow, and brand-green accents.  There
is no warm paper gradient, tape, glow or decorative striping.

Two layouts are available:

* ``scope="all"`` — a two-column card overview containing **only active
  (not yet overdue) assignments**, soonest deadline first with undated items
  last.  Overdue items are never drawn here.  Cards keep the deadline text and
  only show an attachment count when there is at least one attachment.
* ``scope="history"`` — a vertical **timeline** containing only overdue
  assignments, most recently due first and grouped by deadline date.  The
  deadline date/weekday/time sits in the left column next to a neutral rail
  with brand-green nodes; each node points at a white card with subject/level
  tags, title and content.  History cards carry no per-row "overdue" tag and do
  not repeat the deadline already shown in the date column; they only add a
  meta row (with the attachment count) when attachments exist.  The header
  count chip and subtitle already state the scope and ordering.

Header/footer information is deliberately non-repetitive: the header band has
the brand, title, spaced metadata spans (date, ordering, generated time) and a
single state count chip ("未截止 N 项" / "已截止 N 项"); the footer holds the
version, export kind and generated timestamp as spaced columns.

Exports never draw lock icons, "locked" badges or locked counts; the
``locked`` property of an assignment is intentionally ignored.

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
MARGIN_BOTTOM = 48
COLUMN_GAP = 36
CARD_GAP = 26
COLUMNS = 2
CARD_WIDTH = (CANVAS_WIDTH - 2 * MARGIN_X - COLUMN_GAP * (COLUMNS - 1)) // COLUMNS
CARD_RADIUS = 10
CARD_PAD = 24
CARD_SHADOW_OFFSET = 4
CARD_SHADOW_OUTSET = 2
BADGE_HEIGHT = 32
TITLE_LINE_HEIGHT = 44
BODY_LINE_HEIGHT = 40
META_HEIGHT = 30
TITLE_MAX_LINES = 2
CONTENT_MAX_LINES = 3
HEADER_LINE_HEIGHT = 62
CHIP_HEIGHT = 34
EMPTY_CARD_HEIGHT = 280
EMPTY_ICON_SIZE = 72
MIN_CANVAS_HEIGHT = 760

# -- header band geometry ----------------------------------------------------
# The header is a full-width deep-green band (the page's only strong anchor)
# followed by the neutral canvas; all values are shared by measuring and drawing.
HEADER_PAD_TOP = 40
HEADER_BRAND_HEIGHT = 28
HEADER_BRAND_GAP = 6
HEADER_TITLE_GAP = 8
HEADER_SUBTITLE_HEIGHT = 30
HEADER_SUBTITLE_GAP = 14
HEADER_PAD_BOTTOM = 28
HEADER_CONTENT_GAP = 36
SUBTITLE_GAP = 26
FOOTER_GAP = 16

# -- history timeline geometry ----------------------------------------------
# The timeline is a single full-width column: a right-aligned date/weekday/
# time column on the left, a vertical rail with nodes, then a wide card.
TIMELINE_DATE_COL_WIDTH = 220
TIMELINE_RAIL_COL_WIDTH = 64
TIMELINE_CARD_X = MARGIN_X + TIMELINE_DATE_COL_WIDTH + TIMELINE_RAIL_COL_WIDTH
TIMELINE_CARD_WIDTH = CANVAS_WIDTH - MARGIN_X - TIMELINE_CARD_X
TIMELINE_CARD_PAD = 26
TIMELINE_CARD_RADIUS = 10
TIMELINE_CARD_SHADOW_OFFSET = 4
TIMELINE_CARD_GAP = 18
TIMELINE_GROUP_GAP = 36
TIMELINE_RAIL_X = MARGIN_X + TIMELINE_DATE_COL_WIDTH + TIMELINE_RAIL_COL_WIDTH // 2
TIMELINE_LABEL_RIGHT_X = MARGIN_X + TIMELINE_DATE_COL_WIDTH - 24
#: Node centre is aligned with the badge row of its card.
TIMELINE_NODE_OFFSET_Y = TIMELINE_CARD_PAD + BADGE_HEIGHT // 2
TIMELINE_NODE_RADIUS = 11
TIMELINE_NODE_SMALL_RADIUS = 6
TIMELINE_RAIL_WIDTH = 4
TIMELINE_CONNECTOR_WIDTH = 2

# -- palette (v1.6.0 tokens: deep-green board + white paper) -----------------
# Values mirror the CSS custom properties in ``static/css/base.css`` so the
# exported PNG and the live board/H5 read as one product.
PAPER = (241, 244, 241)          # --paper #F1F4F1: neutral light gray-green
SURFACE = (255, 255, 255)        # --surface #FFFFFF: cards, node cores
SURFACE_SOFT = (246, 248, 246)   # --surface-soft #F6F8F6: neutral level tags
INK = (20, 35, 31)               # --ink #14231F: titles, dates
INK_SOFT = (51, 68, 63)          # --ink-soft #33443F: body, deadline text
MUTED = (94, 111, 105)           # --muted #5E6F69: footer, attachments
FAINT = (135, 149, 143)          # --faint #87958F: reserved (text uses MUTED)
LINE = (220, 228, 223)           # --line #DCE4DF: card borders, divider
LINE_STRONG = (196, 209, 203)    # --line-strong #C4D1CB: neutral timeline rail
BRAND = (27, 77, 63)             # --brand #1B4D3F: accents, nodes, chips
BRAND_SOFT = (228, 239, 234)     # --brand-soft #E4EFEA: positive chip fill
TOPBAR_BG = (22, 63, 53)         # --topbar-bg #163F35: deep-green header band
TOPBAR_INK = (246, 248, 246)     # --topbar-ink #F6F8F6: text on the band
DANGER = (163, 60, 50)           # --danger #A33C32: overdue count chip only
DANGER_SOFT = (248, 231, 228)    # --danger-soft #F8E7E4

# Derived tones (opaque RGB; the PNG canvas has no alpha channel).
TOPBAR_MUTED = (188, 200, 196)   # rgba(246,248,246,.74) over TOPBAR_BG
TOPBAR_CHIP_BG = (49, 85, 76)    # translucent light pill fill on the band
DIVIDER = (236, 240, 237)        # hairline inside white cards
CARD_SHADOW = (218, 223, 220)    # soft neutral shadow on PAPER
TIMELINE_RAIL = LINE_STRONG      # history rail stays neutral; nodes carry brand
TIMELINE_NODE_SMALL = BRAND
DEFAULT_SUBJECT_COLOR = BRAND    # "全科" fallback tag uses the brand green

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


def _relative_luminance(color: tuple[int, int, int]) -> float:
    """WCAG 2.x relative luminance for an sRGB triple."""

    def channel(value: int) -> float:
        ratio = value / 255.0
        return ratio / 12.92 if ratio <= 0.04045 else ((ratio + 0.055) / 1.055) ** 2.4

    red, green, blue = color
    return (
        0.2126 * channel(red) + 0.7152 * channel(green) + 0.0722 * channel(blue)
    )


def contrast_ratio(
    first: tuple[int, int, int], second: tuple[int, int, int]
) -> float:
    """WCAG contrast ratio between two opaque sRGB colours."""
    lighter = max(_relative_luminance(first), _relative_luminance(second))
    darker = min(_relative_luminance(first), _relative_luminance(second))
    return (lighter + 0.05) / (darker + 0.05)


def readable_subject_ink(
    color: tuple[int, int, int],
    background: tuple[int, int, int],
    *,
    minimum: float = 4.5,
) -> tuple[int, int, int]:
    """Darken a subject accent until it reads on its soft tag background.

    Mirrors the H5/board tag treatment: the category hue stays recognisable
    while small bold tag text still reaches the 4.5:1 body-text threshold.
    """
    candidate = color
    for step in range(13):
        factor = 1.0 - step * 0.025
        candidate = tuple(int(round(channel * factor)) for channel in color)
        if contrast_ratio(candidate, background) >= minimum:  # type: ignore[arg-type]
            break
    return candidate  # type: ignore[return-value]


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


def _draw_spans(
    draw: ImageDraw.ImageDraw,
    x: float,
    y_top: float,
    parts: Sequence[str],
    font: Any,
    fill: tuple[int, int, int],
    *,
    gap: float,
) -> float:
    """Draw *parts* left-to-right separated by whitespace instead of "·"."""
    cursor = x
    for index, part in enumerate(parts):
        if not part:
            continue
        if index:
            cursor += gap
        _draw_line(draw, cursor, y_top, part, font, fill)
        cursor += _text_width(font, part)
    return cursor


_OPENING_PUNCTUATION = frozenset("（【《「『〈“‘([{")
_CLOSING_PUNCTUATION = frozenset("。，、；：？！）】》」』〉”’…·.,;:!?%)]}")
_WORD_RUN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/%+#@&\-]*")


def _text_em(font: Any) -> float:
    """Approximate one CJK em for *font* (used for hanging punctuation)."""
    return max(8.0, _text_width(font, "汉"))


def _tokenize_for_wrap(text: str) -> list[str]:
    """Split text into CJK characters, atomic Latin/number runs, spaces, punctuation."""
    tokens: list[str] = []
    index = 0
    while index < len(text):
        char = text[index]
        if char.isspace():
            tokens.append(" ")
            index += 1
            continue
        match = (
            _WORD_RUN_RE.match(text, index)
            if char.isascii() and char.isalnum()
            else None
        )
        if match is not None:
            tokens.append(match.group(0))
            index = match.end()
            continue
        tokens.append(char)
        index += 1
    return tokens


def _split_wide_token(token: str, font: Any, max_width: float) -> list[str]:
    """Break an unbreakable run (e.g. a long URL) into width-safe pieces."""
    if _text_width(font, token) <= max_width:
        return [token]
    pieces: list[str] = []
    current = ""
    for char in token:
        if current and _text_width(font, current + char) > max_width:
            pieces.append(current)
            current = char
        else:
            current += char
    if current:
        pieces.append(current)
    return pieces


def _wrap_text(text: str, font: Any, max_width: float, max_lines: int) -> list[str]:
    """Wrap mixed CJK/Latin text by width, appending an ellipsis if truncated.

    Latin words and numbers stay together, closing punctuation never starts a
    line (it may hang up to 0.8em into the card padding), opening punctuation
    never ends a line, and truncated text ends with an ellipsis.
    """
    text = _normalize_text(text)
    if not text or max_lines <= 0 or max_width <= 0:
        return []
    hang_allowance = _text_em(font) * 0.8
    raw_tokens = _tokenize_for_wrap(text)
    tokens: list[str] = []
    for token in raw_tokens:
        if token == " ":
            tokens.append(token)
        else:
            tokens.extend(_split_wide_token(token, font, max_width))

    lines: list[list[str]] = []
    line: list[str] = []

    def commit() -> None:
        nonlocal line
        while line and line[-1] == " ":
            line.pop()
        if line:
            lines.append(line)
        line = []

    for token in tokens:
        if token == " ":
            if line and line[-1] != " ":
                line.append(" ")
            continue
        line_text = "".join(line)
        if not line:
            line = [token]
            continue
        if _text_width(font, line_text + token) <= max_width:
            line.append(token)
            continue
        if (
            token in _CLOSING_PUNCTUATION
            and _text_width(font, line_text + token) <= max_width + hang_allowance
        ):
            line.append(token)
            continue
        # Move the previous unit down instead of stranding punctuation or
        # leaving an opening bracket at the end of a line.
        carry: list[str] = []
        while line and line[-1] == " ":
            line.pop()
        if token in _CLOSING_PUNCTUATION and len(line) > 1:
            carry = [line.pop()]
            while line and (line[-1] in _OPENING_PUNCTUATION or line[-1] == " "):
                popped = line.pop()
                if popped != " ":
                    carry.insert(0, popped)
        elif line and line[-1] in _OPENING_PUNCTUATION:
            carry = [line.pop()]
        commit()
        line = carry + [token]

    commit()
    result = ["".join(parts).strip() for parts in lines]
    result = [line for line in result if line]
    if len(result) <= max_lines:
        return result
    kept = result[:max_lines]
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
    """Select and order assignments for export.

    * ``all`` (overview): **only active** assignments (not yet overdue),
      soonest deadline first and undated items last.  Overdue assignments are
      excluded so the exported overview never shows expired homework.
    * ``history`` (timeline): **only overdue** assignments, most recently due
      first (reverse deadline order).

    Assignments without a valid ``due_date`` are never considered overdue, so
    they only appear in ``all`` (at the end).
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
    return active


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
    timeline_date: Any
    timeline_meta: Any
    timeline_time: Any
    timeline_count: Any


def _build_fonts(
    font_candidates: Sequence[tuple[str, int]] | None = None,
) -> _Fonts:
    def font(size: int, bold: bool = False) -> Any:
        return load_font(size, bold=bold, font_candidates=font_candidates)

    return _Fonts(
        brand=font(20, bold=True),
        header=font(48, bold=True),
        header_meta=font(22),
        badge=font(20, bold=True),
        title=font(32, bold=True),
        body=font(26),
        meta=font(22),
        empty=font(36, bold=True),
        footer=font(20),
        timeline_date=font(32, bold=True),
        timeline_meta=font(22),
        timeline_time=font(26, bold=True),
        timeline_count=font(20),
    )


PILL_PAD_X = 14


def _pill_width(text: str, font: Any) -> int:
    return int(math.ceil(_text_width(font, text) + PILL_PAD_X * 2))


def _draw_right_aligned(
    draw: ImageDraw.ImageDraw,
    right_x: float,
    y_top: float,
    text: str,
    font: Any,
    fill: tuple[int, int, int],
) -> None:
    """Draw *text* with its right edge exactly at *right_x*."""
    if not text:
        return
    bbox = _font_bbox(font, text)
    draw.text(
        (right_x - bbox[2], y_top - bbox[1]),
        text,
        font=font,
        fill=fill,
    )


def _truncate_text(text: str, font: Any, max_width: float) -> str:
    """Fit *text* into *max_width*, appending an ellipsis when needed."""
    text = _normalize_text(text)
    if not text or max_width <= 0:
        return ""
    if _text_width(font, text) <= max_width:
        return text
    ellipsis = "…"
    trimmed = text
    while trimmed and _text_width(font, trimmed + ellipsis) > max_width:
        trimmed = trimmed[:-1]
    return (trimmed.rstrip() + ellipsis) if trimmed else ellipsis


def _draw_pill(
    draw: ImageDraw.ImageDraw,
    x: float,
    y: float,
    text: str,
    font: Any,
    foreground: tuple[int, int, int],
    background: tuple[int, int, int],
    *,
    height: int = BADGE_HEIGHT,
) -> int:
    left = int(round(x))
    top = int(round(y))
    width = _pill_width(text, font)
    draw.rounded_rectangle(
        (left, top, left + width, top + height),
        radius=height // 2,
        fill=background,
    )
    _draw_centered(draw, left + PILL_PAD_X, top + height / 2.0, text, font, foreground)
    return width


# -- card content / layout ---------------------------------------------------
@dataclass(frozen=True)
class _CardContent:
    subject_name: str
    subject_color: tuple[int, int, int]
    subject_soft: tuple[int, int, int]
    level_name: str | None
    title_lines: tuple[str, ...]
    content_lines: tuple[str, ...]
    content_empty: bool
    attachment_count: int


@dataclass(frozen=True)
class _CardLayout:
    assignment: Mapping[str, Any]
    height: int
    content: _CardContent
    due_text: str


def _due_label(assignment: Mapping[str, Any]) -> str:
    raw_date = str(assignment.get("due_date") or "").strip()
    if not raw_date:
        return "未设置截止时间"
    raw_time = str(assignment.get("due_time") or "").strip()
    return f"截止 {raw_date}" + (f" {raw_time}" if raw_time else "")


def _attachment_text(count: int) -> str:
    """Attachment label; zero attachments draw nothing (no "附件 0" noise)."""
    return f"附件 {count}" if count > 0 else ""


def _card_content(
    assignment: Mapping[str, Any],
    fonts: _Fonts,
    *,
    inner_width: int,
) -> _CardContent:
    """Wrap subject/level/title/content/attachments for any card width."""
    # Public API dictionaries carry display names/colors directly; raw DB rows
    # only have subject/level keys, so fall back to the shared metadata.
    subject_key = assignment.get("subject")
    subject_meta = SUBJECT_BY_KEY.get(subject_key) if isinstance(subject_key, str) else None
    subject_name = (
        _normalize_text(assignment.get("subject_name"))
        or (subject_meta["name"] if subject_meta else "全科")
    )
    if subject_name == "全科":
        # "全科" is the neutral all-subjects fallback, not a subject category:
        # keep it on the brand green even if a legacy payload still sends the
        # old gold fallback colour.
        subject_color = DEFAULT_SUBJECT_COLOR
        subject_soft = BRAND_SOFT
    else:
        raw_color = assignment.get("subject_color")
        if not raw_color and subject_meta:
            raw_color = subject_meta.get("color")
        subject_color = _hex_to_rgb(raw_color, DEFAULT_SUBJECT_COLOR)
        soft_fallback = _mix(subject_color, SURFACE, 0.86)
        if subject_meta and subject_meta.get("soft"):
            soft_fallback = _hex_to_rgb(subject_meta.get("soft"), soft_fallback)
        subject_soft = _hex_to_rgb(assignment.get("subject_soft"), soft_fallback)
    level_name = _normalize_text(assignment.get("level_name")) or None
    if level_name is None and assignment.get("level"):
        level_key = str(assignment.get("level")).strip().upper()
        level_name = next(
            (item["name"] for item in LEVELS if item["key"] == level_key), None
        )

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

    return _CardContent(
        subject_name=subject_name,
        subject_color=subject_color,
        subject_soft=subject_soft,
        level_name=level_name,
        title_lines=title_lines,
        content_lines=content_lines,
        content_empty=content_empty,
        attachment_count=attachment_count,
    )


def _card_height(content: _CardContent, *, pad: int, show_meta: bool = True) -> int:
    height = (
        pad
        + BADGE_HEIGHT
        + 16
        + len(content.title_lines) * TITLE_LINE_HEIGHT
        + 10
        + len(content.content_lines) * BODY_LINE_HEIGHT
    )
    if show_meta:
        height += 16 + 1 + 16 + META_HEIGHT
    return height + pad


def _measure_card(assignment: Mapping[str, Any], fonts: _Fonts) -> _CardLayout:
    content = _card_content(
        assignment, fonts, inner_width=CARD_WIDTH - 2 * CARD_PAD
    )
    return _CardLayout(
        assignment=assignment,
        height=_card_height(content, pad=CARD_PAD, show_meta=True),
        content=content,
        due_text=_due_label(assignment),
    )


def _draw_badge_row(
    draw: ImageDraw.ImageDraw,
    *,
    left: int,
    badge_y: int,
    content: _CardContent,
    fonts: _Fonts,
) -> None:
    """Draw the real subject/level tags; never lock or per-row overdue tags."""
    subject_ink = readable_subject_ink(content.subject_color, content.subject_soft)
    cursor_x = left
    cursor_x += (
        _draw_pill(
            draw,
            cursor_x,
            badge_y,
            content.subject_name,
            fonts.badge,
            subject_ink,
            content.subject_soft,
        )
        + 8
    )
    if content.level_name:
        _draw_pill(
            draw,
            cursor_x,
            badge_y,
            content.level_name,
            fonts.badge,
            INK_SOFT,
            SURFACE_SOFT,
        )


def _draw_card_surface(
    draw: ImageDraw.ImageDraw,
    x: int,
    y: int,
    width: int,
    height: int,
    *,
    radius: int,
    shadow_offset: int,
) -> None:
    """Paint a white card with a hairline border and a soft neutral shadow."""
    draw.rounded_rectangle(
        (
            x - CARD_SHADOW_OUTSET,
            y + shadow_offset,
            x + width + CARD_SHADOW_OUTSET,
            y + height + shadow_offset,
        ),
        radius=radius + CARD_SHADOW_OUTSET,
        fill=CARD_SHADOW,
    )
    draw.rounded_rectangle(
        (x, y, x + width, y + height),
        radius=radius,
        fill=SURFACE,
        outline=LINE,
        width=1,
    )


def _draw_card(
    draw: ImageDraw.ImageDraw, x: int, y: int, layout: _CardLayout, fonts: _Fonts
) -> None:
    height = layout.height
    width = CARD_WIDTH
    _draw_card_surface(
        draw,
        x,
        y,
        width,
        height,
        radius=CARD_RADIUS,
        shadow_offset=CARD_SHADOW_OFFSET,
    )

    left = x + CARD_PAD
    right = x + width - CARD_PAD
    content = layout.content

    # -- badge row: subject / level only; exports never show lock/overdue tags --
    badge_y = y + CARD_PAD
    _draw_badge_row(
        draw,
        left=left,
        badge_y=badge_y,
        content=content,
        fonts=fonts,
    )

    cursor_y = badge_y + BADGE_HEIGHT + 16
    for line in content.title_lines:
        _draw_line(draw, left, cursor_y, line, fonts.title, INK)
        cursor_y += TITLE_LINE_HEIGHT
    cursor_y += 10
    content_color = MUTED if content.content_empty else INK_SOFT
    for line in content.content_lines:
        _draw_line(draw, left, cursor_y, line, fonts.body, content_color)
        cursor_y += BODY_LINE_HEIGHT
    cursor_y += 16
    draw.line([(left, cursor_y), (right, cursor_y)], fill=DIVIDER, width=1)
    cursor_y += 16

    center_y = cursor_y + META_HEIGHT / 2.0
    _draw_centered(draw, left, center_y, layout.due_text, fonts.meta, INK_SOFT)
    attachment_text = _attachment_text(content.attachment_count)
    if attachment_text:
        attachment_width = _text_width(fonts.meta, attachment_text)
        _draw_centered(
            draw, right - attachment_width, center_y, attachment_text, fonts.meta, MUTED
        )


# -- history timeline --------------------------------------------------------
@dataclass(frozen=True)
class _TimelineEntry:
    assignment: Mapping[str, Any]
    top: int
    height: int
    content: _CardContent
    due_text: str
    date_iso: str
    date_label: str
    weekday_label: str
    year_label: str
    time_label: str
    group_first: bool
    group_size: int


@dataclass(frozen=True)
class _TimelineLayout:
    entries: tuple[_TimelineEntry, ...] = ()
    height: int = 0


def _parse_due_day(raw: Any) -> date | None:
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _timeline_date_parts(
    assignment: Mapping[str, Any],
) -> tuple[str, str, str, str, str]:
    """Return ``(date_iso, date_label, weekday, year_label, time_label)``."""
    raw_date = str(assignment.get("due_date") or "").strip()
    raw_time = str(assignment.get("due_time") or "").strip()
    day = _parse_due_day(raw_date)
    if day is not None:
        date_label = f"{day.month}月{day.day}日"
        weekday_label = WEEKDAY_NAMES[day.weekday()]
        year_label = f"{day.year}年"
    else:
        date_label = raw_date or "未设置日期"
        weekday_label = ""
        year_label = ""
    return raw_date, date_label, weekday_label, year_label, raw_time or "全天"


def _measure_timeline(
    assignments: Sequence[Mapping[str, Any]], fonts: _Fonts
) -> _TimelineLayout:
    """Measure timeline cards and group them by deadline date.

    ``assignments`` is already ordered (history: most recently due first), so
    consecutive items sharing a ``due_date`` form one date group.
    """
    groups: list[tuple[str, list[Mapping[str, Any]]]] = []
    for item in assignments:
        key = str(item.get("due_date") or "").strip()
        if groups and groups[-1][0] == key:
            groups[-1][1].append(item)
        else:
            groups.append((key, [item]))

    entries: list[_TimelineEntry] = []
    cursor = 0
    inner_width = TIMELINE_CARD_WIDTH - 2 * TIMELINE_CARD_PAD
    for group_index, (_date_key, items) in enumerate(groups):
        if group_index > 0:
            cursor += TIMELINE_GROUP_GAP
        for item_index, item in enumerate(items):
            if item_index > 0:
                cursor += TIMELINE_CARD_GAP
            content = _card_content(item, fonts, inner_width=inner_width)
            # History cards never repeat the deadline (the left date/time
            # column owns it), so the meta row exists only for attachments.
            height = _card_height(
                content,
                pad=TIMELINE_CARD_PAD,
                show_meta=content.attachment_count > 0,
            )
            (
                date_iso,
                date_label,
                weekday_label,
                year_label,
                time_label,
            ) = _timeline_date_parts(item)
            entries.append(
                _TimelineEntry(
                    assignment=item,
                    top=cursor,
                    height=height,
                    content=content,
                    due_text=_due_label(item),
                    date_iso=date_iso,
                    date_label=date_label,
                    weekday_label=weekday_label,
                    year_label=year_label,
                    time_label=time_label,
                    group_first=item_index == 0,
                    group_size=len(items),
                )
            )
            cursor += height
    return _TimelineLayout(entries=tuple(entries), height=cursor)


def _draw_timeline_card(
    draw: ImageDraw.ImageDraw, x: int, y: int, entry: _TimelineEntry, fonts: _Fonts
) -> None:
    height = entry.height
    width = TIMELINE_CARD_WIDTH
    pad = TIMELINE_CARD_PAD
    content = entry.content
    _draw_card_surface(
        draw,
        x,
        y,
        width,
        height,
        radius=TIMELINE_CARD_RADIUS,
        shadow_offset=TIMELINE_CARD_SHADOW_OFFSET,
    )
    left = x + pad
    right = x + width - pad
    badge_y = y + pad
    _draw_badge_row(
        draw,
        left=left,
        badge_y=badge_y,
        content=content,
        fonts=fonts,
    )

    cursor_y = badge_y + BADGE_HEIGHT + 16
    for line in content.title_lines:
        _draw_line(draw, left, cursor_y, line, fonts.title, INK)
        cursor_y += TITLE_LINE_HEIGHT
    cursor_y += 10
    content_color = MUTED if content.content_empty else INK_SOFT
    for line in content.content_lines:
        _draw_line(draw, left, cursor_y, line, fonts.body, content_color)
        cursor_y += BODY_LINE_HEIGHT
    # The left date/time column already carries the deadline, so the card does
    # not repeat "截止 YYYY-MM-DD HH:MM".  It only shows a meta row when there
    # is real attachment information to add.
    attachment_text = _attachment_text(content.attachment_count)
    if attachment_text:
        cursor_y += 16
        draw.line([(left, cursor_y), (right, cursor_y)], fill=DIVIDER, width=1)
        cursor_y += 16
        center_y = cursor_y + META_HEIGHT / 2.0
        attachment_width = _text_width(fonts.meta, attachment_text)
        _draw_centered(
            draw, right - attachment_width, center_y, attachment_text, fonts.meta, MUTED
        )


def _draw_timeline(
    draw: ImageDraw.ImageDraw,
    content_top: int,
    timeline: _TimelineLayout,
    fonts: _Fonts,
) -> None:
    """Draw the rail, nodes, date column and cards for history exports."""
    entries = timeline.entries
    if not entries:
        return
    rail_x = TIMELINE_RAIL_X
    label_width = TIMELINE_LABEL_RIGHT_X - MARGIN_X
    first_node_y = content_top + entries[0].top + TIMELINE_NODE_OFFSET_Y
    last_node_y = content_top + entries[-1].top + TIMELINE_NODE_OFFSET_Y
    draw.line(
        [(rail_x, first_node_y), (rail_x, last_node_y)],
        fill=TIMELINE_RAIL,
        width=TIMELINE_RAIL_WIDTH,
    )

    for entry in entries:
        card_top = content_top + entry.top
        node_y = card_top + TIMELINE_NODE_OFFSET_Y
        draw.line(
            [(rail_x, node_y), (TIMELINE_CARD_X, node_y)],
            fill=TIMELINE_RAIL,
            width=TIMELINE_CONNECTOR_WIDTH,
        )
        _draw_timeline_card(draw, TIMELINE_CARD_X, card_top, entry, fonts)

    # Nodes sit on top of the rail and connector lines.
    for entry in entries:
        node_y = content_top + entry.top + TIMELINE_NODE_OFFSET_Y
        if entry.group_first:
            radius = TIMELINE_NODE_RADIUS
            draw.ellipse(
                (rail_x - radius, node_y - radius, rail_x + radius, node_y + radius),
                fill=BRAND,
            )
            inner = 4
            draw.ellipse(
                (rail_x - inner, node_y - inner, rail_x + inner, node_y + inner),
                fill=SURFACE,
            )
        else:
            radius = TIMELINE_NODE_SMALL_RADIUS
            draw.ellipse(
                (rail_x - radius, node_y - radius, rail_x + radius, node_y + radius),
                fill=TIMELINE_NODE_SMALL,
            )

    # Left column: date/weekday/time (only the first row of a date group
    # repeats the date; later rows show just their deadline time).
    for entry in entries:
        card_top = content_top + entry.top
        if entry.group_first:
            cursor_y = card_top + 20
            date_text = _truncate_text(
                entry.date_label, fonts.timeline_date, label_width
            )
            _draw_right_aligned(
                draw, TIMELINE_LABEL_RIGHT_X, cursor_y, date_text,
                fonts.timeline_date, INK,
            )
            cursor_y += 44
            sub_parts = [part for part in (entry.year_label, entry.weekday_label) if part]
            sub_x = TIMELINE_LABEL_RIGHT_X
            for part in reversed(sub_parts):
                part_text = _truncate_text(
                    part, fonts.timeline_meta, max(0, sub_x - MARGIN_X)
                )
                if not part_text:
                    continue
                _draw_right_aligned(
                    draw, sub_x, cursor_y, part_text,
                    fonts.timeline_meta, MUTED,
                )
                sub_x -= _text_width(fonts.timeline_meta, part_text) + 10
            cursor_y += 28
            time_text = _truncate_text(
                entry.time_label, fonts.timeline_time, label_width
            )
            _draw_right_aligned(
                draw, TIMELINE_LABEL_RIGHT_X, cursor_y, time_text,
                fonts.timeline_time, BRAND,
            )
            if entry.group_size > 1:
                cursor_y += 34
                _draw_right_aligned(
                    draw,
                    TIMELINE_LABEL_RIGHT_X,
                    cursor_y,
                    f"共 {entry.group_size} 项",
                    fonts.timeline_count,
                    MUTED,
                )
        else:
            time_text = _truncate_text(
                entry.time_label, fonts.timeline_time, label_width
            )
            _draw_right_aligned(
                draw, TIMELINE_LABEL_RIGHT_X, card_top + 26, time_text,
                fonts.timeline_time, INK_SOFT,
            )


# -- header / empty state / footer ------------------------------------------
@dataclass(frozen=True)
class _Chip:
    text: str
    foreground: tuple[int, int, int]
    background: tuple[int, int, int]


@dataclass(frozen=True)
class _HeaderPlan:
    brand: str
    title: str
    title_lines: tuple[str, ...]
    subtitle_parts: tuple[str, ...]
    chips: tuple[_Chip, ...]

    @property
    def subtitle(self) -> str:
        """Plain-text join of :attr:`subtitle_parts` (no "·" separators)."""
        return " ".join(self.subtitle_parts)


def _date_label(display_now: datetime) -> str:
    return (
        f"{display_now.year}年{display_now.month}月{display_now.day}日 "
        f"{WEEKDAY_NAMES[display_now.weekday()]}"
    )


def _plan_header(
    *,
    class_name: str,
    scope: str,
    display_now: datetime,
    item_count: int,
    fonts: _Fonts,
) -> _HeaderPlan:
    """Plan all header wording so rendering and layout inspection agree.

    The band carries the product brand, the class/export title, one metadata
    line split into spaced spans (date, ordering, generated time) and a single
    state chip ("未截止 N 项" / "已截止 N 项").  The count lives only here; the
    footer keeps the version, export kind and timestamp without repeating it.
    """
    date_text = _date_label(display_now)
    generated = f"生成于 {display_now:%H:%M}"
    has_items = item_count > 0
    if scope == "history":
        brand = APP_NAME
        title = f"{class_name} 历史作业时间轴" if class_name else "班级历史作业时间轴"
        order = "按截止时间倒序" if has_items else ""
        chip_text = f"已截止 {item_count} 项"
        chip_fg = DANGER if has_items else TOPBAR_MUTED
        chip_bg = DANGER_SOFT if has_items else TOPBAR_CHIP_BG
    else:
        brand = APP_NAME
        title = f"{class_name} 作业总览" if class_name else "班级作业总览"
        order = "按截止时间从近到远" if has_items else ""
        chip_text = f"未截止 {item_count} 项"
        chip_fg = BRAND if has_items else TOPBAR_MUTED
        chip_bg = BRAND_SOFT if has_items else TOPBAR_CHIP_BG
    subtitle_parts = tuple(
        part for part in (date_text, order, generated) if part
    )
    chips = (_Chip(chip_text, chip_fg, chip_bg),)
    title_lines = tuple(
        _wrap_text(title, fonts.header, CANVAS_WIDTH - 2 * MARGIN_X, 2)
    ) or (title,)
    return _HeaderPlan(
        brand=brand,
        title=title,
        title_lines=title_lines,
        subtitle_parts=subtitle_parts,
        chips=chips,
    )


def _header_band_bottom(plan: _HeaderPlan) -> int:
    """Bottom edge of the deep-green header band."""
    return (
        HEADER_PAD_TOP
        + HEADER_BRAND_HEIGHT
        + HEADER_BRAND_GAP
        + len(plan.title_lines) * HEADER_LINE_HEIGHT
        + HEADER_TITLE_GAP
        + HEADER_SUBTITLE_HEIGHT
        + HEADER_SUBTITLE_GAP
        + CHIP_HEIGHT
        + HEADER_PAD_BOTTOM
    )


def _header_height(plan: _HeaderPlan) -> int:
    """Y coordinate where page content starts (below the band + gap)."""
    return _header_band_bottom(plan) + HEADER_CONTENT_GAP


def _draw_brand_line(
    draw: ImageDraw.ImageDraw, x: int, y: int, brand: str, font: Any
) -> None:
    """Product name in white (any trailing scope label stays muted)."""
    main, separator, tail = brand.partition(" · ")
    if not separator:
        _draw_line(draw, x, y, brand, font, TOPBAR_INK)
        return
    _draw_line(draw, x, y, main, font, TOPBAR_INK)
    _draw_line(
        draw,
        x + _text_width(font, main) + 12,
        y,
        separator + tail,
        font,
        TOPBAR_MUTED,
    )


def _draw_header(
    draw: ImageDraw.ImageDraw, plan: _HeaderPlan, fonts: _Fonts
) -> int:
    """Paint the deep-green header band with brand/title/subtitle/chip."""
    band_bottom = _header_band_bottom(plan)
    draw.rectangle(
        (0, 0, CANVAS_WIDTH - 1, band_bottom - 1), fill=TOPBAR_BG
    )
    y = HEADER_PAD_TOP
    _draw_brand_line(draw, MARGIN_X, y, plan.brand, fonts.brand)
    y += HEADER_BRAND_HEIGHT + HEADER_BRAND_GAP
    for line in plan.title_lines:
        _draw_line(draw, MARGIN_X, y, line, fonts.header, TOPBAR_INK)
        y += HEADER_LINE_HEIGHT
    y += HEADER_TITLE_GAP
    _draw_spans(
        draw,
        MARGIN_X,
        y,
        plan.subtitle_parts,
        fonts.header_meta,
        TOPBAR_MUTED,
        gap=SUBTITLE_GAP,
    )
    y += HEADER_SUBTITLE_HEIGHT + HEADER_SUBTITLE_GAP
    chip_x = MARGIN_X
    for chip in plan.chips:
        chip_x += (
            _draw_pill(
                draw,
                chip_x,
                y,
                chip.text,
                fonts.badge,
                chip.foreground,
                chip.background,
                height=CHIP_HEIGHT,
            )
            + 10
        )
    return band_bottom + HEADER_CONTENT_GAP


def _empty_state_texts(scope: str) -> tuple[str, str]:
    if scope == "history":
        return (
            "暂无历史作业",
            "目前没有已截止的作业；作业截止后会按截止时间显示在这里。",
        )
    return (
        "暂无未截止作业",
        "当前没有未截止的作业；发布新作业后即可导出作业总览图片。",
    )


def _draw_empty_icon(
    draw: ImageDraw.ImageDraw, center_x: float, center_y: float
) -> None:
    """Brand-soft tile with a line document glyph, echoing the H5 empty state."""
    half = EMPTY_ICON_SIZE // 2
    draw.rounded_rectangle(
        (
            center_x - half,
            center_y - half,
            center_x + half,
            center_y + half,
        ),
        radius=16,
        fill=BRAND_SOFT,
    )
    draw.rounded_rectangle(
        (center_x - 13, center_y - 18, center_x + 13, center_y + 18),
        radius=5,
        outline=BRAND,
        width=3,
    )
    for offset, right in ((-7, 7), (0, 7), (7, 1)):
        draw.line(
            [
                (center_x - 7, center_y + offset),
                (center_x + right, center_y + offset),
            ],
            fill=BRAND,
            width=3,
        )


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
    _draw_card_surface(
        draw,
        x,
        y,
        width,
        height,
        radius=CARD_RADIUS,
        shadow_offset=CARD_SHADOW_OFFSET,
    )
    title, subtitle = _empty_state_texts(scope)
    center_x = x + width / 2.0
    _draw_empty_icon(draw, center_x, y + 88)
    title_w = _text_width(fonts.empty, title)
    _draw_centered(draw, center_x - title_w / 2.0, y + 172, title, fonts.empty, INK)
    subtitle_w = _text_width(fonts.header_meta, subtitle)
    _draw_centered(
        draw,
        center_x - subtitle_w / 2.0,
        y + 220,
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
    left_parts: Sequence[str],
    right_parts: Sequence[str],
    fonts: _Fonts,
) -> None:
    draw.line(
        [(MARGIN_X, footer_divider_y), (CANVAS_WIDTH - MARGIN_X, footer_divider_y)],
        fill=LINE,
        width=1,
    )
    _draw_spans(
        draw,
        MARGIN_X,
        footer_text_y,
        left_parts,
        fonts.footer,
        MUTED,
        gap=FOOTER_GAP,
    )
    right_x = float(CANVAS_WIDTH - MARGIN_X)
    for index, part in enumerate(reversed(right_parts)):
        if not part:
            continue
        if index:
            right_x -= FOOTER_GAP
        width = _text_width(fonts.footer, part)
        _draw_line(draw, right_x - width, footer_text_y, part, fonts.footer, MUTED)
        right_x -= width


# -- export planning / layout inspection -------------------------------------
@dataclass(frozen=True)
class _ExportPlan:
    scope: str
    class_name: str
    display_now: datetime
    fonts: _Fonts
    ordered: tuple[Mapping[str, Any], ...]
    header: _HeaderPlan
    footer_left: str
    footer_left_parts: tuple[str, ...]
    footer_right: str
    footer_right_parts: tuple[str, ...]
    content_top: int
    content_height: int
    canvas_height: int
    footer_divider_y: int
    footer_text_y: int
    cards: tuple[_CardLayout, ...]
    columns: tuple[tuple[tuple[int, _CardLayout], ...], ...]
    timeline: _TimelineLayout


def _plan_export(
    assignments: Sequence[Mapping[str, Any]],
    *,
    class_name: str = "",
    scope: str = "all",
    now: datetime | None = None,
    font_candidates: Sequence[tuple[str, int]] | None = None,
) -> _ExportPlan:
    """Apply scope filtering, ordering, wrapping and canvas sizing."""
    normalized_scope = normalize_scope(scope)
    display_now = _local_naive(now)
    normalized_class = _normalize_text(class_name)
    fonts = _build_fonts(font_candidates)
    ordered = tuple(
        order_assignments(assignments, scope=normalized_scope, now=display_now)
    )
    header = _plan_header(
        class_name=normalized_class,
        scope=normalized_scope,
        display_now=display_now,
        item_count=len(ordered),
        fonts=fonts,
    )
    content_top = _header_height(header)

    cards: list[_CardLayout] = []
    columns: list[list[tuple[int, _CardLayout]]] = [[] for _ in range(COLUMNS)]
    timeline = _TimelineLayout()
    if ordered:
        if normalized_scope == "history":
            timeline = _measure_timeline(ordered, fonts)
            content_height = timeline.height
        else:
            cards = [_measure_card(item, fonts) for item in ordered]
            column_heights = [0] * COLUMNS
            for layout in cards:
                column = min(
                    range(COLUMNS), key=lambda index: column_heights[index]
                )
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
    export_kind = "历史作业时间轴" if normalized_scope == "history" else "作业总览"
    footer_version = f"{APP_NAME} v{VERSION}"
    # Visual footer columns are spaced spans; the string form keeps the
    # conventional " · " metadata separator.  The item count lives in the
    # header chip only, so the footer no longer repeats "共 N 项".
    footer_left_parts = (footer_version, export_kind)
    footer_left = f"{footer_version} · {export_kind}"
    footer_right_parts = (f"{display_now:%Y-%m-%d %H:%M}",)
    footer_right = footer_right_parts[0]
    return _ExportPlan(
        scope=normalized_scope,
        class_name=normalized_class,
        display_now=display_now,
        fonts=fonts,
        ordered=ordered,
        header=header,
        footer_left=footer_left,
        footer_left_parts=footer_left_parts,
        footer_right=footer_right,
        footer_right_parts=footer_right_parts,
        content_top=content_top,
        content_height=content_height,
        canvas_height=canvas_height,
        footer_divider_y=footer_divider_y,
        footer_text_y=footer_text_y,
        cards=tuple(cards),
        columns=tuple(tuple(entry) for entry in columns),
        timeline=timeline,
    )


def _canvas(height: int) -> Image.Image:
    """Flat neutral light gray-green canvas (no gradient, no decorative bars).

    The deep-green header band is painted afterwards by :func:`_draw_header`,
    so it stays the only strong visual anchor of the exported page.
    """
    return Image.new("RGB", (CANVAS_WIDTH, height), PAPER)


def _layout_item(
    assignment: Mapping[str, Any], content: _CardContent, due_text: str
) -> dict[str, Any]:
    """Serialize one card's text for :func:`build_export_layout`.

    ``due_text`` and ``attachments`` always carry the real data.  On ``history``
    cards the deadline is drawn by the left date/time column and the attachment
    count only when it is non-zero; ``all`` cards always draw ``due_text`` and
    omit "附件 0".
    """
    return {
        "id": assignment.get("id"),
        "title": _normalize_text(assignment.get("title")) or "（无标题）",
        "title_lines": list(content.title_lines),
        "content_lines": list(content.content_lines),
        "content_empty": content.content_empty,
        "subject": content.subject_name,
        "level": content.level_name,
        "due_date": str(assignment.get("due_date") or "").strip(),
        "due_time": str(assignment.get("due_time") or "").strip(),
        "due_text": due_text,
        "attachments": content.attachment_count,
    }


def build_export_layout(
    assignments: Sequence[Mapping[str, Any]],
    *,
    class_name: str = "",
    scope: str = "all",
    now: datetime | None = None,
    font_candidates: Sequence[tuple[str, int]] | None = None,
) -> dict[str, Any]:
    """Return the text and geometry plan behind :func:`render_overview_png`.

    This is the stable seam for tests and debugging: it applies the same scope
    filtering, ordering, wrapping and timeline grouping as the renderer and
    exposes item text, header/footer labels, canvas size and timeline geometry
    without needing OCR on the PNG.  Header ``subtitle_parts`` and footer
    ``left_parts`` / ``right_parts`` mirror the spaced columns that are actually
    drawn, while ``subtitle`` / ``left`` / ``right`` / ``text`` keep the plain
    string forms.
    """
    plan = _plan_export(
        assignments,
        class_name=class_name,
        scope=scope,
        now=now,
        font_candidates=font_candidates,
    )
    items: list[dict[str, Any]] = []
    if plan.scope == "history":
        for entry in plan.timeline.entries:
            item = _layout_item(entry.assignment, entry.content, entry.due_text)
            item.update(
                {
                    "top": entry.top,
                    "height": entry.height,
                    "date_label": entry.date_label,
                    "weekday": entry.weekday_label,
                    "time_label": entry.time_label,
                    "group_first": entry.group_first,
                    "group_size": entry.group_size,
                }
            )
            items.append(item)
    else:
        for card in plan.cards:
            item = _layout_item(card.assignment, card.content, card.due_text)
            item["height"] = card.height
            items.append(item)

    timeline_payload: dict[str, Any] | None = None
    if plan.scope == "history":
        timeline_payload = {
            "rail_x": TIMELINE_RAIL_X,
            "label_right_x": TIMELINE_LABEL_RIGHT_X,
            "card_x": TIMELINE_CARD_X,
            "card_width": TIMELINE_CARD_WIDTH,
            "node_offset_y": TIMELINE_NODE_OFFSET_Y,
            "height": plan.timeline.height,
            "entries": [
                {
                    "index": index,
                    "top": entry.top,
                    "height": entry.height,
                    "node_y": entry.top + TIMELINE_NODE_OFFSET_Y,
                    "date": entry.date_iso,
                    "date_label": entry.date_label,
                    "weekday": entry.weekday_label,
                    "year": entry.year_label,
                    "time": entry.time_label,
                    "group_first": entry.group_first,
                    "group_size": entry.group_size,
                }
                for index, entry in enumerate(plan.timeline.entries)
            ],
        }
    empty_title, empty_subtitle = _empty_state_texts(plan.scope)
    return {
        "scope": plan.scope,
        "width": CANVAS_WIDTH,
        "height": plan.canvas_height,
        "class_name": plan.class_name,
        "generated_at": f"{plan.display_now:%Y-%m-%d %H:%M}",
        "header": {
            "brand": plan.header.brand,
            "title": plan.header.title,
            "title_lines": list(plan.header.title_lines),
            "subtitle": plan.header.subtitle,
            "subtitle_parts": list(plan.header.subtitle_parts),
            "chips": [chip.text for chip in plan.header.chips],
        },
        "footer": {
            "left": plan.footer_left,
            "left_parts": list(plan.footer_left_parts),
            "right": plan.footer_right,
            "right_parts": list(plan.footer_right_parts),
            "text": f"{plan.footer_left} · {plan.footer_right}",
        },
        "empty": not plan.ordered,
        "empty_state": {"title": empty_title, "subtitle": empty_subtitle},
        "content_top": plan.content_top,
        "content_height": plan.content_height,
        "footer_divider_y": plan.footer_divider_y,
        "footer_text_y": plan.footer_text_y,
        "items": items,
        "timeline": timeline_payload,
        "columns": [
            [
                {
                    "id": layout.assignment.get("id"),
                    "offset": offset,
                    "height": layout.height,
                }
                for offset, layout in column
            ]
            for column in plan.columns
        ]
        if plan.scope == "all" and plan.ordered
        else [],
    }


# -- public entry point ------------------------------------------------------
def render_overview_png(
    assignments: Sequence[Mapping[str, Any]],
    *,
    class_name: str = "",
    scope: str = "all",
    now: datetime | None = None,
    font_candidates: Sequence[tuple[str, int]] | None = None,
) -> bytes:
    """Render the overview (``all``) or history timeline (``history``) as PNG.

    ``assignments`` uses the public API shape (``title``, ``content``,
    ``subject_name``, ``subject_color``, ``level_name``, ``due_date``,
    ``due_time``, ``attachments`` ...).  ``scope="all"`` draws only active
    assignments; ``scope="history"`` draws only overdue assignments on a
    timeline.  Lock state is never shown.  ``font_candidates`` is mainly for
    tests; by default local system CJK fonts are discovered automatically.
    """
    plan = _plan_export(
        assignments,
        class_name=class_name,
        scope=scope,
        now=now,
        font_candidates=font_candidates,
    )
    image = _canvas(plan.canvas_height)
    draw = ImageDraw.Draw(image)
    _draw_header(draw, plan.header, plan.fonts)

    if plan.ordered:
        if plan.scope == "history":
            _draw_timeline(draw, plan.content_top, plan.timeline, plan.fonts)
        else:
            for column_index, entries in enumerate(plan.columns):
                x = MARGIN_X + column_index * (CARD_WIDTH + COLUMN_GAP)
                for offset, layout in entries:
                    _draw_card(draw, x, plan.content_top + offset, layout, plan.fonts)
    else:
        _draw_empty_state(
            draw,
            MARGIN_X,
            plan.content_top,
            CANVAS_WIDTH - 2 * MARGIN_X,
            scope=plan.scope,
            fonts=plan.fonts,
        )

    _draw_footer(
        draw,
        footer_divider_y=plan.footer_divider_y,
        footer_text_y=plan.footer_text_y,
        left_parts=plan.footer_left_parts,
        right_parts=plan.footer_right_parts,
        fonts=plan.fonts,
    )

    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=False)
    return buffer.getvalue()
