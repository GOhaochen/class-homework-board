# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 BD1BWG
"""Tests for the v1.6 export image exporter and /api/export/image.

The exporter has two scopes:

* ``all``     — two-column card overview of **active (not overdue)** homework
  only; no lock icons, no "locked" badges/counts and no overdue items.
* ``history`` — a **timeline** of **overdue** homework only, most recently due
  first and grouped by deadline date; no lock icons and no per-row "已截止"
  tag (the header count chip and subtitle carry that state).

The v1.6 visual language mirrors the board/H5 tokens: flat neutral gray-green
paper, a deep-green header band as the single strong anchor, white cards with a
hairline border and soft shadow, brand-green timeline nodes on a neutral rail,
and no warm paper gradient or decorative stripes.

:func:`homework_board.exporter.build_export_layout` exposes the exact text and
geometry plan behind the renderer so these tests can assert filtering,
ordering, grouping, timeline geometry and overlap safety without OCR.
"""

from __future__ import annotations

import io
import json
import re
import struct
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import unquote

import pytest
from PIL import Image

from homework_board import exporter
from homework_board.constants import CLASS_NAME_MAX_LENGTH, SUBJECTS

from conftest import HEADERS

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
REMOTE = {"REMOTE_ADDR": "203.0.113.50"}
#: Pre-v1.6 subject accents still present in older fixtures / saved payloads;
#: they must remain readable after the exporter's tag-ink darkening.
LEGACY_SUBJECT_COLORS = (
    "#a94e41",
    "#3565a6",
    "#66519a",
    "#257782",
    "#b0722b",
    "#4c8245",
    "#8b6238",
    "#3d7897",
    "#a14f67",
    "#9b7a36",
)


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


def open_png(data: bytes) -> Image.Image:
    image = Image.open(io.BytesIO(data))
    image.load()
    return image


def rgb_at(image: Image.Image, x: float, y: float) -> tuple[int, int, int]:
    return image.getpixel((int(x), int(y)))[:3]


def region_colors(image: Image.Image, box: tuple[int, int, int, int]) -> set[tuple[int, int, int]]:
    """Return the exact RGB colours present in *box* (inclusive start, exclusive end)."""
    crop = image.crop(box)
    colors = crop.getcolors(maxcolors=2_000_000)
    assert colors is not None
    return {color[:3] for _count, color in colors}


def assert_flat_board_canvas(image: Image.Image, layout: dict) -> None:
    """The v1.6 canvas: solid deep-green band + flat neutral paper, no gradient."""
    width, height = image.size
    band_bottom = layout["content_top"] - exporter.HEADER_CONTENT_GAP
    # The header band is one solid deep-green block: no gradient, no gold/green
    # decorative stripe and no warm top bar. Text starts at MARGIN_X, so the
    # outer 64px columns stay pure band colour from row 0 to the band's last row.
    for x in (8, width - 8):
        for y in (0, 8, band_bottom // 2, band_bottom - 1):
            assert rgb_at(image, x, y) == exporter.TOPBAR_BG, (x, y)
    # Hard edge between the band and the neutral paper canvas.
    assert rgb_at(image, 16, band_bottom - 1) == exporter.TOPBAR_BG
    assert rgb_at(image, 16, band_bottom) == exporter.PAPER
    # The paper below is flat: identical at top/middle/bottom, never warm beige
    # and never a vertical gradient.
    paper_xs = (8, width // 2, width - 8) if layout["scope"] == "all" else (8, width - 8)
    for y in (
        band_bottom + 4,
        layout["content_top"] - 8,
        layout["footer_divider_y"] - 6,
        height - 6,
    ):
        for x in paper_xs:
            assert rgb_at(image, x, y) == exporter.PAPER, (x, y)
    # In a populated overview, the column gap (canvas centre) is pure paper too.
    if layout["scope"] == "all" and layout["items"]:
        for y in range(layout["content_top"], layout["footer_divider_y"], 23):
            assert rgb_at(image, width // 2, y) == exporter.PAPER, y
    # Safe margins: the outer 32px of the content/footer area never gets clipped text.
    for y in range(layout["content_top"], height, 37):
        for x in (0, 15, 31):
            assert rgb_at(image, x, y) == exporter.PAPER, (x, y)
        for x in (width - 32, width - 16, width - 1):
            assert rgb_at(image, x, y) == exporter.PAPER, (x, y)


def sample_history_items():
    """Overdue items spanning three dates (one date with three entries)."""
    return [
        make_assignment(
            id="h1",
            title="同一天最晚截止的化学作业",
            content="完成化学方程式配平练习 1–10 题，并整理错题本。",
            subject_name="化学",
            subject_color="#b0722b",
            level_name="A/B 通用",
            due_date="2026-12-26",
            due_time="23:59",
            locked=True,
            attachments=[{"id": 1}, {"id": 2}],
        ),
        make_assignment(
            id="h2",
            title="同一天第二项数学作业",
            content="完成函数单调性专题练习 1–8 题。",
            subject_name="数学",
            subject_color="#3565a6",
            level_name="A 层",
            due_date="2026-12-26",
            due_time="08:30",
        ),
        make_assignment(
            id="h3",
            title="同一天最早的语文作业",
            content="背诵并默写《静夜思》。",
            subject_name="语文",
            subject_color="#a94e41",
            due_date="2026-12-26",
            due_time="07:50",
        ),
        make_assignment(
            id="h4",
            title="没有具体时间的英语作业",
            content="",
            subject_name="英语",
            subject_color="#66519a",
            due_date="2026-12-25",
            due_time="",
            attachments=[],
        ),
        make_assignment(
            id="h5",
            title="更早的化学作业",
            content="化学方程式配平练习。",
            subject_name="全科",
            subject_color="#9b7a36",
            due_date="2026-12-20",
            due_time="07:50",
            attachments=[{"id": 3}, {"id": 4}, {"id": 5}],
        ),
    ]


# ---------------------------------------------------------------------------
# Fonts, dependencies and removed lock artefacts
# ---------------------------------------------------------------------------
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


def test_exporter_has_no_lock_glyph_or_locked_wording():
    """Lock icons, "已锁定" badges and locked counts must be gone for good."""
    source = Path(exporter.__file__).read_text(encoding="utf-8")
    assert "_draw_lock_glyph" not in source
    assert not hasattr(exporter, "_draw_lock_glyph")
    assert "已锁定" not in source
    assert "PILL_ICON" not in source
    assert 'icon="lock"' not in source
    assert "icon=" not in source
    # The old "全部作业" header wording was replaced by the active-only wording.
    assert "全部作业" not in source
    assert "历史作业（已截止）" not in source


def test_exporter_source_has_no_warm_paper_or_per_row_overdue_tag():
    """v1.6 removed the warm-paper gradient/top bar and per-row status pills."""
    source = Path(exporter.__file__).read_text(encoding="utf-8")
    assert "_paper_canvas" not in source
    for old_token in (
        "PAPER_TOP",
        "PAPER_BOTTOM",
        "ACCENT",
        "GREEN",
        "GREEN_SOFT",
        "NEUTRAL_SOFT",
    ):
        assert old_token not in source, old_token
    # The overdue state is still explained by the header chip and empty state,
    # but it is never drawn as a per-row pill again.
    assert "已截止" in source
    assert 'tag = "已截止"' not in source
    assert "history: bool" not in source
    assert "已锁定" not in source


def test_v16_export_palette_font_scale_and_geometry():
    """Tokens mirror static/css/base.css; export typography follows audit B4."""
    assert exporter.PAPER == (241, 244, 241)  # --paper #F1F4F1
    assert exporter.SURFACE == (255, 255, 255)  # --surface #FFFFFF
    assert exporter.SURFACE_SOFT == (246, 248, 246)  # --surface-soft #F6F8F6
    assert exporter.INK == (20, 35, 31)  # --ink #14231F
    assert exporter.INK_SOFT == (51, 68, 63)  # --ink-soft #33443F
    assert exporter.MUTED == (94, 111, 105)  # --muted #5E6F69
    assert exporter.LINE == (220, 228, 223)  # --line #DCE4DF
    assert exporter.LINE_STRONG == (196, 209, 203)  # --line-strong #C4D1CB
    assert exporter.BRAND == (27, 77, 63)  # --brand #1B4D3F
    assert exporter.BRAND_SOFT == (228, 239, 234)  # --brand-soft #E4EFEA
    assert exporter.TOPBAR_BG == (22, 63, 53)  # --topbar-bg #163F35
    assert exporter.TOPBAR_INK == (246, 248, 246)  # --topbar-ink #F6F8F6
    assert exporter.DANGER == (163, 60, 50)  # --danger #A33C32
    assert exporter.DANGER_SOFT == (248, 231, 228)  # --danger-soft #F8E7E4

    # The paper canvas is neutral light gray-green, not warm beige/cream.
    red, green, blue = exporter.PAPER
    assert red == blue and green >= red
    assert red <= 244 and green >= 241
    # White cards with 8-10px radius and one soft neutral shadow; no gold accent.
    assert exporter.CARD_RADIUS == exporter.TIMELINE_CARD_RADIUS == 10
    assert min(exporter.CARD_SHADOW) > 200
    assert exporter.CARD_SHADOW != exporter.PAPER
    assert not hasattr(exporter, "GOLD")
    # History rail is neutral and nodes are brand green (no orange/green mix).
    assert exporter.TIMELINE_RAIL == exporter.LINE_STRONG
    assert exporter.TIMELINE_NODE_SMALL == exporter.BRAND
    assert exporter.TIMELINE_NODE_RADIUS > exporter.TIMELINE_NODE_SMALL_RADIUS

    # Export type scale from audit B4 (1600px canvas): 48/32/26/22/20.
    fonts = exporter._build_fonts()
    sizes = {
        name: getattr(getattr(fonts, name), "size", None)
        for name in ("header", "title", "body", "meta", "brand", "badge", "footer", "empty")
    }
    if all(isinstance(size, int) for size in sizes.values()):
        assert sizes["header"] == 48
        assert sizes["title"] == 32
        assert sizes["body"] == 26
        assert sizes["meta"] == 22
        assert sizes["brand"] == sizes["badge"] == sizes["footer"] == 20
        assert sizes["header"] > sizes["empty"] > sizes["title"] > sizes["body"] > sizes["meta"]
    assert exporter.TITLE_LINE_HEIGHT >= 44
    assert exporter.BODY_LINE_HEIGHT >= 40
    assert exporter.META_HEIGHT >= 30
    assert exporter.BADGE_HEIGHT >= 32


def test_export_palette_contrast_is_print_readable():
    """Every exported text token clears 4.5:1; subject tags use a darkened ink."""
    text_pairs = {
        "card title": (exporter.INK, exporter.SURFACE),
        "card body": (exporter.INK_SOFT, exporter.SURFACE),
        "card meta/placeholder": (exporter.MUTED, exporter.SURFACE),
        "footer": (exporter.MUTED, exporter.PAPER),
        "empty title": (exporter.INK, exporter.PAPER),
        "band title": (exporter.TOPBAR_INK, exporter.TOPBAR_BG),
        "band brand/subtitle": (exporter.TOPBAR_MUTED, exporter.TOPBAR_BG),
        "active count chip": (exporter.BRAND, exporter.BRAND_SOFT),
        "overdue count chip": (exporter.DANGER, exporter.DANGER_SOFT),
        "level tag": (exporter.INK_SOFT, exporter.SURFACE_SOFT),
    }
    for name, (foreground, background) in text_pairs.items():
        ratio = exporter.contrast_ratio(foreground, background)
        assert ratio >= 4.5, (name, round(ratio, 2))
    # The timeline rail is decorative but must still be visible on the paper.
    rail_delta = sum(
        abs(first - second)
        for first, second in zip(exporter.TIMELINE_RAIL, exporter.PAPER)
    )
    assert rail_delta >= 60
    # Every real subject colour (updated constants) and every legacy fixture
    # colour gets a tag ink that reaches 4.5:1 on its soft background.
    for subject in SUBJECTS:
        color = exporter._hex_to_rgb(subject["color"], exporter.DEFAULT_SUBJECT_COLOR)
        soft = exporter._hex_to_rgb(subject["soft"], exporter.BRAND_SOFT)
        ink = exporter.readable_subject_ink(color, soft)
        assert exporter.contrast_ratio(ink, soft) >= 4.5, subject["name"]
    for legacy in LEGACY_SUBJECT_COLORS:
        color = exporter._hex_to_rgb(legacy, exporter.DEFAULT_SUBJECT_COLOR)
        soft = exporter._mix(color, exporter.SURFACE, 0.86)
        ink = exporter.readable_subject_ink(color, soft)
        assert exporter.contrast_ratio(ink, soft) >= 4.5, legacy
        assert exporter.contrast_ratio(ink, soft) < 8.0, legacy


# ---------------------------------------------------------------------------
# Scope semantics: active only for "all", overdue only for "history"
# ---------------------------------------------------------------------------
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
    all_items = exporter.order_assignments(items, scope="all", now=now)
    all_ids = [item["id"] for item in all_items]
    # scope=all only exports active homework: oldest/soonest deadline first,
    # undated last; overdue items are excluded entirely.
    assert all_ids == [
        "active_soon",
        "active_soon_later",
        "active_late",
        "undated",
    ]
    assert all(not exporter.is_overdue(item, now) for item in all_items)

    history_items = exporter.order_assignments(items, scope="history", now=now)
    history_ids = [item["id"] for item in history_items]
    # scope=history only exports overdue homework, most recently due first.
    assert history_ids == ["overdue_recent", "overdue_old"]
    assert all(exporter.is_overdue(item, now) for item in history_items)

    # A board with nothing overdue has no history; a board with only overdue
    # homework has an empty active overview.
    assert exporter.order_assignments(
        [item for item in items if exporter.is_overdue(item, now)],
        scope="all",
        now=now,
    ) == []
    assert (
        exporter.order_assignments(
            [item for item in items if not exporter.is_overdue(item, now)],
            scope="history",
            now=now,
        )
        == []
    )
    # Lock state never affects ordering or membership.
    locked = [dict(item, locked=True) for item in items]
    assert (
        [item["id"] for item in exporter.order_assignments(locked, scope="all", now=now)]
        == all_ids
    )
    assert (
        [
            item["id"]
            for item in exporter.order_assignments(locked, scope="history", now=now)
        ]
        == history_ids
    )

    assert (
        exporter.suggested_filename("all", now=datetime(2026, 12, 26, 17, 30))
        == "作业总览-20261226-1730.png"
    )
    assert (
        exporter.suggested_filename("history", now=datetime(2026, 12, 26, 8, 5))
        == "历史作业-20261226-0805.png"
    )


def test_all_scope_layout_only_contains_active_and_no_locked_or_overdue_text():
    now = datetime(2026, 12, 26, 17, 30)
    active_a = make_assignment(
        id="a1",
        title="语文背诵：静夜思",
        content="背诵并默写《静夜思》，家长签字。",
        due_date="2026-12-28",
        due_time="08:30",
        locked=True,
        attachments=[{"id": 1}, {"id": 2}],
    )
    active_b = make_assignment(
        id="a2",
        title="数学分层作业 A 层",
        content="完成函数单调性专题练习 1–8 题。",
        subject_name="数学",
        subject_color="#3565a6",
        level_name="A 层",
        due_date="2026-12-27",
        due_time="07:50",
    )
    undated = make_assignment(
        id="u1",
        title="物理实验报告",
        content="",
        subject_name="物理",
        subject_color="#257782",
        due_date=None,
        due_time="",
    )
    overdue_recent = make_assignment(
        id="o1",
        title="昨天的物理实验报告",
        content="实验报告已截止，作为历史示例。",
        subject_name="物理",
        subject_color="#257782",
        due_date="2026-12-26",
        due_time="07:50",
        locked=True,
    )
    overdue_old = make_assignment(
        id="o2",
        title="更早的化学作业",
        content="化学方程式配平练习。",
        subject_name="化学",
        subject_color="#b0722b",
        due_date="2026-12-20",
        due_time="07:50",
        attachments=[{"id": 9}],
    )
    mixed = [active_a, overdue_old, undated, overdue_recent, active_b]

    layout = exporter.build_export_layout(
        mixed, class_name="高二（3）班", scope="all", now=now
    )
    assert [item["id"] for item in layout["items"]] == ["a2", "a1", "u1"]
    assert layout["empty"] is False
    assert layout["timeline"] is None
    assert layout["scope"] == "all"
    assert layout["width"] == exporter.CANVAS_WIDTH == 1600
    assert layout["height"] == layout["content_top"] + layout["content_height"] + 44 + 24 + exporter.MARGIN_BOTTOM

    header = layout["header"]
    assert header["brand"] == "班级作业板"
    assert header["title"] == "高二（3）班 作业总览"
    assert header["title_lines"] == ["高二（3）班 作业总览"]
    assert header["subtitle_parts"] == [
        "2026年12月26日 星期六",
        "按截止时间从近到远",
        "生成于 17:30",
    ]
    assert header["subtitle"] == "2026年12月26日 星期六 按截止时间从近到远 生成于 17:30"
    assert header["chips"] == ["未截止 3 项"]
    assert layout["footer"]["left"] == f"班级作业板 v{exporter.VERSION} · 作业总览"
    assert layout["footer"]["left_parts"] == [f"班级作业板 v{exporter.VERSION}", "作业总览"]
    assert layout["footer"]["right"] == "2026-12-26 17:30"
    assert layout["footer"]["right_parts"] == ["2026-12-26 17:30"]
    assert layout["footer"]["text"] == (
        f"班级作业板 v{exporter.VERSION} · 作业总览 · 2026-12-26 17:30"
    )
    # The count lives once, in the header chip; no "·" separators in the
    # header metadata spans and no repeated "共 N 项" in the footer.
    assert "共 3 项" not in json.dumps(layout, ensure_ascii=False)
    assert " · " not in header["subtitle"]
    assert " · " not in layout["footer"]["right"]

    active_json = json.dumps(layout, ensure_ascii=False)
    assert "已截止" not in active_json
    assert "已锁定" not in active_json
    assert "过期" not in active_json
    assert "昨天的物理实验报告" not in active_json
    assert "更早的化学作业" not in active_json
    assert layout["empty_state"]["title"] == "暂无未截止作业"
    assert "已截止" not in json.dumps(layout["empty_state"], ensure_ascii=False)

    # First active item keeps its tag/title/content/attachment data.
    first = layout["items"][0]
    assert first["subject"] == "数学"
    assert first["level"] == "A 层"
    assert first["due_text"] == "截止 2026-12-27 07:50"
    assert first["attachments"] == 0
    # Zero attachments never render "附件 0"; the layout still carries the real count.
    assert exporter._attachment_text(first["attachments"]) == ""
    assert exporter._attachment_text(2) == "附件 2"
    # Empty content is still rendered as a placeholder.
    third = layout["items"][2]
    assert third["content_empty"] is True
    assert third["content_lines"] == ["（未填写内容）"]
    assert third["due_text"] == "未设置截止时间"
    # Timeline geometry is only produced for history exports.
    assert layout["timeline"] is None
    assert len(layout["columns"]) == exporter.COLUMNS


def test_history_scope_layout_only_contains_overdue_and_timeline_wording():
    now = datetime(2026, 12, 26, 17, 30)
    active = make_assignment(
        id="a1", title="未截止作业", due_date="2026-12-28", due_time="08:30"
    )
    overdue_recent = make_assignment(
        id="o1",
        title="昨天的物理实验报告",
        subject_name="物理",
        subject_color="#257782",
        due_date="2026-12-26",
        due_time="07:50",
        locked=True,
        attachments=[{"id": 1}],
    )
    overdue_old = make_assignment(
        id="o2",
        title="更早的化学作业",
        subject_name="化学",
        subject_color="#b0722b",
        due_date="2026-12-20",
        due_time="07:50",
    )
    layout = exporter.build_export_layout(
        [active, overdue_old, overdue_recent],
        class_name="高二（3）班",
        scope="history",
        now=now,
    )
    assert [item["id"] for item in layout["items"]] == ["o1", "o2"]
    assert layout["empty"] is False
    header = layout["header"]
    assert header["brand"] == "班级作业板"
    assert header["title"] == "高二（3）班 历史作业时间轴"
    assert header["subtitle_parts"] == [
        "2026年12月26日 星期六",
        "按截止时间倒序",
        "生成于 17:30",
    ]
    assert header["subtitle"] == "2026年12月26日 星期六 按截止时间倒序 生成于 17:30"
    assert header["chips"] == ["已截止 2 项"]
    assert layout["footer"]["left"] == f"班级作业板 v{exporter.VERSION} · 历史作业时间轴"
    assert layout["footer"]["left_parts"] == [
        f"班级作业板 v{exporter.VERSION}",
        "历史作业时间轴",
    ]
    assert layout["footer"]["right"] == "2026-12-26 17:30"
    assert layout["footer"]["text"] == (
        f"班级作业板 v{exporter.VERSION} · 历史作业时间轴 · 2026-12-26 17:30"
    )
    history_json = json.dumps(layout, ensure_ascii=False)
    assert "已锁定" not in history_json
    assert "未截止作业" not in history_json
    assert "共 2 项" not in history_json
    # No per-row "已截止" tag: the state lives in the header chip/subtitle only.
    for item in layout["items"]:
        assert "已截止" not in json.dumps(item, ensure_ascii=False)
        assert item["due_text"].startswith("截止 ")
    assert layout["timeline"] is not None
    entries = layout["timeline"]["entries"]
    assert [(entry["date"], entry["weekday"], entry["time"]) for entry in entries] == [
        ("2026-12-26", "星期六", "07:50"),
        ("2026-12-20", "星期日", "07:50"),
    ]
    assert [entry["group_first"] for entry in entries] == [True, True]
    assert [entry["group_size"] for entry in entries] == [1, 1]

    # Empty states use scope-specific wording.
    empty_history = exporter.build_export_layout(
        [active], class_name="高二（3）班", scope="history", now=now
    )
    assert empty_history["empty"] is True
    assert empty_history["items"] == []
    assert empty_history["timeline"]["entries"] == []
    assert empty_history["empty_state"]["title"] == "暂无历史作业"
    assert "已截止" in empty_history["empty_state"]["subtitle"]
    # Empty headers drop the ordering hint but keep date, generated time and a
    # muted zero-count chip (no red for "0 项").
    assert empty_history["header"]["subtitle_parts"] == [
        "2026年12月26日 星期六",
        "生成于 17:30",
    ]
    assert empty_history["header"]["subtitle"] == "2026年12月26日 星期六 生成于 17:30"
    assert empty_history["header"]["chips"] == ["已截止 0 项"]

    empty_all = exporter.build_export_layout(
        [overdue_recent, overdue_old], class_name="高二（3）班", scope="all", now=now
    )
    assert empty_all["empty"] is True
    assert empty_all["items"] == []
    assert empty_all["empty_state"]["title"] == "暂无未截止作业"
    assert empty_all["header"]["subtitle_parts"] == [
        "2026年12月26日 星期六",
        "生成于 17:30",
    ]
    assert empty_all["header"]["subtitle"] == "2026年12月26日 星期六 生成于 17:30"
    assert empty_all["header"]["chips"] == ["未截止 0 项"]
    assert "已截止" not in json.dumps(empty_all, ensure_ascii=False)


def test_scopes_render_only_their_own_items_and_ignore_lock_state():
    """Pixel-identical proof: overdue never affects ``all``, active never
    affects ``history``, and ``locked`` never changes a single pixel."""
    now = datetime(2026, 12, 26, 17, 30)
    active = make_assignment(
        id="a1", title="语文背诵", due_date="2026-12-27", due_time="07:50"
    )
    active_locked = dict(active, locked=True)
    overdue = make_assignment(
        id="o1",
        title="已截止的数学作业",
        subject_name="数学",
        subject_color="#3565a6",
        due_date="2026-12-25",
        due_time="07:50",
    )
    overdue_locked = dict(overdue, locked=True)
    undated = make_assignment(
        id="u1", title="未设置日期的作业", due_date=None, due_time=""
    )
    mixed = [active, overdue, undated]

    # scope=all ignores overdue items completely.
    assert exporter.render_overview_png(
        mixed, class_name="高二（3）班", scope="all", now=now
    ) == exporter.render_overview_png(
        [active, undated], class_name="高二（3）班", scope="all", now=now
    )
    # scope=history ignores active and undated items completely.
    assert exporter.render_overview_png(
        mixed, class_name="高二（3）班", scope="history", now=now
    ) == exporter.render_overview_png(
        [overdue], class_name="高二（3）班", scope="history", now=now
    )
    # The locked flag changes no pixel in either scope.
    for scope in ("all", "history"):
        unlocked = [active, overdue, undated]
        locked = [active_locked, overdue_locked, undated]
        assert exporter.render_overview_png(
            unlocked, class_name="高二（3）班", scope=scope, now=now
        ) == exporter.render_overview_png(
            locked, class_name="高二（3）班", scope=scope, now=now
        )


# ---------------------------------------------------------------------------
# PNG rendering / palette
# ---------------------------------------------------------------------------
def test_render_overview_png_uses_v16_board_palette():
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
            due_date="2026-12-28",
            due_time="08:30",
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
            title="全科阅读打卡",
            content="每天阅读 30 分钟并记录。",
            subject_name="全科",
            subject_color="#9b7a36",
            due_date="2026-12-26",
            due_time="23:59",
            locked=True,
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
            title="昨天的物理实验报告",
            content="实验报告已截止，作为历史示例。",
            subject_name="物理",
            subject_color="#257782",
            due_date="2026-12-26",
            due_time="07:50",
            locked=True,
        ),
    ]

    all_layout = exporter.build_export_layout(
        assignments, class_name="高二（3）班", scope="all", now=now
    )
    data = exporter.render_overview_png(
        assignments, class_name="高二（3）班", scope="all", now=now
    )
    assert data[:8] == PNG_SIGNATURE
    width, height = png_dimensions(data)
    assert width == exporter.CANVAS_WIDTH == 1600
    assert height == all_layout["height"]
    assert height >= exporter.MIN_CANVAS_HEIGHT
    assert len(data) > 20_000  # rich content, not an empty canvas
    # 4 active cards in two columns; the two overdue ones are not drawn.
    assert len(all_layout["items"]) == 4
    assert [item["title"] for item in all_layout["items"]] == [
        "全科阅读打卡",
        "语文练习册第 12 页",
        "数学分层作业 A 层",
        "物理实验报告",
    ]
    assert "已截止" not in json.dumps(all_layout, ensure_ascii=False)
    assert "已锁定" not in json.dumps(all_layout, ensure_ascii=False)

    with open_png(data) as image:
        assert image.format == "PNG"
        assert image.mode == "RGB"
        assert image.size == (width, height)
        colors = image.getcolors(maxcolors=1_000_000)
        assert colors is not None
        assert len(colors) > 50  # band, cards, badges and text were drawn
        assert_flat_board_canvas(image, all_layout)
        # One solid deep-green header band; the old gold/green decorative top
        # bar is gone, so corner, centre and right edge are the same green.
        assert rgb_at(image, 0, 0) == exporter.TOPBAR_BG
        assert rgb_at(image, width // 2, 4) == exporter.TOPBAR_BG
        assert rgb_at(image, width - 1, 4) == exporter.TOPBAR_BG
        # No warm paper anywhere: the card surface is pure white and the
        # canvas around it is the neutral gray-green --paper token.
        first_card_top = all_layout["content_top"]
        assert rgb_at(image, exporter.MARGIN_X + 40, first_card_top + 10) == exporter.SURFACE
        assert rgb_at(image, exporter.MARGIN_X - 12, first_card_top + 10) == exporter.PAPER
        assert rgb_at(image, width - exporter.MARGIN_X + 12, first_card_top + 10) == exporter.PAPER
        # The first card has a 1px --line border and a soft neutral shadow
        # (card radius 10, no 24px bubble, no beige shadow).
        card_mid_x = exporter.MARGIN_X + exporter.CARD_WIDTH // 2
        first_height = all_layout["columns"][0][0]["height"]
        assert rgb_at(image, card_mid_x, first_card_top) == exporter.LINE
        assert rgb_at(image, card_mid_x, first_card_top + first_height + 2) == exporter.CARD_SHADOW
        assert rgb_at(image, card_mid_x, first_card_top - 2) == exporter.PAPER
        # Footer divider is a neutral hairline on paper, not a warm divider.
        assert rgb_at(image, width // 2, all_layout["footer_divider_y"]) == exporter.LINE
        # Cards and columns fit inside the canvas with the footer below them.
        for column in all_layout["columns"]:
            for index, entry in enumerate(column):
                assert entry["offset"] >= 0
                if index + 1 < len(column):
                    assert (
                        entry["offset"] + entry["height"]
                        <= column[index + 1]["offset"]
                    ), column
            assert column[-1]["offset"] + column[-1]["height"] <= all_layout["content_height"]
        assert (
            all_layout["content_top"] + all_layout["content_height"]
            < all_layout["footer_divider_y"]
            < all_layout["footer_text_y"]
            < height
        )

    history_layout = exporter.build_export_layout(
        assignments, class_name="高二（3）班", scope="history", now=now
    )
    history = exporter.render_overview_png(
        assignments, class_name="高二（3）班", scope="history", now=now
    )
    assert history[:8] == PNG_SIGNATURE
    history_width, history_height = png_dimensions(history)
    assert history_width == 1600
    assert history_height == history_layout["height"]
    assert history_height >= exporter.MIN_CANVAS_HEIGHT
    assert len(history_layout["items"]) == 2
    assert "已锁定" not in json.dumps(history_layout, ensure_ascii=False)

    with open_png(history) as image:
        assert image.format == "PNG"
        assert image.mode == "RGB"
        assert image.size == (history_width, history_height)
        colors = image.getcolors(maxcolors=1_000_000)
        assert colors is not None and len(colors) > 50
        assert_flat_board_canvas(image, history_layout)
        # The vertical rail and its nodes are really painted at the layout
        # coordinates, and the date column stays left of the rail.
        timeline = history_layout["timeline"]
        entries = timeline["entries"]
        rail_x = timeline["rail_x"]
        assert rail_x == exporter.TIMELINE_RAIL_X
        assert timeline["label_right_x"] < rail_x - exporter.TIMELINE_NODE_RADIUS
        assert rail_x < timeline["card_x"]
        assert (
            timeline["card_x"] + timeline["card_width"]
            == exporter.CANVAS_WIDTH - exporter.MARGIN_X
        )
        first_entry = entries[0]
        first_node_y = history_layout["content_top"] + first_entry["node_y"]
        # Brand-green node with a white core; the rail and connector are neutral.
        assert rgb_at(image, rail_x, first_node_y) == exporter.SURFACE
        assert (
            rgb_at(image, rail_x + exporter.TIMELINE_NODE_RADIUS - 3, first_node_y)
            == exporter.BRAND
        )
        connector_x = (rail_x + exporter.TIMELINE_CARD_X) // 2
        assert rgb_at(image, connector_x, first_node_y) == exporter.TIMELINE_RAIL
        for previous, current in zip(entries, entries[1:]):
            previous_y = history_layout["content_top"] + previous["node_y"]
            current_y = history_layout["content_top"] + current["node_y"]
            midpoint = (previous_y + current_y) // 2
            assert rgb_at(image, rail_x, midpoint) == exporter.TIMELINE_RAIL
        assert (
            history_layout["content_top"] + entries[-1]["top"] + entries[-1]["height"]
            < history_layout["footer_divider_y"]
            < history_height
        )


def test_zero_attachments_never_draw_attachment_zero():
    """No per-card "附件 0"; real counts still show and zero cards stay clean."""
    now = datetime(2026, 12, 26, 17, 30)
    zero = make_assignment(
        id="zero",
        title="无附件作业",
        content="完成练习并按时提交。",
        subject_name="语文",
        subject_color="#a94e41",
        due_date="2026-12-27",
        due_time="07:50",
        attachments=[],
    )
    with_files = make_assignment(
        id="files",
        title="有附件作业",
        content="完成练习并按时提交。",
        subject_name="数学",
        subject_color="#3565a6",
        level_name="A 层",
        due_date="2026-12-28",
        due_time="07:50",
        attachments=[{"id": 1}, {"id": 2}],
    )
    layout = exporter.build_export_layout(
        [zero, with_files], class_name="高二（3）班", scope="all", now=now
    )
    assert [item["id"] for item in layout["items"]] == ["zero", "files"]
    assert [item["attachments"] for item in layout["items"]] == [0, 2]
    # Attachments do not change card height; both keep their due-text meta row.
    for item in layout["items"]:
        assert item["height"] == (
            2 * exporter.CARD_PAD
            + exporter.BADGE_HEIGHT
            + 16
            + len(item["title_lines"]) * exporter.TITLE_LINE_HEIGHT
            + 10
            + len(item["content_lines"]) * exporter.BODY_LINE_HEIGHT
            + 16
            + 1
            + 16
            + exporter.META_HEIGHT
        )

    data = exporter.render_overview_png(
        [zero, with_files], class_name="高二（3）班", scope="all", now=now
    )
    with open_png(data) as image:
        assert_flat_board_canvas(image, layout)
        for column_index, item in enumerate(layout["items"]):
            x = exporter.MARGIN_X + column_index * (
                exporter.CARD_WIDTH + exporter.COLUMN_GAP
            )
            top = layout["content_top"]
            center_y = top + item["height"] - exporter.CARD_PAD - exporter.META_HEIGHT / 2
            right = x + exporter.CARD_WIDTH - exporter.CARD_PAD
            left = x + exporter.CARD_PAD
            right_box = (
                int(right - 130),
                int(center_y - 10),
                int(right),
                int(center_y + 10),
            )
            right_colors = region_colors(image, right_box)
            if item["attachments"]:
                # "附件 2" is drawn in the muted meta colour.
                assert right_colors != {exporter.SURFACE}, item["id"]
                assert exporter.MUTED in right_colors, item["id"]
            else:
                # Zero attachments leave the right meta area pure white.
                assert right_colors == {exporter.SURFACE}, item["id"]
            # The due text (普通文字) still lives on the left of the meta row.
            due_box = (
                int(left),
                int(center_y - 10),
                int(left + 260),
                int(center_y + 10),
            )
            due_colors = region_colors(image, due_box)
            assert exporter.INK_SOFT in due_colors, item["id"]


def test_history_cards_shed_per_row_overdue_tag_and_repeated_deadline():
    """History rows carry no red "已截止" pill and do not repeat the deadline."""
    now = datetime(2026, 12, 29, 21, 45)
    items = sample_history_items()
    layout = exporter.build_export_layout(
        items, class_name="高二（3）班", scope="history", now=now
    )
    entries = layout["timeline"]["entries"]
    layout_items = layout["items"]
    # h1 (index 0) has 2 attachments -> keeps a meta row for the attachment only;
    # h2 (index 1) has none -> no divider/meta row at all.
    assert layout_items[0]["attachments"] == 2
    assert layout_items[1]["attachments"] == 0
    assert layout_items[0]["height"] == (
        2 * exporter.TIMELINE_CARD_PAD
        + exporter.BADGE_HEIGHT
        + 16
        + len(layout_items[0]["title_lines"]) * exporter.TITLE_LINE_HEIGHT
        + 10
        + len(layout_items[0]["content_lines"]) * exporter.BODY_LINE_HEIGHT
        + 16
        + 1
        + 16
        + exporter.META_HEIGHT
    )
    assert layout_items[1]["height"] == (
        2 * exporter.TIMELINE_CARD_PAD
        + exporter.BADGE_HEIGHT
        + 16
        + len(layout_items[1]["title_lines"]) * exporter.TITLE_LINE_HEIGHT
        + 10
        + len(layout_items[1]["content_lines"]) * exporter.BODY_LINE_HEIGHT
    )
    # The deadline data is still available to tests/callers (and drawn in the
    # left date/time column), but never repeated as a per-row tag.
    for item in layout_items:
        assert "已截止" not in json.dumps(item, ensure_ascii=False)
        assert item["due_text"].startswith("截止 ")

    data = exporter.render_overview_png(
        items, class_name="高二（3）班", scope="history", now=now
    )
    with open_png(data) as image:
        assert_flat_board_canvas(image, layout)
        timeline = layout["timeline"]
        card_x = timeline["card_x"]
        card_w = timeline["card_width"]
        # (a) The area where the red "已截止" pill used to sit (right side of the
        # badge row) is plain white for every row.
        for entry in entries:
            card_top = layout["content_top"] + entry["top"]
            badge_cy = card_top + exporter.TIMELINE_CARD_PAD + exporter.BADGE_HEIGHT // 2
            right = card_x + card_w - exporter.TIMELINE_CARD_PAD
            badge_box = (
                int(right - 130),
                int(badge_cy - 10),
                int(right),
                int(badge_cy + 10),
            )
            assert region_colors(image, badge_box) == {exporter.SURFACE}, entry["index"]
        # (b) No red pills or red deadline text in the content area; the only
        # semantic red is the single header "已截止 N 项" count chip.
        content_box = (
            0,
            layout["content_top"],
            exporter.CANVAS_WIDTH,
            layout["content_top"] + layout["content_height"] + 8,
        )
        content_colors = region_colors(image, content_box)
        assert exporter.DANGER not in content_colors
        assert exporter.DANGER_SOFT not in content_colors
        band_bottom = layout["content_top"] - exporter.HEADER_CONTENT_GAP
        band_colors = region_colors(image, (0, 0, exporter.CANVAS_WIDTH, band_bottom))
        assert exporter.DANGER in band_colors
        assert exporter.DANGER_SOFT in band_colors
        # (c) h1 shows "附件 2" on the right of its meta row, while the left side
        # (where "截止 2026-…" used to repeat the date column) stays white.
        first = entries[0]
        first_top = layout["content_top"] + first["top"]
        first_center_y = (
            first_top
            + first["height"]
            - exporter.TIMELINE_CARD_PAD
            - exporter.META_HEIGHT / 2
        )
        left = card_x + exporter.TIMELINE_CARD_PAD
        right = card_x + card_w - exporter.TIMELINE_CARD_PAD
        repeated_due_box = (
            int(left),
            int(first_center_y - 10),
            int(left + 360),
            int(first_center_y + 10),
        )
        assert region_colors(image, repeated_due_box) == {exporter.SURFACE}
        attachment_box = (
            int(right - 130),
            int(first_center_y - 10),
            int(right),
            int(first_center_y + 10),
        )
        attachment_colors = region_colors(image, attachment_box)
        assert attachment_colors != {exporter.SURFACE}
        assert exporter.MUTED in attachment_colors
        # (d) h2 has no meta row: its bottom area is plain white card and the
        # neutral shadow starts right below the card border.
        second = entries[1]
        second_bottom = layout["content_top"] + second["top"] + second["height"]
        middle_x = card_x + card_w // 2
        assert rgb_at(image, middle_x, second_bottom - 8) == exporter.SURFACE
        assert rgb_at(image, middle_x, second_bottom) == exporter.LINE
        assert rgb_at(image, middle_x, second_bottom + 2) == exporter.CARD_SHADOW
        assert (
            rgb_at(
                image,
                middle_x,
                second_bottom + exporter.TIMELINE_CARD_SHADOW_OFFSET + 2,
            )
            == exporter.PAPER
        )


def test_long_class_name_wraps_in_band_without_overlapping_cards():
    now = datetime(2026, 12, 29, 21, 45)
    long_name = "高二（3）班" * 5 + "物理竞赛实验班"
    assert len(long_name) <= CLASS_NAME_MAX_LENGTH
    active = make_assignment(due_date="2026-12-30", due_time="08:30")
    short_layout = exporter.build_export_layout(
        [active], class_name="高二（3）班", scope="all", now=now
    )
    layout = exporter.build_export_layout(
        [active], class_name=long_name, scope="all", now=now
    )
    assert layout["header"]["title"] == f"{long_name} 作业总览"
    assert len(layout["header"]["title_lines"]) == 2
    assert all(line.strip() for line in layout["header"]["title_lines"])
    band_bottom = layout["content_top"] - exporter.HEADER_CONTENT_GAP
    short_band_bottom = short_layout["content_top"] - exporter.HEADER_CONTENT_GAP
    assert band_bottom > short_band_bottom
    data = exporter.render_overview_png(
        [active], class_name=long_name, scope="all", now=now
    )
    with open_png(data) as image:
        assert image.size == (exporter.CANVAS_WIDTH, layout["height"])
        fonts = exporter._build_fonts()
        max_title_width = (
            exporter.CANVAS_WIDTH
            - 2 * exporter.MARGIN_X
            + exporter._text_em(fonts.header)
        )
        for line in layout["header"]["title_lines"]:
            assert exporter._text_width(fonts.header, line) <= max_title_width, line
        assert rgb_at(image, 16, band_bottom - 1) == exporter.TOPBAR_BG
        assert rgb_at(image, 16, band_bottom) == exporter.PAPER
        assert_flat_board_canvas(image, layout)
        # The card starts below the taller band; nothing is overlapped by it.
        assert (
            rgb_at(image, exporter.MARGIN_X + 40, layout["content_top"] + 10)
            == exporter.SURFACE
        )
        assert rgb_at(image, exporter.MARGIN_X + 40, band_bottom + 4) == exporter.PAPER


def test_wrap_text_keeps_words_and_punctuation_attached():
    """Long titles/contents never strand punctuation or split numbers/words."""
    fonts = exporter._build_fonts()
    title_width = exporter.TIMELINE_CARD_WIDTH - 2 * exporter.TIMELINE_CARD_PAD
    title = "“一二·九”主题班会观后感（超长标题示例，用于验证自动换行与布局不重叠）"
    title_lines = exporter._wrap_text(
        title, fonts.title, title_width, exporter.TITLE_MAX_LINES
    )
    assert title_lines and "".join(title_lines) == title
    for line in title_lines:
        assert not line.startswith(("）", "。", "，", "、", "；", "：", "”"))
        assert not line.endswith(("（", "“", "《", "【"))

    content_width = exporter.CARD_WIDTH - 2 * exporter.CARD_PAD
    content = (
        "实验报告需要包含实验目的、步骤、数据记录与误差分析，字数不少于 300 字。"
        "请在周五前交给班长。"
    )
    content_lines = exporter._wrap_text(
        content, fonts.body, content_width, exporter.CONTENT_MAX_LINES
    )
    assert content_lines
    # Only wrap-boundary spaces may disappear; all real characters survive.
    assert "".join(content_lines).replace(" ", "") == content.replace(" ", "")
    assert any("300" in line for line in content_lines)  # numbers are not split
    for line in content_lines:
        assert not line.startswith(("。", "，", "、", "；", "："))
        assert not line.endswith(("（", "“", "《", "【"))
        assert (
            exporter._text_width(fonts.body, line)
            <= content_width + exporter._text_em(fonts.body)
        )

    # Latin words stay whole even at a narrow width.
    words = exporter._wrap_text("请完成 Unit 5 单词表并背诵。", fonts.body, 190, 8)
    assert any("Unit" in line for line in words), words
    assert all(
        exporter._text_width(fonts.body, line)
        <= 190 + exporter._text_em(fonts.body)
        for line in words
    )

    # Over-long text is clipped to the line cap with an ellipsis.
    long_text = "这是一段很长的作业内容，用来验证自动换行、截断与省略号。" * 12
    clipped = exporter._wrap_text(
        long_text, fonts.body, content_width, exporter.CONTENT_MAX_LINES
    )
    assert len(clipped) == exporter.CONTENT_MAX_LINES
    assert clipped[-1].endswith("…")
    assert (
        exporter._text_width(fonts.body, clipped[-1]) <= content_width
    )
    assert all(
        exporter._text_width(fonts.body, line)
        <= content_width + exporter._text_em(fonts.body)
        for line in clipped
    )


# ---------------------------------------------------------------------------
# History timeline: grouping, ordering, no overlap, long content
# ---------------------------------------------------------------------------
def test_history_timeline_groups_by_date_orders_desc_and_never_overlaps():
    now = datetime(2026, 12, 29, 21, 45)
    history_items = sample_history_items()
    active = make_assignment(
        id="a1", title="未截止作业", due_date="2026-12-30", due_time="08:30"
    )
    undated = make_assignment(
        id="u1", title="未设置日期", due_date=None, due_time=""
    )
    mixed = [active, *history_items, undated]

    layout = exporter.build_export_layout(
        mixed, class_name="高二（3）班", scope="history", now=now
    )
    assert layout["empty"] is False
    assert layout["header"]["title"] == "高二（3）班 历史作业时间轴"
    assert layout["header"]["subtitle_parts"] == [
        "2026年12月29日 星期二",
        "按截止时间倒序",
        "生成于 21:45",
    ]
    assert layout["header"]["subtitle"] == "2026年12月29日 星期二 按截止时间倒序 生成于 21:45"
    assert layout["header"]["chips"] == ["已截止 5 项"]
    items = layout["items"]
    assert [item["id"] for item in items] == ["h1", "h2", "h3", "h4", "h5"]
    assert all(item["id"] not in {"a1", "u1"} for item in items)

    timeline = layout["timeline"]
    assert timeline["card_width"] == exporter.TIMELINE_CARD_WIDTH
    assert timeline["node_offset_y"] == exporter.TIMELINE_NODE_OFFSET_Y
    entries = timeline["entries"]
    assert [entry["index"] for entry in entries] == [0, 1, 2, 3, 4]
    assert [entry["date"] for entry in entries] == [
        "2026-12-26",
        "2026-12-26",
        "2026-12-26",
        "2026-12-25",
        "2026-12-20",
    ]
    assert [entry["date_label"] for entry in entries] == [
        "12月26日",
        "12月26日",
        "12月26日",
        "12月25日",
        "12月20日",
    ]
    assert [entry["weekday"] for entry in entries] == [
        "星期六",
        "星期六",
        "星期六",
        "星期五",
        "星期日",
    ]
    assert [entry["year"] for entry in entries] == ["2026年"] * 5
    assert [entry["time"] for entry in entries] == [
        "23:59",
        "08:30",
        "07:50",
        "全天",
        "07:50",
    ]
    assert [entry["group_first"] for entry in entries] == [True, False, False, True, True]
    assert [entry["group_size"] for entry in entries] == [3, 3, 3, 1, 1]
    # Descending order within the same day.
    same_day_times = [entry["time"] for entry in entries[:3]]
    assert same_day_times == ["23:59", "08:30", "07:50"]

    # Geometry: cards stack with fixed gaps (larger between date groups) and
    # the last card ends exactly at content_height, so nothing overlaps.
    assert entries[0]["top"] == 0
    for previous, current in zip(entries, entries[1:]):
        gap = current["top"] - (previous["top"] + previous["height"])
        expected = (
            exporter.TIMELINE_CARD_GAP
            if previous["date"] == current["date"]
            else exporter.TIMELINE_GROUP_GAP
        )
        assert gap == expected
        assert previous["node_y"] == previous["top"] + exporter.TIMELINE_NODE_OFFSET_Y
        assert current["node_y"] == current["top"] + exporter.TIMELINE_NODE_OFFSET_Y
    assert layout["content_height"] == timeline["height"]
    assert entries[-1]["top"] + entries[-1]["height"] == layout["content_height"]
    assert (
        layout["content_top"] + layout["content_height"]
        < layout["footer_divider_y"]
        < layout["footer_text_y"]
        < layout["height"]
    )

    # Card content: tags, title, content, attachments and deadline text.
    first = items[0]
    assert first["subject"] == "化学"
    assert first["level"] == "A/B 通用"
    assert first["due_text"] == "截止 2026-12-26 23:59"
    assert first["attachments"] == 2
    assert first["title_lines"] and "同一天最晚截止的化学作业" in first["title_lines"][0]
    assert any("化学方程式配平" in line for line in first["content_lines"])
    fourth = items[3]
    assert fourth["content_empty"] is True
    assert fourth["content_lines"] == ["（未填写内容）"]
    assert fourth["due_text"] == "截止 2026-12-25"
    assert fourth["time_label"] == "全天"
    assert items[4]["attachments"] == 3

    data = exporter.render_overview_png(
        mixed, class_name="高二（3）班", scope="history", now=now
    )
    width, height = png_dimensions(data)
    assert width == 1600
    assert height == layout["height"]
    assert height >= exporter.MIN_CANVAS_HEIGHT
    with open_png(data) as image:
        colors = image.getcolors(maxcolors=1_000_000)
        assert colors is not None and len(colors) > 50
        assert_flat_board_canvas(image, layout)
        rail_x = timeline["rail_x"]
        # Big node for the first row of a group; small node for the second row.
        first_node_y = layout["content_top"] + entries[0]["node_y"]
        second_node_y = layout["content_top"] + entries[1]["node_y"]
        assert rgb_at(image, rail_x, first_node_y) == exporter.SURFACE
        assert (
            rgb_at(image, rail_x + exporter.TIMELINE_NODE_RADIUS - 3, first_node_y)
            == exporter.BRAND
        )
        assert rgb_at(image, rail_x, second_node_y) == exporter.TIMELINE_NODE_SMALL
        for previous, current in zip(entries, entries[1:]):
            midpoint = (
                layout["content_top"] + previous["node_y"] + layout["content_top"] + current["node_y"]
            ) // 2
            assert rgb_at(image, rail_x, midpoint) == exporter.TIMELINE_RAIL


def test_history_timeline_grows_with_many_entries_and_handles_long_text():
    now = datetime(2026, 12, 29, 21, 45)
    base_layout = exporter.build_export_layout(
        sample_history_items(), class_name="高二（3）班", scope="history", now=now
    )
    many = [
        make_assignment(
            id=f"m{index}",
            title=f"历史作业第 {index + 1} 项：包含一个较长的标题用于测试换行与高度自适应",
            content="这是一段很长的历史作业内容，用来验证时间轴卡片会自动换行并在超出时安全截断。"
            * 6,
            subject_name="数学" if index % 2 else "语文",
            subject_color="#3565a6" if index % 2 else "#a94e41",
            level_name="A 层" if index % 2 else None,
            due_date=(date(2026, 12, 1) + timedelta(days=index)).isoformat(),
            due_time="07:50",
            attachments=[{"id": i} for i in range(index % 9)],
        )
        for index in range(14)
    ]
    layout = exporter.build_export_layout(
        many, class_name="高二（3）班", scope="history", now=now
    )
    entries = layout["timeline"]["entries"]
    assert len(entries) == 14
    assert len({entry["date"] for entry in entries}) == 14
    assert [entry["date"] for entry in entries] == sorted(
        (entry["date"] for entry in entries), reverse=True
    )
    # Every long title/content is wrapped safely (never more than the caps).
    for item in layout["items"]:
        assert 1 <= len(item["title_lines"]) <= exporter.TITLE_MAX_LINES
        assert 1 <= len(item["content_lines"]) <= exporter.CONTENT_MAX_LINES
        assert item["title_lines"][-1].endswith("…") or len(item["title_lines"]) < 2
    assert any(
        line.endswith("…")
        for item in layout["items"]
        for line in (item["title_lines"] + item["content_lines"])
    )
    for previous, current in zip(entries, entries[1:]):
        assert previous["top"] + previous["height"] <= current["top"]
    assert layout["content_height"] == entries[-1]["top"] + entries[-1]["height"]
    assert layout["height"] > base_layout["height"]

    data = exporter.render_overview_png(
        many, class_name="高二（3）班", scope="history", now=now
    )
    width, height = png_dimensions(data)
    assert (width, height) == (1600, layout["height"])
    assert height > base_layout["height"]
    with open_png(data) as image:
        assert image.mode == "RGB"
        assert len(image.getcolors(maxcolors=1_000_000) or []) > 50

    # Fallback fonts (Pillow default) must never crash the timeline layout.
    fallback = exporter.render_overview_png(
        many, class_name="高二（3）班" * 4, scope="history", now=now, font_candidates=[]
    )
    assert fallback[:8] == PNG_SIGNATURE
    assert png_dimensions(fallback)[0] == 1600
    assert len(fallback) > 5_000
    # A malformed/undated item is never treated as overdue, so history stays
    # empty for it instead of crashing on date parsing.
    weird = exporter.build_export_layout(
        [
            make_assignment(id="w1", title="坏日期", due_date="bad-date", due_time="07:50"),
            make_assignment(id="w2", title="空日期", due_date=None, due_time=""),
        ],
        scope="history",
        now=now,
    )
    assert weird["empty"] is True
    assert weird["timeline"]["entries"] == []


def test_history_empty_state_and_full_font_fallback():
    now = datetime(2026, 12, 5, 9, 0)
    only_active = [
        make_assignment(title="未截止作业", due_date="2026-12-10", due_time="07:50")
    ]
    layout = exporter.build_export_layout(
        only_active, class_name="高二（3）班", scope="history", now=now
    )
    assert layout["empty"] is True
    assert layout["items"] == []
    assert layout["timeline"]["entries"] == []
    assert layout["content_height"] == exporter.EMPTY_CARD_HEIGHT
    data = exporter.render_overview_png(
        only_active, class_name="高二（3）班", scope="history", now=now
    )
    width, height = png_dimensions(data)
    assert width == 1600
    assert height == layout["height"] >= exporter.MIN_CANVAS_HEIGHT
    assert len(data) > 5_000
    assert layout["header"]["chips"] == ["已截止 0 项"]
    assert layout["header"]["subtitle_parts"] == [
        "2026年12月5日 星期六",
        "生成于 09:00",
    ]
    with open_png(data) as image:
        assert image.size == (width, height)
        assert image.mode == "RGB"
        assert_flat_board_canvas(image, layout)
        # Empty state: white card + brand-soft document icon tile + friendly copy.
        center_x = exporter.CANVAS_WIDTH // 2
        card_top = layout["content_top"]
        assert rgb_at(image, center_x, card_top + 10) == exporter.SURFACE
        assert rgb_at(image, center_x, card_top + 60) == exporter.BRAND_SOFT
        assert rgb_at(image, center_x, card_top + 140) == exporter.SURFACE
        assert rgb_at(image, center_x, card_top + exporter.EMPTY_CARD_HEIGHT - 10) == exporter.SURFACE
        band_colors = region_colors(
            image, (0, 0, exporter.CANVAS_WIDTH, card_top - exporter.HEADER_CONTENT_GAP)
        )
        assert exporter.TOPBAR_CHIP_BG in band_colors  # muted "已截止 0 项" chip
        assert exporter.DANGER not in band_colors  # zero count is not red
        assert exporter.BRAND_SOFT not in band_colors

    # Empty active overview when every assignment is already overdue.
    overdue_only = [
        make_assignment(
            title="已截止作业", due_date="2026-12-01", due_time="07:50", locked=True
        )
    ]
    all_layout = exporter.build_export_layout(
        overdue_only, class_name="高二（3）班", scope="all", now=now
    )
    assert all_layout["empty"] is True
    assert all_layout["empty_state"]["title"] == "暂无未截止作业"
    assert "已截止" not in json.dumps(all_layout, ensure_ascii=False)
    empty_all = exporter.render_overview_png(
        overdue_only, class_name="高二（3）班", scope="all", now=now
    )
    assert empty_all[:8] == PNG_SIGNATURE
    assert png_dimensions(empty_all)[0] == 1600
    assert len(empty_all) > 5_000
    assert all_layout["header"]["chips"] == ["未截止 0 项"]
    with open_png(empty_all) as image:
        assert image.size == (exporter.CANVAS_WIDTH, all_layout["height"])
        assert_flat_board_canvas(image, all_layout)
        center_x = exporter.CANVAS_WIDTH // 2
        card_top = all_layout["content_top"]
        assert rgb_at(image, center_x, card_top + 10) == exporter.SURFACE
        assert rgb_at(image, center_x, card_top + 60) == exporter.BRAND_SOFT
        band_colors = region_colors(
            image, (0, 0, exporter.CANVAS_WIDTH, card_top - exporter.HEADER_CONTENT_GAP)
        )
        assert exporter.TOPBAR_CHIP_BG in band_colors  # muted "未截止 0 项" chip
        assert exporter.DANGER not in band_colors
        assert exporter.BRAND_SOFT not in band_colors


# ---------------------------------------------------------------------------
# Resilience: missing fonts, malformed assignments, many cards
# ---------------------------------------------------------------------------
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
        # Overdue extreme item: only appears in the history timeline.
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
        # Active extreme item: appears in the all overview.
        make_assignment(
            title=long_title,
            content=long_content,
            subject_name="数学",
            subject_color="#not-a-color",
            level_name="A/B 通用",
            locked=True,
            attachments=[{"id": i} for i in range(8)],
            due_date="2026-12-28",
            due_time="08:30",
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
        # Raw DB rows (subject/level keys instead of public display fields).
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
        {
            "id": 100,
            "title": "原始数据库历史行",
            "content": "历史时间轴也要兼容原始数据库行。",
            "scope": "subject",
            "subject": "physics",
            "level": None,
            "due_date": "2026-12-24",
            "due_time": "07:50",
            "locked": 1,
            "attachments": [],
        },
    ]
    all_layout = exporter.build_export_layout(
        extreme, class_name="高二（3）班" * 5, scope="all", now=now
    )
    # The malformed/undated rows are active, and the two DB rows with
    # 2026-12-28 deadlines are active: four active cards in total.
    assert len(all_layout["items"]) == 4
    assert all_layout["header"]["title_lines"]
    data = exporter.render_overview_png(
        extreme, class_name="高二（3）班" * 5, scope="all", now=now
    )
    width, height = png_dimensions(data)
    assert width == 1600
    assert height == all_layout["height"] >= exporter.MIN_CANVAS_HEIGHT
    with open_png(data) as image:
        assert image.size == (width, height)

    history_layout = exporter.build_export_layout(
        extreme, class_name="高二（3）班" * 5, scope="history", now=now
    )
    assert [item["id"] for item in history_layout["items"]] == [None, 100]
    history_data = exporter.render_overview_png(
        extreme, class_name="高二（3）班" * 5, scope="history", now=now
    )
    history_width, history_height = png_dimensions(history_data)
    assert history_width == 1600
    assert history_height == history_layout["height"]
    assert len(history_data) > 20_000

    # Many cards grow the canvas instead of clipping or failing.
    many = [
        make_assignment(
            title=f"第 {index + 1} 项作业",
            due_date="2026-12-28",
            due_time="08:30",
        )
        for index in range(16)
    ]
    many_layout = exporter.build_export_layout(
        many, class_name="高二（3）班", scope="all", now=now
    )
    many_data = exporter.render_overview_png(many, class_name="高二（3）班", now=now)
    many_width, many_height = png_dimensions(many_data)
    assert many_width == 1600
    assert many_height == many_layout["height"] > height
    for column in many_layout["columns"]:
        for index, entry in enumerate(column):
            assert entry["offset"] >= 0
            if index + 1 < len(column):
                assert (
                    entry["offset"] + entry["height"] <= column[index + 1]["offset"]
                )
        assert (
            column[-1]["offset"] + column[-1]["height"]
            <= many_layout["content_height"]
        )


# ---------------------------------------------------------------------------
# HTTP endpoint: /api/export/image
# ---------------------------------------------------------------------------
def _seed_board(hw):
    """Seed 3 active + 2 overdue assignments; locked flags are ignored."""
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

    with open_png(data) as image:
        assert image.format == "PNG"
        assert image.mode == "RGB"
        assert image.size == (width, height)
        colors = image.getcolors(maxcolors=1_000_000)
        assert colors is not None and len(colors) > 50

    # The endpoint's PNG must match the exporter plan: scope=all renders only
    # the 3 active assignments, with no overdue/locked wording.
    board = client.get("/api/board").get_json()
    all_layout = exporter.build_export_layout(
        board["assignments"],
        class_name="高二（3）班",
        scope="all",
        now=datetime.now(),
    )
    assert all_layout["height"] == height
    assert len(all_layout["items"]) == 3
    assert all(
        not exporter.is_overdue(item, datetime.now()) for item in all_layout["items"]
    )
    assert "已截止" not in json.dumps(all_layout, ensure_ascii=False)
    assert "已锁定" not in json.dumps(all_layout, ensure_ascii=False)

    # Explicit scope values, including the default and case-insensitive forms.
    for query in ("?scope=all", "?scope=ALL", "?scope="):
        scoped = client.get(f"/api/export/image{query}")
        assert scoped.status_code == 200, query
        assert png_dimensions(scoped.data)[0] == 1600

    # history renders only the two overdue assignments as a timeline.
    history = client.get("/api/export/image?scope=history")
    assert history.status_code == 200
    assert history.mimetype == "image/png"
    history_height = png_dimensions(history.data)[1]
    assert history_height >= exporter.MIN_CANVAS_HEIGHT
    history_disposition = history.headers["Content-Disposition"]
    history_name = unquote(history_disposition.split("filename*=UTF-8''", 1)[1])
    assert re.fullmatch(r"历史作业-\d{8}-\d{4}\.png", history_name), history_name
    assert 'filename="homework-board-history-' in history_disposition

    history_layout = exporter.build_export_layout(
        board["assignments"],
        class_name="高二（3）班",
        scope="history",
        now=datetime.now(),
    )
    assert history_layout["height"] == history_height
    assert len(history_layout["items"]) == 2
    assert all(
        exporter.is_overdue(item, datetime.now()) for item in history_layout["items"]
    )
    assert history_layout["header"]["title"] == "高二（3）班 历史作业时间轴"
    assert len(history_layout["timeline"]["entries"]) == 2
    assert "已锁定" not in json.dumps(history_layout, ensure_ascii=False)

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
    with open_png(response.data) as image:
        assert image.size == (width, height)

    history = client.get("/api/export/image?scope=history")
    assert history.status_code == 200
    assert png_dimensions(history.data)[0] == 1600
    assert png_dimensions(history.data)[1] >= exporter.MIN_CANVAS_HEIGHT
    assert len(history.data) > 5_000


def test_export_endpoint_history_empty_when_nothing_overdue(client, hw):
    """A board with only active homework exports a clean empty history image."""
    today = date.today()
    hw["db"].create_assignment(
        title="未截止作业",
        content="还没到截止时间。",
        scope="subject",
        subject="chinese",
        level=None,
        due_date=(today + timedelta(days=2)).isoformat(),
        due_time="07:50",
    )
    response = client.get("/api/export/image?scope=history")
    assert response.status_code == 200
    assert response.mimetype == "image/png"
    width, height = png_dimensions(response.data)
    assert width == 1600
    assert height >= exporter.MIN_CANVAS_HEIGHT

    board = client.get("/api/board").get_json()
    layout = exporter.build_export_layout(
        board["assignments"], scope="history", now=datetime.now()
    )
    assert layout["empty"] is True
    assert layout["timeline"]["entries"] == []
    assert layout["empty_state"]["title"] == "暂无历史作业"
    assert layout["height"] == height

    # The same board's active overview contains the single assignment.
    all_response = client.get("/api/export/image?scope=all")
    assert all_response.status_code == 200
    all_layout = exporter.build_export_layout(
        board["assignments"], scope="all", now=datetime.now()
    )
    assert len(all_layout["items"]) == 1
    assert all_layout["height"] == png_dimensions(all_response.data)[1]
