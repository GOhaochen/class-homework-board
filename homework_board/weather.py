# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 BD1BWG
"""Optional weather lookup.

The core homework board never imports this module on a synchronous request
path: the UI fetches /api/weather separately, with short timeouts, and hides
the weather element if anything fails.  Location is resolved from the IP
address (Chinese localised city name) unless the teacher enters a city.
"""

from __future__ import annotations

import json
import logging
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

logger = logging.getLogger(__name__)

WEATHER_TTL_SECONDS = 15 * 60
LOCATION_TTL_SECONDS = 24 * 60 * 60
HTTP_TIMEOUT_SECONDS = 4.0
USER_AGENT = "ClassHomeworkBoard/1.1 (+https://fire-tnt.cn)"

# WMO weather interpretation codes -> (Chinese label, simple category).
_WMO_CONDITIONS: dict[int, tuple[str, str]] = {
    0: ("晴", "sun"),
    1: ("晴间多云", "partly"),
    2: ("多云", "cloud"),
    3: ("阴", "cloud"),
    45: ("雾", "fog"),
    48: ("雾凇", "fog"),
    51: ("小毛毛雨", "drizzle"),
    53: ("毛毛雨", "drizzle"),
    55: ("毛毛雨", "drizzle"),
    56: ("冻毛毛雨", "drizzle"),
    57: ("冻毛毛雨", "drizzle"),
    61: ("小雨", "rain"),
    63: ("中雨", "rain"),
    65: ("大雨", "rain"),
    66: ("冻雨", "rain"),
    67: ("冻雨", "rain"),
    71: ("小雪", "snow"),
    73: ("中雪", "snow"),
    75: ("大雪", "snow"),
    77: ("雪粒", "snow"),
    80: ("阵雨", "rain"),
    81: ("阵雨", "rain"),
    82: ("强阵雨", "rain"),
    85: ("阵雪", "snow"),
    86: ("强阵雪", "snow"),
    95: ("雷雨", "thunder"),
    96: ("雷雨伴冰雹", "thunder"),
    99: ("强雷雨伴冰雹", "thunder"),
}


def condition_for_code(code: Any) -> tuple[str, str]:
    """Return a Chinese label and icon category for an Open-Meteo WMO code."""
    try:
        number = int(code)
    except (TypeError, ValueError):
        return "天气", "unknown"
    return _WMO_CONDITIONS.get(number, ("天气", "unknown"))


def _http_json(url: str) -> Any:
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT_SECONDS) as response:
        payload = response.read(512 * 1024)
    return json.loads(payload.decode("utf-8"))


class WeatherService:
    """Fetch and cache current weather for the single board installation."""

    def __init__(
        self,
        cache_path: Path,
        *,
        get_json: Callable[[str], Any] | None = None,
        now: Callable[[], float] | None = None,
    ):
        self.cache_path = Path(cache_path)
        self._get_json = get_json or _http_json
        self._now = now or time.time
        self._lock = threading.RLock()
        self._cache: dict[str, Any] | None = None
        self._loaded = False

    # -- cache ----------------------------------------------------------
    def _load_cache(self) -> dict[str, Any]:
        if self._loaded:
            return self._cache or {}
        self._loaded = True
        try:
            raw = json.loads(self.cache_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                self._cache = raw
        except FileNotFoundError:
            pass
        except (OSError, ValueError):
            logger.debug("天气缓存文件损坏，忽略", exc_info=True)
        return self._cache or {}

    def _save_cache(self, cache: dict[str, Any]) -> None:
        self._cache = cache
        try:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.cache_path.with_suffix(self.cache_path.suffix + ".tmp")
            temporary.write_text(
                json.dumps(cache, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            temporary.replace(self.cache_path)
        except OSError:
            logger.debug("保存天气缓存失败", exc_info=True)

    @staticmethod
    def _fresh(timestamp: Any, ttl: float, now: float) -> bool:
        try:
            return now - float(timestamp) < ttl
        except (TypeError, ValueError):
            return False

    # -- network helpers ------------------------------------------------
    def _ip_location(self) -> dict[str, Any]:
        data = self._get_json("https://ipwho.is/?lang=zh-CN")
        if not isinstance(data, dict) or not data.get("success"):
            raise ValueError("IP location lookup failed")
        return {
            "name": str(data.get("city") or data.get("region") or "").strip(),
            "region": str(data.get("region") or "").strip(),
            "country": str(data.get("country") or "").strip(),
            "latitude": float(data["latitude"]),
            "longitude": float(data["longitude"]),
        }

    def _geocode_city(self, city: str) -> dict[str, Any]:
        query = urllib.parse.urlencode(
            {"name": city, "count": 1, "language": "zh", "format": "json"}
        )
        data = self._get_json(
            f"https://geocoding-api.open-meteo.com/v1/search?{query}"
        )
        results = data.get("results") if isinstance(data, dict) else None
        if not results:
            raise ValueError("city not found")
        item = results[0]
        return {
            "name": str(item.get("name") or city).strip(),
            "region": str(item.get("admin1") or "").strip(),
            "country": str(item.get("country") or "").strip(),
            "latitude": float(item["latitude"]),
            "longitude": float(item["longitude"]),
        }

    def _fetch_weather(self, latitude: float, longitude: float) -> dict[str, Any]:
        query = urllib.parse.urlencode(
            {
                "latitude": f"{latitude:.4f}",
                "longitude": f"{longitude:.4f}",
                "current": "temperature_2m,apparent_temperature,weather_code,is_day,relative_humidity_2m",
                "daily": "temperature_2m_max,temperature_2m_min",
                "timezone": "auto",
                "forecast_days": 1,
            }
        )
        data = self._get_json(
            f"https://api.open-meteo.com/v1/forecast?{query}"
        )
        current = data.get("current") if isinstance(data, dict) else None
        if not isinstance(current, dict):
            raise ValueError("weather response missing current conditions")
        daily = data.get("daily") if isinstance(data.get("daily"), dict) else {}

        def first_number(container: dict[str, Any], key: str) -> float | None:
            values = container.get(key)
            if isinstance(values, list) and values:
                try:
                    return round(float(values[0]), 1)
                except (TypeError, ValueError):
                    return None
            return None

        code = current.get("weather_code")
        label, category = condition_for_code(code)
        return {
            "temperature": round(float(current["temperature_2m"]), 1),
            "apparent_temperature": (
                round(float(current["apparent_temperature"]), 1)
                if current.get("apparent_temperature") is not None
                else None
            ),
            "humidity": (
                int(current["relative_humidity_2m"])
                if current.get("relative_humidity_2m") is not None
                else None
            ),
            "weather_code": int(code) if code is not None else None,
            "condition": label,
            "category": category,
            "is_day": bool(current.get("is_day", True)),
            "high": first_number(daily, "temperature_2m_max"),
            "low": first_number(daily, "temperature_2m_min"),
        }

    # -- public API -----------------------------------------------------
    def get(self, city: str = "", *, force: bool = False) -> dict[str, Any]:
        """Return current weather, reusing a short-lived cache."""
        key = (city or "").strip() or "auto"
        with self._lock:
            now = float(self._now())
            cache = self._load_cache()
            same_key = cache.get("key") == key
            location = cache.get("location") if same_key else None
            location_ok = (
                isinstance(location, dict)
                and "latitude" in location
                and "longitude" in location
                and self._fresh(cache.get("location_fetched_at"), LOCATION_TTL_SECONDS, now)
            )
            weather = cache.get("weather") if same_key else None
            weather_ok = isinstance(weather, dict) and self._fresh(
                cache.get("weather_fetched_at"), WEATHER_TTL_SECONDS, now
            )
            if weather_ok and not force:
                return self._public(cache, stale=False)

            resolved_location = location if location_ok else None
            if resolved_location is None:
                try:
                    if key == "auto":
                        resolved_location = self._ip_location()
                    else:
                        resolved_location = self._geocode_city(key)
                except Exception:
                    logger.debug("天气位置解析失败", exc_info=True)
                    resolved_location = location if isinstance(location, dict) else None
            if not resolved_location:
                return {"available": False, "reason": "天气暂时不可用。"}

            try:
                fresh_weather = self._fetch_weather(
                    float(resolved_location["latitude"]),
                    float(resolved_location["longitude"]),
                )
            except Exception:
                logger.debug("天气接口请求失败", exc_info=True)
                if isinstance(weather, dict):
                    return self._public(cache, stale=True)
                return {"available": False, "reason": "天气暂时不可用。"}

            now = float(self._now())
            updated = {
                "key": key,
                "location": resolved_location,
                "location_fetched_at": now,
                "weather": fresh_weather,
                "weather_fetched_at": now,
            }
            self._save_cache(updated)
            return self._public(updated, stale=False)

    @staticmethod
    def _public(cache: dict[str, Any], *, stale: bool) -> dict[str, Any]:
        location = cache.get("location") or {}
        weather = cache.get("weather") or {}
        try:
            updated_at = datetime.fromtimestamp(
                float(cache.get("weather_fetched_at") or 0)
            ).astimezone().isoformat(timespec="seconds")
        except (OSError, OverflowError, ValueError):
            updated_at = ""
        return {
            "available": True,
            "city": location.get("name") or "",
            "region": location.get("region") or "",
            "country": location.get("country") or "",
            "latitude": location.get("latitude"),
            "longitude": location.get("longitude"),
            "temperature": weather.get("temperature"),
            "apparent_temperature": weather.get("apparent_temperature"),
            "humidity": weather.get("humidity"),
            "high": weather.get("high"),
            "low": weather.get("low"),
            "weather_code": weather.get("weather_code"),
            "condition": weather.get("condition") or "天气",
            "category": weather.get("category") or "unknown",
            "is_day": weather.get("is_day", True),
            "updated_at": updated_at,
            "stale": bool(stale),
            "provider": "Open-Meteo",
        }


