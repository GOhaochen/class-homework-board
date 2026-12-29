# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 BD1BWG
"""Tests for the optional Open-Meteo weather service (current + 3-day forecast).

No test touches the real network: every ``WeatherService`` gets an injected
``get_json`` callable, an injected clock and a pinned local calendar date
(``today``) so midnight-boundary behaviour is fully deterministic.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from urllib.parse import parse_qs, urlparse

from homework_board.weather import (
    FORECAST_DAYS,
    WEEKDAY_NAMES,
    WeatherService,
    _parse_forecast,
    condition_for_code,
)

WEEKDAYS = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")
#: Fixed reference "today" for the default mock payload dates.
PINNED_TODAY = date(2026, 12, 29)


def weekday_for(day: date) -> str:
    return WEEKDAYS[day.weekday()]


def pinned_today() -> date:
    return PINNED_TODAY


def ipwho_payload():
    return {
        "success": True,
        "city": "北京",
        "region": "北京市",
        "country": "中国",
        "latitude": 39.9,
        "longitude": 116.4,
    }


def open_meteo_payload(
    *,
    times=("2026-12-29", "2026-12-30", "2026-12-31"),
    codes=(0, 61, 3),
    highs=(9.44, 7.26, 5.0),
    lows=(-1.24, 0.04, -3.56),
    precips=(10, 80, 42),
    temperature=7.24,
):
    return {
        "current": {
            "temperature_2m": temperature,
            "apparent_temperature": 4.1,
            "weather_code": 2,
            "is_day": 1,
            "relative_humidity_2m": 50,
        },
        "daily": {
            "time": list(times),
            "weather_code": list(codes),
            "temperature_2m_max": list(highs),
            "temperature_2m_min": list(lows),
            "precipitation_probability_max": list(precips),
        },
    }


def write_legacy_cache(
    path,
    *,
    key="auto",
    location=None,
    weather=None,
    fetched_at=1_000_000.0 - 60,
):
    """Write a pre-v1.5 weather cache that has no ``forecast`` field."""
    cache = {
        "key": key,
        "location": location
        or {
            "name": "北京",
            "region": "北京市",
            "country": "中国",
            "latitude": 39.9,
            "longitude": 116.4,
        },
        "location_fetched_at": fetched_at,
        "weather": weather
        or {
            "temperature": 7.2,
            "apparent_temperature": 4.1,
            "humidity": 50,
            "high": 9.4,
            "low": -1.2,
            "weather_code": 2,
            "condition": "多云",
            "category": "cloud",
            "is_day": True,
        },
        "weather_fetched_at": fetched_at,
    }
    path.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
    return cache


def cache_weather(forecast=None, *, temperature=7.2):
    """Cached weather payload; pass *forecast* to include the v1.5 field."""
    weather = {
        "temperature": temperature,
        "apparent_temperature": 4.1,
        "humidity": 50,
        "high": 9.4,
        "low": -1.2,
        "weather_code": 2,
        "condition": "多云",
        "category": "cloud",
        "is_day": True,
    }
    if forecast is not None:
        weather["forecast"] = forecast
    return weather


def forecast_entry(day: date, *, high=9.0, low=1.0, condition="晴", category="sun"):
    return {
        "date": day.isoformat(),
        "weekday": weekday_for(day),
        "condition": condition,
        "category": category,
        "high": high,
        "low": low,
        "precipitation_probability": 10,
    }


def test_wmo_conditions_are_localised():
    assert condition_for_code(0) == ("晴", "sun")
    assert condition_for_code(2) == ("多云", "cloud")
    assert condition_for_code(45) == ("雾", "fog")
    assert condition_for_code(65) == ("大雨", "rain")
    assert condition_for_code(75) == ("大雪", "snow")
    assert condition_for_code(95) == ("雷雨", "thunder")
    assert condition_for_code("unknown")[0] == "天气"


def test_weekday_names_cover_monday_to_sunday():
    assert WEEKDAY_NAMES == ("周一", "周二", "周三", "周四", "周五", "周六", "周日")
    assert weekday_for(date(2026, 12, 28)) == "周一"
    assert weekday_for(date(2026, 12, 29)) == "周二"
    assert weekday_for(date(2027, 1, 3)) == "周日"


def test_weather_caches_location_weather_and_three_day_forecast(tmp_path):
    calls: list[str] = []
    clock = [1_000_000.0]

    def get_json(url: str):
        calls.append(url)
        if "ipwho.is" in url:
            return ipwho_payload()
        if "api.open-meteo.com" in url:
            return open_meteo_payload()
        raise AssertionError(url)

    service = WeatherService(
        tmp_path / "weather-cache.json",
        get_json=get_json,
        now=lambda: clock[0],
        today=pinned_today,
    )
    first = service.get("")
    assert first["available"] is True
    assert first["city"] == "北京"
    assert first["temperature"] == 7.2
    assert first["condition"] == "多云"
    assert first["high"] == 9.4
    assert first["low"] == -1.2
    assert first["stale"] is False
    assert len(calls) == 2

    # The Open-Meteo request asks for 3 forecast days and all daily fields.
    forecast_url = next(item for item in calls if "api.open-meteo.com" in item)
    query = parse_qs(urlparse(forecast_url).query)
    assert query["forecast_days"] == [str(FORECAST_DAYS)] == ["3"]
    daily_fields = query["daily"][0].split(",")
    assert daily_fields == [
        "weather_code",
        "temperature_2m_max",
        "temperature_2m_min",
        "precipitation_probability_max",
    ]
    assert "weather_code" in query["current"][0]
    assert query["timezone"] == ["auto"]

    # Three forecast entries starting today, weekdays derived from the dates.
    assert first["forecast"] == [
        {
            "date": "2026-12-29",
            "weekday": "周二",
            "condition": "晴",
            "category": "sun",
            "high": 9.4,
            "low": -1.2,
            "precipitation_probability": 10,
        },
        {
            "date": "2026-12-30",
            "weekday": "周三",
            "condition": "小雨",
            "category": "rain",
            "high": 7.3,
            "low": 0.0,
            "precipitation_probability": 80,
        },
        {
            "date": "2026-12-31",
            "weekday": "周四",
            "condition": "阴",
            "category": "cloud",
            "high": 5.0,
            "low": -3.6,
            "precipitation_probability": 42,
        },
    ]

    # Cache stores the forecast so fresh reads keep returning it.
    saved = json.loads((tmp_path / "weather-cache.json").read_text(encoding="utf-8"))
    assert len(saved["weather"]["forecast"]) == 3

    # Still fresh: no network calls.
    calls.clear()
    cached = service.get("")
    assert cached["temperature"] == 7.2
    assert cached["forecast"] == first["forecast"]
    assert calls == []

    # Weather expires before the 24h location cache.
    clock[0] += 16 * 60
    calls.clear()
    refreshed = service.get("")
    assert refreshed["temperature"] == 7.2
    assert len(refreshed["forecast"]) == 3
    assert len(calls) == 1
    assert "api.open-meteo.com" in calls[0]

    # force=true starts a fetch even inside the TTL.
    calls.clear()
    service.get("", force=True)
    assert len(calls) == 1


def test_weather_city_uses_geocoding_and_failure_hides_weather(tmp_path):
    calls: list[str] = []

    def get_json(url: str):
        calls.append(url)
        if "geocoding-api.open-meteo.com" in url:
            return {
                "results": [
                    {
                        "name": "上海",
                        "admin1": "上海市",
                        "country": "中国",
                        "latitude": 31.2,
                        "longitude": 121.4,
                    }
                ]
            }
        if "api.open-meteo.com" in url:
            payload = open_meteo_payload()
            payload["current"] = {
                "temperature_2m": 12.0,
                "climate": None,
                "weather_code": 0,
                "is_day": 0,
            }
            return payload
        raise AssertionError(url)

    service = WeatherService(
        tmp_path / "weather.json",
        get_json=get_json,
        now=lambda: 1000.0,
        today=pinned_today,
    )
    city = service.get("上海")
    assert city["available"] is True
    assert city["city"] == "上海"
    assert city["forecast"][0]["condition"] == "晴"
    assert any("geocoding-api.open-meteo.com" in item for item in calls)
    assert not any("ipwho.is" in item for item in calls)

    def broken(_url: str):
        raise OSError("offline")

    offline = WeatherService(
        tmp_path / "other.json",
        get_json=broken,
        now=lambda: 1000.0,
        today=pinned_today,
    )
    assert offline.get("") == {
        "available": False,
        "reason": "天气暂时不可用。",
        "forecast": [],
    }


def test_forecast_handles_missing_and_abnormal_daily_values(tmp_path):
    created: list[int] = []

    def make_service(daily):
        created.append(len(created))
        payload = open_meteo_payload()
        payload["daily"] = daily

        def get_json(url: str):
            if "ipwho.is" in url:
                return ipwho_payload()
            return payload

        return WeatherService(
            tmp_path / f"weather-{created[-1]}.json",
            get_json=get_json,
            now=lambda: 1000.0,
            today=pinned_today,
        )

    # Malformed / out-of-range daily values never crash the parser.
    service = make_service(
        {
            "time": ["2026-12-29", "2026-12-30", "2026-12-31"],
            "weather_code": [2, None, 999],
            "temperature_2m_max": [12.56, "bad", None],
            "temperature_2m_min": [3.0, float("nan"), 0.0],
            "precipitation_probability_max": [30, 150, "x"],
        }
    )
    payload = service.get("")
    assert payload["available"] is True
    assert payload["forecast"] == [
        {
            "date": "2026-12-29",
            "weekday": "周二",
            "condition": "多云",
            "category": "cloud",
            "high": 12.6,
            "low": 3.0,
            "precipitation_probability": 30,
        },
        {
            "date": "2026-12-30",
            "weekday": "周三",
            "condition": "天气",
            "category": "unknown",
            "high": None,
            "low": None,
            "precipitation_probability": 100,  # clamped to 0..100
        },
        {
            "date": "2026-12-31",
            "weekday": "周四",
            "condition": "天气",
            "category": "unknown",
            "high": None,
            "low": 0.0,
            "precipitation_probability": None,
        },
    ]
    assert payload["high"] == 12.6
    assert payload["low"] == 3.0

    # Missing ``time`` falls back to today, today+1, today+2.
    today = PINNED_TODAY
    partial = make_service(
        {
            "temperature_2m_max": [11.0],
            "temperature_2m_min": [2.0],
        }
    ).get("")
    forecast = partial["forecast"]
    assert len(forecast) == 3
    assert [item["date"] for item in forecast] == [
        (today + timedelta(days=offset)).isoformat() for offset in range(3)
    ]
    assert [item["weekday"] for item in forecast] == [
        weekday_for(today + timedelta(days=offset)) for offset in range(3)
    ]
    assert [item["high"] for item in forecast] == [11.0, None, None]
    assert [item["low"] for item in forecast] == [2.0, None, None]
    assert [item["precipitation_probability"] for item in forecast] == [None] * 3
    assert [item["condition"] for item in forecast] == ["天气"] * 3
    assert [item["category"] for item in forecast] == ["unknown"] * 3

    # A response with no daily block at all returns an empty forecast.
    empty_daily = make_service({})
    # ``make_service`` replaces ``daily``; drop the key entirely as well.
    payload = open_meteo_payload()
    payload.pop("daily")

    def get_json_no_daily(url: str):
        if "ipwho.is" in url:
            return ipwho_payload()
        return payload

    no_daily = WeatherService(
        tmp_path / "no-daily.json",
        get_json=get_json_no_daily,
        now=lambda: 1000.0,
        today=pinned_today,
    ).get("")
    assert no_daily["available"] is True
    assert no_daily["forecast"] == []
    assert no_daily["high"] is None
    assert no_daily["low"] is None
    assert empty_daily.get("")["forecast"] == []

    # Invalid times are skipped; out-of-order/duplicate dates are pushed
    # forward so the emitted list stays chronological and never starts before
    # today.
    today = PINNED_TODAY
    odd_times = make_service(
        {
            "time": [
                "not-a-date",
                (today + timedelta(days=1)).isoformat(),
                today.isoformat(),
            ],
            "weather_code": [0, 0, 0],
            "temperature_2m_max": [1.0, 2.0, 3.0],
            "temperature_2m_min": [0.0, 0.0, 0.0],
            "precipitation_probability_max": [0, 0, 0],
        }
    ).get("")
    assert [item["date"] for item in odd_times["forecast"]] == [
        "2026-12-30",
        "2026-12-31",  # 2026-12-29 was out of order, so it moved to +2
    ]
    assert [item["high"] for item in odd_times["forecast"]] == [2.0, 3.0]
    assert all(item["weekday"] == weekday_for(date.fromisoformat(item["date"])) for item in odd_times["forecast"])


def test_legacy_cache_without_forecast_is_treated_as_stale(tmp_path):
    cache_path = tmp_path / "weather-cache.json"
    write_legacy_cache(cache_path)
    calls: list[str] = []

    def get_json(url: str):
        calls.append(url)
        if "api.open-meteo.com" in url:
            return open_meteo_payload(temperature=8.5)
        raise AssertionError(url)

    service = WeatherService(
        cache_path,
        get_json=get_json,
        now=lambda: 1_000_000.0,
        today=pinned_today,
    )
    result = service.get("")
    # The cached location is still fresh, but the weather lacked ``forecast``,
    # so only the forecast endpoint is called to refresh it.
    assert len(calls) == 1
    assert "api.open-meteo.com" in calls[0]
    assert result["available"] is True
    assert result["stale"] is False
    assert result["temperature"] == 8.5
    assert [item["date"] for item in result["forecast"]] == [
        "2026-12-29",
        "2026-12-30",
        "2026-12-31",
    ]
    saved = json.loads(cache_path.read_text(encoding="utf-8"))
    assert len(saved["weather"]["forecast"]) == 3

    # A legacy cache with an explicit ``forecast: None`` is stale as well.
    legacy_path = tmp_path / "null-forecast.json"
    cache = write_legacy_cache(legacy_path)
    cache["weather"]["forecast"] = None
    legacy_path.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
    calls.clear()
    refreshed = WeatherService(
        legacy_path,
        get_json=get_json,
        now=lambda: 1_000_000.0,
        today=pinned_today,
    ).get("")
    assert len(calls) == 1
    assert len(refreshed["forecast"]) == 3

    # A cache with ``forecast: []`` is considered fresh (do not loop on a
    # partial upstream response).
    partial_path = tmp_path / "empty-forecast.json"
    cache = write_legacy_cache(partial_path)
    cache["weather"]["forecast"] = []
    partial_path.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
    calls.clear()
    kept = WeatherService(
        partial_path,
        get_json=get_json,
        now=lambda: 1_000_000.0,
        today=pinned_today,
    ).get("")
    assert calls == []
    assert kept["forecast"] == []
    assert kept["stale"] is False


def test_failed_refresh_returns_stale_weather_and_old_or_empty_forecast(tmp_path):
    def broken(_url: str):
        raise OSError("offline")

    # The cache falls outside the 15-minute weather TTL but its location is
    # still inside the 24-hour location TTL, so the refresh attempt fails.
    later = 1_000_000.0 + 1000

    # Legacy cache without forecast + failed fetch: stale current data is
    # returned with an empty forecast list so the UI never breaks.
    legacy_path = tmp_path / "legacy.json"
    write_legacy_cache(legacy_path)
    legacy = WeatherService(
        legacy_path, get_json=broken, now=lambda: later, today=pinned_today
    ).get("")
    assert legacy["available"] is True
    assert legacy["stale"] is True
    assert legacy["temperature"] == 7.2
    assert legacy["forecast"] == []
    assert legacy["city"] == "北京"

    # New cache with a stored forecast + failed fetch: the old forecast is
    # preserved along with the stale current conditions.
    stored_forecast = [
        {
            "date": "2026-12-29",
            "weekday": "周二",
            "condition": "晴",
            "category": "sun",
            "high": 9.4,
            "low": -1.2,
            "precipitation_probability": 10,
        },
        {
            "date": "2026-12-30",
            "weekday": "周三",
            "condition": "小雨",
            "category": "rain",
            "high": 7.3,
            "low": 0.0,
            "precipitation_probability": 80,
        },
        {
            "date": "2026-12-31",
            "weekday": "周四",
            "condition": "阴",
            "category": "cloud",
            "high": 5.0,
            "low": -3.6,
            "precipitation_probability": 42,
        },
    ]
    fresh_path = tmp_path / "fresh.json"
    cache = write_legacy_cache(fresh_path)
    cache["weather"]["forecast"] = stored_forecast
    fresh_path.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
    stale = WeatherService(
        fresh_path, get_json=broken, now=lambda: later, today=pinned_today
    ).get("")
    assert stale["available"] is True
    assert stale["stale"] is True
    assert stale["temperature"] == 7.2
    assert stale["forecast"] == stored_forecast

    # force=True that fails must not overwrite the good cache.
    force_stale = WeatherService(
        fresh_path, get_json=broken, now=lambda: later, today=pinned_today
    ).get("", force=True)
    assert force_stale["stale"] is True
    assert force_stale["forecast"] == stored_forecast
    assert json.loads(fresh_path.read_text(encoding="utf-8"))["weather"]["forecast"] == stored_forecast


def test_public_payload_sanitizes_corrupt_cached_forecast(tmp_path):
    cache_path = tmp_path / "corrupt-forecast.json"
    cache = write_legacy_cache(cache_path)
    cache["weather"]["forecast"] = [
        {
            "date": "2026-12-29",
            "weekday": "",
            "condition": "",
            "category": None,
            "high": "5.56",
            "low": "nan",
            "precipitation_probability": -20,
        },
        "not-a-dict",
        {
            "date": "bad-date",
            "weekday": "自定义",
            "condition": "晴",
            "category": "sun",
            "high": None,
            "low": 1.0,
            "precipitation_probability": 200,
        },
        {
            "date": "2026-12-31",
            "weekday": "周四",
            "condition": "阴",
            "category": "cloud",
            "high": 3.0,
            "low": -1.0,
            "precipitation_probability": 50,
        },
        {
            "date": "2027-01-01",
            "weekday": "周五",
            "condition": "晴",
            "category": "sun",
            "high": 1.0,
            "low": 0.0,
            "precipitation_probability": 0,
        },
    ]
    cache_path.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")

    def should_not_fetch(url: str):  # pragma: no cover - asserted below
        raise AssertionError(url)

    result = WeatherService(
        cache_path,
        get_json=should_not_fetch,
        now=lambda: 1_000_000.0,
        today=pinned_today,
    ).get("")
    assert result["available"] is True
    assert result["stale"] is False
    # Corrupt/invalid-date entries are skipped, weekdays are derived when
    # missing, values are cleaned and at most 3 entries are returned (the
    # 2027-01-01 entry now fills the third slot).
    assert result["forecast"] == [
        {
            "date": "2026-12-29",
            "weekday": "周二",
            "condition": "天气",
            "category": "unknown",
            "high": 5.6,
            "low": None,
            "precipitation_probability": 0,
        },
        {
            "date": "2026-12-31",
            "weekday": "周四",
            "condition": "阴",
            "category": "cloud",
            "high": 3.0,
            "low": -1.0,
            "precipitation_probability": 50,
        },
        {
            "date": "2027-01-01",
            "weekday": "周五",
            "condition": "晴",
            "category": "sun",
            "high": 1.0,
            "low": 0.0,
            "precipitation_probability": 0,
        },
    ]


def test_weather_endpoint_uses_injected_service(tmp_path):
    from homework_board.paths import resolve_data_dir
    from homework_board.server import create_app

    class FakeWeather:
        def get(self, city, force=False):
            return {
                "available": True,
                "city": city or "北京",
                "temperature": 8,
                "forecast": [
                    {
                        "date": "2026-12-29",
                        "weekday": "周二",
                        "condition": "晴",
                        "category": "sun",
                        "high": 9.0,
                        "low": -1.0,
                        "precipitation_probability": 10,
                    }
                ],
            }

    app = create_app(
        tmp_path / "data",
        port=5080,
        ips_provider=lambda: ["192.168.10.20"],
        weather_service=FakeWeather(),
    )
    client = app.test_client()
    response = client.get("/api/weather")
    assert response.status_code == 200
    assert response.get_json()["temperature"] == 8
    assert response.get_json()["forecast"][0]["weekday"] == "周二"
    assert "no-store" in response.headers["Cache-Control"]

    # Weather failures also must not surface as a 500 or affect core APIs.
    class BrokenWeather:
        def get(self, city, force=False):
            raise RuntimeError("boom")

    app2 = create_app(
        tmp_path / "data2",
        port=5080,
        ips_provider=lambda: ["192.168.10.20"],
        weather_service=BrokenWeather(),
    )
    failed = app2.test_client().get("/api/weather")
    assert failed.status_code == 200
    body = failed.get_json()
    assert body["available"] is False
    assert body["forecast"] == []


def test_weather_endpoint_serves_real_service_forecast(tmp_path):
    from homework_board.server import create_app

    def get_json(url: str):
        if "ipwho.is" in url:
            return ipwho_payload()
        if "api.open-meteo.com" in url:
            return open_meteo_payload()
        raise AssertionError(url)

    service = WeatherService(
        tmp_path / "weather-cache.json",
        get_json=get_json,
        now=lambda: 1_000_000.0,
        today=pinned_today,
    )
    app = create_app(
        tmp_path / "data",
        port=5080,
        ips_provider=lambda: ["192.168.10.20"],
        weather_service=service,
    )
    client = app.test_client()
    response = client.get("/api/weather")
    assert response.status_code == 200
    payload = response.get_json()
    assert payload["available"] is True
    assert payload["provider"] == "Open-Meteo"
    assert len(payload["forecast"]) == FORECAST_DAYS == 3
    assert payload["forecast"][0] == {
        "date": "2026-12-29",
        "weekday": "周二",
        "condition": "晴",
        "category": "sun",
        "high": 9.4,
        "low": -1.2,
        "precipitation_probability": 10,
    }
    assert "no-store" in response.headers["Cache-Control"]

    # Refresh parameter forces a new upstream call without changing shape.
    refreshed = client.get("/api/weather?refresh=1")
    assert refreshed.status_code == 200
    assert len(refreshed.get_json()["forecast"]) == 3


# ---------------------------------------------------------------------------
# Midnight boundary: a cached forecast must not keep yesterday as "today"
# ---------------------------------------------------------------------------
def test_has_forecast_rejects_yesterday_and_keeps_empty_list_fresh():
    day = date(2026, 12, 30)
    yesterday = {"date": "2026-12-29"}
    today = {"date": "2026-12-30"}
    tomorrow = {"date": "2026-12-31"}

    assert WeatherService._has_forecast({"forecast": [today]}, today=day) is True
    assert WeatherService._has_forecast({"forecast": [tomorrow]}, today=day) is True
    assert WeatherService._has_forecast({"forecast": [yesterday]}, today=day) is False
    # A non-empty forecast whose first day is yesterday is stale even inside
    # the 15-minute cache TTL, so it triggers a refresh after midnight.
    assert (
        WeatherService._has_forecast(
            {"forecast": [yesterday, today, tomorrow]}, today=day
        )
        is False
    )
    # An empty forecast stays fresh: a partial upstream response without a
    # daily block must not cause a refetch on every request.
    assert WeatherService._has_forecast({"forecast": []}, today=day) is True
    # Legacy/corrupt cache shapes are still treated as stale.
    assert WeatherService._has_forecast({}, today=day) is False
    assert WeatherService._has_forecast({"forecast": None}, today=day) is False
    assert WeatherService._has_forecast({"forecast": "bad"}, today=day) is False
    assert WeatherService._has_forecast({"forecast": ["junk"]}, today=day) is False
    assert (
        WeatherService._has_forecast(
            {"forecast": [{"date": "bad-date"}]}, today=day
        )
        is False
    )

    # Without an explicit reference, the local calendar date is used.
    local_today = date.today()
    assert (
        WeatherService._has_forecast(
            {"forecast": [{"date": local_today.isoformat()}]}
        )
        is True
    )
    assert (
        WeatherService._has_forecast(
            {
                "forecast": [
                    {"date": (local_today - timedelta(days=1)).isoformat()}
                ]
            }
        )
        is False
    )


def test_cache_starting_yesterday_refreshes_after_midnight(tmp_path):
    before_midnight = date(2026, 12, 29)
    after_midnight = date(2026, 12, 30)
    cached_forecast = [
        forecast_entry(before_midnight, high=9.4, low=-1.2),
        forecast_entry(
            after_midnight, high=7.3, low=0.0, condition="小雨", category="rain"
        ),
        forecast_entry(
            date(2026, 12, 31), high=5.0, low=-3.6, condition="阴", category="cloud"
        ),
    ]
    cache_path = tmp_path / "midnight.json"
    write_legacy_cache(cache_path, weather=cache_weather(cached_forecast))

    # Just before midnight the same cache is fresh: no network request and
    # yesterday is still "today".
    calls_before: list[str] = []

    def should_not_fetch(url: str):
        calls_before.append(url)
        raise AssertionError(url)

    before = WeatherService(
        cache_path,
        get_json=should_not_fetch,
        now=lambda: 1_000_000.0,
        today=lambda: before_midnight,
    ).get("")
    assert calls_before == []
    assert before["available"] is True
    assert before["stale"] is False
    assert [item["date"] for item in before["forecast"]] == [
        "2026-12-29",
        "2026-12-30",
        "2026-12-31",
    ]

    # After midnight the first cached day is yesterday -> stale -> refresh
    # (the cached location is still fresh, so only the forecast endpoint runs).
    calls: list[str] = []

    def get_json(url: str):
        calls.append(url)
        if "api.open-meteo.com" in url:
            return open_meteo_payload(
                times=("2026-12-30", "2026-12-31", "2027-01-01"),
                temperature=8.5,
            )
        raise AssertionError(url)

    refreshed = WeatherService(
        cache_path,
        get_json=get_json,
        now=lambda: 1_000_000.0,
        today=lambda: after_midnight,
    ).get("")
    assert len(calls) == 1
    assert "api.open-meteo.com" in calls[0]
    assert refreshed["available"] is True
    assert refreshed["stale"] is False
    assert refreshed["temperature"] == 8.5
    assert [item["date"] for item in refreshed["forecast"]] == [
        "2026-12-30",
        "2026-12-31",
        "2027-01-01",
    ]
    assert refreshed["forecast"][0]["weekday"] == "周三"
    saved = json.loads(cache_path.read_text(encoding="utf-8"))
    assert saved["weather"]["forecast"][0]["date"] == "2026-12-30"

    # If the post-midnight refresh fails, stale current data is returned with
    # yesterday stripped from the public forecast (today/future stay).
    stale_path = tmp_path / "midnight-stale.json"
    write_legacy_cache(stale_path, weather=cache_weather(cached_forecast))

    def broken(_url: str):
        raise OSError("offline")

    stale = WeatherService(
        stale_path,
        get_json=broken,
        now=lambda: 1_000_000.0,
        today=lambda: after_midnight,
    ).get("")
    assert stale["available"] is True
    assert stale["stale"] is True
    assert stale["temperature"] == 7.2
    assert [item["date"] for item in stale["forecast"]] == ["2026-12-30", "2026-12-31"]
    assert stale["forecast"][0]["date"] == after_midnight.isoformat()

    # A stale forecast that only contains yesterday becomes empty rather than
    # showing yesterday as the first day.
    yesterday_only_path = tmp_path / "yesterday-only.json"
    write_legacy_cache(
        yesterday_only_path, weather=cache_weather([cached_forecast[0]])
    )
    yesterday_only = WeatherService(
        yesterday_only_path,
        get_json=broken,
        now=lambda: 1_000_000.0,
        today=lambda: after_midnight,
    ).get("")
    assert yesterday_only["available"] is True
    assert yesterday_only["stale"] is True
    assert yesterday_only["temperature"] == 7.2
    assert yesterday_only["forecast"] == []


def test_empty_forecast_cache_does_not_refetch_loop(tmp_path):
    cache_path = tmp_path / "empty-forecast.json"
    write_legacy_cache(cache_path, weather=cache_weather([]))
    calls: list[str] = []

    def should_not_fetch(url: str):
        calls.append(url)
        raise AssertionError(url)

    service = WeatherService(
        cache_path,
        get_json=should_not_fetch,
        now=lambda: 1_000_000.0,
        today=lambda: date(2026, 12, 30),
    )
    for _ in range(3):
        result = service.get("")
        assert result["available"] is True
        assert result["stale"] is False
        assert result["temperature"] == 7.2
        assert result["forecast"] == []
    assert calls == []


def test_parse_forecast_filters_past_days_and_all_expired(tmp_path):
    after_midnight = date(2026, 12, 30)

    def parse(daily):
        return _parse_forecast(daily, today=after_midnight)

    # A three-day response that still starts yesterday: yesterday is skipped
    # and the remaining values stay aligned with the kept days.
    daily = {
        "time": ["2026-12-29", "2026-12-30", "2026-12-31"],
        "weather_code": [0, 61, 3],
        "temperature_2m_max": [9.4, 7.3, 5.0],
        "temperature_2m_min": [-1.2, 0.0, -3.6],
        "precipitation_probability_max": [10, 80, 42],
    }
    filtered = parse(daily)
    assert [item["date"] for item in filtered] == ["2026-12-30", "2026-12-31"]
    assert [item["weekday"] for item in filtered] == ["周三", "周四"]
    assert [item["condition"] for item in filtered] == ["小雨", "阴"]
    assert [item["category"] for item in filtered] == ["rain", "cloud"]
    assert [item["high"] for item in filtered] == [7.3, 5.0]
    assert [item["low"] for item in filtered] == [0.0, -3.6]
    assert [item["precipitation_probability"] for item in filtered] == [80, 42]
    assert all(item["date"] >= after_midnight.isoformat() for item in filtered)

    # All returned days are already in the past -> empty forecast.
    all_past = {
        "time": ["2026-12-27", "2026-12-28", "2026-12-29"],
        "weather_code": [0, 0, 0],
        "temperature_2m_max": [1.0, 2.0, 3.0],
        "temperature_2m_min": [0.0, 0.0, 0.0],
        "precipitation_probability_max": [0, 0, 0],
    }
    assert parse(all_past) == []

    # Without a usable time series the today..today+2 fallback is kept.
    no_time = parse({"temperature_2m_max": [11.0], "temperature_2m_min": [2.0]})
    assert [item["date"] for item in no_time] == [
        "2026-12-30",
        "2026-12-31",
        "2027-01-01",
    ]
    assert [item["weekday"] for item in no_time] == ["周三", "周四", "周五"]

    # End-to-end: an all-expired daily block stores forecast=[] and the next
    # request reuses that fresh empty list instead of refetching in a loop.
    calls: list[str] = []
    payload = open_meteo_payload(times=("2026-12-27", "2026-12-28", "2026-12-29"))

    def get_json(url: str):
        calls.append(url)
        if "ipwho.is" in url:
            return ipwho_payload()
        return payload

    service = WeatherService(
        tmp_path / "expired.json",
        get_json=get_json,
        now=lambda: 1_000_000.0,
        today=lambda: after_midnight,
    )
    first = service.get("")
    assert first["available"] is True
    assert first["stale"] is False
    assert first["forecast"] == []
    assert len([url for url in calls if "api.open-meteo.com" in url]) == 1
    second = service.get("")
    assert second["available"] is True
    assert second["forecast"] == []
    assert len([url for url in calls if "api.open-meteo.com" in url]) == 1
