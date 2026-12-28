# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 BD1BWG
"""Tests for export-folder settings, saving exports and opening folders."""

from __future__ import annotations

import json
import os
import re
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
from PIL import Image

from conftest import HEADERS
from homework_board import exporter, server as server_module
from homework_board.config import (
    DEFAULT_SETTINGS,
    EXPORT_DIR_MAX_LENGTH,
    NOTE_HEIGHT_TIERS,
    SettingsStore,
    sanitize_export_dir,
    sanitize_note_height_tier,
    validate_export_dir,
    validate_note_height_tier,
)
from homework_board.paths import resolve_data_dir
from homework_board.server import ApiError, create_app

REMOTE = {"REMOTE_ADDR": "203.0.113.50"}
LAN_REMOTE = {"REMOTE_ADDR": "192.168.10.99"}
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


# ---------------------------------------------------------------------------
# Test helpers
# ---------------------------------------------------------------------------
@pytest.fixture
def fake_home(tmp_path, monkeypatch):
    """Isolate the user's home directory and export defaults."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(exporter, "_home_dir", lambda: home)
    return home


def seed_board(hw, *, active: bool = True, overdue: bool = True) -> None:
    db = hw["db"]
    today = date.today()
    if active:
        db.create_assignment(
            title="语文背诵：静夜思",
            content="背诵并默写《静夜思》。",
            scope="subject",
            subject="chinese",
            level=None,
            due_date=(today + timedelta(days=1)).isoformat(),
            due_time="08:30",
        )
        db.create_assignment(
            title="数学分层作业 A 层",
            content="完成函数单调性专题练习 1–8 题。",
            scope="subject",
            subject="math",
            level="A",
            due_date=(today + timedelta(days=2)).isoformat(),
            due_time="07:50",
        )
    if overdue:
        db.create_assignment(
            title="昨天的物理实验报告",
            content="实验报告已截止，作为历史示例。",
            scope="subject",
            subject="physics",
            level=None,
            due_date=(today - timedelta(days=1)).isoformat(),
            due_time="07:50",
        )


def png_size(path: Path) -> tuple[int, int]:
    with Image.open(path) as image:
        image.load()
        return image.size


# ---------------------------------------------------------------------------
# config.py: defaults, validation and sanitising
# ---------------------------------------------------------------------------
def test_settings_defaults_include_export_path_and_note_height():
    assert DEFAULT_SETTINGS["export_dir"] == ""
    assert DEFAULT_SETTINGS["note_height_tier"] == "xlarge"
    assert NOTE_HEIGHT_TIERS == ("small", "medium", "large", "xlarge")
    assert EXPORT_DIR_MAX_LENGTH == 260


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, ""),
        (123, ""),
        (["x"], ""),
        ("", ""),
        ("   ", ""),
        ("  C:\\Users\\老师\\Downloads  ", "C:\\Users\\老师\\Downloads"),
        ("D:\\作业\\导出\r\n", "D:\\作业\\导出"),
        ("a\x00b\nc\rd", "abcd"),
        ("x" * 300, "x" * 260),
    ],
)
def test_sanitize_export_dir(raw, expected):
    assert sanitize_export_dir(raw) == expected


def test_sanitize_export_dir_truncates_then_strips():
    assert sanitize_export_dir("a" * 259 + "   ") == "a" * 259


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("", ""),
        ("   ", ""),
        ("  D:\\Exports\\作业  ", "D:\\Exports\\作业"),
        ("D:\\Exports\r\n", "D:\\Exports"),
        ("D:\\a\x00b", "D:\\ab"),
        ("~/导出", "~/导出"),
        ("x" * 260, "x" * 260),
    ],
)
def test_validate_export_dir_accepts_and_normalizes(raw, expected):
    assert validate_export_dir(raw) == expected


@pytest.mark.parametrize("bad", [None, 123, True, ["C:\\Exports"], {"path": "x"}])
def test_validate_export_dir_rejects_non_strings(bad):
    with pytest.raises(ValueError, match="导出路径格式不正确"):
        validate_export_dir(bad)


def test_validate_export_dir_rejects_too_long_and_control_characters():
    with pytest.raises(ValueError, match="过长"):
        validate_export_dir("x" * 261)
    with pytest.raises(ValueError, match="控制字符"):
        validate_export_dir("C:\\Exports\x01bad")
    with pytest.raises(ValueError, match="控制字符"):
        validate_export_dir("C:\\Exports\x7fbad")
    # Tabs / newlines / NULs are stripped as documented; other controls rejected.
    assert validate_export_dir("C:\\Exports\t") == "C:\\Exports"
    assert validate_export_dir("C:\\Exports\r\n\x00") == "C:\\Exports"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("small", "small"),
        ("medium", "medium"),
        ("large", "large"),
        ("xlarge", "xlarge"),
        (" large ", "large"),
        ("huge", "xlarge"),
        ("", "xlarge"),
        (None, "xlarge"),
        (123, "xlarge"),
        ("XLARGE", "xlarge"),
    ],
)
def test_sanitize_note_height_tier(raw, expected):
    assert sanitize_note_height_tier(raw) == expected


@pytest.mark.parametrize("tier", NOTE_HEIGHT_TIERS)
def test_validate_note_height_tier_accepts_all_tiers(tier):
    assert validate_note_height_tier(tier) == tier
    assert validate_note_height_tier(f" {tier} ") == tier


@pytest.mark.parametrize("bad", ["", "huge", "XLARGE", None, 123, True, ["large"]])
def test_validate_note_height_tier_rejects_other_values(bad):
    with pytest.raises(ValueError, match="便签高度"):
        validate_note_height_tier(bad)


def test_settings_store_sanitizes_export_fields_on_load(tmp_path):
    paths = resolve_data_dir(tmp_path / "data")
    paths.settings.write_text(
        json.dumps(
            {
                "class_name": "高二（3）班",
                "export_dir": "  C:\\Exports\\ \r\n",
                "note_height_tier": "huge",
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    snapshot = SettingsStore(paths.settings).snapshot()
    assert snapshot["export_dir"] == "C:\\Exports\\"
    assert snapshot["note_height_tier"] == "xlarge"
    assert snapshot["class_name"] == "高二（3）班"

    paths.settings.write_text(
        json.dumps({"note_height_tier": " medium ", "export_dir": 42}),
        encoding="utf-8",
    )
    snapshot = SettingsStore(paths.settings).snapshot()
    assert snapshot["note_height_tier"] == "medium"
    assert snapshot["export_dir"] == ""

    # Missing fields fall back to defaults.
    paths.settings.write_text(json.dumps({"class_name": "高二"}), encoding="utf-8")
    snapshot = SettingsStore(paths.settings).snapshot()
    assert snapshot["export_dir"] == ""
    assert snapshot["note_height_tier"] == "xlarge"


# ---------------------------------------------------------------------------
# exporter.py: folder resolution, unique names and saving
# ---------------------------------------------------------------------------
def test_default_export_dir_prefers_downloads_then_pictures_then_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(exporter, "_home_dir", lambda: home)

    assert exporter.default_export_dir() == home

    (home / "Pictures").mkdir()
    assert exporter.default_export_dir() == home / "Pictures"

    (home / "Downloads").mkdir()
    assert exporter.default_export_dir() == home / "Downloads"

    # A plain file named Downloads is ignored.
    (home / "Downloads").rmdir()
    (home / "Downloads").write_text("not a folder", encoding="utf-8")
    assert exporter.default_export_dir() == home / "Pictures"


def test_resolve_export_dir_expands_tilde_env_and_relative(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(exporter, "_home_dir", lambda: home)
    monkeypatch.setenv("HOMEWORK_EXPORT_BASE", str(tmp_path / "env-base"))

    assert exporter.resolve_export_dir(None) == home
    assert exporter.resolve_export_dir("") == home
    assert exporter.resolve_export_dir("   ") == home
    assert exporter.resolve_export_dir("~") == home
    assert exporter.resolve_export_dir("~/导出/2026") == home / "导出" / "2026"
    assert exporter.resolve_export_dir("~\\导出") == home / "导出"
    assert exporter.resolve_export_dir("exports/2026") == home / "exports" / "2026"
    assert exporter.resolve_export_dir("$HOMEWORK_EXPORT_BASE/out") == tmp_path / "env-base" / "out"
    assert exporter.resolve_export_dir(str(tmp_path / "abs" / "dir")) == tmp_path / "abs" / "dir"
    assert exporter.resolve_export_dir("~/a/../b") == home / "b"

    # Resolution never creates directories and does not require existence.
    assert not (home / "导出").exists()
    assert not (tmp_path / "abs").exists()


def test_unique_export_path_appends_counters_and_strips_directories(tmp_path):
    folder = tmp_path / "exports"
    folder.mkdir()

    first = exporter.unique_export_path(folder, "作业总览-20261228-2245.png")
    assert first == folder / "作业总览-20261228-2245.png"
    first.write_bytes(b"1")

    second = exporter.unique_export_path(folder, "作业总览-20261228-2245.png")
    assert second == folder / "作业总览-20261228-2245-2.png"
    second.write_bytes(b"2")

    third = exporter.unique_export_path(folder, "作业总览-20261228-2245.png")
    assert third == folder / "作业总览-20261228-2245-3.png"

    # No extension, hidden files and path components.
    (folder / "report").write_bytes(b"x")
    assert exporter.unique_export_path(folder, "report") == folder / "report-2"
    assert exporter.unique_export_path(folder, "../../evil.png") == folder / "evil.png"
    assert exporter.unique_export_path(folder, "C:\\Users\\x\\evil.png") == folder / "evil.png"
    assert exporter.unique_export_path(folder, "") == folder / "export.png"
    assert exporter.unique_export_path(folder, "..") == folder / "export.png"


def test_save_export_png_creates_folder_and_never_overwrites(tmp_path, fake_home):
    out_dir = tmp_path / "新建导出文件夹" / "2026"
    assert not out_dir.exists()
    now = datetime(2026, 12, 28, 22, 45)
    assignments = [
        {
            "title": "语文练习册第 12 页",
            "content": "完成《练习册》P12 第 1—5 题。",
            "subject_name": "语文",
            "subject_color": "#a94e41",
            "level_name": None,
            "due_date": "2026-12-30",
            "due_time": "07:50",
            "locked": False,
            "attachments": [],
        }
    ]

    result = exporter.save_export_png(
        "all",
        str(out_dir),
        now,
        assignments=assignments,
        class_name="高二（3）班",
    )
    assert result["ok"] is True
    assert result["filename"] == "作业总览-20261228-2245.png"
    assert result["directory"] == str(out_dir.absolute())
    assert result["path"] == str(out_dir.absolute() / result["filename"])
    saved = Path(result["path"])
    assert saved.is_file()
    assert saved.read_bytes()[:8] == PNG_SIGNATURE
    assert saved.stat().st_size > 20_000
    width, height = png_size(saved)
    assert width == exporter.CANVAS_WIDTH
    assert height >= exporter.MIN_CANVAS_HEIGHT

    second = exporter.save_export_png(
        "all",
        str(out_dir),
        now,
        assignments=assignments,
        class_name="高二（3）班",
    )
    assert second["filename"] == "作业总览-20261228-2245-2.png"
    assert Path(second["path"]).is_file()
    assert saved.read_bytes()[:8] == PNG_SIGNATURE  # untouched

    history = exporter.save_export_png(
        "history",
        str(out_dir),
        now,
        assignments=assignments,
        class_name="高二（3）班",
    )
    assert history["filename"] == "历史作业-20261228-2245.png"
    assert Path(history["path"]).is_file()
    assert {path.name for path in out_dir.glob("*.png")} == {
        "作业总览-20261228-2245.png",
        "作业总览-20261228-2245-2.png",
        "历史作业-20261228-2245.png",
    }


def test_save_export_png_uses_default_home_and_resolved_paths(tmp_path, fake_home):
    now = datetime(2026, 12, 28, 8, 5)
    downloads = fake_home / "Downloads"
    downloads.mkdir()

    default_result = exporter.save_export_png("all", "", now, assignments=[], class_name="")
    assert default_result["directory"] == str(downloads)
    assert default_result["filename"] == "作业总览-20261228-0805.png"
    assert Path(default_result["path"]).parent == downloads
    assert Path(default_result["path"]).is_file()
    assert Path(default_result["path"]).stat().st_size > 5_000

    relative_result = exporter.save_export_png(
        "all", "我的导出/作业", now, assignments=[], class_name=""
    )
    assert relative_result["directory"] == str(fake_home / "我的导出" / "作业")
    assert Path(relative_result["path"]).is_file()

    tilde_result = exporter.save_export_png(
        "history", "~/图片导出", now, assignments=[], class_name=""
    )
    assert tilde_result["directory"] == str(fake_home / "图片导出")
    assert tilde_result["filename"] == "历史作业-20261228-0805.png"
    assert Path(tilde_result["path"]).is_file()


def test_save_export_png_accepts_prebuilt_bytes_and_validates_inputs(tmp_path, fake_home):
    out_dir = tmp_path / "bytes-out"
    now = datetime(2026, 12, 28, 22, 45)
    result = exporter.save_export_png(
        "all", str(out_dir), now, image_bytes=b"\x89PNG\r\n\x1a\nfake-body"
    )
    assert Path(result["path"]).read_bytes() == b"\x89PNG\r\n\x1a\nfake-body"

    with pytest.raises(ValueError):
        exporter.save_export_png("bogus", str(out_dir), now, image_bytes=b"x")


def test_save_export_png_raises_oserror_when_folder_cannot_be_created(tmp_path, fake_home):
    blocker = tmp_path / "blocker"
    blocker.write_text("I am a file", encoding="utf-8")
    nested = blocker / "sub"
    with pytest.raises(OSError):
        exporter.save_export_png(
            "all", str(nested), datetime(2026, 12, 28, 22, 45), assignments=[]
        )
    # A configured export path that is itself a regular file also fails cleanly.
    with pytest.raises(OSError):
        exporter.save_export_png(
            "all", str(blocker), datetime(2026, 12, 28, 22, 45), assignments=[]
        )


# ---------------------------------------------------------------------------
# /api/settings: export_dir and note_height_tier
# ---------------------------------------------------------------------------
def test_settings_payload_exposes_export_fields(client, fake_home):
    downloads = fake_home / "Downloads"
    downloads.mkdir()
    settings = client.get("/api/settings").get_json()
    assert settings["export_dir"] == ""
    assert settings["export_default_dir"] == str(downloads)
    assert settings["note_height_tier"] == "xlarge"
    # Existing fields are still present.
    for key in (
        "font_scale",
        "class_name",
        "weather_city",
        "parent_sync_enabled",
        "parent_sync_url",
        "parent_sync_configured",
        "parent_sync_last",
        "default_due_time",
        "port",
    ):
        assert key in settings

    board = client.get("/api/board").get_json()
    assert board["settings"]["export_dir"] == ""
    assert board["settings"]["export_default_dir"] == str(downloads)
    assert board["settings"]["note_height_tier"] == "xlarge"


def test_put_settings_export_dir_and_note_height_tier(client, fake_home):
    updated = client.put(
        "/api/settings",
        json={"export_dir": "  D:\\Exports\\作业  "},
        headers=HEADERS,
    )
    assert updated.status_code == 200
    body = updated.get_json()
    assert body["export_dir"] == "D:\\Exports\\作业"
    assert body["note_height_tier"] == "xlarge"
    assert body["font_scale"] == 1.0

    updated = client.put(
        "/api/settings", json={"note_height_tier": "medium"}, headers=HEADERS
    )
    assert updated.status_code == 200
    body = updated.get_json()
    assert body["note_height_tier"] == "medium"
    assert body["export_dir"] == "D:\\Exports\\作业"

    updated = client.put(
        "/api/settings",
        json={"export_dir": "~/导出", "note_height_tier": "large"},
        headers=HEADERS,
    )
    assert updated.status_code == 200
    body = updated.get_json()
    assert body["export_dir"] == "~/导出"
    assert body["note_height_tier"] == "large"

    # Empty export_dir restores the default without touching the tier.
    updated = client.put(
        "/api/settings", json={"export_dir": ""}, headers=HEADERS
    )
    assert updated.status_code == 200
    body = updated.get_json()
    assert body["export_dir"] == ""
    assert body["note_height_tier"] == "large"

    # Whitespace/newline cleanup on save.
    updated = client.put(
        "/api/settings",
        json={"export_dir": "  E:\\导出\r\n"},
        headers=HEADERS,
    )
    assert updated.status_code == 200
    assert updated.get_json()["export_dir"] == "E:\\导出"


def test_put_settings_export_fields_validation_is_atomic(client, hw):
    client.put("/api/settings", json={"font_scale": 1.2}, headers=HEADERS)

    cases = [
        ({"export_dir": 123}, "导出路径"),
        ({"export_dir": ["D:\\x"]}, "导出路径"),
        ({"export_dir": "x" * 261}, "导出路径"),
        ({"export_dir": "D:\\bad\x01name"}, "导出路径"),
        ({"note_height_tier": "huge"}, "便签高度"),
        ({"note_height_tier": ""}, "便签高度"),
        ({"note_height_tier": None}, "便签高度"),
        ({"note_height_tier": 3}, "便签高度"),
        ({"note_height_tier": "XLARGE"}, "便签高度"),
    ]
    for payload, needle in cases:
        response = client.put("/api/settings", json=payload, headers=HEADERS)
        assert response.status_code == 400, payload
        assert needle in response.get_json()["error"], payload

    # Rejected updates must not partially apply other keys in the same body.
    rejected = client.put(
        "/api/settings",
        json={"export_dir": "D:\\Good", "note_height_tier": "huge", "font_scale": 1.5},
        headers=HEADERS,
    )
    assert rejected.status_code == 400
    current = client.get("/api/settings").get_json()
    assert current["export_dir"] == ""
    assert current["note_height_tier"] == "xlarge"
    assert current["font_scale"] == 1.2

    # Only valid combinations persist.
    accepted = client.put(
        "/api/settings",
        json={"export_dir": "D:\\Good", "note_height_tier": "small"},
        headers=HEADERS,
    )
    assert accepted.status_code == 200
    assert accepted.get_json()["export_dir"] == "D:\\Good"
    assert accepted.get_json()["note_height_tier"] == "small"


def test_export_settings_persist_across_restart(app, client, fake_home):
    client.put(
        "/api/settings",
        json={
            "export_dir": "D:\\Exports\\作业",
            "note_height_tier": "large",
            "class_name": "高二（3）班",
        },
        headers=HEADERS,
    )
    root = app.extensions["homework_board"]["paths"].root
    store = SettingsStore(root / "settings.json")
    snapshot = store.snapshot()
    assert snapshot["export_dir"] == "D:\\Exports\\作业"
    assert snapshot["note_height_tier"] == "large"

    restarted = create_app(root, port=5080, ips_provider=lambda: ["192.168.10.20"])
    body = restarted.test_client().get("/api/settings").get_json()
    assert body["export_dir"] == "D:\\Exports\\作业"
    assert body["note_height_tier"] == "large"
    assert body["class_name"] == "高二（3）班"


def test_export_settings_put_requires_local(client):
    response = client.put(
        "/api/settings",
        json={"export_dir": "D:\\Exports"},
        headers=HEADERS,
        environ_base=REMOTE,
    )
    assert response.status_code == 403
    assert response.get_json()["code"] == "local_only"
    assert client.get("/api/settings").get_json()["export_dir"] == ""


# ---------------------------------------------------------------------------
# POST /api/export/image
# ---------------------------------------------------------------------------
def test_post_export_image_saves_png_to_configured_folder(client, hw, tmp_path, fake_home):
    seed_board(hw)
    export_dir = tmp_path / "导出目录"
    settings = client.put(
        "/api/settings",
        json={"export_dir": str(export_dir), "class_name": "高二（3）班"},
        headers=HEADERS,
    )
    assert settings.status_code == 200
    assert not export_dir.exists()

    response = client.post("/api/export/image?scope=all", headers=HEADERS)
    assert response.status_code == 200, response.get_data(as_text=True)
    assert response.mimetype == "application/json"
    assert "no-store" in response.headers["Cache-Control"]
    payload = response.get_json()
    assert set(payload) == {"ok", "filename", "path", "directory"}
    assert payload["ok"] is True
    assert re.fullmatch(r"作业总览-\d{8}-\d{4}\.png", payload["filename"])
    assert payload["directory"] == str(export_dir.absolute())
    assert payload["path"] == str(export_dir.absolute() / payload["filename"])
    saved = Path(payload["path"])
    assert saved.is_file()
    assert saved.read_bytes()[:8] == PNG_SIGNATURE
    assert saved.stat().st_size > 20_000
    width, height = png_size(saved)
    assert width == exporter.CANVAS_WIDTH
    assert height >= exporter.MIN_CANVAS_HEIGHT

    # A second export at the same minute must not overwrite the first file.
    second = client.post("/api/export/image?scope=all", headers=HEADERS)
    assert second.status_code == 200
    second_payload = second.get_json()
    assert second_payload["filename"] != payload["filename"]
    assert second_payload["filename"].endswith(".png")
    assert second_payload["path"] != payload["path"]
    assert saved.is_file() and Path(second_payload["path"]).is_file()
    assert saved.read_bytes()[:8] == PNG_SIGNATURE

    # History scope writes a separate file.
    history = client.post("/api/export/image?scope=history", headers=HEADERS)
    assert history.status_code == 200
    history_payload = history.get_json()
    assert re.fullmatch(r"历史作业-\d{8}-\d{4}\.png", history_payload["filename"])
    assert Path(history_payload["path"]).is_file()
    assert len(list(export_dir.glob("*.png"))) == 3

    # GET /api/export/image keeps streaming the PNG bytes for browser download.
    before_files = sorted(path.name for path in export_dir.iterdir())
    download = client.get("/api/export/image?scope=all")
    assert download.status_code == 200
    assert download.mimetype == "image/png"
    assert download.data[:8] == PNG_SIGNATURE
    assert download.headers["Content-Disposition"].startswith("attachment;")
    assert sorted(path.name for path in export_dir.iterdir()) == before_files

    # Missing scope defaults to all.
    default_scope = client.post("/api/export/image", headers=HEADERS)
    assert default_scope.status_code == 200
    assert re.fullmatch(
        r"作业总览-\d{8}-\d{4}(?:-\d+)?\.png", default_scope.get_json()["filename"]
    )


def test_post_export_image_duplicate_names_get_numeric_suffix(
    client, hw, tmp_path, fake_home, monkeypatch
):
    """With a pinned clock two saves in the same minute yield -2, -3 ... names."""

    class FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):  # noqa: D102
            fixed = datetime(2026, 12, 28, 22, 45, tzinfo=timezone(timedelta(hours=8)))
            return fixed if tz is None else fixed.astimezone(tz)

        def astimezone(self, tz=None):  # noqa: D102 - keep pinned wall-clock time
            if tz is None:
                return self
            return super().astimezone(tz)

    monkeypatch.setattr(server_module, "datetime", FixedDateTime)
    seed_board(hw)
    export_dir = tmp_path / "fixed-clock"
    client.put("/api/settings", json={"export_dir": str(export_dir)}, headers=HEADERS)

    first = client.post("/api/export/image?scope=all", headers=HEADERS).get_json()
    second = client.post("/api/export/image?scope=all", headers=HEADERS).get_json()
    third = client.post("/api/export/image?scope=all", headers=HEADERS).get_json()
    history = client.post("/api/export/image?scope=history", headers=HEADERS).get_json()

    assert first["filename"] == "作业总览-20261228-2245.png"
    assert second["filename"] == "作业总览-20261228-2245-2.png"
    assert third["filename"] == "作业总览-20261228-2245-3.png"
    assert history["filename"] == "历史作业-20261228-2245.png"
    for payload in (first, second, third, history):
        assert Path(payload["path"]).is_file()
        assert Path(payload["path"]).stat().st_size > 5_000


def test_post_export_image_uses_default_folder_and_relative_paths(
    client, hw, tmp_path, fake_home
):
    seed_board(hw)
    downloads = fake_home / "Downloads"
    downloads.mkdir()

    response = client.post("/api/export/image", headers=HEADERS)
    assert response.status_code == 200
    payload = response.get_json()
    assert payload["directory"] == str(downloads)
    assert Path(payload["path"]).parent == downloads
    assert Path(payload["path"]).is_file()

    # Relative configured path resolves against the home directory.
    client.put("/api/settings", json={"export_dir": "我的导出/子目录"}, headers=HEADERS)
    relative = client.post("/api/export/image?scope=history", headers=HEADERS)
    assert relative.status_code == 200
    relative_payload = relative.get_json()
    assert relative_payload["directory"] == str(fake_home / "我的导出" / "子目录")
    assert Path(relative_payload["path"]).is_file()

    # Tilde expansion.
    client.put("/api/settings", json={"export_dir": "~/作业图片"}, headers=HEADERS)
    tilde = client.post("/api/export/image", headers=HEADERS)
    assert tilde.status_code == 200
    assert tilde.get_json()["directory"] == str(fake_home / "作业图片")
    assert Path(tilde.get_json()["path"]).is_file()


def test_post_export_image_works_on_empty_board(client, fake_home, tmp_path):
    export_dir = tmp_path / "empty-out"
    client.put("/api/settings", json={"export_dir": str(export_dir)}, headers=HEADERS)
    response = client.post("/api/export/image", headers=HEADERS)
    assert response.status_code == 200
    payload = response.get_json()
    saved = Path(payload["path"])
    assert saved.is_file()
    assert saved.read_bytes()[:8] == PNG_SIGNATURE
    assert saved.stat().st_size > 5_000
    history = client.post("/api/export/image?scope=history", headers=HEADERS)
    assert history.status_code == 200
    assert Path(history.get_json()["path"]).is_file()


def test_post_export_image_validates_scope_and_local_only(client, hw, tmp_path, fake_home):
    export_dir = tmp_path / "scoped-out"
    client.put("/api/settings", json={"export_dir": str(export_dir)}, headers=HEADERS)
    for bad in ("bogus", "current", "past", "all,history"):
        response = client.post(f"/api/export/image?scope={bad}", headers=HEADERS)
        assert response.status_code == 400, bad
        assert "导出范围" in response.get_json()["error"]
    assert not export_dir.exists()

    remote = client.post(
        "/api/export/image?scope=all", headers=HEADERS, environ_base=REMOTE
    )
    assert remote.status_code == 403
    assert remote.get_json()["code"] == "local_only"
    lan = client.post(
        "/api/export/image?scope=all", headers=HEADERS, environ_base=LAN_REMOTE
    )
    assert lan.status_code == 403
    assert lan.get_json()["code"] == "local_only"
    assert not export_dir.exists()

    # Without the upload safety header the write guard rejects before routing.
    no_header = client.post("/api/export/image?scope=all")
    assert no_header.status_code == 403
    assert no_header.get_json()["code"] == "upload_header_required"


def test_post_export_image_returns_500_for_unwritable_or_failing_export(
    client, hw, tmp_path, fake_home, monkeypatch
):
    blocker = tmp_path / "blocker"
    blocker.write_text("file, not a folder", encoding="utf-8")
    client.put(
        "/api/settings",
        json={"export_dir": str(blocker / "sub")},
        headers=HEADERS,
    )
    failed = client.post("/api/export/image", headers=HEADERS)
    assert failed.status_code == 500
    assert "保存导出图片失败" in failed.get_json()["error"]
    assert "导出" in failed.get_json()["error"]

    # Rendering failures are likewise reported as a friendly 500.
    export_dir = tmp_path / "render-fail"
    client.put("/api/settings", json={"export_dir": str(export_dir)}, headers=HEADERS)

    def broken_render(*args, **kwargs):
        raise RuntimeError("render exploded")

    monkeypatch.setattr(exporter, "render_overview_png", broken_render)
    failed_render = client.post("/api/export/image", headers=HEADERS)
    assert failed_render.status_code == 500
    assert "保存导出图片失败" in failed_render.get_json()["error"]
    assert list(export_dir.glob("*.png")) == []


def test_post_export_image_logs_path_but_never_tokens(client, hw, tmp_path, fake_home, caplog):
    seed_board(hw)
    fake_token = "fake-push-token-for-log-test-123456"
    client.put(
        "/api/settings",
        json={
            "export_dir": str(tmp_path / "logged-exports"),
            "parent_sync_token": fake_token,
        },
        headers=HEADERS,
    )
    with caplog.at_level("INFO", logger="homework_board.server"):
        response = client.post("/api/export/image?scope=all", headers=HEADERS)
    assert response.status_code == 200
    payload = response.get_json()
    text = caplog.text
    assert "保存导出图片" in text
    assert Path(payload["path"]).name in text
    assert fake_token not in text
    assert "Authorization" not in text and "Bearer" not in text


# ---------------------------------------------------------------------------
# POST /api/export/open and the shared folder opener
# ---------------------------------------------------------------------------
def test_post_export_open_creates_and_opens_configured_folder(
    client, app, tmp_path, fake_home, monkeypatch
):
    opened: list[Path] = []
    monkeypatch.setattr(server_module, "_open_folder", lambda path: opened.append(Path(path)))
    export_dir = tmp_path / "待打开" / "导出"
    client.put("/api/settings", json={"export_dir": str(export_dir)}, headers=HEADERS)
    assert not export_dir.exists()

    response = client.post("/api/export/open", headers=HEADERS)
    assert response.status_code == 200, response.get_data(as_text=True)
    payload = response.get_json()
    assert payload == {"ok": True, "path": str(export_dir.absolute())}
    assert export_dir.is_dir()
    assert opened == [export_dir.absolute()]

    # Empty export_dir opens the default folder (created if needed).
    downloads = fake_home / "Downloads"
    downloads.mkdir()
    client.put("/api/settings", json={"export_dir": ""}, headers=HEADERS)
    default_open = client.post("/api/export/open", headers=HEADERS)
    assert default_open.status_code == 200
    assert default_open.get_json()["path"] == str(downloads)
    assert opened[-1] == downloads


def test_post_export_open_resolves_relative_and_tilde_paths(
    client, tmp_path, fake_home, monkeypatch
):
    opened: list[Path] = []
    monkeypatch.setattr(server_module, "_open_folder", lambda path: opened.append(Path(path)))

    client.put("/api/settings", json={"export_dir": "相对目录/导出"}, headers=HEADERS)
    relative = client.post("/api/export/open", headers=HEADERS)
    assert relative.status_code == 200
    expected = fake_home / "相对目录" / "导出"
    assert relative.get_json()["path"] == str(expected)
    assert expected.is_dir()
    assert opened[-1] == expected

    client.put("/api/settings", json={"export_dir": "~/带空格 的目录"}, headers=HEADERS)
    tilde = client.post("/api/export/open", headers=HEADERS)
    assert tilde.status_code == 200
    expected_tilde = fake_home / "带空格 的目录"
    assert tilde.get_json()["path"] == str(expected_tilde)
    assert expected_tilde.is_dir()
    assert opened[-1] == expected_tilde


def test_post_export_open_reports_errors(client, tmp_path, fake_home, monkeypatch):
    opened: list[Path] = []
    monkeypatch.setattr(server_module, "_open_folder", lambda path: opened.append(Path(path)))

    blocker = tmp_path / "blocker"
    blocker.write_text("file", encoding="utf-8")
    client.put(
        "/api/settings", json={"export_dir": str(blocker / "sub")}, headers=HEADERS
    )
    mkdir_failed = client.post("/api/export/open", headers=HEADERS)
    assert mkdir_failed.status_code == 400
    assert "无法创建导出文件夹" in mkdir_failed.get_json()["error"]
    assert opened == []

    export_dir = tmp_path / "open-fail"
    client.put("/api/settings", json={"export_dir": str(export_dir)}, headers=HEADERS)

    def failing_open(path):
        raise OSError("cannot open")

    monkeypatch.setattr(server_module, "_open_folder", failing_open)
    os_failed = client.post("/api/export/open", headers=HEADERS)
    assert os_failed.status_code == 400
    assert "无法打开导出文件夹" in os_failed.get_json()["error"]

    def no_file_manager(path):
        raise ApiError("当前系统没有可用的文件管理器。")

    monkeypatch.setattr(server_module, "_open_folder", no_file_manager)
    no_opener = client.post("/api/export/open", headers=HEADERS)
    assert no_opener.status_code == 400
    assert "文件管理器" in no_opener.get_json()["error"]


def test_post_export_open_requires_local(client, tmp_path, fake_home, monkeypatch):
    opened: list[Path] = []
    monkeypatch.setattr(server_module, "_open_folder", lambda path: opened.append(Path(path)))
    client.put(
        "/api/settings",
        json={"export_dir": str(tmp_path / "remote-open")},
        headers=HEADERS,
    )
    remote = client.post("/api/export/open", headers=HEADERS, environ_base=REMOTE)
    assert remote.status_code == 403
    assert remote.get_json()["code"] == "local_only"
    assert opened == []
    assert not (tmp_path / "remote-open").exists()

    no_header = client.post("/api/export/open")
    assert no_header.status_code == 403
    assert no_header.get_json()["code"] == "upload_header_required"


def test_open_data_folder_uses_shared_helper(client, app, monkeypatch):
    opened: list[Path] = []
    monkeypatch.setattr(server_module, "_open_folder", lambda path: opened.append(Path(path)))
    paths = app.extensions["homework_board"]["paths"]
    response = client.post("/api/system/open-data", headers=HEADERS)
    assert response.status_code == 200
    assert response.get_json() == {"ok": True, "path": str(paths.root)}
    assert opened == [paths.root]

    def failing(path):
        raise OSError("nope")

    monkeypatch.setattr(server_module, "_open_folder", failing)
    failed = client.post("/api/system/open-data", headers=HEADERS)
    assert failed.status_code == 400
    assert "无法打开数据文件夹" in failed.get_json()["error"]


def test_open_folder_helper_platform_branches(tmp_path, monkeypatch):
    target = tmp_path / "folder"
    target.mkdir()

    # Windows: os.startfile.
    called: list[str] = []
    monkeypatch.setattr(server_module, "IS_WINDOWS", True)
    monkeypatch.setattr(
        server_module.os, "startfile", lambda value: called.append(value), raising=False
    )
    server_module._open_folder(target)
    assert called == [str(target)]

    # macOS: open.
    launched: list[list[str]] = []
    monkeypatch.setattr(server_module, "IS_WINDOWS", False)
    monkeypatch.setattr(server_module.sys, "platform", "darwin")
    monkeypatch.setattr(
        server_module.subprocess, "Popen", lambda args: launched.append(list(args))
    )
    server_module._open_folder(target)
    assert launched == [["open", str(target)]]

    # Linux: xdg-open.
    monkeypatch.setattr(server_module.sys, "platform", "linux")
    monkeypatch.setattr(server_module.shutil, "which", lambda name: "/usr/bin/xdg-open")
    server_module._open_folder(target)
    assert launched[-1] == ["xdg-open", str(target)]

    # Linux without xdg-open: friendly ApiError.
    monkeypatch.setattr(server_module.shutil, "which", lambda name: None)
    with pytest.raises(ApiError, match="文件管理器"):
        server_module._open_folder(target)

    # An OSError from the OS propagates for the route to translate.
    monkeypatch.setattr(server_module, "IS_WINDOWS", True)

    def failing_startfile(value):
        raise OSError("no shell")

    monkeypatch.setattr(server_module.os, "startfile", failing_startfile, raising=False)
    with pytest.raises(OSError):
        server_module._open_folder(target)
