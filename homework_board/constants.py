# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 BD1BWG
"""Shared constants for 班级作业板 (Class Homework Board)."""

from __future__ import annotations

APP_NAME = "班级作业板"
APP_ID = "ClassHomeworkBoard"
VERSION = "1.4.0"
AUTHOR = "BD1BWG"
LICENSE_NAME = "GPL-3.0-or-later"
DESCRIPTION = "面向教室电子白板的作业发布、查看与留存工具"

#: Default read-only parent portal endpoint (Cloudflare Pages). The URL can be
#: changed in Settings → 三方共阅 for self-hosted deployments.
DEFAULT_PARENT_SYNC_URL = "https://homework.fire-tnt.cn"
PARENT_SYNC_TOKEN_MIN_LENGTH = 8
PARENT_SYNC_TOKEN_MAX_LENGTH = 256
PARENT_SYNC_URL_MAX_LENGTH = 320

# The order matters: 语数英物化生史地政.
SUBJECTS = [
    {
        "key": "chinese",
        "name": "语文",
        "short": "语",
        "color": "#a94e41",
        "soft": "#f6e3de",
    },
    {
        "key": "math",
        "name": "数学",
        "short": "数",
        "color": "#3565a6",
        "soft": "#e3ebf7",
        "has_levels": True,
    },
    {
        "key": "english",
        "name": "英语",
        "short": "英",
        "color": "#66519a",
        "soft": "#ece5f6",
        "has_levels": True,
    },
    {
        "key": "physics",
        "name": "物理",
        "short": "物",
        "color": "#257782",
        "soft": "#dff0f2",
    },
    {
        "key": "chemistry",
        "name": "化学",
        "short": "化",
        "color": "#b0722b",
        "soft": "#f6e9d8",
    },
    {
        "key": "biology",
        "name": "生物",
        "short": "生",
        "color": "#4c8245",
        "soft": "#e5f0e1",
    },
    {
        "key": "history",
        "name": "历史",
        "short": "史",
        "color": "#8b6238",
        "soft": "#f2e6d7",
    },
    {
        "key": "geography",
        "name": "地理",
        "short": "地",
        "color": "#3d7897",
        "soft": "#e1edf4",
    },
    {
        "key": "politics",
        "name": "政治",
        "short": "政",
        "color": "#a14f67",
        "soft": "#f6e2e9",
    },
]

SUBJECT_BY_KEY = {subject["key"]: subject for subject in SUBJECTS}
LEVEL_SUBJECTS = frozenset(key for key, subject in SUBJECT_BY_KEY.items() if subject.get("has_levels"))
LEVELS = [
    {"key": "A", "name": "A 层"},
    {"key": "B", "name": "B 层"},
    {"key": "AB", "name": "A/B 通用"},
]
LEVEL_KEYS = frozenset(level["key"] for level in LEVELS)

DEFAULT_PRESETS = [
    {"name": "练习册", "scope": "all", "subject": None, "level": None},
    {"name": "伴你学", "scope": "all", "subject": None, "level": None},
    {"name": "背诵单词", "scope": "subject", "subject": "english", "level": "AB"},
]

# File types accepted from the upload page. Everything is stored under a random
# name and never executed by the app. SVG/HTML-ish formats are intentionally
# excluded so a file can't become an active document inside the WebView.
ALLOWED_EXTENSIONS = frozenset(
    {
        ".jpg",
        ".jpeg",
        ".png",
        ".webp",
        ".gif",
        ".bmp",
        ".heic",
        ".heif",
        ".pdf",
        ".doc",
        ".docx",
        ".wps",
        ".xls",
        ".xlsx",
        ".et",
        ".ppt",
        ".pptx",
        ".dps",
        ".txt",
        ".csv",
        ".zip",
        ".rar",
        ".7z",
        ".mp3",
        ".m4a",
        ".wav",
        ".mp4",
        ".mov",
    }
)
THUMBNAIL_IMAGE_EXTENSIONS = frozenset({".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"})
IMAGE_EXTENSIONS = THUMBNAIL_IMAGE_EXTENSIONS | {".heic", ".heif"}
AUDIO_EXTENSIONS = frozenset({".mp3", ".m4a", ".wav"})
VIDEO_EXTENSIONS = frozenset({".mp4", ".mov"})

MAX_FILE_SIZE = 40 * 1024 * 1024  # 40 MiB per file
MAX_FILES_PER_ASSIGNMENT = 8
MAX_FILES_PER_UPLOAD_REQUEST = 8
MAX_REQUEST_BYTES = 180 * 1024 * 1024

FONT_SCALE_MIN = 0.8
FONT_SCALE_MAX = 1.6
TITLE_MAX_LENGTH = 80
CONTENT_MAX_LENGTH = 4000
CLASS_NAME_MAX_LENGTH = 40
WEATHER_CITY_MAX_LENGTH = 40
PRESET_NAME_MAX_LENGTH = 30
COUNTDOWN_TITLE_MAX_LENGTH = 40
DEFAULT_DUE_TIME = "07:50"
