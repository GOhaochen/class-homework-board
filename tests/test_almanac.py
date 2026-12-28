# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 BD1BWG
"""Unit tests for the offline almanac (lunar calendar, solar terms, Sun position)."""

from __future__ import annotations

import ast
import json
import math
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

import pytest

from homework_board import almanac

BEIJING = almanac.BEIJING_TZ

# Verified against the Hong Kong Observatory Gregorian-Lunar conversion tables
# (T2025c.txt .. T2028c.txt): every lunar month start in 2025-2028.
HKO_MONTH_STARTS = (
    ("2025-01-29", 1, False, "正月"),
    ("2025-02-28", 2, False, "二月"),
    ("2025-03-29", 3, False, "三月"),
    ("2025-04-28", 4, False, "四月"),
    ("2025-05-27", 5, False, "五月"),
    ("2025-06-25", 6, False, "六月"),
    ("2025-07-25", 6, True, "闰六月"),
    ("2025-08-23", 7, False, "七月"),
    ("2025-09-22", 8, False, "八月"),
    ("2025-10-21", 9, False, "九月"),
    ("2025-11-20", 10, False, "十月"),
    ("2025-12-20", 11, False, "冬月"),
    ("2026-01-19", 12, False, "腊月"),
    ("2026-02-17", 1, False, "正月"),
    ("2026-03-19", 2, False, "二月"),
    ("2026-04-17", 3, False, "三月"),
    ("2026-05-17", 4, False, "四月"),
    ("2026-06-15", 5, False, "五月"),
    ("2026-07-14", 6, False, "六月"),
    ("2026-08-13", 7, False, "七月"),
    ("2026-09-11", 8, False, "八月"),
    ("2026-10-10", 9, False, "九月"),
    ("2026-11-09", 10, False, "十月"),
    ("2026-12-09", 11, False, "冬月"),
    ("2027-01-08", 12, False, "腊月"),
    ("2027-02-06", 1, False, "正月"),
    ("2027-03-08", 2, False, "二月"),
    ("2027-04-07", 3, False, "三月"),
    ("2027-05-06", 4, False, "四月"),
    ("2027-06-05", 5, False, "五月"),
    ("2027-07-04", 6, False, "六月"),
    ("2027-08-02", 7, False, "七月"),
    ("2027-09-01", 8, False, "八月"),
    ("2027-09-30", 9, False, "九月"),
    ("2027-10-29", 10, False, "十月"),
    ("2027-11-28", 11, False, "冬月"),
    ("2027-12-28", 12, False, "腊月"),
    ("2028-01-26", 1, False, "正月"),
    ("2028-02-25", 2, False, "二月"),
    ("2028-03-26", 3, False, "三月"),
    ("2028-04-25", 4, False, "四月"),
    ("2028-05-24", 5, False, "五月"),
    ("2028-06-23", 5, True, "闰五月"),
    ("2028-07-22", 6, False, "六月"),
    ("2028-08-20", 7, False, "七月"),
    ("2028-09-19", 8, False, "八月"),
    ("2028-10-18", 9, False, "九月"),
    ("2028-11-16", 10, False, "十月"),
    ("2028-12-16", 11, False, "冬月"),
)

# NAOJ 暦計算室 二十四節気 長期版 (JST - 1h = Beijing time, UTC+8), 2026.
NAOJ_2026_TERMS = {
    "小寒": "2026-01-05 16:23",
    "大寒": "2026-01-20 09:45",
    "立春": "2026-02-04 04:02",
    "雨水": "2026-02-18 23:52",
    "惊蛰": "2026-03-05 21:59",
    "春分": "2026-03-20 22:46",
    "清明": "2026-04-05 02:40",
    "谷雨": "2026-04-20 09:39",
    "立夏": "2026-05-05 19:49",
    "小满": "2026-05-21 08:37",
    "芒种": "2026-06-05 23:48",
    "夏至": "2026-06-21 16:25",
    "小暑": "2026-07-07 09:57",
    "大暑": "2026-07-23 03:13",
    "立秋": "2026-08-07 19:43",
    "处暑": "2026-08-23 10:19",
    "白露": "2026-09-07 22:41",
    "秋分": "2026-09-23 08:05",
    "寒露": "2026-10-08 14:29",
    "霜降": "2026-10-23 17:38",
    "立冬": "2026-11-07 17:52",
    "小雪": "2026-11-22 15:23",
    "大雪": "2026-12-07 10:53",
    "冬至": "2026-12-22 04:50",
}

# Spot checks for the neighbouring years (also from NAOJ, Beijing time).
KEY_TERMS_OTHER_YEARS = {
    (2025, "小寒"): "2025-01-05 10:33",
    (2025, "立春"): "2025-02-03 22:10",
    (2025, "春分"): "2025-03-20 17:01",
    (2025, "夏至"): "2025-06-21 10:42",
    (2025, "秋分"): "2025-09-23 02:19",
    (2025, "冬至"): "2025-12-21 23:03",
    (2027, "小寒"): "2027-01-05 22:10",
    (2027, "立春"): "2027-02-04 09:46",
    (2027, "春分"): "2027-03-21 04:25",
    (2027, "夏至"): "2027-06-21 22:11",
    (2027, "秋分"): "2027-09-23 14:02",
    (2027, "冬至"): "2027-12-22 10:42",
    (2028, "小寒"): "2028-01-06 03:55",
    (2028, "立春"): "2028-02-04 15:31",
    (2028, "春分"): "2028-03-20 10:17",
    (2028, "夏至"): "2028-06-21 04:02",
    (2028, "秋分"): "2028-09-22 19:45",
    (2028, "冬至"): "2028-12-21 16:20",
}


def bj(*args: int) -> datetime:
    return datetime(*args, tzinfo=BEIJING)


def clock_minutes(value: str) -> int:
    hour, minute = value.split(":")
    return int(hour) * 60 + int(minute)


# ---------------------------------------------------------------------------
# Module hygiene
# ---------------------------------------------------------------------------
def test_almanac_is_offline_and_uses_only_stdlib():
    source_path = Path(almanac.__file__)
    source = source_path.read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert imported <= {
        "__future__",
        "dataclasses",
        "datetime",
        "functools",
        "math",
        "re",
        "typing",
        "zoneinfo",
    }
    for forbidden in ("urllib", "requests", "socket", "http://", "https://"):
        assert forbidden not in source


# ---------------------------------------------------------------------------
# Lunar calendar
# ---------------------------------------------------------------------------
def test_lunar_year_2026_dec_28_is_bing_wu_winter_month_twentieth():
    info = almanac.lunar_info(date(2026, 12, 28))
    assert info == {
        "year": 2026,
        "month": 11,
        "day": 20,
        "month_name": "冬月",
        "day_name": "二十",
        "year_ganzhi": "丙午",
        "zodiac": "马",
        "leap": False,
        "text": "农历丙午年冬月二十",
    }


def test_lunar_spring_festival_and_zodiacs():
    # 2026-02-17 is 正月初一 of 丙午 (horse); the day before still belongs to
    # 乙巳 (snake) because the lunar year starts at 春节.
    new_year = almanac.lunar_info(date(2026, 2, 17))
    assert new_year["year"] == 2026
    assert new_year["month"] == 1
    assert new_year["day"] == 1
    assert new_year["month_name"] == "正月"
    assert new_year["day_name"] == "初一"
    assert new_year["year_ganzhi"] == "丙午"
    assert new_year["zodiac"] == "马"
    assert new_year["text"] == "农历丙午年正月初一"

    eve = almanac.lunar_info(date(2026, 2, 16))
    assert eve["year"] == 2025
    assert eve["month"] == 12
    assert eve["day"] == 29
    assert eve["month_name"] == "腊月"
    assert eve["day_name"] == "廿九"
    assert eve["year_ganzhi"] == "乙巳"
    assert eve["zodiac"] == "蛇"
    assert eve["leap"] is False

    assert almanac.lunar_info(date(2025, 1, 29))["text"] == "农历乙巳年正月初一"
    assert almanac.lunar_info(date(2025, 1, 28))["year_ganzhi"] == "甲辰"
    assert almanac.lunar_info(date(2027, 2, 6))["text"] == "农历丁未年正月初一"
    assert almanac.lunar_info(date(2028, 1, 26))["text"] == "农历戊申年正月初一"


@pytest.mark.parametrize(
    ("day", "ganzhi", "zodiac"),
    [
        (date(2020, 1, 25), "庚子", "鼠"),
        (date(2021, 2, 12), "辛丑", "牛"),
        (date(2022, 2, 1), "壬寅", "虎"),
        (date(2023, 1, 22), "癸卯", "兔"),
        (date(2024, 2, 10), "甲辰", "龙"),
        (date(2025, 1, 29), "乙巳", "蛇"),
        (date(2026, 2, 17), "丙午", "马"),
        (date(2027, 2, 6), "丁未", "羊"),
        (date(2028, 1, 26), "戊申", "猴"),
    ],
)
def test_lunar_spring_festival_zodiac_cycle(day, ganzhi, zodiac):
    info = almanac.lunar_info(day)
    assert info["month"] == 1 and info["day"] == 1
    assert info["year_ganzhi"] == ganzhi
    assert info["zodiac"] == zodiac
    assert info["month_name"] == "正月"
    assert info["day_name"] == "初一"


@pytest.mark.parametrize(("iso", "month", "leap", "month_name"), HKO_MONTH_STARTS)
def test_lunar_month_starts_match_hong_kong_observatory(iso, month, leap, month_name):
    info = almanac.lunar_info(date.fromisoformat(iso))
    assert info["day"] == 1
    assert info["month"] == month
    assert info["leap"] is leap
    assert info["month_name"] == month_name
    assert info["day_name"] == "初一"


def test_lunar_leap_months_and_table_edges():
    # 2025 has 闰六月: 六月三十 (2025-07-24) -> 闰六月初一 -> 闰六月廿九 -> 七月初一.
    assert almanac.lunar_info(date(2025, 7, 24))["text"] == "农历乙巳年六月三十"
    leap_first = almanac.lunar_info(date(2025, 7, 25))
    assert leap_first["month"] == 6
    assert leap_first["leap"] is True
    assert leap_first["month_name"] == "闰六月"
    assert leap_first["text"] == "农历乙巳年闰六月初一"
    assert almanac.lunar_info(date(2025, 8, 22))["text"] == "农历乙巳年闰六月廿九"
    assert almanac.lunar_info(date(2025, 8, 23))["text"] == "农历乙巳年七月初一"

    # 2028 has 闰五月.
    assert almanac.lunar_info(date(2028, 6, 22))["text"] == "农历戊申年五月三十"
    leap_2028 = almanac.lunar_info(date(2028, 6, 23))
    assert leap_2028["leap"] is True
    assert leap_2028["month_name"] == "闰五月"
    assert leap_2028["text"] == "农历戊申年闰五月初一"

    # Years without a leap month.
    assert len(almanac.LUNAR_INFO) == 201
    assert almanac._leap_month(2026) == 0
    assert almanac._leap_month(2025) == 6
    assert almanac._leap_month(2028) == 5

    # First and last supported dates.
    assert almanac.lunar_info(date(1900, 1, 31)) == {
        "year": 1900,
        "month": 1,
        "day": 1,
        "month_name": "正月",
        "day_name": "初一",
        "year_ganzhi": "庚子",
        "zodiac": "鼠",
        "leap": False,
        "text": "农历庚子年正月初一",
    }
    last = almanac.lunar_info(date(2100, 12, 31))
    assert last["year"] == 2100
    assert last["month"] == 12
    assert last["month_name"] == "腊月"
    assert last["day_name"] == "初一"
    assert last["year_ganzhi"] == "庚申"


@pytest.mark.parametrize(
    "bad",
    [date(1900, 1, 30), date(1899, 12, 31), date(2101, 1, 1), date(2200, 1, 1)],
)
def test_lunar_info_rejects_dates_outside_1900_2100(bad):
    with pytest.raises(ValueError, match="农历"):
        almanac.lunar_info(bad)


def test_lunar_info_rejects_invalid_input_types():
    with pytest.raises(ValueError, match="日期"):
        almanac.lunar_info("2026-12-28")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="日期"):
        almanac.lunar_info(None)  # type: ignore[arg-type]
    # A datetime is accepted and reduced to its date.
    assert almanac.lunar_info(datetime(2026, 12, 28, 23, 45))["day"] == 20


def test_lunar_day_names_cover_every_day_of_a_month():
    # Walk a whole long lunar month and confirm 初一..三十 appear in order.
    info = almanac.lunar_info(date(2026, 12, 9))  # 冬月初一
    assert info["day"] == 1 and info["month_name"] == "冬月"
    seen = []
    for offset in range(30):
        current = almanac.lunar_info(date(2026, 12, 9) + timedelta(days=offset))
        seen.append(current["day_name"])
    assert seen[0] == "初一"
    assert seen[19] == "二十"
    assert seen[20] == "廿一"
    assert seen[-1] == "三十"  # 2026 冬月 has 30 days (Dec 9 .. Jan 7)


# ---------------------------------------------------------------------------
# Solar terms
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(("name", "expected"), sorted(NAOJ_2026_TERMS.items()))
def test_solar_term_instants_2026_match_naoj(name, expected):
    day = date.fromisoformat(expected[:10])
    info = almanac.solar_term_info(day)
    event = info["today"]
    assert event is not None
    assert event["name"] == name
    assert f"{event['date']} {event['time']}" == expected
    assert info["is_term_day"] is True
    assert info["current"] == event


@pytest.mark.parametrize(
    ("year", "name", "expected"),
    [(year, name, expected) for (year, name), expected in sorted(KEY_TERMS_OTHER_YEARS.items())],
)
def test_solar_term_instants_other_years_match_naoj(year, name, expected):
    day = date.fromisoformat(expected[:10])
    info = almanac.solar_term_info(day)
    assert info["is_term_day"] is True
    assert info["today"] is not None
    assert info["today"]["name"] == name
    assert f"{info['today']['date']} {info['today']['time']}" == expected


def test_solar_term_current_next_and_term_day_semantics():
    # 2026-12-22: 冬至 day.
    winter = almanac.solar_term_info(date(2026, 12, 22))
    assert winter == {
        "current": {"name": "冬至", "date": "2026-12-22", "time": "04:50"},
        "next": {"name": "小寒", "date": "2027-01-05", "time": "22:10"},
        "is_term_day": True,
        "today": {"name": "冬至", "date": "2026-12-22", "time": "04:50"},
    }

    # 2026-12-28: after 冬至, before 小寒.
    between = almanac.solar_term_info(date(2026, 12, 28))
    assert between["current"] == {"name": "冬至", "date": "2026-12-22", "time": "04:50"}
    assert between["next"] == {"name": "小寒", "date": "2027-01-05", "time": "22:10"}
    assert between["is_term_day"] is False
    assert between["today"] is None

    # 2027-01-05: 小寒 day; next is 大寒.
    small_cold = almanac.solar_term_info(date(2027, 1, 5))
    assert small_cold["is_term_day"] is True
    assert small_cold["today"] == {"name": "小寒", "date": "2027-01-05", "time": "22:10"}
    assert small_cold["current"] == small_cold["today"]
    assert small_cold["next"] == {"name": "大寒", "date": "2027-01-20", "time": "15:30"}

    # The day before 冬至 still points at the previous term (大雪).
    before = almanac.solar_term_info(date(2026, 12, 21))
    assert before["is_term_day"] is False
    assert before["current"] == {"name": "大雪", "date": "2026-12-07", "time": "10:53"}
    assert before["next"] == {"name": "冬至", "date": "2026-12-22", "time": "04:50"}

    # Year boundary: 2026-01-01 sees 2025's 冬至; 2026-12-31 sees 2027's 小寒.
    jan_first = almanac.solar_term_info(date(2026, 1, 1))
    assert jan_first["current"] == {"name": "冬至", "date": "2025-12-21", "time": "23:03"}
    assert jan_first["next"] == {"name": "小寒", "date": "2026-01-05", "time": "16:23"}
    dec_last = almanac.solar_term_info(date(2026, 12, 31))
    assert dec_last["current"] == {"name": "冬至", "date": "2026-12-22", "time": "04:50"}
    assert dec_last["next"] == {"name": "小寒", "date": "2027-01-05", "time": "22:10"}

    # 2025-12-21: 冬至 falls at 23:03, still the term day; 2025-12-22 is not.
    assert almanac.solar_term_info(date(2025, 12, 21))["today"] == {
        "name": "冬至",
        "date": "2025-12-21",
        "time": "23:03",
    }
    after_2025 = almanac.solar_term_info(date(2025, 12, 22))
    assert after_2025["is_term_day"] is False
    assert after_2025["current"]["date"] == "2025-12-21"
    assert after_2025["next"]["name"] == "小寒"


def test_every_term_day_advances_to_the_following_term():
    events = []
    for year in (2025, 2026, 2027, 2028):
        for index, name in enumerate(almanac.SOLAR_TERM_NAMES):
            raw = almanac.SOLAR_TERM_TABLE[year][index]
            events.append(
                (
                    date(year, int(raw[0:2]), int(raw[2:4])),
                    name,
                    f"{raw[4:6]}:{raw[6:8]}",
                )
            )
    events.sort()
    assert len(events) == 96
    for index, (day, name, moment) in enumerate(events):
        info = almanac.solar_term_info(day)
        assert info["is_term_day"] is True, day
        assert info["today"] == {"name": name, "date": day.isoformat(), "time": moment}
        assert info["current"] == info["today"]
        if index + 1 < len(events):
            next_day, next_name, next_moment = events[index + 1]
            assert info["next"] == {
                "name": next_name,
                "date": next_day.isoformat(),
                "time": next_moment,
            }


def test_solar_terms_formula_fallback_agrees_with_table():
    # Outside the exact table (e.g. far-future or historic dates) Meeus'
    # series is used.  It must agree with the authoritative table to within a
    # quarter of an hour and always land on the same calendar date.
    worst = 0.0
    for year in range(almanac.SOLAR_TERM_TABLE_START, almanac.SOLAR_TERM_TABLE_END + 1):
        exact = almanac._solar_terms_for_year(year)
        approx = almanac._formula_term_events(year)
        assert len(exact) == len(approx) == 24
        for expected, computed in zip(exact, approx):
            assert expected.name == computed.name
            assert expected.dt.date() == computed.dt.date(), (year, expected.name)
            worst = max(worst, abs((expected.dt - computed.dt).total_seconds()) / 60.0)
    assert worst <= 20.0


def test_solar_terms_work_outside_the_exact_table():
    old = almanac.solar_term_info(date(1900, 1, 31))
    assert old["current"]["name"] == "大寒"
    assert old["current"]["date"].startswith("1900-01-20")
    assert old["next"]["name"] == "立春"
    assert old["next"]["date"].startswith("1900-02-04")
    assert old["is_term_day"] is False

    future = almanac.solar_term_info(date(2100, 12, 31))
    assert future["current"]["name"] == "冬至"
    assert future["current"]["date"].startswith("2100-12-2")
    assert future["next"]["name"] == "小寒"
    assert future["next"]["date"].startswith("2101-01-0")

    # 2018 is before the exact table; the 2019 table still supplies 小寒.
    y2018 = almanac.solar_term_info(date(2018, 12, 24))
    assert y2018["current"]["name"] == "冬至"
    assert y2018["next"] == {"name": "小寒", "date": "2019-01-05", "time": "23:39"}

    # 2036 is after the exact table; 小寒 comes from the Meeus fallback.
    y2036 = almanac.solar_term_info(date(2036, 1, 1))
    assert y2036["current"]["name"] == "冬至"
    assert y2036["next"]["name"] == "小寒"
    assert y2036["next"]["date"] in {"2036-01-05", "2036-01-06"}


# ---------------------------------------------------------------------------
# Solar position
# ---------------------------------------------------------------------------
def test_sun_info_beijing_2026_12_28_night_matches_reference():
    sun = almanac.sun_info(
        date(2026, 12, 28),
        39.9042,
        116.4074,
        now=bj(2026, 12, 28, 22, 45),
    )
    # Values cross-checked against the NOAA solar calculator for Beijing.
    assert sun["declination"] == -23.3
    assert sun["direct_point"] == "南纬23.3°"
    assert sun["noon_altitude"] == 26.8
    assert sun["sunrise"] == "07:35"
    assert sun["sunset"] == "16:56"
    assert sun["solar_noon"] == "12:16"
    assert sun["day_length"] == "09小时21分"
    assert sun["day_length_minutes"] == 561
    assert sun["current_altitude"] == -64.6
    assert sun["current_azimuth"] == 304.1
    assert sun["observed_at"] == "22:45"
    assert sun["is_day"] is False

    # Within the reviewer's tolerance of the hand-checked reference values
    # (07:35 / 16:56 / ~12:15 / ~9h21m / ~26.9 deg / ~-23.2 deg).
    assert abs(clock_minutes(sun["sunrise"]) - clock_minutes("07:35")) <= 2
    assert abs(clock_minutes(sun["sunset"]) - clock_minutes("16:56")) <= 2
    assert abs(clock_minutes(sun["solar_noon"]) - clock_minutes("12:15")) <= 2
    assert abs(sun["day_length_minutes"] - 561) <= 2
    assert abs(sun["declination"] - (-23.2)) <= 0.5
    assert abs(sun["noon_altitude"] - 26.9) <= 0.5


def test_sun_info_daytime_and_non_today_observation_time():
    # Today at 12:16 (near solar noon): sun is up and due south.
    noon_today = almanac.sun_info(
        date(2026, 12, 28),
        39.9042,
        116.4074,
        now=bj(2026, 12, 28, 12, 16),
    )
    assert noon_today["observed_at"] == "12:16"
    assert noon_today["is_day"] is True
    assert noon_today["current_altitude"] == pytest.approx(26.8, abs=0.2)
    assert noon_today["current_azimuth"] == pytest.approx(180.0, abs=1.0)

    # A different day uses local clock 12:00 for the current position.
    other_day = almanac.sun_info(
        date(2026, 12, 28),
        39.9042,
        116.4074,
        now=bj(2026, 12, 27, 22, 45),
    )
    assert other_day["observed_at"] == "12:00"
    assert other_day["is_day"] is True
    assert 25.5 <= other_day["current_altitude"] <= 27.0
    assert 170.0 <= other_day["current_azimuth"] <= 185.0
    # Sunrise/sunset/noon altitude do not depend on the observation clock.
    assert other_day["sunrise"] == "07:35"
    assert other_day["solar_noon"] == "12:16"


def test_sun_info_summer_solstice_beijing():
    sun = almanac.sun_info(
        date(2026, 6, 21),
        39.9042,
        116.4074,
        now=bj(2026, 6, 21, 12, 0),
    )
    assert sun["declination"] == 23.4
    assert sun["direct_point"] == "北纬23.4°"
    assert sun["noon_altitude"] == 73.5
    assert sun["sunrise"] == "04:46"
    assert sun["sunset"] == "19:46"
    assert sun["day_length_minutes"] == 900
    assert sun["day_length"] == "15小时00分"
    assert sun["is_day"] is True
    assert 70.0 <= sun["current_altitude"] <= 74.0


def test_sun_info_other_locations_and_southern_hemisphere():
    # Shanghai on 2026-12-28.
    shanghai = almanac.sun_info(
        date(2026, 12, 28), 31.2304, 121.4737, now=bj(2026, 12, 28, 22, 45)
    )
    assert shanghai["noon_altitude"] == 35.5
    assert shanghai["sunrise"] == "06:52"
    assert shanghai["sunset"] == "16:59"
    assert shanghai["solar_noon"] == "11:55"
    assert shanghai["day_length_minutes"] == 607

    # Sydney is in southern summer on 2026-12-28: high noon Sun, long day.
    sydney = almanac.sun_info(
        date(2026, 12, 28), -33.8688, 151.2093, now=bj(2026, 12, 28, 22, 45)
    )
    assert sydney["noon_altitude"] == 79.4
    assert sydney["day_length_minutes"] == 863
    assert sydney["day_length_minutes"] > 840

    # At local solar noon in the southern hemisphere the Sun is due north
    # (azimuth 0 deg), unlike Beijing where it is due south (180 deg).
    sydney_noon = almanac.sun_info(
        date(2026, 12, 28), -33.8688, 120.0, now=bj(2026, 12, 28, 12, 0)
    )
    assert sydney_noon["observed_at"] == "12:00"
    assert sydney_noon["current_azimuth"] == pytest.approx(0.0, abs=2.0)
    assert sydney_noon["current_altitude"] == pytest.approx(79.4, abs=0.5)


def test_sun_info_equator_and_equinox():
    sun = almanac.sun_info(
        date(2026, 3, 20), 0.0, 116.4074, now=bj(2026, 3, 20, 12, 0)
    )
    # On the equinox the noon Sun is close to the zenith at the equator.
    assert sun["noon_altitude"] >= 89.0
    assert sun["day_length_minutes"] == pytest.approx(720, abs=15)
    assert sun["is_day"] is True


@pytest.mark.parametrize(
    ("day", "latitude", "longitude", "expected_day", "expected_noon"),
    [
        (date(2026, 6, 21), 78.22, 15.65, "极昼", 35.2),  # Svalbard midsummer
        (date(2026, 12, 21), 78.22, 15.65, "极夜", -11.6),  # Svalbard midwinter
        (date(2026, 6, 21), 90.0, 0.0, "极昼", 23.4),  # North Pole summer
        (date(2026, 12, 21), 90.0, 0.0, "极夜", -23.4),  # North Pole winter
        (date(2026, 6, 21), -90.0, 0.0, "极夜", -23.4),  # South Pole winter
        (date(2026, 12, 21), -90.0, 0.0, "极昼", 23.4),  # South Pole summer
    ],
)
def test_polar_day_and_night_are_handled_gracefully(
    day, latitude, longitude, expected_day, expected_noon
):
    sun = almanac.sun_info(day, latitude, longitude, now=bj(2026, 12, 28, 22, 45))
    assert sun["sunrise"] is None
    assert sun["sunset"] is None
    assert sun["day_length"] == expected_day
    assert sun["day_length_minutes"] == (1440 if expected_day == "极昼" else 0)
    assert sun["noon_altitude"] == expected_noon
    assert isinstance(sun["solar_noon"], str) and ":" in sun["solar_noon"]
    assert sun["is_day"] is (expected_day == "极昼")
    # Everything must stay JSON-safe (no NaN/Infinity).
    json.dumps(sun, ensure_ascii=False, allow_nan=False)


def test_polar_fact_mentions_local_polar_condition():
    midsummer = almanac.build_almanac(
        date(2026, 6, 21),
        lat=78.22,
        lon=15.65,
        place="朗伊尔城",
        now=bj(2026, 12, 28, 22, 45),
    )
    assert midsummer["sun"]["day_length"] == "极昼"
    assert "本地正值极昼，太阳整天不落" in midsummer["fact"]
    assert midsummer["fact"].endswith("。")

    midwinter = almanac.build_almanac(
        date(2026, 12, 21),
        lat=78.22,
        lon=15.65,
        place="朗伊尔城",
        now=bj(2026, 12, 28, 22, 45),
    )
    assert midwinter["sun"]["day_length"] == "极夜"
    assert "本地正值极夜，太阳整天不升" in midwinter["fact"]


@pytest.mark.parametrize(
    ("latitude", "longitude"),
    [
        (39.9042, 116.4074),
        (31.2304, 121.4737),
        (-33.8688, 151.2093),
        (0.0, 0.0),
        (64.1466, -21.9426),
        (90.0, 0.0),
        (-90.0, 0.0),
        (0.0, 180.0),
        (0.0, -180.0),
        (89.9, -179.9),
        (-89.9, 179.9),
    ],
)
@pytest.mark.parametrize(
    "day",
    [date(2026, 3, 20), date(2026, 6, 21), date(2026, 9, 23), date(2026, 12, 28)],
)
def test_sun_info_never_produces_nan_or_crashes(latitude, longitude, day):
    sun = almanac.sun_info(day, latitude, longitude, now=bj(2026, 12, 28, 22, 45))
    for key in (
        "declination",
        "noon_altitude",
        "current_altitude",
        "current_azimuth",
        "day_length_minutes",
    ):
        assert math.isfinite(float(sun[key])), (latitude, longitude, day, key, sun[key])
    assert 0.0 <= sun["current_azimuth"] < 360.0
    assert -90.0 <= sun["current_altitude"] <= 90.0
    assert -23.5 <= sun["declination"] <= 23.5
    json.dumps(sun, ensure_ascii=False, allow_nan=False)


@pytest.mark.parametrize(
    ("latitude", "longitude"),
    [(39.9042, 116.4074), (31.2304, 121.4737), (-33.8688, 151.2093), (1.3521, 103.8198)],
)
def test_sunrise_solar_noon_sunset_are_consistent(latitude, longitude):
    for day in (date(2026, 1, 15), date(2026, 3, 20), date(2026, 6, 21), date(2026, 12, 28)):
        sun = almanac.sun_info(day, latitude, longitude, now=bj(2026, 12, 28, 22, 45))
        if sun["sunrise"] is None or sun["sunset"] is None:
            continue
        sunrise = clock_minutes(sun["sunrise"])
        noon = clock_minutes(sun["solar_noon"])
        sunset = clock_minutes(sun["sunset"])
        assert sunrise < noon < sunset, (latitude, longitude, day, sun)
        assert sun["day_length_minutes"] == (sunset - sunrise) % 1440
        hours, minutes = divmod(sun["day_length_minutes"], 60)
        assert sun["day_length"] == f"{hours:02d}小时{minutes:02d}分"
        # Noon altitude must never be below the 12:00 altitude by much.
        assert sun["noon_altitude"] >= sun["current_altitude"] - 0.3


# ---------------------------------------------------------------------------
# build_almanac payload, location handling, season and fact
# ---------------------------------------------------------------------------
def test_build_almanac_contract_for_2026_12_28():
    payload = almanac.build_almanac(date(2026, 12, 28), now=bj(2026, 12, 28, 22, 45))
    assert set(payload) == {
        "date",
        "weekday",
        "weekday_index",
        "is_today",
        "lunar",
        "solar_term",
        "sun",
        "season",
        "fact",
        "location_source",
    }
    assert payload["date"] == "2026-12-28"
    assert payload["weekday"] == "星期一"
    assert payload["weekday_index"] == 1
    assert payload["is_today"] is True
    assert payload["season"] == "冬季"
    assert payload["location_source"] == "北京（默认）"
    assert payload["lunar"] == {
        "year": 2026,
        "month": 11,
        "day": 20,
        "month_name": "冬月",
        "day_name": "二十",
        "year_ganzhi": "丙午",
        "zodiac": "马",
        "leap": False,
        "text": "农历丙午年冬月二十",
    }
    assert payload["solar_term"] == {
        "current": {"name": "冬至", "date": "2026-12-22", "time": "04:50"},
        "next": {"name": "小寒", "date": "2027-01-05", "time": "22:10"},
        "is_term_day": False,
        "today": None,
    }
    sun = payload["sun"]
    assert set(sun) == {
        "place",
        "latitude",
        "longitude",
        "declination",
        "direct_point",
        "noon_altitude",
        "sunrise",
        "sunset",
        "solar_noon",
        "day_length",
        "day_length_minutes",
        "current_altitude",
        "current_azimuth",
        "observed_at",
        "is_day",
    }
    assert sun["place"] == "北京"
    assert sun["latitude"] == 39.9042
    assert sun["longitude"] == 116.4074
    assert sun["declination"] == -23.3
    assert sun["direct_point"] == "南纬23.3°"
    assert sun["noon_altitude"] == 26.8
    assert sun["sunrise"] == "07:35"
    assert sun["sunset"] == "16:56"
    assert sun["solar_noon"] == "12:16"
    assert sun["day_length"] == "09小时21分"
    assert sun["day_length_minutes"] == 561
    assert sun["current_altitude"] == -64.6
    assert sun["current_azimuth"] == 304.1
    assert sun["observed_at"] == "22:45"
    assert sun["is_day"] is False
    assert payload["fact"] == (
        "冬至已过，太阳直射点在南回归线附近，北半球正午太阳高度低、昼短夜长；"
        "此后太阳直射点逐渐北移，北半球白昼将一天天变长。"
    )
    json.dumps(payload, ensure_ascii=False, allow_nan=False)


def test_build_almanac_defaults_to_today_in_beijing_time():
    # 2026-12-28 16:30 UTC is already 2026-12-29 00:30 in Beijing.
    payload = almanac.build_almanac(now=datetime(2026, 12, 28, 16, 30, tzinfo=timezone.utc))
    assert payload["date"] == "2026-12-29"
    assert payload["weekday"] == "星期二"
    assert payload["weekday_index"] == 2
    assert payload["is_today"] is True
    assert payload["solar_term"]["current"]["name"] == "冬至"
    assert payload["solar_term"]["next"]["name"] == "小寒"

    # A naive datetime is interpreted as Beijing wall-clock time.
    naive = almanac.build_almanac(now=datetime(2026, 12, 28, 22, 45))
    assert naive["date"] == "2026-12-28"
    assert naive["sun"]["observed_at"] == "22:45"
    assert almanac.today(datetime(2026, 12, 28, 16, 30, tzinfo=timezone.utc)) == date(
        2026, 12, 29
    )


def test_build_almanac_is_today_depends_on_observation_day():
    payload = almanac.build_almanac(date(2026, 12, 28), now=bj(2026, 12, 29, 9, 0))
    assert payload["is_today"] is False
    assert payload["sun"]["observed_at"] == "12:00"
    assert payload["sun"]["is_day"] is True


def test_build_almanac_location_defaults_and_weather_city():
    payload = almanac.build_almanac(date(2026, 12, 28), now=bj(2026, 12, 28, 22, 45))
    assert payload["sun"]["place"] == "北京"
    assert payload["sun"]["latitude"] == 39.9042
    assert payload["sun"]["longitude"] == 116.4074
    assert payload["location_source"] == "北京（默认）"

    shanghai = almanac.build_almanac(
        date(2026, 12, 28),
        lat="31.2304",
        lon="121.4737",
        place="上海",
        now=bj(2026, 12, 28, 22, 45),
    )
    assert shanghai["sun"]["place"] == "上海"
    assert shanghai["sun"]["latitude"] == 31.2304
    assert shanghai["sun"]["longitude"] == 121.4737
    assert shanghai["location_source"] == "上海（天气城市）"
    assert shanghai["sun"]["noon_altitude"] == 35.5
    assert shanghai["lunar"]["text"] == "农历丙午年冬月二十"

    coords_only = almanac.build_almanac(
        date(2026, 12, 28),
        lat=31.2304,
        lon=121.4737,
        now=bj(2026, 12, 28, 22, 45),
    )
    assert coords_only["sun"]["place"] == "自定义位置"
    assert coords_only["location_source"] == "自定义位置（坐标）"

    place_only = almanac.build_almanac(
        date(2026, 12, 28), place="上海", now=bj(2026, 12, 28, 22, 45)
    )
    assert place_only["sun"]["place"] == "上海"
    assert place_only["location_source"] == "上海（天气城市）"
    assert place_only["sun"]["latitude"] == 39.9042  # coordinates fall back to Beijing


def test_build_almanac_cleans_and_truncates_place():
    messy = almanac.build_almanac(
        date(2026, 12, 28),
        place="\x00 上\n海\x1f\u202e ",
        now=bj(2026, 12, 28, 22, 45),
    )
    assert messy["sun"]["place"] == "上海"
    assert messy["location_source"] == "上海（天气城市）"

    long_place = "很长的地点名称" * 10
    truncated = almanac.build_almanac(
        date(2026, 12, 28),
        lat=31.2304,
        lon=121.4737,
        place=long_place,
        now=bj(2026, 12, 28, 22, 45),
    )
    assert len(truncated["sun"]["place"]) == 40
    assert long_place.startswith(truncated["sun"]["place"])
    assert truncated["location_source"] == long_place[:40] + "（天气城市）"

    # Blank strings behave like "not provided".
    blank = almanac.build_almanac(
        date(2026, 12, 28),
        lat="  ",
        lon="",
        place="   ",
        now=bj(2026, 12, 28, 22, 45),
    )
    assert blank["location_source"] == "北京（默认）"
    assert blank["sun"]["place"] == "北京"


@pytest.mark.parametrize(
    "bad_lat", [91, -91, 90.5, "abc", "nan", "inf", float("nan"), float("inf"), True]
)
def test_build_almanac_rejects_bad_latitude(bad_lat):
    with pytest.raises(ValueError, match="纬度"):
        almanac.build_almanac(date(2026, 12, 28), lat=bad_lat, now=bj(2026, 12, 28, 22, 45))


@pytest.mark.parametrize(
    "bad_lon", [181, -181, 200, "abc", "nan", "inf", float("nan"), float("-inf"), False]
)
def test_build_almanac_rejects_bad_longitude(bad_lon):
    with pytest.raises(ValueError, match="经度"):
        almanac.build_almanac(date(2026, 12, 28), lon=bad_lon, now=bj(2026, 12, 28, 22, 45))


def test_build_almanac_rejects_bad_place_day_and_now():
    with pytest.raises(ValueError, match="地点"):
        almanac.build_almanac(date(2026, 12, 28), place=123)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="农历"):
        almanac.build_almanac(date(1900, 1, 1), now=bj(2026, 12, 28, 22, 45))
    with pytest.raises(ValueError, match="日期"):
        almanac.build_almanac("2026-12-28", now=bj(2026, 12, 28, 22, 45))  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="时间"):
        almanac.build_almanac(date(2026, 12, 28), now="now")  # type: ignore[arg-type]


def test_build_almanac_accepts_boundary_coordinates():
    north = almanac.build_almanac(
        date(2026, 6, 21), lat=90, lon=180, place="北极点", now=bj(2026, 12, 28, 22, 45)
    )
    assert north["sun"]["day_length"] == "极昼"
    assert north["sun"]["latitude"] == 90.0
    assert north["sun"]["longitude"] == 180.0
    south = almanac.build_almanac(
        date(2026, 6, 21), lat=-90, lon=-180, place="南极点", now=bj(2026, 12, 28, 22, 45)
    )
    assert south["sun"]["day_length"] == "极夜"
    assert south["sun"]["latitude"] == -90.0
    assert south["sun"]["longitude"] == -180.0


def test_season_follows_the_24_solar_terms():
    cases = [
        (date(2026, 2, 3), "冬季"),
        (date(2026, 2, 4), "春季"),  # 立春
        (date(2026, 5, 4), "春季"),
        (date(2026, 5, 5), "夏季"),  # 立夏
        (date(2026, 8, 6), "夏季"),
        (date(2026, 8, 7), "秋季"),  # 立秋
        (date(2026, 11, 6), "秋季"),
        (date(2026, 11, 7), "冬季"),  # 立冬
        (date(2027, 1, 5), "冬季"),
        (date(2026, 3, 20), "春季"),
        (date(2026, 6, 21), "夏季"),
        (date(2026, 9, 23), "秋季"),
        (date(2026, 12, 22), "冬季"),
    ]
    for day, expected in cases:
        payload = almanac.build_almanac(day, now=bj(2026, 12, 28, 22, 45))
        assert payload["season"] == expected, day


def test_geographic_fact_changes_with_terms_seasons_and_direct_point():
    now = bj(2026, 12, 28, 22, 45)

    def fact(day: date) -> str:
        return almanac.build_almanac(day, now=now)["fact"]

    winter_after = fact(date(2026, 12, 28))
    assert winter_after == (
        "冬至已过，太阳直射点在南回归线附近，北半球正午太阳高度低、昼短夜长；"
        "此后太阳直射点逐渐北移，北半球白昼将一天天变长。"
    )

    winter_solstice = fact(date(2026, 12, 22))
    assert "今天是冬至" in winter_solstice
    assert "太阳直射南回归线" in winter_solstice
    assert "北移" in winter_solstice

    before_winter = fact(date(2026, 12, 20))
    assert "冬至将至" in before_winter
    assert "南回归线" in before_winter
    assert "转为北移" in before_winter

    summer_solstice = fact(date(2026, 6, 21))
    assert "今天是夏至" in summer_solstice
    assert "太阳直射北回归线" in summer_solstice
    assert "南移" in summer_solstice
    assert "白昼将逐渐变短" in summer_solstice

    after_summer = fact(date(2026, 6, 25))
    assert "夏至已过" in after_summer
    assert "北回归线附近" in after_summer
    assert "昼长夜短" in after_summer
    assert "一天天变短" in after_summer

    spring = fact(date(2026, 3, 20))
    assert "今天是春分" in spring and "直射赤道" in spring and "北移" in spring
    autumn = fact(date(2026, 9, 23))
    assert "今天是秋分" in autumn and "直射赤道" in autumn and "南移" in autumn

    # Generic spring/autumn days: direct point in the northern hemisphere.
    spring_day = fact(date(2026, 4, 15))
    assert "太阳直射点位于北纬9.8°" in spring_day
    assert "北半球正午太阳高度较高、昼长夜短" in spring_day
    assert "继续北移" in spring_day and "白昼渐长" in spring_day

    autumn_day = fact(date(2026, 9, 1))
    assert "太阳直射点位于北纬8.3°" in autumn_day
    assert "继续南移" in autumn_day and "白昼渐短" in autumn_day

    # Term day that is not a solstice/equinox mentions the term and trend.
    great_cold = fact(date(2026, 1, 20))
    assert "今天是大寒" in great_cold
    assert "太阳直射点位于南纬20.1°" in great_cold
    assert "北半球正午太阳高度较低、昼短夜长" in great_cold
    assert "继续北移" in great_cold

    small_cold = fact(date(2027, 1, 5))
    assert "今天是小寒" in small_cold
    assert "南纬22.6°" in small_cold
    assert "继续北移" in small_cold

    # Near the equator the fact says day and night are roughly equal.
    equator_day = fact(date(2026, 3, 10))
    assert "太阳直射点位于赤道附近" in equator_day
    assert "全球各地昼夜大致平分" in equator_day
    assert "继续北移" in equator_day

    # Facts are short (1-2 sentences) and differ across the year.
    samples = {
        date(2026, 1, 20),
        date(2026, 3, 20),
        date(2026, 4, 15),
        date(2026, 6, 21),
        date(2026, 9, 1),
        date(2026, 12, 28),
    }
    facts = {fact(day) for day in samples}
    assert len(facts) == len(samples)
    for text in facts:
        assert text.endswith("。")
        assert 1 <= text.count("。") <= 2


def test_fact_for_southern_hemisphere_remains_globally_accurate():
    # The fact speaks about the northern hemisphere and the subsolar point, so
    # it stays correct for a southern-hemisphere observation point too.
    payload = almanac.build_almanac(
        date(2026, 12, 28),
        lat=-33.8688,
        lon=151.2093,
        place="悉尼",
        now=bj(2026, 12, 28, 22, 45),
    )
    assert payload["sun"]["noon_altitude"] == 79.4
    assert payload["sun"]["day_length_minutes"] == 863
    assert "冬至已过" in payload["fact"]
    assert "北半球正午太阳高度低、昼短夜长" in payload["fact"]
