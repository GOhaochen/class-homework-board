# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 BD1BWG
"""Offline Chinese almanac: lunar calendar, 24 solar terms and the Sun's position.

The module is deliberately self-contained and uses only the Python standard
library.  It never opens a network connection and can be computed offline on
the classroom whiteboard.

Accuracy notes
--------------
* Lunar calendar: classic 1900-2100 ``lunarInfo`` compression table, verified
  day by day against the Hong Kong Observatory Gregorian-Lunar conversion
  tables for 2025-2028.  The lunar year starts at 春节 (正月初一).
* Solar terms: for 2019-2035 the Beijing-time (UTC+8) instants are taken from
  the National Astronomical Observatory of Japan (NAOJ) "二十四節気・雑節
  長期版" ephemeris (JST minus one hour = Beijing time) and match the Hong Kong
  Observatory calendar dates for 2025-2028.  Outside that window the instants
  are computed with Meeus' apparent-solar-longitude series and an approximate
  Delta-T, accurate to about a quarter of an hour (dates still hold).
* Sun position: NOAA solar calculator equations (declination, equation of
  time, sunrise/sunset with the standard -0.833 degree refraction correction,
  altitude and azimuth).  Times are Beijing time (Asia/Shanghai, UTC+8) and
  the azimuth is measured clockwise from true north.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache
from typing import Any

try:  # pragma: no cover - the fallback only runs when tzdata is unavailable
    from zoneinfo import ZoneInfo

    BEIJING_TZ = ZoneInfo("Asia/Shanghai")
except Exception:  # pragma: no cover - e.g. Windows without the tzdata wheel
    BEIJING_TZ = timezone(timedelta(hours=8), "Asia/Shanghai")

#: Fixed Beijing standard time used for astronomical instants and tables.
#: China has observed UTC+8 all year since 1991; historical DST is irrelevant
#: to the 1900-2100 almanac and would only shift published term times.
_CST = timezone(timedelta(hours=8), "Asia/Shanghai")

DEFAULT_PLACE = "北京"
DEFAULT_LATITUDE = 39.9042
DEFAULT_LONGITUDE = 116.4074
PLACE_MAX_LENGTH = 40

WEEKDAY_NAMES = ("星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日")

#: Official date range supported by the lunar table.
LUNAR_MIN_DATE = date(1900, 1, 31)
LUNAR_MAX_DATE = date(2100, 12, 31)
_LUNAR_EPOCH = date(1900, 1, 31)

LUNAR_MONTH_NAMES = (
    "正月",
    "二月",
    "三月",
    "四月",
    "五月",
    "六月",
    "七月",
    "八月",
    "九月",
    "十月",
    "冬月",
    "腊月",
)

LUNAR_DAY_NAMES = (
    "初一",
    "初二",
    "初三",
    "初四",
    "初五",
    "初六",
    "初七",
    "初八",
    "初九",
    "初十",
    "十一",
    "十二",
    "十三",
    "十四",
    "十五",
    "十六",
    "十七",
    "十八",
    "十九",
    "二十",
    "廿一",
    "廿二",
    "廿三",
    "廿四",
    "廿五",
    "廿六",
    "廿七",
    "廿八",
    "廿九",
    "三十",
)

HEAVENLY_STEMS = "甲乙丙丁戊己庚辛壬癸"
EARTHLY_BRANCHES = "子丑寅卯辰巳午未申酉戌亥"
ZODIAC_ANIMALS = "鼠牛虎兔龙蛇马羊猴鸡狗猪"

#: Classic lunarInfo table for lunar years 1900-2100 (201 entries).
#: Bits 0-3: leap month number (0 = none); bits 4-15: month lengths
#: (1 = 30 days, 0 = 29 days) for months 1..12; bit 16: leap month length.
LUNAR_INFO = (
    0x04BD8, 0x04AE0, 0x0A570, 0x054D5, 0x0D260, 0x0D950, 0x16554, 0x056A0,
    0x09AD0, 0x055D2, 0x04AE0, 0x0A5B6, 0x0A4D0, 0x0D250, 0x1D255, 0x0B540,
    0x0D6A0, 0x0ADA2, 0x095B0, 0x14977, 0x04970, 0x0A4B0, 0x0B4B5, 0x06A50,
    0x06D40, 0x1AB54, 0x02B60, 0x09570, 0x052F2, 0x04970, 0x06566, 0x0D4A0,
    0x0EA50, 0x06E95, 0x05AD0, 0x02B60, 0x186E3, 0x092E0, 0x1C8D7, 0x0C950,
    0x0D4A0, 0x1D8A6, 0x0B550, 0x056A0, 0x1A5B4, 0x025D0, 0x092D0, 0x0D2B2,
    0x0A950, 0x0B557, 0x06CA0, 0x0B550, 0x15355, 0x04DA0, 0x0A5B0, 0x14573,
    0x052B0, 0x0A9A8, 0x0E950, 0x06AA0, 0x0AEA6, 0x0AB50, 0x04B60, 0x0AAE4,
    0x0A570, 0x05260, 0x0F263, 0x0D950, 0x05B57, 0x056A0, 0x096D0, 0x04DD5,
    0x04AD0, 0x0A4D0, 0x0D4D4, 0x0D250, 0x0D558, 0x0B540, 0x0B6A0, 0x195A6,
    0x095B0, 0x049B0, 0x0A974, 0x0A4B0, 0x0B27A, 0x06A50, 0x06D40, 0x0AF46,
    0x0AB60, 0x09570, 0x04AF5, 0x04970, 0x064B0, 0x074A3, 0x0EA50, 0x06B58,
    0x05AC0, 0x0AB60, 0x096D5, 0x092E0, 0x0C960, 0x0D954, 0x0D4A0, 0x0DA50,
    0x07552, 0x056A0, 0x0ABB7, 0x025D0, 0x092D0, 0x0CAB5, 0x0A950, 0x0B4A0,
    0x0BAA4, 0x0AD50, 0x055D9, 0x04BA0, 0x0A5B0, 0x15176, 0x052B0, 0x0A930,
    0x07954, 0x06AA0, 0x0AD50, 0x05B52, 0x04B60, 0x0A6E6, 0x0A4E0, 0x0D260,
    0x0EA65, 0x0D530, 0x05AA0, 0x076A3, 0x096D0, 0x04AFB, 0x04AD0, 0x0A4D0,
    0x1D0B6, 0x0D250, 0x0D520, 0x0DD45, 0x0B5A0, 0x056D0, 0x055B2, 0x049B0,
    0x0A577, 0x0A4B0, 0x0AA50, 0x1B255, 0x06D20, 0x0ADA0, 0x14B63, 0x09370,
    0x049F8, 0x04970, 0x064B0, 0x168A6, 0x0EA50, 0x06B20, 0x1A6C4, 0x0AAE0,
    0x092E0, 0x0D2E3, 0x0C960, 0x0D557, 0x0D4A0, 0x0DA50, 0x05D55, 0x056A0,
    0x0A6D0, 0x055D4, 0x052D0, 0x0A9B8, 0x0A950, 0x0B4A0, 0x0B6A6, 0x0AD50,
    0x055A0, 0x0ABA4, 0x0A5B0, 0x052B0, 0x0B273, 0x06930, 0x07337, 0x06AA0,
    0x0AD50, 0x14B55, 0x04B60, 0x0A570, 0x054E4, 0x0D160, 0x0E968, 0x0D520,
    0x0DAA0, 0x16AA6, 0x056D0, 0x04AE0, 0x0A9D4, 0x0A4D0, 0x0D150, 0x0F252,
    0x0D520,
)

# -- 24 solar terms ----------------------------------------------------------
#: Term names in ecliptic-longitude order, starting at 小寒 (285 degrees).
SOLAR_TERM_NAMES = (
    "小寒",
    "大寒",
    "立春",
    "雨水",
    "惊蛰",
    "春分",
    "清明",
    "谷雨",
    "立夏",
    "小满",
    "芒种",
    "夏至",
    "小暑",
    "大暑",
    "立秋",
    "处暑",
    "白露",
    "秋分",
    "寒露",
    "霜降",
    "立冬",
    "小雪",
    "大雪",
    "冬至",
)

#: Apparent geocentric solar ecliptic longitude (degrees) for each term.
SOLAR_TERM_LONGITUDES = tuple((285 + 15 * index) % 360 for index in range(24))

#: Exact Beijing-time instants for 2019-2035, encoded as "MMDDHHMM".
#: Source: NAOJ 暦計算室 二十四節気・雑節 長期版 (JST minus 1 hour = UTC+8).
SOLAR_TERM_TABLE_START = 2019
SOLAR_TERM_TABLE_END = 2035
SOLAR_TERM_TABLE: dict[int, tuple[str, ...]] = {
    2019: (
        "01052339", "01201700", "02041114", "02190704", "03060510", "03210558",
        "04050951", "04201655", "05060303", "05211559", "06060706", "06212354",
        "07071721", "07231050", "08080313", "08231802", "09080617", "09231550",
        "10082206", "10240120", "11080124", "11222259", "12071818", "12221219",
    ),
    2020: (
        "01060530", "01202255", "02041703", "02191257", "03051057", "03201150",
        "04041538", "04192245", "05050851", "05202149", "06051258", "06210544",
        "07062314", "07221637", "08070906", "08222345", "09071208", "09222131",
        "10080355", "10230700", "11070714", "11220440", "12070009", "12211802",
    ),
    2021: (
        "01051123", "01200440", "02032259", "02181844", "03051654", "03201737",
        "04042135", "04200433", "05051447", "05210337", "06051852", "06211132",
        "07070505", "07222226", "08071454", "08230535", "09071753", "09230321",
        "10080939", "10231251", "11071259", "11221034", "12070557", "12212359",
    ),
    2022: (
        "01051714", "01201039", "02040451", "02190043", "03052244", "03202333",
        "04050320", "04201024", "05052026", "05210923", "06060026", "06211714",
        "07071038", "07230407", "08072029", "08231116", "09072332", "09230904",
        "10081522", "10231836", "11071845", "11221620", "12071146", "12220548",
    ),
    2023: (
        "01052305", "01201630", "02041043", "02190634", "03060436", "03210524",
        "04050913", "04201614", "05060219", "05211509", "06060618", "06212258",
        "07071631", "07230950", "08080223", "08231701", "09080527", "09231450",
        "10082116", "10240021", "11080036", "11222203", "12071733", "12221127",
    ),
    2024: (
        "01060449", "01202207", "02041627", "02191213", "03051023", "03201106",
        "04041502", "04192200", "05050810", "05202100", "06051210", "06210451",
        "07062220", "07221544", "08070809", "08222255", "09071111", "09222044",
        "10080300", "10230615", "11070620", "11220356", "12062317", "12211721",
    ),
    2025: (
        "01051033", "01200400", "02032210", "02181807", "03051607", "03201701",
        "04042049", "04200356", "05051357", "05210255", "06051757", "06211042",
        "07070405", "07222129", "08071352", "08230434", "09071652", "09230219",
        "10080841", "10231151", "11071204", "11220936", "12070505", "12212303",
    ),
    2026: (
        "01051623", "01200945", "02040402", "02182352", "03052159", "03202246",
        "04050240", "04200939", "05051949", "05210837", "06052348", "06211625",
        "07070957", "07230313", "08071943", "08231019", "09072241", "09230805",
        "10081429", "10231738", "11071752", "11221523", "12071053", "12220450",
    ),
    2027: (
        "01052210", "01201530", "02040946", "02190533", "03060340", "03210425",
        "04050817", "04201518", "05060125", "05211418", "06060526", "06212211",
        "07071537", "07230905", "08080127", "08231614", "09080428", "09231402",
        "10082017", "10232333", "11072339", "11222116", "12071638", "12221042",
    ),
    2028: (
        "01060355", "01202122", "02041531", "02191126", "03050925", "03201017",
        "04041403", "04192109", "05050712", "05202010", "06051116", "06210402",
        "07062130", "07221454", "08070721", "08222201", "09071022", "09221945",
        "10080209", "10230513", "11070527", "11220254", "12062225", "12211620",
    ),
    2029: (
        "01050942", "01200301", "02032121", "02181708", "03051518", "03201602",
        "04041958", "04200256", "05051308", "05210156", "06051710", "06210948",
        "07070322", "07222042", "08071312", "08230352", "09071612", "09230139",
        "10080758", "10231108", "11071117", "11220849", "12070414", "12212214",
    ),
    2030: (
        "01051531", "01200854", "02040308", "02182300", "03052103", "03202152",
        "04050141", "04200844", "05051846", "05210741", "06052245", "06211531",
        "07070855", "07230225", "08071847", "08230936", "09072153", "09230727",
        "10081345", "10231701", "11071709", "11221445", "12071008", "12220410",
    ),
    2031: (
        "01052123", "01201448", "02040858", "02190451", "03060251", "03210341",
        "04050728", "04201431", "05060035", "05211328", "06060436", "06212117",
        "07071449", "07230810", "08080043", "08231523", "09080350", "09231315",
        "10081943", "10232249", "11072306", "11222033", "12071603", "12220956",
    ),
    2032: (
        "01060316", "01202031", "02041449", "02191032", "03050840", "03200922",
        "04041318", "04192014", "05050626", "05201915", "06051028", "06210309",
        "07062041", "07221405", "08070633", "08222118", "09070938", "09221911",
        "10080130", "10230446", "11070454", "11220231", "12062153", "12211556",
    ),
    2033: (
        "01050908", "01200233", "02032042", "02181634", "03051432", "03201523",
        "04041908", "04200213", "05051214", "05210111", "06051613", "06210901",
        "07070225", "07221953", "08071216", "08230302", "09071520", "09230052",
        "10080714", "10231028", "11071041", "11220816", "12070345", "12212146",
    ),
    2034: (
        "01051505", "01200827", "02040241", "02182230", "03052032", "03202117",
        "04050106", "04200804", "05051809", "05210657", "06052207", "06211444",
        "07070818", "07230136", "08071809", "08230848", "09072114", "09230640",
        "10081307", "10231616", "11071634", "11221405", "12070937", "12220334",
    ),
    2035: (
        "01052056", "01201414", "02040832", "02190416", "03060222", "03210303",
        "04050654", "04201349", "05052355", "05211243", "06060351", "06212033",
        "07071401", "07230729", "08072354", "08231444", "09080303", "09231239",
        "10081858", "10232216", "11072224", "11222003", "12071526", "12220931",
    ),
}

_SEASON_BOUNDARIES = {
    "立春": "春季",
    "立夏": "夏季",
    "立秋": "秋季",
    "立冬": "冬季",
}
_SEASON_BY_MONTH = {
    1: "冬季",
    2: "冬季",
    3: "春季",
    4: "春季",
    5: "春季",
    6: "夏季",
    7: "夏季",
    8: "夏季",
    9: "秋季",
    10: "秋季",
    11: "秋季",
    12: "冬季",
}

_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f-\x9f\u200b-\u200f\u202a-\u202e\u2066-\u2069]")


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def _round1(value: float) -> float:
    """Round to one decimal and normalise ``-0.0`` to ``0.0``."""
    rounded = round(float(value), 1)
    return 0.0 if rounded == 0 else rounded


def _round4(value: float) -> float:
    rounded = round(float(value), 4)
    return 0.0 if rounded == 0 else rounded


def _coerce_day(day: Any) -> date:
    if isinstance(day, datetime):
        return day.date()
    if isinstance(day, date):
        return day
    raise ValueError("日期格式不正确，请使用 YYYY-MM-DD 格式。")


def _is_blank(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    return False


def _beijing_now(now: datetime | None = None) -> datetime:
    """Return *now* as an aware Asia/Shanghai datetime."""
    if now is None:
        return datetime.now(BEIJING_TZ)
    if not isinstance(now, datetime):
        raise ValueError("时间格式不正确。")
    if now.tzinfo is None:
        return now.replace(tzinfo=BEIJING_TZ)
    return now.astimezone(BEIJING_TZ)


def today(now: datetime | None = None) -> date:
    """Today's date in Beijing time."""
    return _beijing_now(now).date()


# ---------------------------------------------------------------------------
# Lunar calendar
# ---------------------------------------------------------------------------
def _leap_month(year: int) -> int:
    return LUNAR_INFO[year - 1900] & 0xF


def _leap_days(year: int) -> int:
    if not _leap_month(year):
        return 0
    return 30 if (LUNAR_INFO[year - 1900] & 0x10000) else 29


def _month_days(year: int, month: int) -> int:
    return 30 if (LUNAR_INFO[year - 1900] & (0x10000 >> month)) else 29


def _lunar_year_days(year: int) -> int:
    return sum(_month_days(year, month) for month in range(1, 13)) + _leap_days(year)


def _solar_to_lunar(day: date) -> tuple[int, int, int, bool]:
    """Convert a solar date to ``(lunar_year, month, day, is_leap_month)``."""
    offset = (day - _LUNAR_EPOCH).days
    year = 1900
    while year <= 2100:
        year_days = _lunar_year_days(year)
        if offset < year_days:
            break
        offset -= year_days
        year += 1
    else:  # pragma: no cover - guarded by the range check in lunar_info()
        raise ValueError("日期超出农历支持范围（1900–2100 年）。")
    leap_month = _leap_month(year)
    for month in range(1, 13):
        days = _month_days(year, month)
        if offset < days:
            return year, month, offset + 1, False
        offset -= days
        if leap_month == month:
            days = _leap_days(year)
            if offset < days:
                return year, month, offset + 1, True
            offset -= days
    raise RuntimeError("lunar conversion failed")  # pragma: no cover


def lunar_info(day: date) -> dict[str, Any]:
    """Return the Chinese lunar date for *day* (1900-01-31 .. 2100-12-31)."""
    target = _coerce_day(day)
    if target < LUNAR_MIN_DATE or target > LUNAR_MAX_DATE:
        raise ValueError("日期超出农历支持范围（1900–2100 年）。")
    year, month, month_day, leap = _solar_to_lunar(target)
    stem = HEAVENLY_STEMS[(year - 4) % 10]
    branch = EARTHLY_BRANCHES[(year - 4) % 12]
    year_ganzhi = stem + branch
    zodiac = ZODIAC_ANIMALS[(year - 4) % 12]
    month_name = ("闰" if leap else "") + LUNAR_MONTH_NAMES[month - 1]
    day_name = LUNAR_DAY_NAMES[month_day - 1]
    return {
        "year": year,
        "month": month,
        "day": month_day,
        "month_name": month_name,
        "day_name": day_name,
        "year_ganzhi": year_ganzhi,
        "zodiac": zodiac,
        "leap": leap,
        "text": f"农历{year_ganzhi}年{month_name}{day_name}",
    }


# ---------------------------------------------------------------------------
# Solar terms
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class _TermEvent:
    name: str
    longitude: int
    dt: datetime


# -- astronomy helpers (Meeus / NOAA approximations) -------------------------
def _julian_day(moment: datetime) -> float:
    """Julian Day number for an aware datetime (converted to UTC)."""
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    moment = moment.astimezone(timezone.utc)
    year, month = moment.year, moment.month
    day = (
        moment.day
        + (moment.hour + (moment.minute + (moment.second + moment.microsecond / 1e6) / 60.0) / 60.0)
        / 24.0
    )
    if month <= 2:
        year -= 1
        month += 12
    a = year // 100
    b = 2 - a + a // 4
    return (
        math.floor(365.25 * (year + 4716))
        + math.floor(30.6001 * (month + 1))
        + day
        + b
        - 1524.5
    )


def _utc_from_julian_day(jd: float) -> datetime:
    """Convert a Julian Day number to an aware UTC datetime."""
    jd += 0.5
    z = math.floor(jd)
    fraction = jd - z
    if z < 2299161:
        a = z
    else:
        alpha = math.floor((z - 1867216.25) / 36524.25)
        a = z + 1 + alpha - alpha // 4
    b = a + 1524
    c = math.floor((b - 122.1) / 365.25)
    d = math.floor(365.25 * c)
    e = math.floor((b - d) / 30.6001)
    day = b - d - math.floor(30.6001 * e) + fraction
    month = e - 1 if e < 14 else e - 13
    year = c - 4716 if month > 2 else c - 4715
    day_number = int(math.floor(day))
    base = datetime(year, month, day_number, tzinfo=timezone.utc)
    return base + timedelta(days=day - day_number)


def _delta_t_seconds(decimal_year: float) -> float:
    """Approximate TT - UT in seconds (Espenak & Meeus polynomials)."""
    year = decimal_year
    if year < 1920:
        t = year - 1900
        return -2.79 + 1.494119 * t - 0.0598939 * t * t + 0.0061966 * t**3 - 0.000197 * t**4
    if year < 1941:
        t = year - 1920
        return 21.20 + 0.84493 * t - 0.076100 * t * t + 0.0020936 * t**3
    if year < 1961:
        t = year - 1950
        return 29.07 + 0.407 * t - t * t / 233.0 + t**3 / 2547.0
    if year < 1986:
        t = year - 1975
        return 45.45 + 1.067 * t - t * t / 260.0 - t**3 / 718.0
    if year < 2005:
        t = year - 2000
        return (
            63.86
            + 0.3345 * t
            - 0.060374 * t * t
            + 0.0017275 * t**3
            + 0.000651814 * t**4
            + 0.00002373599 * t**5
        )
    if year < 2050:
        t = year - 2000
        return 62.92 + 0.32217 * t + 0.005589 * t * t
    if year < 2150:
        return -20.0 + 32.0 * ((year - 1820.0) / 100.0) ** 2 - 0.5628 * (2150.0 - year)
    return -20.0 + 32.0 * ((year - 1820.0) / 100.0) ** 2


def _apparent_solar_longitude(jd_tt: float) -> float:
    """Apparent geocentric ecliptic longitude of the Sun (Meeus, ~0.01 deg)."""
    t = (jd_tt - 2451545.0) / 36525.0
    mean_lon = 280.46646 + t * (36000.76983 + t * 0.0003032)
    mean_anomaly = 357.52911 + t * (35999.05029 - 0.0001537 * t)
    eccentricity = 0.016708634 - t * (0.000042037 + 0.0000001267 * t)
    m = math.radians(mean_anomaly)
    center = (
        math.sin(m) * (1.914602 - t * (0.004817 + 0.000014 * t))
        + math.sin(2.0 * m) * (0.019993 - 0.000101 * t)
        + math.sin(3.0 * m) * 0.000289
    )
    true_lon = mean_lon + center
    omega = 125.04 - 1934.136 * t
    apparent = true_lon - 0.00569 - 0.00478 * math.sin(math.radians(omega))
    return apparent % 360.0


def _formula_term_events(year: int) -> tuple[_TermEvent, ...]:
    """Compute the 24 solar terms for *year* with the Meeus approximation."""
    events: list[_TermEvent] = []
    delta_t = _delta_t_seconds(year + 0.5)
    for index, name in enumerate(SOLAR_TERM_NAMES):
        target = SOLAR_TERM_LONGITUDES[index]
        guess = datetime(year, 1, 5, 12, 0, tzinfo=timezone.utc) + timedelta(
            days=index * 15.22
        )
        jd_ut = _julian_day(guess)
        for _ in range(8):
            longitude = _apparent_solar_longitude(jd_ut + delta_t / 86400.0)
            difference = ((longitude - target + 180.0) % 360.0) - 180.0
            jd_ut -= difference / 0.98564736
        moment = _utc_from_julian_day(jd_ut).astimezone(_CST)
        events.append(_TermEvent(name=name, longitude=target, dt=moment))
    return tuple(events)


@lru_cache(maxsize=64)
def _solar_terms_for_year(year: int) -> tuple[_TermEvent, ...]:
    encoded = SOLAR_TERM_TABLE.get(year)
    if encoded is None:
        return _formula_term_events(year)
    events: list[_TermEvent] = []
    for index, (name, raw) in enumerate(zip(SOLAR_TERM_NAMES, encoded)):
        month = int(raw[0:2])
        day = int(raw[2:4])
        hour = int(raw[4:6])
        minute = int(raw[6:8])
        moment = datetime(year, month, day, hour, minute, tzinfo=_CST)
        events.append(
            _TermEvent(
                name=name,
                longitude=SOLAR_TERM_LONGITUDES[index],
                dt=moment,
            )
        )
    return tuple(events)


def _terms_around(day: date) -> list[_TermEvent]:
    events: list[_TermEvent] = []
    for year in (day.year - 1, day.year, day.year + 1):
        events.extend(_solar_terms_for_year(year))
    events.sort(key=lambda event: event.dt)
    return events


def _term_public(event: _TermEvent) -> dict[str, str]:
    return {
        "name": event.name,
        "date": event.dt.date().isoformat(),
        "time": event.dt.strftime("%H:%M"),
    }


def solar_term_info(day: date) -> dict[str, Any]:
    """Return the current/next solar term around *day* (date granularity)."""
    target = _coerce_day(day)
    events = _terms_around(target)
    on_day = [event for event in events if event.dt.date() == target]
    past = [event for event in events if event.dt.date() <= target]
    future = [event for event in events if event.dt.date() > target]
    current = past[-1]
    upcoming = future[0]
    today_event = on_day[0] if on_day else None
    return {
        "current": _term_public(current),
        "next": _term_public(upcoming),
        "is_term_day": today_event is not None,
        "today": _term_public(today_event) if today_event is not None else None,
    }


def _season_for(day: date, events: list[_TermEvent]) -> str:
    past_boundaries = [
        event
        for event in events
        if event.name in _SEASON_BOUNDARIES and event.dt.date() <= day
    ]
    if past_boundaries:
        return _SEASON_BOUNDARIES[past_boundaries[-1].name]
    return _SEASON_BY_MONTH.get(day.month, "冬季")  # pragma: no cover - defensive


# ---------------------------------------------------------------------------
# Solar position (NOAA solar calculator equations)
# ---------------------------------------------------------------------------
def _coerce_latitude(value: Any) -> float:
    if isinstance(value, bool):
        raise ValueError("纬度需为 -90 到 90 之间的数字。")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("纬度需为 -90 到 90 之间的数字。") from exc
    if not math.isfinite(number):
        raise ValueError("纬度需为 -90 到 90 之间的数字。")
    if number < -90.0 or number > 90.0:
        raise ValueError("纬度需在 -90 到 90 之间。")
    return number


def _coerce_longitude(value: Any) -> float:
    if isinstance(value, bool):
        raise ValueError("经度需为 -180 到 180 之间的数字。")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("经度需为 -180 到 180 之间的数字。") from exc
    if not math.isfinite(number):
        raise ValueError("经度需为 -180 到 180 之间的数字。")
    if number < -180.0 or number > 180.0:
        raise ValueError("经度需在 -180 到 180 之间。")
    return number


def _solar_parameters(moment: datetime) -> tuple[float, float]:
    """Return ``(declination_degrees, equation_of_time_minutes)`` at *moment*."""
    jd = _julian_day(moment)
    t = (jd - 2451545.0) / 36525.0
    mean_lon = (280.46646 + t * (36000.76983 + t * 0.0003032)) % 360.0
    mean_anomaly = 357.52911 + t * (35999.05029 - 0.0001537 * t)
    eccentricity = 0.016708634 - t * (0.000042037 + 0.0000001267 * t)
    m = math.radians(mean_anomaly)
    center = (
        math.sin(m) * (1.914602 - t * (0.004817 + 0.000014 * t))
        + math.sin(2.0 * m) * (0.019993 - 0.000101 * t)
        + math.sin(3.0 * m) * 0.000289
    )
    true_lon = mean_lon + center
    omega = 125.04 - 1934.136 * t
    apparent_lon = true_lon - 0.00569 - 0.00478 * math.sin(math.radians(omega))
    mean_obliq = 23.0 + (
        26.0 + (21.448 - t * (46.815 + t * (0.00059 - t * 0.001813))) / 60.0
    ) / 60.0
    obliq = mean_obliq + 0.00256 * math.cos(math.radians(omega))
    sin_decl = math.sin(math.radians(obliq)) * math.sin(math.radians(apparent_lon))
    declination = math.degrees(math.asin(max(-1.0, min(1.0, sin_decl))))
    y = math.tan(math.radians(obliq / 2.0)) ** 2
    l0 = math.radians(mean_lon)
    equation_of_time = 4.0 * math.degrees(
        y * math.sin(2.0 * l0)
        - 2.0 * eccentricity * math.sin(m)
        + 4.0 * eccentricity * y * math.sin(m) * math.cos(2.0 * l0)
        - 0.5 * y * y * math.sin(4.0 * l0)
        - 1.25 * eccentricity * eccentricity * math.sin(2.0 * m)
    )
    return declination, equation_of_time


def _format_clock(minutes: float) -> str:
    total = int(round(minutes)) % 1440
    return f"{total // 60:02d}:{total % 60:02d}"


def _format_duration(minutes: int) -> str:
    total = max(0, min(1440, int(minutes)))
    return f"{total // 60:02d}小时{total % 60:02d}分"


def _direct_point_text(declination: float) -> str:
    if abs(declination) < 0.05:
        return "赤道附近"
    if declination < 0:
        return f"南纬{abs(declination):.1f}°"
    return f"北纬{declination:.1f}°"


def _solar_noon_minutes(longitude: float) -> float:
    """Clock minutes (Beijing time) of local solar noon."""
    return 720.0 + 8.0 * 60.0 - 4.0 * longitude


def _sunrise_hour_angle_cos(latitude: float, declination: float) -> float:
    lat_rad = math.radians(latitude)
    decl_rad = math.radians(declination)
    zenith = math.radians(90.833)  # sun centre 0.833 deg below horizon
    return math.cos(zenith) / (math.cos(lat_rad) * math.cos(decl_rad)) - math.tan(
        lat_rad
    ) * math.tan(decl_rad)


def _current_position(
    latitude: float, longitude: float, moment: datetime
) -> tuple[float, float]:
    """Return ``(altitude_degrees, azimuth_degrees)`` for *moment* (Beijing)."""
    declination, equation_of_time = _solar_parameters(moment)
    clock_minutes = (
        moment.hour * 60.0
        + moment.minute
        + (moment.second + moment.microsecond / 1e6) / 60.0
    )
    true_solar_minutes = clock_minutes + equation_of_time + 4.0 * longitude - 8.0 * 60.0
    hour_angle = true_solar_minutes / 4.0 - 180.0
    lat_rad = math.radians(latitude)
    decl_rad = math.radians(declination)
    hour_angle_rad = math.radians(hour_angle)
    cos_zenith = math.sin(lat_rad) * math.sin(decl_rad) + math.cos(
        lat_rad
    ) * math.cos(decl_rad) * math.cos(hour_angle_rad)
    cos_zenith = max(-1.0, min(1.0, cos_zenith))
    altitude = 90.0 - math.degrees(math.acos(cos_zenith))
    azimuth_from_south = math.degrees(
        math.atan2(
            math.sin(hour_angle_rad),
            math.cos(hour_angle_rad) * math.sin(lat_rad)
            - math.tan(decl_rad) * math.cos(lat_rad),
        )
    )
    azimuth = (180.0 + azimuth_from_south) % 360.0
    return altitude, azimuth


def sun_info(
    day: date,
    lat: float = DEFAULT_LATITUDE,
    lon: float = DEFAULT_LONGITUDE,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Solar position summary for *day* at ``(lat, lon)`` in Beijing time.

    The Sun's declination and noon altitude describe local solar noon.  Current
    altitude/azimuth use ``now`` when *day* is today in Beijing, otherwise local
    clock 12:00.  Polar day/night is reported as ``day_length`` "极昼"/"极夜"
    with null sunrise/sunset so high latitudes never raise.
    """
    target = _coerce_day(day)
    latitude = _coerce_latitude(lat)
    longitude = _coerce_longitude(lon)
    current = _beijing_now(now)
    is_today = target == current.date()
    day_start = datetime(target.year, target.month, target.day, tzinfo=_CST)
    noon_estimate = _solar_noon_minutes(longitude)
    _, eot = _solar_parameters(day_start + timedelta(minutes=noon_estimate))
    noon_minutes = noon_estimate - eot
    noon_moment = day_start + timedelta(minutes=noon_minutes)
    declination, eot_noon = _solar_parameters(noon_moment)
    noon_minutes = noon_estimate - eot_noon
    noon_moment = day_start + timedelta(minutes=noon_minutes)
    declination, _ = _solar_parameters(noon_moment)

    declination_rounded = _round1(declination)
    direct_point = _direct_point_text(declination_rounded)
    noon_altitude = _round1(90.0 - abs(latitude - declination_rounded))
    solar_noon = _format_clock(noon_minutes)

    sunrise: str | None
    sunset: str | None
    day_length: str
    day_length_minutes: int
    cos_latitude = math.cos(math.radians(latitude))
    if abs(cos_latitude) < 1e-12:
        # Exactly at a pole: the Sun is above the horizon when its declination
        # has the same sign as the observer's latitude.
        polar_day = (latitude > 0 and declination >= 0.0) or (
            latitude < 0 and declination <= 0.0
        )
        polar_night = not polar_day
    else:
        try:
            cos_hour_angle = _sunrise_hour_angle_cos(latitude, declination)
        except (ZeroDivisionError, ValueError):  # pragma: no cover - defensive
            cos_hour_angle = 2.0
        polar_day = cos_hour_angle <= -1.0
        polar_night = cos_hour_angle >= 1.0
    if polar_day:
        sunrise = None
        sunset = None
        day_length = "极昼"
        day_length_minutes = 1440
    elif polar_night:
        sunrise = None
        sunset = None
        day_length = "极夜"
        day_length_minutes = 0
    else:
        half_arc_minutes = 4.0 * math.degrees(math.acos(cos_hour_angle))
        sunrise_minutes = int(round(noon_minutes - half_arc_minutes))
        sunset_minutes = int(round(noon_minutes + half_arc_minutes))
        sunrise = _format_clock(sunrise_minutes)
        sunset = _format_clock(sunset_minutes)
        day_length_minutes = int((sunset_minutes - sunrise_minutes) % 1440)
        day_length = _format_duration(day_length_minutes)

    if is_today:
        observed = current.astimezone(_CST)
        observed_at = observed.strftime("%H:%M")
    else:
        observed = datetime(target.year, target.month, target.day, 12, 0, tzinfo=_CST)
        observed_at = "12:00"
    altitude, azimuth = _current_position(latitude, longitude, observed)
    current_altitude = _round1(altitude)
    current_azimuth = round(azimuth, 1) % 360.0
    if current_azimuth == 360.0:
        current_azimuth = 0.0
    return {
        "declination": declination_rounded,
        "direct_point": direct_point,
        "noon_altitude": noon_altitude,
        "sunrise": sunrise,
        "sunset": sunset,
        "solar_noon": solar_noon,
        "day_length": day_length,
        "day_length_minutes": day_length_minutes,
        "current_altitude": current_altitude,
        "current_azimuth": current_azimuth,
        "observed_at": observed_at,
        "is_day": bool(altitude > 0.0),
    }


# ---------------------------------------------------------------------------
# Location handling
# ---------------------------------------------------------------------------
def _clean_place(value: Any) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError("地点格式不正确。")
    cleaned = _CONTROL_RE.sub("", value).strip()
    if len(cleaned) > PLACE_MAX_LENGTH:
        cleaned = cleaned[:PLACE_MAX_LENGTH].strip()
    return cleaned


def _resolve_location(
    place: Any, lat: Any, lon: Any
) -> tuple[str, float, float, str]:
    cleaned_place = _clean_place(place)
    lat_provided = not _is_blank(lat)
    lon_provided = not _is_blank(lon)
    latitude = _coerce_latitude(lat) if lat_provided else DEFAULT_LATITUDE
    longitude = _coerce_longitude(lon) if lon_provided else DEFAULT_LONGITUDE
    latitude = _round4(latitude)
    longitude = _round4(longitude)
    coords_provided = lat_provided or lon_provided
    if cleaned_place:
        place_label = cleaned_place
        location_source = f"{cleaned_place}（天气城市）"
    elif coords_provided:
        place_label = "自定义位置"
        location_source = "自定义位置（坐标）"
    else:
        place_label = DEFAULT_PLACE
        location_source = f"{DEFAULT_PLACE}（默认）"
    return place_label, latitude, longitude, location_source


# ---------------------------------------------------------------------------
# Season and geographic fact
# ---------------------------------------------------------------------------
def _nearest_event(events: list[_TermEvent], name: str, day: date) -> _TermEvent:
    candidates = [event for event in events if event.name == name]
    return min(candidates, key=lambda event: abs((event.dt.date() - day).days))


def _noon_declination(day: date, longitude: float) -> float:
    moment = datetime(day.year, day.month, day.day, 12, 0, tzinfo=_CST)
    return _solar_parameters(moment)[0]


def _fact_for(
    day: date,
    events: list[_TermEvent],
    sun: dict[str, Any],
) -> str:
    declination = float(sun["declination"])
    direct_point = str(sun["direct_point"])
    longitude = float(sun["longitude"])
    on_day = [event for event in events if event.dt.date() == day]
    today_name = on_day[0].name if on_day else ""

    winter = _nearest_event(events, "冬至", day)
    summer = _nearest_event(events, "夏至", day)
    spring = _nearest_event(events, "春分", day)
    autumn = _nearest_event(events, "秋分", day)
    days_after_winter = (day - winter.dt.date()).days
    days_after_summer = (day - summer.dt.date()).days
    days_after_spring = (day - spring.dt.date()).days
    days_after_autumn = (day - autumn.dt.date()).days
    moving_north = _noon_declination(day + timedelta(days=1), longitude) > _noon_declination(
        day - timedelta(days=1), longitude
    )

    if today_name == "冬至":
        fact = (
            "今天是冬至，太阳直射南回归线，北半球正午太阳高度最低、白昼最短；"
            "此后太阳直射点开始北移，北半球白昼将逐渐变长。"
        )
    elif today_name == "夏至":
        fact = (
            "今天是夏至，太阳直射北回归线，北半球正午太阳高度最高、白昼最长；"
            "此后太阳直射点开始南移，北半球白昼将逐渐变短。"
        )
    elif today_name == "春分":
        fact = (
            "今天是春分，太阳直射赤道，全球各地昼夜大致平分；"
            "此后太阳直射点北移，北半球白昼渐长。"
        )
    elif today_name == "秋分":
        fact = (
            "今天是秋分，太阳直射赤道，全球各地昼夜大致平分；"
            "此后太阳直射点南移，北半球白昼渐短。"
        )
    elif 0 <= days_after_winter <= 10:
        fact = (
            "冬至已过，太阳直射点在南回归线附近，北半球正午太阳高度低、昼短夜长；"
            "此后太阳直射点逐渐北移，北半球白昼将一天天变长。"
        )
    elif 0 <= days_after_summer <= 10:
        fact = (
            "夏至已过，太阳直射点在北回归线附近，北半球正午太阳高度高、昼长夜短；"
            "此后太阳直射点逐渐南移，北半球白昼将一天天变短。"
        )
    elif -5 <= days_after_winter < 0:
        fact = (
            "冬至将至，太阳直射点接近南回归线，北半球正午太阳高度低、昼短夜长；"
            "冬至后太阳直射点将转为北移。"
        )
    elif -5 <= days_after_summer < 0:
        fact = (
            "夏至将至，太阳直射点接近北回归线，北半球正午太阳高度高、昼长夜短；"
            "夏至后太阳直射点将转为南移。"
        )
    elif abs(days_after_spring) <= 5:
        fact = (
            "春分前后，太阳直射赤道附近，全球各地昼夜大致平分；"
            "此后太阳直射点北移，北半球白昼渐长。"
        )
    elif abs(days_after_autumn) <= 5:
        fact = (
            "秋分前后，太阳直射赤道附近，全球各地昼夜大致平分；"
            "此后太阳直射点南移，北半球白昼渐短。"
        )
    else:
        if declination >= 5.0:
            decl_sentence = (
                f"太阳直射点位于{direct_point}，北半球正午太阳高度较高、昼长夜短"
            )
        elif declination <= -5.0:
            decl_sentence = (
                f"太阳直射点位于{direct_point}，北半球正午太阳高度较低、昼短夜长"
            )
        else:
            decl_sentence = "太阳直射点位于赤道附近，全球各地昼夜大致平分"
        trend = (
            "此后太阳直射点继续北移，北半球白昼渐长"
            if moving_north
            else "此后太阳直射点继续南移，北半球白昼渐短"
        )
        prefix = f"今天是{today_name}，" if today_name else ""
        fact = f"{prefix}{decl_sentence}；{trend}。"

    day_length = str(sun.get("day_length") or "")
    if day_length == "极昼":
        fact = f"本地正值极昼，太阳整天不落；{fact}"
    elif day_length == "极夜":
        fact = f"本地正值极夜，太阳整天不升；{fact}"
    return fact


# ---------------------------------------------------------------------------
# Top-level builder
# ---------------------------------------------------------------------------
def build_almanac(
    day: date | None = None,
    lat: float | str | None = None,
    lon: float | str | None = None,
    place: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Build the complete almanac payload for *day* at the given location.

    ``day`` defaults to today in Beijing time.  ``lat``/``lon``/``place``
    default to Beijing; invalid values raise ``ValueError`` with a Chinese
    message suitable for an API 400 response.
    """
    current = _beijing_now(now)
    target = current.date() if _is_blank(day) else _coerce_day(day)
    place_label, latitude, longitude, location_source = _resolve_location(place, lat, lon)
    lunar = lunar_info(target)
    solar_term = solar_term_info(target)
    sun: dict[str, Any] = {
        "place": place_label,
        "latitude": latitude,
        "longitude": longitude,
    }
    sun.update(sun_info(target, latitude, longitude, now=current))
    events = _terms_around(target)
    season = _season_for(target, events)
    fact = _fact_for(target, events, sun)
    return {
        "date": target.isoformat(),
        "weekday": WEEKDAY_NAMES[target.weekday()],
        "weekday_index": target.isoweekday(),
        "is_today": target == current.date(),
        "lunar": lunar,
        "solar_term": solar_term,
        "sun": sun,
        "season": season,
        "fact": fact,
        "location_source": location_source,
    }


__all__ = [
    "BEIJING_TZ",
    "DEFAULT_LATITUDE",
    "DEFAULT_LONGITUDE",
    "DEFAULT_PLACE",
    "LUNAR_INFO",
    "LUNAR_MAX_DATE",
    "LUNAR_MIN_DATE",
    "SOLAR_TERM_LONGITUDES",
    "SOLAR_TERM_NAMES",
    "SOLAR_TERM_TABLE",
    "SOLAR_TERM_TABLE_END",
    "SOLAR_TERM_TABLE_START",
    "build_almanac",
    "lunar_info",
    "solar_term_info",
    "sun_info",
    "today",
]
