# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 BD1BWG
"""Tests for the text-file holiday calendar (2026/2027).

Official sources verified on 2026-12-26:
- 2026: 国办发明电〔2025〕7号, published 2025-11-04,
  https://www.gov.cn/zhengce/zhengceku/202511/content_7047091.htm
- 2027: 国办发明电〔2026〕10号, published 2026-11-05,
  https://www.gov.cn/zhengce/content/202611/content_7085101.htm
"""

from __future__ import annotations

import importlib.util
import logging
import py_compile
import shutil
import subprocess
import sys
from datetime import date
from pathlib import Path

from homework_board import holidays
from homework_board.holidays import (
    COVERED_YEARS,
    HOLIDAY_DATA_DIR,
    HOLIDAY_RANGES,
    ADJUSTED_WORKDAYS,
    load_calendar,
    is_workday,
    next_workday,
)
from homework_board.server import _default_due_date


def _load_pyc_module(pyc_path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, pyc_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    finally:
        sys.modules.pop(name, None)
    return module


def test_holiday_text_data_files_exist_and_record_sources():
    project = Path(__file__).resolve().parent.parent
    data_dir = project / "homework_board" / "holidays"
    assert Path(HOLIDAY_DATA_DIR).resolve() == data_dir.resolve()
    for year in (2026, 2027):
        path = data_dir / f"{year}.txt"
        assert path.is_file(), path
        assert path.read_text(encoding="utf-8").strip()
    assert (data_dir / "README.md").is_file()

    # 2026 source + verification date.
    text_2026 = (data_dir / "2026.txt").read_text(encoding="utf-8")
    assert "国办发明电〔2025〕7号" in text_2026
    assert "2025-11-04" in text_2026
    assert "2026-12-26" in text_2026
    assert "2026-02-15 2026-02-23 春节" in text_2026
    assert "workday 2026-02-14 春节调休上班" in text_2026

    # 2027 source + verification date (notice published 2026-11-05).
    text_2027 = (data_dir / "2027.txt").read_text(encoding="utf-8")
    assert "国办发明电〔2026〕10号" in text_2027
    assert "2026-11-05" in text_2027
    assert "2026-12-26" in text_2027
    assert "https://www.gov.cn/" in text_2027
    assert "holiday 2027-02-05 2027-02-13 春节" in text_2027
    assert "workday 2027-09-26 国庆节调休上班" in text_2027

    # The text files drive the tables; the module must not keep a second copy
    # of the dates hard-coded.
    module_source = Path(holidays.__file__).read_text(encoding="utf-8")
    assert "2027-02-05" not in module_source
    assert "2026-02-15" not in module_source


def test_module_tables_match_official_2026_and_2027_schedules():
    assert {2026, 2027} <= set(COVERED_YEARS)
    assert 2028 not in COVERED_YEARS

    assert HOLIDAY_RANGES[2026] == (
        ("2026-01-01", "2026-01-03"),
        ("2026-02-15", "2026-02-23"),
        ("2026-04-04", "2026-04-06"),
        ("2026-05-01", "2026-05-05"),
        ("2026-06-19", "2026-06-21"),
        ("2026-09-25", "2026-09-27"),
        ("2026-10-01", "2026-10-07"),
    )
    assert ADJUSTED_WORKDAYS[2026] == (
        "2026-01-04",
        "2026-02-14",
        "2026-02-28",
        "2026-05-09",
        "2026-09-20",
        "2026-10-10",
    )

    # 2027: 国办发明电〔2026〕10号 (verified 2026-12-26).
    assert HOLIDAY_RANGES[2027] == (
        ("2027-01-01", "2027-01-03"),  # 元旦
        ("2027-02-05", "2027-02-13"),  # 春节
        ("2027-04-03", "2027-04-05"),  # 清明节
        ("2027-05-01", "2027-05-05"),  # 劳动节
        ("2027-06-09", "2027-06-09"),  # 端午节
        ("2027-09-15", "2027-09-15"),  # 中秋节
        ("2027-10-01", "2027-10-07"),  # 国庆节
    )
    assert ADJUSTED_WORKDAYS[2027] == (
        "2027-01-31",
        "2027-02-14",
        "2027-05-08",
        "2027-09-26",
        "2027-10-09",
    )

    # Names/comments from the text files are preserved for diagnostics.
    assert holidays.HOLIDAY_NAMES[date(2026, 2, 15)] == "春节"
    assert holidays.HOLIDAY_NAMES[date(2027, 10, 1)] == "国庆节"
    assert holidays.WORKDAY_NAMES[date(2027, 1, 31)] == "春节调休上班"
    assert holidays.WORKDAY_NAMES[date(2026, 10, 10)] == "国庆节调休上班"

    # No day may be both a holiday and an adjusted workday; every range day is
    # a non-workday and every adjusted workday is a workday.
    for year in (2026, 2027):
        for start, end in HOLIDAY_RANGES[year]:
            cursor = date.fromisoformat(start)
            last = date.fromisoformat(end)
            while cursor <= last:
                assert not is_workday(cursor), cursor
                assert cursor not in holidays.WORKDAYS
                cursor = date.fromordinal(cursor.toordinal() + 1)
        for value in ADJUSTED_WORKDAYS[year]:
            assert is_workday(date.fromisoformat(value)), value


def test_2027_representative_dates_and_makeup_workdays():
    # 元旦: 1/1 Fri - 1/3 Sun; 1/4 Mon first workday.
    assert not is_workday(date(2027, 1, 1))
    assert not is_workday(date(2027, 1, 2))
    assert not is_workday(date(2027, 1, 3))
    assert is_workday(date(2027, 1, 4))
    assert next_workday(date(2027, 1, 1)) == date(2027, 1, 4)
    assert next_workday(date(2027, 1, 3)) == date(2027, 1, 4)

    # 春节: 2/5 Fri - 2/13 Sat; 1/31 Sun and 2/14 Sun are makeup workdays.
    assert is_workday(date(2027, 1, 31))  # Sunday
    assert not is_workday(date(2027, 2, 5))
    assert not is_workday(date(2027, 2, 13))
    assert is_workday(date(2027, 2, 14))  # Sunday
    assert is_workday(date(2027, 2, 15))
    assert next_workday(date(2027, 2, 5)) == date(2027, 2, 14)
    assert next_workday(date(2027, 2, 13)) == date(2027, 2, 14)
    assert next_workday(date(2027, 2, 14)) == date(2027, 2, 14)
    # Saturday 1/30 rolls forward to the Sunday makeup day.
    assert not is_workday(date(2027, 1, 30))
    assert next_workday(date(2027, 1, 30)) == date(2027, 1, 31)

    # 清明节: 4/3 Sat - 4/5 Mon; 4/6 Tue first workday.
    assert not is_workday(date(2027, 4, 3))
    assert not is_workday(date(2027, 4, 5))
    assert is_workday(date(2027, 4, 6))
    assert next_workday(date(2027, 4, 3)) == date(2027, 4, 6)

    # 劳动节: 5/1 Sat - 5/5 Wed; 5/8 Sat makeup workday; 5/6 Thu is a workday.
    assert not is_workday(date(2027, 5, 1))
    assert not is_workday(date(2027, 5, 5))
    assert is_workday(date(2027, 5, 6))
    assert next_workday(date(2027, 5, 1)) == date(2027, 5, 6)
    assert is_workday(date(2027, 5, 8))  # Saturday
    assert not is_workday(date(2027, 5, 9))  # Sunday

    # 端午节: 6/9 Wed only.
    assert not is_workday(date(2027, 6, 9))
    assert is_workday(date(2027, 6, 10))

    # 中秋节: 9/15 Wed only; 9/26 Sun makeup workday before 国庆.
    assert not is_workday(date(2027, 9, 15))
    assert is_workday(date(2027, 9, 16))
    assert not is_workday(date(2027, 9, 25))  # Saturday
    assert is_workday(date(2027, 9, 26))  # Sunday makeup
    assert next_workday(date(2027, 9, 25)) == date(2027, 9, 26)

    # 国庆节: 10/1 Fri - 10/7 Thu; 9/26 Sun & 10/9 Sat makeup; 10/8 Fri workday.
    assert not is_workday(date(2027, 10, 1))
    assert not is_workday(date(2027, 10, 7))
    assert is_workday(date(2027, 10, 8))
    assert is_workday(date(2027, 10, 9))  # Saturday
    assert not is_workday(date(2027, 10, 10))  # Sunday
    assert next_workday(date(2027, 10, 1)) == date(2027, 10, 8)
    assert next_workday(date(2027, 10, 7)) == date(2027, 10, 8)


def test_2026_official_schedule_is_preserved():
    assert is_workday(date(2026, 1, 4))  # Sunday makeup
    assert next_workday(date(2026, 1, 1)) == date(2026, 1, 4)

    assert not is_workday(date(2026, 2, 15))
    assert not is_workday(date(2026, 2, 23))
    assert is_workday(date(2026, 2, 14))  # Saturday makeup
    assert is_workday(date(2026, 2, 28))  # Saturday makeup
    assert _default_due_date(date(2026, 2, 13)) == date(2026, 2, 14)
    assert next_workday(date(2026, 2, 14)) == date(2026, 2, 14)
    assert next_workday(date(2026, 2, 15)) == date(2026, 2, 24)
    assert is_workday(date(2026, 2, 24))

    assert not is_workday(date(2026, 4, 4))
    assert not is_workday(date(2026, 4, 6))
    assert is_workday(date(2026, 4, 7))

    assert not is_workday(date(2026, 5, 1))
    assert not is_workday(date(2026, 5, 5))
    assert is_workday(date(2026, 5, 9))  # Saturday makeup
    assert next_workday(date(2026, 5, 1)) == date(2026, 5, 6)

    assert not is_workday(date(2026, 6, 19))
    assert not is_workday(date(2026, 6, 21))
    assert is_workday(date(2026, 6, 22))

    assert not is_workday(date(2026, 9, 25))
    assert not is_workday(date(2026, 9, 27))
    assert is_workday(date(2026, 9, 20))  # Sunday makeup

    assert not is_workday(date(2026, 10, 1))
    assert not is_workday(date(2026, 10, 7))
    assert is_workday(date(2026, 10, 10))  # Saturday makeup
    assert _default_due_date(date(2026, 9, 30)) == date(2026, 10, 8)
    assert next_workday(date(2026, 10, 1)) == date(2026, 10, 8)


def test_default_due_date_cross_year_and_holiday_shifts():
    # 2026-12-31 -> 2027-01-04 (2027 New Year holiday ends 1/3 Sunday).
    assert _default_due_date(date(2026, 12, 31)) == date(2027, 1, 4)
    # 2027-12-31 -> 2028-01-03 (2028 has no data file; Mon-Fri fallback:
    # 2028-01-01 Saturday, 01-02 Sunday, 01-03 Monday).
    assert _default_due_date(date(2027, 12, 31)) == date(2028, 1, 3)

    assert _default_due_date(date(2027, 9, 30)) == date(2027, 10, 8)
    assert _default_due_date(date(2027, 10, 7)) == date(2027, 10, 8)
    assert _default_due_date(date(2027, 4, 2)) == date(2027, 4, 6)
    assert _default_due_date(date(2027, 4, 30)) == date(2027, 5, 6)
    assert _default_due_date(date(2027, 1, 30)) == date(2027, 1, 31)
    assert _default_due_date(date(2027, 2, 4)) == date(2027, 2, 14)
    assert _default_due_date(date(2027, 2, 13)) == date(2027, 2, 14)
    assert _default_due_date(date(2027, 6, 9)) == date(2027, 6, 10)
    assert _default_due_date(date(2027, 9, 15)) == date(2027, 9, 16)

    # 2026 examples from the docs stay valid as well.
    assert _default_due_date(date(2026, 2, 13)) == date(2026, 2, 14)
    assert _default_due_date(date(2026, 2, 15)) == date(2026, 2, 24)
    assert _default_due_date(date(2026, 9, 30)) == date(2026, 10, 8)


def test_loader_parses_custom_text_files_with_comments_and_bom(tmp_path):
    data_dir = tmp_path / "holidays"
    data_dir.mkdir()
    (data_dir / "2030.txt").write_text(
        """
        # 2030 test schedule
        holiday 2030-01-01 2030-01-03 元旦   # inline comment
        workday 2030-01-05 元旦调休上班
        holiday 2030-10-01 2030-10-02 国庆
        workday 2030-09-29 国庆调休上班
        """,
        encoding="utf-8",
    )
    # BOM + CRLF must also be accepted (Windows editors commonly write these).
    (data_dir / "2031.txt").write_text(
        "\ufeff# 2031\r\nholiday 2031-05-01 2031-05-01 劳动节\r\n"
        "workday 2031-05-03 劳动节调休上班\r\n",
        encoding="utf-8",
    )
    (data_dir / "notes.txt").write_text("not a year file", encoding="utf-8")

    calendar = load_calendar(data_dir)
    assert calendar.covered_years == frozenset({2030, 2031})
    assert calendar.holiday_ranges[2030] == (
        ("2030-01-01", "2030-01-03"),
        ("2030-10-01", "2030-10-02"),
    )
    assert calendar.adjusted_workdays[2030] == ("2030-01-05", "2030-09-29")
    assert calendar.holiday_ranges[2031] == (("2031-05-01", "2031-05-01"),)
    assert calendar.adjusted_workdays[2031] == ("2031-05-03",)
    assert calendar.holiday_names[date(2030, 1, 2)] == "元旦"
    assert calendar.workday_names[date(2030, 1, 5)] == "元旦调休上班"
    assert calendar.workday_names[date(2031, 5, 3)] == "劳动节调休上班"

    # 2030-01-01 is Tuesday; 1/4 Fri is a normal workday, 1/5 Sat is makeup.
    assert not calendar.is_workday(date(2030, 1, 1))
    assert calendar.is_workday(date(2030, 1, 4))
    assert calendar.is_workday(date(2030, 1, 5))
    assert not calendar.is_workday(date(2030, 1, 6))  # Sunday
    assert calendar.next_workday(date(2030, 1, 1)) == date(2030, 1, 4)
    assert calendar.next_workday(date(2030, 1, 5)) == date(2030, 1, 5)
    assert calendar.is_workday(date(2031, 5, 3))  # Saturday makeup

    # A year without a file falls back to Monday-Friday.
    assert 2032 not in calendar.covered_years
    assert not calendar.is_workday(date(2032, 1, 3))  # Saturday
    assert calendar.is_workday(date(2032, 1, 5))  # Monday
    assert calendar.next_workday(date(2032, 1, 3)) == date(2032, 1, 5)


def test_loader_skips_bad_or_conflicting_files_and_falls_back(tmp_path, caplog):
    data_dir = tmp_path / "holidays"
    data_dir.mkdir()
    # Bad keyword on the second line invalidates the whole year file.
    (data_dir / "2028.txt").write_text(
        "holiday 2028-01-01 2028-01-03 元旦\nhello world\n", encoding="utf-8"
    )
    # A workday inside a holiday range is inconsistent -> skip the file.
    (data_dir / "2029.txt").write_text(
        "holiday 2029-01-01 2029-01-03 元旦\nworkday 2029-01-02 冲突\n",
        encoding="utf-8",
    )
    # Date belongs to another year.
    (data_dir / "2030.txt").write_text(
        "holiday 2031-01-01 2031-01-03 元旦\n", encoding="utf-8"
    )
    # Nonexistent calendar date.
    (data_dir / "2031.txt").write_text(
        "holiday 2031-02-30 2031-03-01 错日期\n", encoding="utf-8"
    )
    # Start date after end date.
    (data_dir / "2033.txt").write_text(
        "holiday 2033-01-05 2033-01-01 反向\n", encoding="utf-8"
    )
    # Broken UTF-8 bytes.
    (data_dir / "2034.txt").write_bytes(b"\xff\xfe\x00holiday\n")
    # One valid year must still load despite all the broken neighbours.
    (data_dir / "2032.txt").write_text(
        "holiday 2032-01-01 2032-01-02 元旦\nworkday 2032-01-03 元旦调休上班\n",
        encoding="utf-8",
    )
    # Non-year files are ignored.
    (data_dir / "notes.txt").write_text("holiday 2035-01-01 2035-01-01 忽略\n", encoding="utf-8")

    with caplog.at_level(logging.WARNING, logger="homework_board.holidays"):
        calendar = load_calendar(data_dir)

    assert calendar.covered_years == frozenset({2032})
    assert calendar.holiday_ranges[2032] == (("2032-01-01", "2032-01-02"),)
    assert calendar.adjusted_workdays[2032] == ("2032-01-03",)
    assert not calendar.is_workday(date(2032, 1, 1))
    assert calendar.is_workday(date(2032, 1, 3))  # Saturday makeup

    # Every skipped year falls back to plain Monday-Friday, without raising.
    assert 2028 not in calendar.covered_years
    assert calendar.is_workday(date(2028, 1, 3))  # Monday
    assert not calendar.is_workday(date(2028, 1, 1))  # Saturday
    assert calendar.is_workday(date(2029, 1, 1))  # Monday fallback
    assert calendar.is_workday(date(2030, 1, 1))  # Tuesday fallback
    assert calendar.is_workday(date(2031, 1, 1))  # Wednesday fallback
    assert calendar.is_workday(date(2033, 1, 3))  # Monday fallback
    assert calendar.is_workday(date(2034, 1, 2))  # Monday fallback
    assert calendar.next_workday(date(2028, 1, 1)) == date(2028, 1, 3)

    warned = [record.getMessage() for record in caplog.records]
    assert any("2028.txt" in message for message in warned)
    assert any("2029.txt" in message for message in warned)
    assert any("2034.txt" in message for message in warned)

    # Missing directory and empty directory are tolerated as well.
    for missing in (tmp_path / "does-not-exist", tmp_path / "empty"):
        if missing.name == "empty":
            missing.mkdir()
        fallback = load_calendar(missing)
        assert fallback.covered_years == frozenset()
        assert fallback.holidays == frozenset()
        assert fallback.workdays == frozenset()
        assert fallback.is_workday(date(2028, 1, 3))  # Monday
        assert not fallback.is_workday(date(2028, 1, 1))  # Saturday
        assert fallback.next_workday(date(2028, 1, 1)) == date(2028, 1, 3)


def test_compiled_pyc_module_loads_sibling_data_files(tmp_path):
    """Simulate the no-source payload layout: holidays.pyc + holidays/*.txt."""
    source = Path(holidays.__file__).resolve()
    source_data_dir = Path(HOLIDAY_DATA_DIR).resolve()

    payload = tmp_path / "payload" / "homework_board"
    payload.mkdir(parents=True)
    shutil.copytree(source_data_dir, payload / "holidays")
    py_compile.compile(str(source), cfile=str(payload / "holidays.pyc"), doraise=True)
    assert not (payload / "holidays.py").exists()

    module = _load_pyc_module(payload / "holidays.pyc", "payload_holidays_test")
    assert Path(module.__file__).suffix == ".pyc"
    assert Path(module.HOLIDAY_DATA_DIR) == payload / "holidays"
    assert {2026, 2027} <= set(module.COVERED_YEARS)
    assert not module.is_workday(date(2027, 1, 1))
    assert module.next_workday(date(2027, 1, 1)) == date(2027, 1, 4)
    assert module.is_workday(date(2026, 2, 14))

    # If packaging forgets the data folder, the compiled module still imports
    # and falls back to Monday-Friday instead of crashing.
    bare_payload = tmp_path / "bare" / "homework_board"
    bare_payload.mkdir(parents=True)
    py_compile.compile(
        str(source), cfile=str(bare_payload / "holidays.pyc"), doraise=True
    )
    bare = _load_pyc_module(bare_payload / "holidays.pyc", "payload_holidays_bare")
    assert bare.COVERED_YEARS == frozenset()
    assert bare.is_workday(date(2027, 1, 1))  # Friday under Mon-Fri fallback
    assert not bare.is_workday(date(2027, 1, 2))  # Saturday
    assert bare.next_workday(date(2027, 1, 1)) == date(2027, 1, 1)


def test_pyc_payload_package_import_resolves_sibling_holiday_files(tmp_path):
    """A normal ``import homework_board.holidays`` must pick holidays.pyc while
    still finding the sibling ``holidays/`` text directory."""
    source_dir = Path(holidays.__file__).resolve().parent
    payload_root = tmp_path / "payload"
    package_dir = payload_root / "homework_board"
    package_dir.mkdir(parents=True)
    shutil.copytree(Path(HOLIDAY_DATA_DIR), package_dir / "holidays")
    for name in ("__init__.py", "constants.py", "holidays.py"):
        py_compile.compile(
            str(source_dir / name),
            cfile=str(package_dir / (Path(name).stem + ".pyc")),
            doraise=True,
        )
    assert not (package_dir / "holidays.py").exists()
    assert (package_dir / "holidays.pyc").is_file()
    assert (package_dir / "holidays" / "2027.txt").is_file()

    script = (
        "import sys\n"
        f"sys.path.insert(0, {str(payload_root)!r})\n"
        "from datetime import date\n"
        "import homework_board.holidays as h\n"
        "assert h.__file__.endswith('holidays.pyc'), h.__file__\n"
        "print(sorted(h.COVERED_YEARS))\n"
        "print(h.is_workday(date(2027, 1, 1)), h.next_workday(date(2027, 1, 1)))\n"
        "print(h.is_workday(date(2027, 1, 31)))\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr
    assert "[2026, 2027]" in result.stdout
    assert "False 2027-01-04" in result.stdout
    assert "True" in result.stdout
