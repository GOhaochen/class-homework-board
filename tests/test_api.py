# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 BD1BWG
from __future__ import annotations

import io
import json
from pathlib import Path

import pytest
from PIL import Image

from homework_board.config import (
    DEFAULT_SETTINGS,
    SettingsStore,
    sanitize_classic_sidebar_hidden,
    validate_classic_sidebar_hidden,
)
from homework_board.paths import resolve_data_dir
from homework_board.server import create_app

from conftest import FAKE_IPS, HEADERS

REMOTE = {"REMOTE_ADDR": "203.0.113.50"}


def make_png(color=(190, 80, 60)) -> io.BytesIO:
    buffer = io.BytesIO()
    Image.new("RGB", (96, 96), color).save(buffer, format="PNG")
    buffer.seek(0)
    return buffer


def create_assignment(client, **overrides):
    payload = {
        "title": "练习册",
        "content": "P12 第 1—5 题",
        "scope": "subject",
        "subject": "chinese",
    }
    payload.update(overrides)
    return client.post("/api/assignments", json=payload, headers=HEADERS)


def test_pages_health_public_and_license(client):
    home = client.get("/")
    assert home.status_code == 200
    assert "班级作业板" in home.get_data(as_text=True)
    upload = client.get("/upload")
    assert upload.status_code == 200
    assert "上传作业" in upload.get_data(as_text=True)

    health = client.get("/healthz")
    assert health.get_json()["ok"] is True

    public = client.get("/api/public").get_json()
    assert [item["name"] for item in public["subjects"]] == [
        "语文",
        "数学",
        "英语",
        "物理",
        "化学",
        "生物",
        "历史",
        "地理",
        "政治",
    ]
    assert {"A", "B", "AB"} == {item["key"] for item in public["levels"]}
    assert [item["name"] for item in public["presets"]] == ["练习册", "伴你学", "背诵单词"]
    assert public["presets"][2]["subject"] == "english"
    assert public["presets"][2]["level"] == "AB"
    assert public["max_files"] == 8
    assert ".pdf" in public["allowed_extensions"]
    assert public["default_due_time"] == "07:50"
    assert public["default_due_date"]
    assert "uploader_name" not in public

    license_page = client.get("/license")
    assert license_page.status_code == 200
    assert "GNU GENERAL PUBLIC LICENSE" in license_page.get_data(as_text=True)


def test_board_contains_seeded_network_and_subject_metadata(client):
    board = client.get("/api/board")
    assert board.status_code == 200
    data = board.get_json()
    assert data["settings"]["font_scale"] == 1.0
    assert data["network"]["upload_url"] == "http://192.168.10.20:5080/upload"
    assert len([item for item in data["subjects"] if item.get("has_levels")]) == 2
    assert data["assignments"] == []
    assert data["presets"][0]["scope"] == "all"
    assert data["features"]["firewall_setup"] is False
    assert data["files"]["max_file_size"] == 40 * 1024 * 1024
    assert data["default_due_time"] == "07:50"
    assert data["default_due_date"]
    assert "uploader_name" not in data["settings"]


def test_write_requires_custom_header_even_locally(client):
    response = client.post(
        "/api/assignments",
        json={"title": "无标记", "scope": "all"},
    )
    assert response.status_code == 403
    assert response.get_json()["code"] == "upload_header_required"
    assert client.get("/api/board").get_json()["assignments"] == []


def test_remote_visitor_gets_upload_page_but_not_admin_api(client):
    root = client.get("/", environ_base=REMOTE)
    assert root.status_code == 302
    assert root.headers["Location"].endswith("/upload")

    board = client.get("/api/board", environ_base=REMOTE)
    assert board.status_code == 403
    assert board.get_json()["code"] == "local_only"

    public = client.get("/api/public", environ_base=REMOTE)
    assert public.status_code == 200

    blocked = client.post(
        "/api/assignments",
        json={"title": "没有安全标记", "scope": "all"},
        environ_base=REMOTE,
    )
    assert blocked.status_code == 403

    allowed = client.post(
        "/api/assignments",
        json={"title": "手机上发布的作业", "scope": "all"},
        headers=HEADERS,
        environ_base=REMOTE,
    )
    assert allowed.status_code == 201
    assignment = allowed.get_json()
    assert assignment["title"] == "手机上发布的作业"

    delete = client.delete(
        f"/api/assignments/{assignment['id']}", headers=HEADERS, environ_base=REMOTE
    )
    assert delete.status_code == 403

    assert client.get("/api/board", environ_base=REMOTE).status_code == 403


def test_desktop_note_page_is_local_and_mode_setting_works(client):
    desktop = client.get("/desktop")
    assert desktop.status_code == 200
    html = desktop.get_data(as_text=True)
    assert "desktop-page" in html
    assert "desktopDock" in html
    assert "windowModeControl" in html

    remote = client.get("/desktop", environ_base=REMOTE)
    assert remote.status_code == 302
    assert remote.headers["Location"].endswith("/upload")

    board = client.get("/api/board").get_json()
    assert board["settings"]["window_mode"] == "desktop"

    invalid = client.put(
        "/api/settings", json={"window_mode": "floating"}, headers=HEADERS
    )
    assert invalid.status_code == 400

    classic = client.put(
        "/api/settings", json={"window_mode": "classic"}, headers=HEADERS
    )
    assert classic.status_code == 200
    assert classic.get_json()["window_mode"] == "classic"

    # The classic page stays the management window, without the desktop layer.
    classic_html = client.get("/").get_data(as_text=True)
    assert "desktopDock" not in classic_html
    assert "windowModeControl" in classic_html


def test_local_address_equal_to_detected_lan_ip_is_trusted(client):
    # Opening the board at its own LAN address on the teacher's PC is still local.
    response = client.get(
        "/api/board", environ_base={"REMOTE_ADDR": FAKE_IPS[0]}
    )
    assert response.status_code == 200


def test_assignment_validation_levels_and_scope(client):
    missing_level = create_assignment(client, subject="math")
    assert missing_level.status_code == 400
    assert "A 层" in missing_level.get_json()["error"]

    bad_level = create_assignment(client, subject="english", level="C")
    assert bad_level.status_code == 400

    bad_subject = create_assignment(client, subject="art")
    assert bad_subject.status_code == 400

    missing_title = create_assignment(client, title="   ")
    assert missing_title.status_code == 400

    bad_due_time = create_assignment(
        client,
        title="时间格式错误",
        subject="math",
        level="A",
        due_date="2026-12-20",
        due_time="25:99",
    )
    assert bad_due_time.status_code == 400

    math_a = create_assignment(
        client, title="函数", subject="math", level="A", due_date="2026-12-20",
        due_time="7:50",
    )
    assert math_a.status_code == 201
    assert math_a.get_json()["level"] == "A"
    assert math_a.get_json()["level_name"] == "A 层"
    assert math_a.get_json()["due_time"] == "07:50"

    english_b = create_assignment(
        client, title="阅读", subject="english", level="B", due_date=""
    )
    assert english_b.status_code == 201
    assert english_b.get_json()["level_name"] == "B 层"

    all_scope = create_assignment(
        client,
        title="伴你学",
        scope="all",
        subject="math",
        level="A",
        due_date="not-a-date",
    )
    # A supplied subject/level is ignored for all-subject homework, but an
    # invalid due date is still rejected.
    assert all_scope.status_code == 400

    all_scope = create_assignment(
        client,
        title="伴你学",
        scope="all",
        subject="math",
        level="A",
        due_date="2026-12-22",
    )
    assert all_scope.status_code == 201
    data = all_scope.get_json()
    assert data["scope"] == "all"
    assert data["subject"] is None
    assert data["level"] is None
    assert data["due_date"] == "2026-12-22"

    # Non-level subjects ignore stray level input.
    chinese = create_assignment(client, title="背诵", subject="chinese", level="A")
    assert chinese.status_code == 201
    assert chinese.get_json()["level"] is None


def test_assignment_crud_and_update_replaces_fields(client):
    created = create_assignment(
        client,
        title="原题",
        content="原内容",
        subject="physics",
        due_date="2026-12-21",
        due_time="07:50",
    ).get_json()
    assignment_id = created["id"]

    updated = client.put(
        f"/api/assignments/{assignment_id}",
        json={
            "title": "新标题",
            "content": "新内容",
            "scope": "all",
            "subject": "physics",
            "level": "A",
            "due_date": "2026-12-23",
            "due_time": "08:15",
        },
        headers=HEADERS,
    )
    assert updated.status_code == 200
    data = updated.get_json()
    assert data["title"] == "新标题"
    assert data["content"] == "新内容"
    assert data["scope"] == "all"
    assert data["subject"] is None
    assert data["level"] is None
    assert "author" not in data
    assert data["due_date"] == "2026-12-23"
    assert data["due_time"] == "08:15"

    board = client.get("/api/board").get_json()
    assert board["assignments"][0]["id"] == assignment_id
    assert board["assignments"][0]["title"] == "新标题"

    delete = client.delete(f"/api/assignments/{assignment_id}", headers=HEADERS)
    assert delete.status_code == 200
    assert client.get("/api/board").get_json()["assignments"] == []
    missing = client.delete(f"/api/assignments/{assignment_id}", headers=HEADERS)
    assert missing.status_code == 404


def test_attachment_upload_thumbnail_serving_and_delete(app, client):
    # Build the multipart request ourselves so the image is part of creation.
    created = client.post(
        "/api/assignments",
        data={
            "title": "图片作业",
            "content": "图片里是题目",
            "scope": "all",
            "files": (make_png(), "题目.png"),
        },
        content_type="multipart/form-data",
        headers=HEADERS,
    )
    assert created.status_code == 201
    assignment = created.get_json()
    assert len(assignment["attachments"]) == 1
    attachment = assignment["attachments"][0]
    assert attachment["name"] == "题目.png"
    assert attachment["is_image"] is True
    assert attachment["previewable"] is True
    assert attachment["thumb_url"].endswith(f"/api/attachments/{attachment['id']}/thumb")

    image_response = client.get(f"/api/attachments/{attachment['id']}")
    assert image_response.status_code == 200
    assert image_response.mimetype == "image/png"
    assert image_response.get_data()[:8] == b"\x89PNG\r\n\x1a\n"
    thumb_response = client.get(f"/api/attachments/{attachment['id']}/thumb")
    assert thumb_response.status_code == 200
    assert thumb_response.mimetype == "image/jpeg"

    hw = app.extensions["homework_board"]
    record = hw["db"].get_attachment(attachment["id"])
    upload_dir = hw["paths"].uploads
    files = [upload_dir / record["stored_name"], upload_dir / record["thumb_name"]]
    assert all(path.exists() for path in files)

    deleted = client.delete(f"/api/assignments/{assignment['id']}", headers=HEADERS)
    assert deleted.status_code == 200
    assert all(not path.exists() for path in files)
    assert client.get(f"/api/attachments/{attachment['id']}").status_code == 404


def test_invalid_attachment_type_does_not_create_assignment(client):
    count_before = len(client.get("/api/board").get_json()["assignments"])
    response = client.post(
        "/api/assignments",
        data={
            "title": "危险附件",
            "scope": "all",
            "files": (io.BytesIO(b"not really an image"), "virus.exe"),
        },
        content_type="multipart/form-data",
        headers=HEADERS,
    )
    assert response.status_code == 400
    assert "类型不支持" in response.get_json()["error"]
    board = client.get("/api/board").get_json()
    assert len(board["assignments"]) == count_before


def test_attachment_count_limit(client):
    files = [(make_png((i * 20, 60, 90)), f"图片{i}.png") for i in range(9)]
    payload = {
        "title": "太多附件",
        "scope": "all",
        "files": files,
    }
    response = client.post(
        "/api/assignments",
        data=payload,
        content_type="multipart/form-data",
        headers=HEADERS,
    )
    assert response.status_code == 400
    assert "最多" in response.get_json()["error"]


def test_update_removes_selected_attachment_and_can_add_another(client):
    created = client.post(
        "/api/assignments",
        data={
            "title": "有两个附件",
            "scope": "all",
            "files": [(make_png((10, 30, 200)), "A.png"), (make_png((200, 30, 10)), "B.png")],
        },
        content_type="multipart/form-data",
        headers=HEADERS,
    ).get_json()
    old_id = created["attachments"][0]["id"]

    updated = client.put(
        f"/api/assignments/{created['id']}",
        data={
            "title": "有两个附件",
            "scope": "all",
            "remove_attachment_ids": json.dumps([old_id]),
            "files": (make_png((30, 200, 30)), "C.png"),
        },
        content_type="multipart/form-data",
        headers=HEADERS,
        method="PUT",
    )
    assert updated.status_code == 200
    data = updated.get_json()
    attachments = data["attachments"]
    assert len(attachments) == 2
    assert {item["name"] for item in attachments} == {"B.png", "C.png"}
    assert client.get(f"/api/attachments/{old_id}").status_code == 404

    invalid = client.put(
        f"/api/assignments/{created['id']}",
        data={
            "title": "改坏附件",
            "scope": "all",
            "files": (io.BytesIO(b"x"), "bad.exe"),
        },
        content_type="multipart/form-data",
        headers=HEADERS,
        method="PUT",
    )
    assert invalid.status_code == 400


def test_presets_crud_seed_once_and_validation(app, client):
    assert len(client.get("/api/presets").get_json()["presets"]) == 3

    created = client.post(
        "/api/presets",
        json={"name": "背诵课文", "scope": "subject", "subject": "chinese"},
        headers=HEADERS,
    )
    assert created.status_code == 201
    preset = created.get_json()
    assert preset["level"] is None
    assert preset["subject_name"] == "语文"

    english = client.post(
        "/api/presets",
        json={"name": "听写", "scope": "subject", "subject": "english"},
        headers=HEADERS,
    )
    assert english.status_code == 201
    assert english.get_json()["level"] == "AB"

    all_scope = client.post(
        "/api/presets",
        json={"name": "试卷", "scope": "all", "subject": "math", "level": "A"},
        headers=HEADERS,
    )
    assert all_scope.status_code == 201
    assert all_scope.get_json()["subject"] is None
    assert all_scope.get_json()["level"] is None

    bad_scope = client.post(
        "/api/presets", json={"name": "坏预设", "scope": "weird"}, headers=HEADERS
    )
    assert bad_scope.status_code == 400

    updated = client.put(
        f"/api/presets/{preset['id']}",
        json={"name": "背诵课文（改）", "scope": "all"},
        headers=HEADERS,
    )
    assert updated.status_code == 200
    assert updated.get_json()["name"] == "背诵课文（改）"
    assert updated.get_json()["scope"] == "all"

    deleted = client.delete(f"/api/presets/{preset['id']}", headers=HEADERS)
    assert deleted.status_code == 200
    assert client.delete(f"/api/presets/{preset['id']}", headers=HEADERS).status_code == 404

    # Deleting every preset must not resurrect the defaults on restart.
    for item in client.get("/api/presets").get_json()["presets"]:
        client.delete(f"/api/presets/{item['id']}", headers=HEADERS)
    data_dir = app.extensions["homework_board"]["paths"].root
    restarted = create_app(data_dir, port=5080, ips_provider=lambda: list(FAKE_IPS))
    assert restarted.test_client().get("/api/presets").get_json()["presets"] == []


def test_countdowns_crud_and_validation(client):
    bad_date = client.post(
        "/api/countdowns",
        json={"title": "不可能的日子", "target_date": "2026-02-30"},
        headers=HEADERS,
    )
    assert bad_date.status_code == 400

    missing_title = client.post(
        "/api/countdowns", json={"title": "", "target_date": "2026-12-30"}, headers=HEADERS
    )
    assert missing_title.status_code == 400

    first = client.post(
        "/api/countdowns",
        json={"title": "期末考试", "target_date": "2026-12-28"},
        headers=HEADERS,
    )
    assert first.status_code == 201
    second = client.post(
        "/api/countdowns",
        json={"title": "元旦", "target_date": "2027-01-01"},
        headers=HEADERS,
    )
    assert second.status_code == 201
    data = second.get_json()

    listed = client.get("/api/countdowns").get_json()["countdowns"]
    assert [item["title"] for item in listed] == ["期末考试", "元旦"]

    updated = client.put(
        f"/api/countdowns/{data['id']}",
        json={"title": "元旦假期", "target_date": "2027-01-02"},
        headers=HEADERS,
    )
    assert updated.status_code == 200
    assert updated.get_json()["title"] == "元旦假期"

    deleted = client.delete(f"/api/countdowns/{data['id']}", headers=HEADERS)
    assert deleted.status_code == 200
    assert client.delete(f"/api/countdowns/{data['id']}", headers=HEADERS).status_code == 404


def test_settings_validation_persistence_and_boot_style(app, client):
    updated = client.put(
        "/api/settings",
        json={
            "font_scale": 1.25,
            "class_name": "高二（3）班",
            "weather_city": "北京",
        },
        headers=HEADERS,
    )
    assert updated.status_code == 200
    data = updated.get_json()
    assert data["font_scale"] == 1.25
    assert data["class_name"] == "高二（3）班"
    assert data["weather_city"] == "北京"
    assert "uploader_name" not in data

    page = client.get("/").get_data(as_text=True)
    assert "--font-scale: 1.25" in page
    assert "高二（3）班" in page

    for bad in (-1, 2, "big"):
        response = client.put(
            "/api/settings", json={"font_scale": bad}, headers=HEADERS
        )
        assert response.status_code == 400

    invalid_ip = client.put(
        "/api/settings", json={"lan_ip": "127.0.0.1"}, headers=HEADERS
    )
    assert invalid_ip.status_code == 400
    valid_ip = client.put(
        "/api/settings", json={"lan_ip": "192.168.10.99"}, headers=HEADERS
    )
    assert valid_ip.status_code == 200

    board = client.get("/api/board").get_json()
    assert board["settings"]["font_scale"] == 1.25
    assert board["network"]["selected_ip"] == "192.168.10.99"
    assert board["network"]["upload_url"] == "http://192.168.10.99:5080/upload"

    autostart = client.put(
        "/api/settings", json={"autostart": True}, headers=HEADERS
    )
    assert autostart.status_code == 400
    assert "Windows" in autostart.get_json()["error"]

    # A fresh app instance must read the same settings back from disk.
    root = app.extensions["homework_board"]["paths"].root
    restarted = create_app(root, port=5080, ips_provider=lambda: list(FAKE_IPS))
    data = restarted.test_client().get("/api/board").get_json()
    assert data["settings"]["font_scale"] == 1.25
    assert data["settings"]["class_name"] == "高二（3）班"
    assert data["network"]["selected_ip"] == "192.168.10.99"

    store = SettingsStore(root / "settings.json")
    assert store.snapshot()["weather_city"] == "北京"


def test_default_deadline_is_next_workday_at_0750():
    from datetime import date

    from homework_board.server import _default_due_date

    assert _default_due_date(date(2026, 12, 17)) == date(2026, 12, 18)
    # Friday -> Monday; Saturday/Sunday -> Monday.
    assert _default_due_date(date(2026, 12, 18)) == date(2026, 12, 21)
    assert _default_due_date(date(2026, 12, 19)) == date(2026, 12, 21)
    assert _default_due_date(date(2026, 12, 20)) == date(2026, 12, 21)
    # New Year 2027 holiday -> first official workday Jan 4.
    assert _default_due_date(date(2026, 12, 31)) == date(2027, 1, 4)
    # Official makeup Saturday before Spring Festival counts as a workday.
    assert _default_due_date(date(2026, 2, 13)) == date(2026, 2, 14)


def test_qr_uses_configured_network_address(client):
    response = client.get("/api/qr.svg")
    assert response.status_code == 200
    assert response.mimetype == "image/svg+xml"
    assert b"<svg" in response.get_data()
    assert b"svg" in response.get_data().lower()

    # Force an address not returned by the detector; the board should use it.
    client.put("/api/settings", json={"lan_ip": "192.168.10.77"}, headers=HEADERS)
    board = client.get("/api/board").get_json()
    assert board["network"]["upload_url"] == "http://192.168.10.77:5080/upload"
    assert "192.168.10.77" in board["network"]["ips"]


def test_persistence_of_assignments_across_processes(tmp_path):
    data_dir = tmp_path / "persisted"
    first = create_app(data_dir, port=5080, ips_provider=lambda: list(FAKE_IPS))
    with first.test_client() as client:
        created = client.post(
            "/api/assignments",
            json={
                "title": "重启后仍在",
                "content": "内容",
                "scope": "subject",
                "subject": "math",
                "level": "B",
            },
            headers=HEADERS,
        )
        assert created.status_code == 201
        client.post(
            "/api/countdowns",
            json={"title": "考试", "target_date": "2026-12-30"},
            headers=HEADERS,
        )

    second = create_app(data_dir, port=5080, ips_provider=lambda: list(FAKE_IPS))
    with second.test_client() as client:
        board = client.get("/api/board").get_json()
        assert board["assignments"][0]["title"] == "重启后仍在"
        assert board["assignments"][0]["level"] == "B"
        assert board["countdowns"][0]["title"] == "考试"


def test_source_files_do_not_reference_external_cdn():
    project = Path(__file__).resolve().parent.parent
    template_dir = project / "homework_board" / "templates"
    static_dir = project / "homework_board" / "static"
    files = list(template_dir.glob("*.html")) + list(static_dir.rglob("*.css")) + list(
        static_dir.rglob("*.js")
    )
    forbidden = ("cdn.", "unpkg.com", "jsdelivr", "googleapis.com", "fonts.gstatic")
    for path in files:
        text = path.read_text(encoding="utf-8")
        for token in forbidden:
            assert token not in text, f"{path} references external resource {token}"


def test_due_time_migration_and_legacy_uploader_setting_cleanup(tmp_path):
    import sqlite3

    from homework_board.db import Database
    from homework_board.paths import resolve_data_dir

    path = tmp_path / "legacy.db"
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE assignments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            content TEXT NOT NULL DEFAULT '',
            scope TEXT NOT NULL,
            subject TEXT,
            level TEXT,
            due_date TEXT,
            author TEXT NOT NULL DEFAULT '老师',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        """
    )
    conn.commit()
    conn.close()

    database = Database(path)
    database.initialize()
    with sqlite3.connect(path) as check:
        columns = {row[1] for row in check.execute("PRAGMA table_info(assignments)")}
    assert "due_time" in columns

    paths = resolve_data_dir(tmp_path / "data")
    paths.settings.write_text(
        json.dumps({"uploader_name": "旧名字", "class_name": "高二（3）班"}),
        encoding="utf-8",
    )
    store = SettingsStore(paths.settings)
    assert "uploader_name" not in store.snapshot()
    assert store.snapshot()["class_name"] == "高二（3）班"


# ---------------------------------------------------------------------------
# v1.5: large-screen sidebar visibility (classic_sidebar_hidden)
# ---------------------------------------------------------------------------
def test_classic_sidebar_hidden_default_persists_and_roundtrips(app, client):
    assert DEFAULT_SETTINGS["classic_sidebar_hidden"] is False
    settings = client.get("/api/settings").get_json()
    assert settings["classic_sidebar_hidden"] is False
    board = client.get("/api/board").get_json()
    assert board["settings"]["classic_sidebar_hidden"] is False
    # Deprecated note_height_tier is still exposed for old clients/configs.
    assert settings["note_height_tier"] == "xlarge"
    assert board["settings"]["note_height_tier"] == "xlarge"

    response = client.put(
        "/api/settings", json={"classic_sidebar_hidden": True}, headers=HEADERS
    )
    assert response.status_code == 200
    payload = response.get_json()
    assert payload["classic_sidebar_hidden"] is True
    assert payload["note_height_tier"] == "xlarge"
    assert client.get("/api/settings").get_json()["classic_sidebar_hidden"] is True
    assert client.get("/api/board").get_json()["settings"]["classic_sidebar_hidden"] is True

    root = app.extensions["homework_board"]["paths"].root
    assert SettingsStore(root / "settings.json").snapshot()["classic_sidebar_hidden"] is True

    restarted = create_app(root, port=5080, ips_provider=lambda: list(FAKE_IPS))
    with restarted.test_client() as other:
        assert other.get("/api/settings").get_json()["classic_sidebar_hidden"] is True
        reset = other.put(
            "/api/settings", json={"classic_sidebar_hidden": False}, headers=HEADERS
        )
        assert reset.status_code == 200
        assert reset.get_json()["classic_sidebar_hidden"] is False
        # Old clients can still write the deprecated note_height_tier without
        # disturbing the new sidebar setting.
        compat = other.put(
            "/api/settings", json={"note_height_tier": "medium"}, headers=HEADERS
        )
        assert compat.status_code == 200
        assert compat.get_json()["note_height_tier"] == "medium"
        assert compat.get_json()["classic_sidebar_hidden"] is False

    third = create_app(root, port=5080, ips_provider=lambda: list(FAKE_IPS))
    final = third.test_client().get("/api/settings").get_json()
    assert final["classic_sidebar_hidden"] is False
    assert final["note_height_tier"] == "medium"


def test_classic_sidebar_hidden_rejects_non_booleans(client):
    invalid_values = [None, "yes", "true", "false", "1", 1, 0, 1.0, [], {}, ["yes"]]
    for value in invalid_values:
        response = client.put(
            "/api/settings",
            json={"classic_sidebar_hidden": value},
            headers=HEADERS,
        )
        assert response.status_code == 400, value
        error = response.get_json()["error"]
        assert "格式不正确" in error
        assert "侧边栏" in error

    # A rejected update must not persist anything or partially apply other keys.
    partial = client.put(
        "/api/settings",
        json={"font_scale": 1.2, "classic_sidebar_hidden": "yes"},
        headers=HEADERS,
    )
    assert partial.status_code == 400
    current = client.get("/api/settings").get_json()
    assert current["font_scale"] == 1.0
    assert current["classic_sidebar_hidden"] is False

    invalid_body = client.put(
        "/api/settings", json=["classic_sidebar_hidden"], headers=HEADERS
    )
    assert invalid_body.status_code == 400

    ok = client.put(
        "/api/settings", json={"classic_sidebar_hidden": True}, headers=HEADERS
    )
    assert ok.status_code == 200
    assert ok.get_json()["classic_sidebar_hidden"] is True

    remote = client.put(
        "/api/settings",
        json={"classic_sidebar_hidden": False},
        headers=HEADERS,
        environ_base=REMOTE,
    )
    assert remote.status_code == 403
    assert remote.get_json()["code"] == "local_only"
    assert client.get("/api/settings").get_json()["classic_sidebar_hidden"] is True
    remote_get = client.get("/api/settings", environ_base=REMOTE)
    assert remote_get.status_code == 403


def test_classic_sidebar_hidden_sanitizes_old_and_hand_edited_settings(tmp_path):
    # Strict boolean helpers used by load/sanitise and PUT validation.
    assert sanitize_classic_sidebar_hidden(True) is True
    assert sanitize_classic_sidebar_hidden(False) is False
    for bad in (None, "true", "yes", "1", 1, 0, 1.0, [], {}, ["yes"]):
        assert sanitize_classic_sidebar_hidden(bad) is False, bad
    assert validate_classic_sidebar_hidden(True) is True
    assert validate_classic_sidebar_hidden(False) is False
    for bad in (None, "true", "yes", 1, 0, 1.0, [], {}):
        with pytest.raises(ValueError):
            validate_classic_sidebar_hidden(bad)

    # Hand-edited invalid value sanitises to False instead of crashing.
    legacy_root = tmp_path / "legacy-sidebar"
    paths = resolve_data_dir(legacy_root)
    paths.settings.write_text(
        json.dumps(
            {"class_name": "高二（3）班", "classic_sidebar_hidden": "yes"},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    store = SettingsStore(paths.settings)
    snapshot = store.snapshot()
    assert snapshot["classic_sidebar_hidden"] is False
    assert snapshot["class_name"] == "高二（3）班"
    assert snapshot["note_height_tier"] == "xlarge"  # legacy default intact
    app = create_app(legacy_root, port=5080, ips_provider=lambda: list(FAKE_IPS))
    body = app.test_client().get("/api/settings").get_json()
    assert body["classic_sidebar_hidden"] is False
    assert body["note_height_tier"] == "xlarge"

    # Explicit true survives reload; a missing field defaults to false.
    paths.settings.write_text(
        json.dumps({"classic_sidebar_hidden": True}, ensure_ascii=False),
        encoding="utf-8",
    )
    assert SettingsStore(paths.settings).snapshot()["classic_sidebar_hidden"] is True
    paths.settings.write_text(
        json.dumps({"class_name": "高二（4）班"}, ensure_ascii=False),
        encoding="utf-8",
    )
    reloaded = SettingsStore(paths.settings).snapshot()
    assert reloaded["classic_sidebar_hidden"] is False
    assert reloaded["class_name"] == "高二（4）班"
