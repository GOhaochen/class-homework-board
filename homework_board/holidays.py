# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 BD1BWG
"""China statutory holiday and adjusted-workday calendar.

The yearly schedules live in editable text files next to this module:
``homework_board/holidays/YYYY.txt`` (one ``holiday``/``workday`` line per
entry, with comments and sources).  See ``homework_board/holidays/README.md``
for the format.  Every year is loaded independently; a missing or malformed
file simply falls back to Monday-Friday for that year without crashing.

The calendar is only used to choose the *default* homework deadline (the next
working day, at the teacher's configured default due time).  Teachers can
always change the date/time manually.

2026 and 2027 schedules were verified against the State Council notices
(国办发明电〔2025〕7号, published 2025-11-04; 国办发明电〔2026〕10号, published
2026-11-05) on 2026-12-26.  Future annual notices can be added by dropping a
new ``YYYY.txt`` into the data folder and shipping an update package.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Mapping

logger = logging.getLogger(__name__)

#: Directory that holds ``YYYY.txt`` schedule files.  Using ``__file__`` keeps
#: this working both from source (``holidays.py``) and from a no-source build
#: (``holidays.pyc`` plus the sibling ``holidays/`` data folder).
HOLIDAY_DATA_DIR = Path(__file__).resolve().parent / "holidays"

_YEAR_FILE_RE = re.compile(r"^[0-9]{4}$")
_DATE_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
_MIN_YEAR = 2000
_MAX_YEAR = 2100
_MAX_SEARCH_DAYS = 366


def _parse_iso_date(text: str, *, label: str) -> date:
    if not _DATE_RE.fullmatch(text):
        raise ValueError(f"{label}不是 YYYY-MM-DD 格式：{text!r}")
    try:
        value = date.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(f"{label}不是有效日期：{text!r}") from exc
    if not _MIN_YEAR <= value.year <= _MAX_YEAR:
        raise ValueError(f"{label}年份超出 {_MIN_YEAR}–{_MAX_YEAR}：{text!r}")
    return value


@dataclass(frozen=True)
class HolidayCalendar:
    """Parsed holiday/workday tables for the years that have valid data files."""

    holiday_ranges: Mapping[int, tuple[tuple[str, str], ...]]
    adjusted_workdays: Mapping[int, tuple[str, ...]]
    holidays: frozenset[date]
    workdays: frozenset[date]
    holiday_names: Mapping[date, str]
    workday_names: Mapping[date, str]

    @property
    def covered_years(self) -> frozenset[int]:
        return frozenset(self.holiday_ranges) | frozenset(self.adjusted_workdays)

    def is_workday(self, day: date) -> bool:
        """True for official working days, including adjusted weekend workdays."""
        if day in self.workdays:
            return True
        if day in self.holidays:
            return False
        return day.weekday() < 5

    def next_workday(self, day: date) -> date:
        """First working day on or after *day*."""
        cursor = day
        # Bound the loop so malformed or empty data can never spin forever.
        for _ in range(_MAX_SEARCH_DAYS):
            if self.is_workday(cursor):
                return cursor
            cursor += timedelta(days=1)
        return cursor


def _parse_year_file(
    path: Path, year: int
) -> tuple[
    tuple[tuple[str, str], ...],
    tuple[str, ...],
    dict[date, str],
    dict[date, str],
]:
    """Parse one ``YYYY.txt`` file, raising ``ValueError`` on malformed data."""
    ranges: list[tuple[date, date, str]] = []
    workdays: list[tuple[date, str]] = []
    holiday_names: dict[date, str] = {}
    workday_names: dict[date, str] = {}
    text = path.read_text(encoding="utf-8-sig")
    for lineno, raw_line in enumerate(text.splitlines(), 1):
        line = raw_line.split("#", 1)[0].strip()
        if not line:
            continue
        parts = line.split()
        keyword = parts[0].lower()
        location = f"第 {lineno} 行"
        if keyword == "holiday":
            if len(parts) < 3:
                raise ValueError(f"{location} holiday 需要起始和结束日期")
            start = _parse_iso_date(parts[1], label=f"{location}起始日期")
            end = _parse_iso_date(parts[2], label=f"{location}结束日期")
            if start.year != year or end.year != year:
                raise ValueError(f"{location}日期不属于 {year} 年")
            if start > end:
                raise ValueError(f"{location}起始日期晚于结束日期")
            name = " ".join(parts[3:]).strip() or f"{year} 年假期"
            ranges.append((start, end, name))
            cursor = start
            while cursor <= end:
                if cursor in holiday_names:
                    raise ValueError(f"{location}与其它假期区间重叠：{cursor.isoformat()}")
                holiday_names[cursor] = name
                cursor += timedelta(days=1)
        elif keyword == "workday":
            if len(parts) < 2:
                raise ValueError(f"{location} workday 需要日期")
            day = _parse_iso_date(parts[1], label=f"{location}调休日期")
            if day.year != year:
                raise ValueError(f"{location}日期不属于 {year} 年")
            if day in workday_names:
                raise ValueError(f"{location}重复的调休上班日：{day.isoformat()}")
            name = " ".join(parts[2:]).strip() or "调休上班"
            workdays.append((day, name))
            workday_names[day] = name
        else:
            raise ValueError(f"{location}无法识别的指令：{parts[0]!r}")

    for day in workday_names:
        if day in holiday_names:
            raise ValueError(
                f"{day.isoformat()} 同时被标记为假期和调休上班日"
            )

    ranges.sort(key=lambda item: (item[0], item[1]))
    workdays.sort(key=lambda item: item[0])
    return (
        tuple((start.isoformat(), end.isoformat()) for start, end, _ in ranges),
        tuple(day.isoformat() for day, _ in workdays),
        holiday_names,
        workday_names,
    )


def load_calendar(directory: Path | str | None = None) -> HolidayCalendar:
    """Load every valid ``YYYY.txt`` file from *directory*.

    Missing directories, unreadable files and malformed entries are logged and
    skipped per year, so callers always get a usable calendar object.
    """
    base = Path(directory) if directory is not None else HOLIDAY_DATA_DIR
    holiday_ranges: dict[int, tuple[tuple[str, str], ...]] = {}
    adjusted_workdays: dict[int, tuple[str, ...]] = {}
    holiday_names: dict[date, str] = {}
    workday_names: dict[date, str] = {}

    try:
        candidates = sorted(base.glob("*.txt"))
    except OSError as exc:  # pragma: no cover - defensive for odd filesystems
        logger.warning("节假日数据目录不可读：%s（%s）", base, exc)
        candidates = []

    for path in candidates:
        if not _YEAR_FILE_RE.fullmatch(path.stem):
            continue
        year = int(path.stem)
        try:
            ranges, workdays, names, workday_labels = _parse_year_file(path, year)
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            logger.warning(
                "节假日数据文件 %s 无效，%s 年按周一至周五回退：%s",
                path.name,
                year,
                exc,
            )
            continue
        holiday_ranges[year] = ranges
        adjusted_workdays[year] = workdays
        holiday_names.update(names)
        workday_names.update(workday_labels)

    return HolidayCalendar(
        holiday_ranges=holiday_ranges,
        adjusted_workdays=adjusted_workdays,
        holidays=frozenset(holiday_names),
        workdays=frozenset(workday_names),
        holiday_names=holiday_names,
        workday_names=workday_names,
    )


# Load at import time so every request uses the same in-memory tables.
CALENDAR = load_calendar()

HOLIDAY_RANGES: dict[int, tuple[tuple[str, str], ...]] = dict(CALENDAR.holiday_ranges)
ADJUSTED_WORKDAYS: dict[int, tuple[str, ...]] = dict(CALENDAR.adjusted_workdays)
HOLIDAY_NAMES: dict[date, str] = dict(CALENDAR.holiday_names)
WORKDAY_NAMES: dict[date, str] = dict(CALENDAR.workday_names)
HOLIDAYS: frozenset[date] = CALENDAR.holidays
WORKDAYS: frozenset[date] = CALENDAR.workdays
COVERED_YEARS: frozenset[int] = CALENDAR.covered_years


def is_workday(day: date) -> bool:
    """True for official working days, including adjusted weekend workdays."""
    return CALENDAR.is_workday(day)


def next_workday(day: date) -> date:
    """First working day on or after *day*."""
    return CALENDAR.next_workday(day)
