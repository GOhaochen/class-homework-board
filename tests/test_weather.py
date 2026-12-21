# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 BD1BWG
from __future__ import annotations

from homework_board.weather import WeatherService, condition_for_code


def test_wmo_conditions_are_localised():
    assert condition_for_code(0) == ("晴", "sun")
    assert condition_for_code(2) == ("多云", "cloud")
    assert condition_for_code(45) == ("雾", "fog")
    assert condition_for_code(65) == ("大雨", "rain")
    assert condition_for_code(75) == ("大雪", "snow")
    assert condition_for_code(95) == ("雷雨", "thunder")
    assert condition_for_code("unknown")[0] == "天气"


def test_weather_caches_location_and_weather(tmp_path):
    calls: list[str] = []
    clock = [1_000_000.0]

    def get_json(url: str):
        calls.append(url)
        if "ipwho.is" in url:
            return {
                "success": True,
                "city": "北京",
                "region": "北京市",
                "country": "中国",
                "latitude": 39.9,
                "longitude": 116.4,
            }
        if "api.open-meteo.com" in url:
            return {
                "current": {
                    "temperature_2m": 7.24,
                    "apparent_temperature": 4.1,
                    "weather_code": 2,
                    "is_day": 1,
                    "relative_humidity_2m": 50,
                },
                "daily": {"temperature_2m_max": [9.4], "temperature_2m_min": [-1.2]},
            }
        raise AssertionError(url)

    service = WeatherService(
        tmp_path / "weather-cache.json",
        get_json=get_json,
        now=lambda: clock[0],
    )
    first = service.get("")
    assert first["available"] is True
    assert first["city"] == "北京"
    assert first["temperature"] == 7.2
    assert first["condition"] == "多云"
    assert first["high"] == 9.4
    assert first["stale"] is False
    assert len(calls) == 2

    # Still fresh: no network calls.
    calls.clear()
    assert service.get("")["temperature"] == 7.2
    assert calls == []

    # Weather expires before the 24h location cache.
    clock[0] += 16 * 60
    calls.clear()
    assert service.get("")["temperature"] == 7.2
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
            return {
                "current": {
                    "temperature_2m": 12.0,
                    "climate": None,
                    "weather_code": 0,
                    "is_day": 0,
                },
                "daily": {"temperature_2m_max": [14.0], "temperature_2m_min": [5.0]},
            }
        raise AssertionError(url)

    service = WeatherService(
        tmp_path / "weather.json",
        get_json=get_json,
        now=lambda: 1000.0,
    )
    city = service.get("上海")
    assert city["available"] is True
    assert city["city"] == "上海"
    assert any("geocoding-api.open-meteo.com" in item for item in calls)
    assert not any("ipwho.is" in item for item in calls)

    def broken(_url: str):
        raise OSError("offline")

    offline = WeatherService(
        tmp_path / "other.json",
        get_json=broken,
        now=lambda: 1000.0,
    )
    assert offline.get("") == {"available": False, "reason": "天气暂时不可用。"}


def test_weather_endpoint_uses_injected_service(tmp_path):
    from homework_board.config import SettingsStore
    from homework_board.paths import resolve_data_dir
    from homework_board.server import create_app

    class FakeWeather:
        def get(self, city, force=False):
            return {"available": True, "city": city or "北京", "temperature": 8}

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
    assert failed.get_json()["available"] is False
