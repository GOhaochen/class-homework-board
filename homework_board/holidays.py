# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 BD1BWG
"""China statutory holiday and adjusted-workday calendar.

Used only to choose the *default* homework deadline (the next working day at
07:50).  A teacher can always change the date manually, and a missing entry
falls back to Monday-Friday.

2026 and 2027 shifts come from the State Council General Office notices
(国办发明电〔2025〕7号 and 国办发明电〔2026〕10号).  Future annual notices can
be added by extending the two tables below and shipping an update package.
"""

from __future__ import annotations

from datetime import date, timedelta

# Inclusive vacation ranges: (first day, last day).
HOLIDAY_RANGES: dict[int, tuple[tuple[str, str], ...]] = {
    2026: (
        ("2026-01-01", "2026-01-03"),  # 元旦
        ("2026-02-15", "2026-02-23"),  # 春节
        ("2026-04-04", "2026-04-06"),  # 清明
        ("2026-05-01", "2026-05-05"),  # 劳动节
        ("2026-06-19", "2026-06-21"),  # 端午
        ("2026-09-25", "2026-09-27"),  # 中秋
        ("2026-10-01", "2026-10-07"),  # 国庆
    ),
    2027: (
        ("2027-01-01", "2027-01-03"),  # 元旦
        ("2027-02-05", "2027-02-13"),  # 春节
        ("2027-04-03", "2027-04-05"),  # 清明
        ("2027-05-01", "2027-05-05"),  # 劳动节
        ("2027-06-09", "2027-06-09"),  # 端午
        ("2027-09-15", "2027-09-15"),  # 中秋
        ("2027-10-01", "2027-10-07"),  # 国庆
    ),
}

# Weekend days that are official working days because of 调休 (make-up days).
ADJUSTED_WORKDAYS: dict[int, tuple[str, ...]] = {
    2026: (
        "2026-01-04",
        "2026-02-14",
        "2026-02-28",
        "2026-05-09",
        "2026-09-20",
        "2026-10-10",
    ),
    2027: (
        "2027-01-31",
        "2027-02-14",
        "2027-05-08",
        "2027-09-26",
        "2027-10-09",
    ),
}

COVERED_YEARS = frozenset(HOLIDAY_RANGES) | frozenset(ADJUSTED_WORKDAYS)


def _expand(day_range: tuple[str, str]) -> set[date]:
    first = date.fromisoformat(day_range[0])
    last = date.fromisoformat(day_range[1])
    result: set[date] = set()
    cursor = first
    while cursor <= last:
        result.add(cursor)
        cursor += timedelta(days=1)
    return result


HOLIDAYS: frozenset[date] = frozenset(
    day
    for ranges in HOLIDAY_RANGES.values()
    for item in ranges
    for day in _expand(item)
)
WORKDAYS: frozenset[date] = frozenset(
    date.fromisoformat(value)
    for values in ADJUSTED_WORKDAYS.values()
    for value in values
)


def is_workday(day: date) -> bool:
    """True for official working days, including adjusted weekend workdays."""
    if day in WORKDAYS:
        return True
    if day in HOLIDAYS:
        return False
    return day.weekday() < 5


def next_workday(day: date) -> date:
    """First working day on or after *day*."""
    cursor = day
    # Bound the loop so malformed data can never make a request spin forever.
    for _ in range(366):
        if is_workday(cursor):
            return cursor
        cursor += timedelta(days=1)
    return cursor
