# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 BD1BWG
"""Tests for the homework overview image exporter and /api/export/image."""

from __future__ import annotations

import io
import re
import struct
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import unquote

import pytest
from PIL import Image

from homework_board import exporter

from conftest import HEADERS

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
REMOTE = {"REMOTE_ADDR": "203.0.113.50"}


def png_dimensions(data: bytes) -> tuple[int, int]:
    assert data[:8] == PNG_SIGNATURE
    assert data[12:16] == b"IHDR"
    width, height = struct.unpack(">II", data[16:24])
    return int(width), int(height)


def make_assignment(**overrides):
    payload = {
        "title": "语文练习册第 12 页",
        "content": "完成《练习册》P12 第 1—5 题，并背诵古诗《静夜思》。",
        "subject_name": "语文",
        "subject_color": "#a94e41",
        "level_name": None,
        "due_date": "2026-12-27",
        "due_time": "07:50",
        "locked": False,
        "attachments": [],
    }
    payload.update(overrides)
    return payload


def test_font_candidates_prioritize_windows_chinese_fonts_then_linux_fallback():
    regular = exporter.build_font_candidates(bold=False)
    bold = exporter.build_font_candidates(bold=True)
    regular_names = [Path(path).name for path, _index in regular]
    bold_names = [Path(path).name for path, _index in bold]

    assert "msyh.ttc" in regular_names[:6]
    assert "simhei.ttf" in regular_names[:6]
    assert "msyhbd.ttc" in bold_names[:6]
    assert "msyh.ttc" in bold_names[:6]
    # Windows fonts come first; Linux Noto/WenQuanYi and DejaVu follow.
    noto_index = next(i for i, name in enumerate(regular_names) if "NotoSansCJK" in name)
    dejavu_index = regular_names.index("DejaVuSans.ttf")
    assert regular_names.index("msyh.ttc") < noto_index < dejavu_index
    assert any("wqy" in name for name in regular_names)
    assert any("NotoSansCJK" in name for name in bold_names)
    assert "DejaVuSans-Bold.ttf" in bold_names


def test_exporter_source_uses_no_external_resources():
    source = Path(exporter.__file__).read_text(encoding="utf-8")
    for token in ("http://", "https://", "urllib", "requests", "socket"):
        assert token not in source


def test_export_scope_overdue_and_ordering_helpers():
    now = datetime(2026, 12, 26, 17, 30)

    assert exporter.normalize_scope(None) == "all"
    assert exporter.normalize_scope("") == "all"
    assert exporter.normalize_scope("  ") == "all"
    assert exporter.normalize_scope("ALL") == "all"
    assert exporter.normalize_scope(" history ") == "history"
    for bad in ("bogus", "current", "past", "all,history"):
        with pytest.raises(ValueError):
            exporter.normalize_scope(bad)

    # Deadline compared against the local wall clock.
    assert exporter.is_overdue(
        {"due_date": "2026-12-26", "due_time": "17:29"}, now
    )
    # Reaching the exact deadline counts as expired, matching the board UI.
    assert exporter.is_overdue(
        {"due_date": "2026-12-26", "due_time": "17:30"}, now
    )
    assert not exporter.is_overdue(
        {"due_date": "2026-12-26", "due_time": "17:31"}, now
    )
    # Date-only deadlines stay open until the calendar day ends.
    assert not exporter.is_overdue({"due_date": "2026-12-26"}, now)
    assert exporter.is_overdue({"due_date": "2026-12-25"}, now)
    assert exporter.is_overdue(
        {"due_date": "2026-12-25", "due_time": "23:59"}, now
    )
    assert exporter.is_overdue(
        {"due_date": "2026-12-26", "due_time": "7:05"}, now
    )
    # Missing or malformed dates are never marked overdue.
    assert not exporter.is_overdue({}, now)
    assert not exporter.is_overdue({"due_date": None, "due_time": "07:50"}, now)
    assert not exporter.is_overdue({"due_date": "not-a-date"}, now)

    items = [
        {"id": "undated", "due_date": None, "due_time": ""},
        {"id": "overdue_old", "due_date": "2026-12-20", "due_time": "07:50"},
        {"id": "active_late", "due_date": "2026-12-28", "due_time": "08:30"},
        {
            "id": "overdue_recent",
            "due_date": "2026-12-26",
            "due_time": "07:50",
        },
        {"id": "active_soon", "due_date": "2026-12-27", "due_time": "07:50"},
        {
            "id": "active_soon_later",
            "due_date": "2026-12-27",
            "due_time": "08:30",
        },
    ]
    all_ids = [
        item["id"]
        for item in exporter.order_assignments(items, scope="all", now=now)
    ]
    assert all_ids == [
        "active_soon",
        "active_soon_later",
        "active_late",
        "undated",
        "overdue_recent",
        "overdue_old",
    ]
    history_ids = [
        item["id"]
        for item in exporter.order_assignments(items, scope="history", now=now)
    ]
    assert history_ids == ["overdue_recent", "overdue_old"]

    assert (
        exporter.suggested_filename("all", now=datetime(2026, 12, 26, 17, 30))
        == "作业总览-20261226-1730.png"
    )
    assert (
        exporter.suggested_filename("history", now=datetime(2026, 12, 26, 8, 5))
        == "历史作业-20261226-0805.png"
    )


def test_render_overview_png_returns_valid_non_empty_image():
    now = datetime(2026, 12, 26, 17, 30)
    assignments = [
        make_assignment(
            title="语文练习册第 12 页",
            content="完成《练习册》P12 第 1—5 题，并背诵古诗《静夜思》。注意书写工整，家长签字。",
            locked=True,
            attachments=[{"id": 1}, {"id": 2}],
            due_date="2026-12-27",
            due_time="07:50",
        ),
        make_assignment(
            title="数学分层作业 A 层",
            content="完成函数单调性专题练习 1–8 题。",
            subject_name="数学",
            subject_color="#3565a6",
            level_name="A 层",
            due_date="2026-12-26",
            due_time="07:50",  # already overdue at 17:30
        ),
        make_assignment(
            title="背诵单词 Unit 5",
            content="背诵 Unit 5 单词表，下节课听写。",
            subject_name="英语",
            subject_color="#66519a",
            level_name="A/B 通用",
            due_date="2026-12-28",
            due_time="08:30",
            attachments=[{"id": 3}],
        ),
        make_assignment(
            title="物理实验报告",
            content="",
            subject_name="物理",
            subject_color="#257782",
            due_date=None,
            due_time="",
        ),
        make_assignment(
            title="国庆假期化学作业（已截止示例）",
            content="完成化学方程式配平练习。",
            subject_name="化学",
            subject_color="#b0722b",
            due_date="2026-10-07",
            due_time="07:50",
            locked=True,
            attachments=[{"id": 4}],
        ),
        make_assignment(
            title="全科阅读打卡",
            content="每天阅读 30 分钟并记录。",
            subject_name="全科",
            subject_color="#9b7a36",
            due_date="2026-12-26",
            due_time="23:59",
        ),
    ]

    data = exporter.render_overview_png(
        assignments, class_name="高二（3）班", scope="all", now=now
    )
    assert data[:8] == PNG_SIGNATURE
    width, height = png_dimensions(data)
    assert width == exporter.CANVAS_WIDTH == 1600
    assert height >= exporter.MIN_CANVAS_HEIGHT
    assert height > 900  # 6 cards in two columns exceed the minimum height
    assert len(data) > 20_000  # rich content, not an empty canvas

    with Image.open(io.BytesIO(data)) as image:
        assert image.format == "PNG"
        assert image.mode == "RGB"
        assert image.size == (width, height)
        image.load()
        colors = image.getcolors(maxcolors=1_000_000)
        assert colors is not None
        assert len(colors) > 50  # gradient, cards, badges and text were drawn

    history = exporter.render_overview_png(
        assignments, class_name="高二（3）班", scope="history", now=now
    )
    assert history[:8] == PNG_SIGNATURE
    history_width, history_height = png_dimensions(history)
    assert history_width == 1600
    assert history_height >= exporter.MIN_CANVAS_HEIGHT
    assert history_height < height  # only the 2 overdue cards remain

    # Empty board and empty history still produce a clean, valid PNG.
    empty = exporter.render_overview_png(
        [], class_name="", scope="all", now=now
    )
    empty_width, empty_height = png_dimensions(empty)
    assert empty_width == 1600
    assert empty_height >= exporter.MIN_CANVAS_HEIGHT
    assert len(empty) > 5_000
    with Image.open(io.BytesIO(empty)) as image:
        image.load()
        assert image.size == (empty_width, empty_height)

    empty_history = exporter.render_overview_png(
        assignments[:1], class_name="", scope="history", now=now
    )
    assert empty_history[:8] == PNG_SIGNATURE
    assert png_dimensions(empty_history)[0] == 1600


def test_render_handles_missing_fonts_and_extreme_text():
    now = datetime(2026, 12, 26, 17, 30)

    # No font candidates at all -> Pillow's built-in fallback font is used.
    data = exporter.render_overview_png(
        [make_assignment()],
        class_name="高二（3）班",
        scope="all",
        now=now,
        font_candidates=[],
    )
    assert data[:8] == PNG_SIGNATURE
    assert png_dimensions(data)[0] == 1600
    assert len(data) > 5_000

    # Nonexistent font files are skipped without raising.
    data = exporter.render_overview_png(
        [make_assignment()],
        class_name="高二（3）班",
        scope="all",
        now=now,
        font_candidates=[("/definitely/missing/font.ttf", 0)],
    )
    assert data[:8] == PNG_SIGNATURE

    # Direct font loader also falls back gracefully.
    fallback_font = exporter.load_font(24, font_candidates=[])
    assert hasattr(fallback_font, "getlength")

    # Very long CJK / Latin text, unusual characters and sparse payloads.
    long_title = "超长标题" * 20
    long_content = ("这是一段非常长的作业内容，用来测试自动换行和省略号。 " * 80) + "\n第二段😀𠀀"
    extreme = [
        make_assignment(
            title=long_title,
            content=long_content,
            subject_name="数学",
            subject_color="#not-a-color",
            level_name="A/B 通用",
            locked=True,
            attachments=[{"id": i} for i in range(8)],
            due_date="2026-12-25",
            due_time="07:50",
        ),
        {
            "title": None,
            "content": None,
            "subject_name": None,
            "subject_color": None,
            "level_name": None,
            "locked": None,
            "attachments": None,
            "due_date": "bad-date",
            "due_time": "07:50",
        },
        {
            "title": "",
            "content": "   ",
            "attachments": "not-a-list",
            "due_date": None,
            "due_time": "",
        },
        # Raw DB row shape (subject/level keys instead of public display fields).
        {
            "id": 99,
            "title": "原始数据库行",
            "content": "通过 subject/level 推导展示字段。",
            "scope": "subject",
            "subject": "math",
            "level": "A",
            "due_date": "2026-12-28",
            "due_time": "08:30",
            "locked": 0,
            "attachments": [],
        },
    ]
    data = exporter.render_overview_png(
        extreme,
        class_name="高二（3）班" * 5,
        scope="all",
        now=now,
    )
    width, height = png_dimensions(data)
    assert width == 1600
    assert height >= exporter.MIN_CANVAS_HEIGHT
    with Image.open(io.BytesIO(data)) as image:
        image.load()
        assert image.size == (width, height)

    # Many cards grow the canvas instead of clipping or failing.
    many = [
        make_assignment(
            title=f"第 {index + 1} 项作业",
            due_date="2026-12-28",
            due_time="08:30",
        )
        for index in range(16)
    ]
    many_data = exporter.render_overview_png(many, class_name="高二（3）班", now=now)
    many_width, many_height = png_dimensions(many_data)
    assert many_width == 1600
    assert many_height > height


def _seed_board(hw):
    """Seed 3 active + 2 overdue assignments, one with an attachment."""
    db = hw["db"]
    today = date.today()
    future_one = (today + timedelta(days=1)).isoformat()
    future_two = (today + timedelta(days=2)).isoformat()
    past_one = (today - timedelta(days=1)).isoformat()
    past_old = (today - timedelta(days=10)).isoformat()

    active_chinese = db.create_assignment(
        title="语文背诵：静夜思",
        content="背诵并默写《静夜思》，家长签字。",
        scope="subject",
        subject="chinese",
        level=None,
        due_date=future_one,
        due_time="08:30",
    )
    db.set_assignment_locked(active_chinese["id"], True)
    db.add_attachment(
        active_chinese["id"],
        stored_name="abc123.png",
        original_name="题目.png",
        mime="image/png",
        size=1234,
        thumb_name=None,
    )
    db.create_assignment(
        title="数学分层作业 A 层",
        content="完成函数单调性专题练习 1–8 题。",
        scope="subject",
        subject="math",
        level="A",
        due_date=future_two,
        due_time="07:50",
    )
    db.create_assignment(
        title="英语单词默写",
        content="Unit 5 单词表。",
        scope="subject",
        subject="english",
        level="B",
        due_date=None,
        due_time="",
    )
    overdue_recent = db.create_assignment(
        title="昨天的物理实验报告",
        content="实验报告已截止，作为历史示例。",
        scope="subject",
        subject="physics",
        level=None,
        due_date=past_one,
        due_time="07:50",
    )
    db.set_assignment_locked(overdue_recent["id"], True)
    db.create_assignment(
        title="更早的化学作业",
        content="化学方程式配平练习。",
        scope="all",
        subject=None,
        level=None,
        due_date=past_old,
        due_time="07:50",
    )


def test_export_endpoint_returns_png_attachment(app, client, hw):
    client.put(
        "/api/settings", json={"class_name": "高二（3）班"}, headers=HEADERS
    )
    _seed_board(hw)

    response = client.get("/api/export/image")
    assert response.status_code == 200
    assert response.mimetype == "image/png"
    assert response.headers["Content-Type"].startswith("image/png")
    data = response.data
    width, height = png_dimensions(data)
    assert width == 1600
    assert height >= exporter.MIN_CANVAS_HEIGHT
    assert len(data) > 20_000
    assert response.headers.get("Content-Length") == str(len(data))

    disposition = response.headers["Content-Disposition"]
    assert disposition.startswith("attachment;")
    assert 'filename="homework-board-all-' in disposition
    assert "filename*=UTF-8''" in disposition
    encoded_name = disposition.split("filename*=UTF-8''", 1)[1]
    filename = unquote(encoded_name)
    assert re.fullmatch(r"作业总览-\d{8}-\d{4}\.png", filename), filename

    with Image.open(io.BytesIO(data)) as image:
        assert image.format == "PNG"
        assert image.mode == "RGB"
        assert image.size == (width, height)
        image.load()
        colors = image.getcolors(maxcolors=1_000_000)
        assert colors is not None and len(colors) > 50

    # Explicit scope values, including the default and case-insensitive forms.
    for query in ("?scope=all", "?scope=ALL", "?scope="):
        scoped = client.get(f"/api/export/image{query}")
        assert scoped.status_code == 200, query
        assert png_dimensions(scoped.data)[0] == 1600

    # history only contains the two overdue assignments, so the image is shorter.
    history = client.get("/api/export/image?scope=history")
    assert history.status_code == 200
    assert history.mimetype == "image/png"
    history_height = png_dimensions(history.data)[1]
    assert exporter.MIN_CANVAS_HEIGHT <= history_height < height
    history_disposition = history.headers["Content-Disposition"]
    history_name = unquote(history_disposition.split("filename*=UTF-8''", 1)[1])
    assert re.fullmatch(r"历史作业-\d{8}-\d{4}\.png", history_name), history_name
    assert 'filename="homework-board-history-' in history_disposition

    # Invalid scopes are rejected with a clear error; remote visitors are blocked.
    for bad in ("bogus", "current", "all,history"):
        invalid = client.get(f"/api/export/image?scope={bad}")
        assert invalid.status_code == 400, bad
        assert "导出范围" in invalid.get_json()["error"]

    remote = client.get("/api/export/image", environ_base=REMOTE)
    assert remote.status_code == 403
    assert remote.get_json()["code"] == "local_only"


def test_export_endpoint_works_on_empty_board(client):
    response = client.get("/api/export/image")
    assert response.status_code == 200
    assert response.mimetype == "image/png"
    width, height = png_dimensions(response.data)
    assert width == 1600
    assert height >= exporter.MIN_CANVAS_HEIGHT
    with Image.open(io.BytesIO(response.data)) as image:
        image.load()
        assert image.size == (width, height)

    history = client.get("/api/export/image?scope=history")
    assert history.status_code == 200
    assert png_dimensions(history.data)[0] == 1600
    assert len(history.data) > 5_000
