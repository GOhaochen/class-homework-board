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
import math
import threading
import time
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable

logger = logging.getLogger(__name__)

WEATHER_TTL_SECONDS = 15 * 60
LOCATION_TTL_SECONDS = 24 * 60 * 60
HTTP_TIMEOUT_SECONDS = 4.0
USER_AGENT = "ClassHomeworkBoard/1.1 (+https://fire-tnt.cn)"
FORECAST_DAYS = 3
#: Weekday labels used by the 3-day forecast ("今天起" starting today).
WEEKDAY_NAMES = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")
#: Daily series requested from Open-Meteo for the 3-day forecast.
FORECAST_SERIES_KEYS = (
    "time",
    "weather_code",
    "temperature_2m_max",
    "temperature_2m_min",
    "precipitation_probability_max",
)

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


def _weekday_label(day: date) -> str:
    """Return ``周一`` … ``周日`` for *day*."""
    return WEEKDAY_NAMES[day.weekday()]


def _local_today() -> date:
    """Return the local calendar date (Asia/Shanghai on the classroom PC)."""
    return date.today()


def _parse_iso_day(value: Any) -> date | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if len(text) < 10:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def _finite_number(value: Any) -> float | None:
    """Return a finite float for numeric input, ignoring booleans/NaN/inf."""
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return number


def _clean_temperature(value: Any) -> float | None:
    number = _finite_number(value)
    return round(number, 1) if number is not None else None


def _clean_precipitation(value: Any) -> int | None:
    number = _finite_number(value)
    if number is None:
        return None
    return max(0, min(100, int(round(number))))


def _series_value(values: Any, index: int) -> Any:
    if not isinstance(values, list) or index < 0 or index >= len(values):
        return None
    return values[index]


def _parse_forecast(daily: Any, *, today: date | None = None) -> list[dict[str, Any]]:
    """Build the three-day ``forecast`` list from an Open-Meteo ``daily`` block.

    Only days from *today* (local calendar date) onwards are kept: entries
    whose ``time`` is before today are skipped, so data produced before
    midnight can never make the UI label yesterday as "今天".  If every
    returned date is already in the past, ``[]`` is returned.  When the
    response carries no usable ``time`` series at all, the usual
    today/today+1/today+2 layout is assumed.  Missing or malformed individual
    values become ``None`` / safe defaults so the UI can render partial data;
    an absent or empty ``daily`` block yields ``[]`` and the UI hides the
    forecast.
    """
    if not isinstance(daily, dict):
        return []
    has_series = any(
        isinstance(daily.get(key), list) and daily.get(key)
        for key in FORECAST_SERIES_KEYS
    )
    if not has_series:
        return []

    reference = today if today is not None else _local_today()
    raw_times = daily.get("time") if isinstance(daily.get("time"), list) else []
    parsed_days = [
        _parse_iso_day(_series_value(raw_times, index))
        for index in range(FORECAST_DAYS)
    ]
    if any(day is not None for day in parsed_days):
        # Trust the dates returned by the API; never invent extra days beyond
        # them.  Invalid/missing entries are skipped below.
        candidate_days = parsed_days
    else:
        candidate_days = [
            reference + timedelta(days=index) for index in range(FORECAST_DAYS)
        ]
    raw_codes = daily.get("weather_code")
    raw_highs = daily.get("temperature_2m_max")
    raw_lows = daily.get("temperature_2m_min")
    raw_precip = daily.get("precipitation_probability_max")

    forecast: list[dict[str, Any]] = []
    previous_day: date | None = None
    for index, day in enumerate(candidate_days):
        if day is None or day < reference:
            # Past or malformed dates are skipped: the first emitted entry is
            # always today or a future day (or the list is empty).
            continue
        if previous_day is not None and day <= previous_day:
            day = previous_day + timedelta(days=1)
        previous_day = day
        condition, category = condition_for_code(
            _series_value(raw_codes, index)
        )
        forecast.append(
            {
                "date": day.isoformat(),
                "weekday": _weekday_label(day),
                "condition": condition,
                "category": category,
                "high": _clean_temperature(_series_value(raw_highs, index)),
                "low": _clean_temperature(_series_value(raw_lows, index)),
                "precipitation_probability": _clean_precipitation(
                    _series_value(raw_precip, index)
                ),
            }
        )
    return forecast


def _sanitize_forecast(
    value: Any, *, today: date | None = None
) -> list[dict[str, Any]]:
    """Normalize a cached/legacy ``forecast`` value for the public payload.

    Only entries with a valid date that is today or later are emitted, so a
    cache written just before midnight (or a corrupt cache) can never surface
    yesterday as the first forecast day.  Past/invalid entries are skipped and
    at most ``FORECAST_DAYS`` items are returned.
    """
    if not isinstance(value, list):
        return []
    reference = today if today is not None else _local_today()
    cleaned: list[dict[str, Any]] = []
    for item in value:
        if len(cleaned) >= FORECAST_DAYS:
            break
        if not isinstance(item, dict):
            continue
        day = _parse_iso_day(item.get("date"))
        if day is None or day < reference:
            continue
        raw_weekday = item.get("weekday")
        weekday = (
            raw_weekday.strip()
            if isinstance(raw_weekday, str) and raw_weekday.strip()
            else _weekday_label(day)
        )
        condition = item.get("condition")
        category = item.get("category")
        cleaned.append(
            {
                "date": day.isoformat(),
                "weekday": weekday,
                "condition": (
                    condition.strip()
                    if isinstance(condition, str) and condition.strip()
                    else "天气"
                ),
                "category": (
                    category.strip()
                    if isinstance(category, str) and category.strip()
                    else "unknown"
                ),
                "high": _clean_temperature(item.get("high")),
                "low": _clean_temperature(item.get("low")),
                "precipitation_probability": _clean_precipitation(
                    item.get("precipitation_probability")
                ),
            }
        )
    return cleaned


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
        today: Callable[[], date] | None = None,
    ):
        self.cache_path = Path(cache_path)
        self._get_json = get_json or _http_json
        self._now = now or time.time
        #: Local calendar date seam (defaults to ``date.today()``); used to
        #: decide whether a cached/returned forecast still starts today.
        self._today = today or _local_today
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

    def _fetch_weather(
        self,
        latitude: float,
        longitude: float,
        *,
        today: date | None = None,
    ) -> dict[str, Any]:
        query = urllib.parse.urlencode(
            {
                "latitude": f"{latitude:.4f}",
                "longitude": f"{longitude:.4f}",
                "current": "temperature_2m,apparent_temperature,weather_code,is_day,relative_humidity_2m",
                "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max",
                "timezone": "auto",
                "forecast_days": FORECAST_DAYS,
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
                return _clean_temperature(values[0])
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
            # Three-day daily forecast starting today (past days filtered);
            # ``[]`` when the response carried no daily series at all.
            "forecast": _parse_forecast(daily, today=today),
        }

    # -- public API -----------------------------------------------------
    @staticmethod
    def _has_forecast(weather: Any, *, today: date | None = None) -> bool:
        """Whether cached *weather* carries a usable, non-expired forecast.

        * Missing ``forecast`` key, non-list value, or an invalid first entry
          means a legacy/corrupt cache: stale, so the next request refreshes.
        * A non-empty forecast whose first ``date`` is before *today* (local
          calendar date) is stale too.  This closes the post-midnight window
          where a 15-minute cache still held yesterday's first day and the UI
          labelled it with a weekday instead of "今天".
        * ``forecast == []`` is treated as fresh so a partial upstream
          response without a daily block does not cause a refetch on every
          request.
        """
        if not isinstance(weather, dict) or not isinstance(
            weather.get("forecast"), list
        ):
            return False
        forecast = weather["forecast"]
        if not forecast:
            return True
        first = forecast[0]
        if not isinstance(first, dict):
            return False
        first_day = _parse_iso_day(first.get("date"))
        if first_day is None:
            return False
        reference = today if today is not None else _local_today()
        return first_day >= reference

    def get(self, city: str = "", *, force: bool = False) -> dict[str, Any]:
        """Return current weather, reusing a short-lived cache."""
        key = (city or "").strip() or "auto"
        with self._lock:
            now = float(self._now())
            today_value = self._today()
            today = (
                today_value.date()
                if isinstance(today_value, datetime)
                else today_value
            )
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
            weather_ok = (
                isinstance(weather, dict)
                and self._fresh(cache.get("weather_fetched_at"), WEATHER_TTL_SECONDS, now)
                and self._has_forecast(weather, today=today)
            )
            if weather_ok and not force:
                return self._public(cache, stale=False, today=today)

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
                return {
                    "available": False,
                    "reason": "天气暂时不可用。",
                    "forecast": [],
                }

            try:
                fresh_weather = self._fetch_weather(
                    float(resolved_location["latitude"]),
                    float(resolved_location["longitude"]),
                    today=today,
                )
            except Exception:
                logger.debug("天气接口请求失败", exc_info=True)
                if isinstance(weather, dict):
                    return self._public(cache, stale=True, today=today)
                return {
                    "available": False,
                    "reason": "天气暂时不可用。",
                    "forecast": [],
                }

            now = float(self._now())
            updated = {
                "key": key,
                "location": resolved_location,
                "location_fetched_at": now,
                "weather": fresh_weather,
                "weather_fetched_at": now,
            }
            self._save_cache(updated)
            return self._public(updated, stale=False, today=today)

    @staticmethod
    def _public(
        cache: dict[str, Any],
        *,
        stale: bool,
        today: date | None = None,
    ) -> dict[str, Any]:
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
            # Always present so the UI can iterate safely: legacy caches and
            # failed refreshes fall back to an empty list.
            "forecast": _sanitize_forecast(weather.get("forecast"), today=today),
            "updated_at": updated_at,
            "stale": bool(stale),
            "provider": "Open-Meteo",
        }
