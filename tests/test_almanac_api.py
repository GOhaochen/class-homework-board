# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 BD1BWG
"""Integration tests for ``GET /api/almanac`` (offline date knowledge card)."""

from __future__ import annotations

import json
import math
import re
import socket
from datetime import date, datetime, timedelta

import pytest

from homework_board import almanac

REMOTE = {"REMOTE_ADDR": "203.0.113.50"}
LAN_REMOTE = {"REMOTE_ADDR": "192.168.10.99"}

TOP_LEVEL_KEYS = {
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
LUNAR_KEYS = {
    "year",
    "month",
    "day",
    "month_name",
    "day_name",
    "year_ganzhi",
    "zodiac",
    "leap",
    "text",
}
SOLAR_TERM_KEYS = {"current", "next", "is_term_day", "today"}
TERM_KEYS = {"name", "date", "time"}
SUN_KEYS = {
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


def get_json(client, query: str = "", **kwargs):
    response = client.get(f"/api/almanac{query}", **kwargs)
    assert response.status_code == 200, response.get_data(as_text=True)
    return response, response.get_json()


def test_almanac_api_returns_full_contract_for_known_date(client):
    response, payload = get_json(client, "?date=2026-12-28")
    assert response.mimetype == "application/json"
    assert response.headers["Cache-Control"] == "no-store"
    assert set(payload) == TOP_LEVEL_KEYS
    assert set(payload["lunar"]) == LUNAR_KEYS
    assert set(payload["solar_term"]) == SOLAR_TERM_KEYS
    assert set(payload["solar_term"]["current"]) == TERM_KEYS
    assert set(payload["solar_term"]["next"]) == TERM_KEYS
    assert set(payload["sun"]) == SUN_KEYS

    assert payload["date"] == "2026-12-28"
    assert payload["weekday"] == "星期一"
    assert payload["weekday_index"] == 1
    assert payload["season"] == "冬季"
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
    assert payload["fact"] == (
        "冬至已过，太阳直射点在南回归线附近，北半球正午太阳高度低、昼短夜长；"
        "此后太阳直射点逐渐北移，北半球白昼将一天天变长。"
    )

    # Request with no location parameters -> default Beijing.
    sun = payload["sun"]
    assert sun["place"] == "北京"
    assert sun["latitude"] == 39.9042
    assert sun["longitude"] == 116.4074
    assert payload["location_source"] == "北京（默认）"
    assert sun["declination"] == -23.3
    assert sun["direct_point"] == "南纬23.3°"
    assert sun["noon_altitude"] == 26.8
    assert sun["sunrise"] == "07:35"
    assert sun["sunset"] == "16:56"
    assert sun["solar_noon"] == "12:16"
    assert sun["day_length"] == "09小时21分"
    assert sun["day_length_minutes"] == 561

    # Current altitude/azimuth depend on whether the test machine's "today"
    # is 2026-12-28; the observation timestamp rule is deterministic either way.
    today_iso = almanac.today().isoformat()
    assert payload["is_today"] is (today_iso == "2026-12-28")
    if payload["is_today"]:
        assert re.fullmatch(r"\d{2}:\d{2}", sun["observed_at"])
        assert isinstance(sun["is_day"], bool)
        assert -90.0 <= sun["current_altitude"] <= 90.0
    else:
        assert sun["observed_at"] == "12:00"
        assert sun["is_day"] is True
        assert 26.0 <= sun["current_altitude"] <= 27.5
        assert 170.0 <= sun["current_azimuth"] <= 185.0
    assert 0.0 <= sun["current_azimuth"] < 360.0

    # JSON types: numbers are numbers, flags are booleans, no NaN/Infinity.
    assert isinstance(payload["lunar"]["year"], int)
    assert isinstance(payload["lunar"]["month"], int)
    assert isinstance(payload["lunar"]["day"], int)
    assert isinstance(payload["lunar"]["leap"], bool)
    assert isinstance(payload["solar_term"]["is_term_day"], bool)
    assert isinstance(payload["sun"]["day_length_minutes"], int)
    assert isinstance(payload["is_today"], bool)
    for value in (
        sun["latitude"],
        sun["longitude"],
        sun["declination"],
        sun["noon_altitude"],
        sun["current_altitude"],
        sun["current_azimuth"],
    ):
        assert isinstance(value, (int, float)) and not isinstance(value, bool)
        assert math.isfinite(float(value))
    raw = response.get_data(as_text=True)
    assert "NaN" not in raw and "Infinity" not in raw
    json.loads(raw)


def test_almanac_api_default_date_is_today_in_beijing(client):
    before = almanac.today()
    response, payload = get_json(client)
    after = almanac.today()
    assert payload["date"] in {before.isoformat(), after.isoformat()}
    assert payload["is_today"] is True
    assert payload["location_source"] == "北京（默认）"
    assert payload["sun"]["place"] == "北京"
    assert re.fullmatch(r"\d{2}:\d{2}", payload["sun"]["observed_at"])
    assert set(payload) == TOP_LEVEL_KEYS
    assert response.headers["Cache-Control"] == "no-store"
    # Explicit empty parameters behave like omitted ones.
    _, empty = get_json(client, "?date=&lat=&lon=&place=")
    assert empty["date"] == payload["date"]
    assert empty["location_source"] == "北京（默认）"
    assert empty["sun"]["observed_at"] == payload["sun"]["observed_at"]


def test_almanac_api_known_lunar_and_term_dates(client):
    _, spring = get_json(client, "?date=2026-02-17")
    assert spring["lunar"] == {
        "year": 2026,
        "month": 1,
        "day": 1,
        "month_name": "正月",
        "day_name": "初一",
        "year_ganzhi": "丙午",
        "zodiac": "马",
        "leap": False,
        "text": "农历丙午年正月初一",
    }
    assert spring["solar_term"]["current"] == {
        "name": "立春",
        "date": "2026-02-04",
        "time": "04:02",
    }
    assert spring["solar_term"]["next"] == {
        "name": "雨水",
        "date": "2026-02-18",
        "time": "23:52",
    }
    assert spring["solar_term"]["is_term_day"] is False
    assert spring["season"] == "春季"

    _, new_year_2025 = get_json(client, "?date=2025-01-29")
    assert new_year_2025["lunar"]["text"] == "农历乙巳年正月初一"
    assert new_year_2025["lunar"]["year_ganzhi"] == "乙巳"
    assert new_year_2025["lunar"]["zodiac"] == "蛇"

    _, leap_month = get_json(client, "?date=2025-07-25")
    assert leap_month["lunar"]["leap"] is True
    assert leap_month["lunar"]["month_name"] == "闰六月"
    assert leap_month["lunar"]["text"] == "农历乙巳年闰六月初一"

    _, leap_2028 = get_json(client, "?date=2028-06-23")
    assert leap_2028["lunar"]["leap"] is True
    assert leap_2028["lunar"]["month_name"] == "闰五月"

    _, winter_day = get_json(client, "?date=2026-12-22")
    assert winter_day["lunar"]["month_name"] == "冬月"
    assert winter_day["lunar"]["day_name"] == "十四"
    assert winter_day["solar_term"] == {
        "current": {"name": "冬至", "date": "2026-12-22", "time": "04:50"},
        "next": {"name": "小寒", "date": "2027-01-05", "time": "22:10"},
        "is_term_day": True,
        "today": {"name": "冬至", "date": "2026-12-22", "time": "04:50"},
    }
    assert winter_day["season"] == "冬季"

    _, small_cold = get_json(client, "?date=2027-01-05")
    assert small_cold["solar_term"] == {
        "current": {"name": "小寒", "date": "2027-01-05", "time": "22:10"},
        "next": {"name": "大寒", "date": "2027-01-20", "time": "15:30"},
        "is_term_day": True,
        "today": {"name": "小寒", "date": "2027-01-05", "time": "22:10"},
    }
    assert small_cold["fact"].startswith("今天是小寒，")

    _, summer = get_json(client, "?date=2026-06-21")
    assert summer["solar_term"]["today"] == {
        "name": "夏至",
        "date": "2026-06-21",
        "time": "16:25",
    }
    assert "今天是夏至" in summer["fact"]
    assert "北回归线" in summer["fact"]

    _, before_winter = get_json(client, "?date=2026-12-20")
    assert "冬至将至" in before_winter["fact"]

    _, year_end = get_json(client, "?date=2026-12-31")
    assert year_end["solar_term"]["current"]["name"] == "冬至"
    assert year_end["solar_term"]["next"] == {
        "name": "小寒",
        "date": "2027-01-05",
        "time": "22:10",
    }

    # Supported table edges still answer with the full contract.
    _, first = get_json(client, "?date=1900-01-31")
    assert first["lunar"]["text"] == "农历庚子年正月初一"
    assert first["solar_term"]["current"]["name"] == "大寒"
    _, last = get_json(client, "?date=2100-12-31")
    assert last["lunar"]["month_name"] == "腊月"
    assert last["lunar"]["day_name"] == "初一"
    assert last["solar_term"]["next"]["name"] == "小寒"


def test_almanac_api_location_parameters(client):
    _, shanghai = get_json(
        client, "?date=2026-12-28&lat=31.2304&lon=121.4737&place=上海"
    )
    assert shanghai["sun"]["place"] == "上海"
    assert shanghai["sun"]["latitude"] == 31.2304
    assert shanghai["sun"]["longitude"] == 121.4737
    assert shanghai["location_source"] == "上海（天气城市）"
    assert shanghai["sun"]["noon_altitude"] == 35.5
    assert shanghai["sun"]["day_length_minutes"] == 607
    assert shanghai["lunar"]["text"] == "农历丙午年冬月二十"

    # Coordinates only -> generic label.
    _, coords_only = get_json(client, "?date=2026-12-28&lat=31.2304&lon=121.4737")
    assert coords_only["sun"]["place"] == "自定义位置"
    assert coords_only["location_source"] == "自定义位置（坐标）"
    assert coords_only["sun"]["noon_altitude"] == 35.5

    # Southern hemisphere (Sydney in summer).
    _, sydney = get_json(
        client, "?date=2026-12-28&lat=-33.8688&lon=151.2093&place=悉尼"
    )
    assert sydney["sun"]["place"] == "悉尼"
    assert sydney["location_source"] == "悉尼（天气城市）"
    assert sydney["sun"]["noon_altitude"] == 79.4
    assert sydney["sun"]["day_length_minutes"] == 863

    # Place with control characters / over-long text is cleaned and truncated.
    _, messy = get_json(
        client, "?date=2026-12-28&lat=31.2304&lon=121.4737&place=%00%E4%B8%8A%0A%E6%B5%B7%1F"
    )
    assert messy["sun"]["place"] == "上海"
    assert messy["location_source"] == "上海（天气城市）"

    long_place = "地点" * 30
    response = client.get(
        "/api/almanac",
        query_string={"date": "2026-12-28", "lat": "31.2304", "lon": "121.4737", "place": long_place},
    )
    assert response.status_code == 200
    long_payload = response.get_json()
    assert len(long_payload["sun"]["place"]) == 40
    assert long_payload["location_source"] == long_place[:40] + "（天气城市）"

    # Valid extreme coordinates do not crash.
    for lat, lon in ((90, 180), (-90, -180), (0, 0), (90, 0), (-90, 0)):
        _, polar = get_json(client, f"?date=2026-06-21&lat={lat}&lon={lon}")
        assert polar["sun"]["latitude"] == float(lat)
        assert polar["sun"]["longitude"] == float(lon)
        assert isinstance(polar["fact"], str)


@pytest.mark.parametrize(
    ("query", "needle"),
    [
        ("?date=2026-13-01", "日期"),
        ("?date=2026-02-30", "日期"),
        ("?date=2026-00-10", "日期"),
        ("?date=2026/12/28", "日期"),
        ("?date=2026-2-3", "日期"),
        ("?date=2026-12-28T00:00:00", "日期"),
        ("?date=not-a-date", "日期"),
        ("?date=1900-01-01", "农历"),
        ("?date=1900-01-30", "农历"),
        ("?date=1899-12-31", "农历"),
        ("?date=2101-01-01", "农历"),
        ("?date=2200-01-01", "农历"),
        ("?date=2026-12-28&lat=91", "纬度"),
        ("?date=2026-12-28&lat=-90.1", "纬度"),
        ("?date=2026-12-28&lat=abc", "纬度"),
        ("?date=2026-12-28&lat=nan", "纬度"),
        ("?date=2026-12-28&lat=inf", "纬度"),
        ("?date=2026-12-28&lat=39.9&lon=181", "经度"),
        ("?date=2026-12-28&lat=39.9&lon=-180.1", "经度"),
        ("?date=2026-12-28&lat=39.9&lon=abc", "经度"),
        ("?date=2026-12-28&lat=39.9&lon=-Infinity", "经度"),
    ],
)
def test_almanac_api_rejects_invalid_parameters(client, query, needle):
    response = client.get(f"/api/almanac{query}")
    assert response.status_code == 400, (query, response.get_data(as_text=True))
    assert response.mimetype == "application/json"
    body = response.get_json()
    assert set(body) == {"error"}
    assert needle in body["error"], body
    assert "家长页" not in body["error"]


def test_almanac_api_requires_local_request(client):
    remote = client.get("/api/almanac?date=2026-12-28", environ_base=REMOTE)
    assert remote.status_code == 403
    assert remote.get_json()["code"] == "local_only"
    assert "本机" in remote.get_json()["error"]

    lan = client.get("/api/almanac?date=2026-12-28", environ_base=LAN_REMOTE)
    assert lan.status_code == 403
    assert lan.get_json()["code"] == "local_only"


def test_almanac_api_works_offline_without_network_calls(client, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("almanac must not touch the network")

    monkeypatch.setattr(socket, "socket", forbidden)
    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(socket, "getaddrinfo", forbidden)

    response = client.get("/api/almanac?date=2026-12-28&lat=39.9042&lon=116.4074&place=北京")
    assert response.status_code == 200
    payload = response.get_json()
    assert payload["lunar"]["text"] == "农历丙午年冬月二十"
    assert payload["sun"]["sunrise"] == "07:35"


def test_almanac_api_ignores_unknown_query_parameters(client):
    _, payload = get_json(client, "?date=2026-12-28&foo=bar&scope=all")
    assert payload["date"] == "2026-12-28"
    assert payload["lunar"]["text"] == "农历丙午年冬月二十"


def test_almanac_api_weekday_matches_calendar(client):
    # 2026-12-28 Monday .. 2027-01-03 Sunday.
    start = date(2026, 12, 28)
    names = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]
    for offset, name in enumerate(names):
        day = start + timedelta(days=offset)
        _, payload = get_json(client, f"?date={day.isoformat()}")
        assert payload["weekday"] == name
        assert payload["weekday_index"] == offset + 1
        assert payload["date"] == day.isoformat()
        assert payload["is_today"] is (day == almanac.today())


def test_almanac_api_response_is_cacheable_only_as_no_store(client):
    for query in ("", "?date=2026-12-28", "?date=2026-12-28&lat=31.2304&lon=121.4737&place=上海"):
        response = client.get(f"/api/almanac{query}")
        assert response.status_code == 200
        assert "no-store" in response.headers["Cache-Control"]
        assert response.headers["X-Content-Type-Options"] == "nosniff"


def test_almanac_api_repeated_calls_are_consistent(client):
    _, first = get_json(client, "?date=2026-12-28&lat=31.2304&lon=121.4737&place=上海")
    _, second = get_json(client, "?date=2026-12-28&lat=31.2304&lon=121.4737&place=上海")
    # Deterministic fields are identical; current position may roll over a minute.
    for key in ("date", "weekday", "weekday_index", "lunar", "solar_term", "season", "fact"):
        assert first[key] == second[key]
    for key in (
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
    ):
        assert first["sun"][key] == second["sun"][key]
    assert first["location_source"] == second["location_source"]


def test_almanac_api_does_not_leak_into_settings_or_board(client):
    _, payload = get_json(client, "?date=2026-12-28&place=上海&lat=31.2304&lon=121.4737")
    assert payload["sun"]["place"] == "上海"
    settings = client.get("/api/settings").get_json()
    # Query parameters are read-only: they must not be persisted.
    assert settings["weather_city"] == ""
    board = client.get("/api/board").get_json()
    assert board["settings"]["weather_city"] == ""
