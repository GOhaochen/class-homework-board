# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 BD1BWG
"""Tests for assignment locking and the first-run onboarding flag."""

from __future__ import annotations

import io
import json
import sqlite3

from PIL import Image

from homework_board.config import DEFAULT_SETTINGS, SettingsStore
from homework_board.db import Database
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


def assignment_payload(**overrides):
    payload = {
        "title": "改后的标题",
        "content": "改后的内容",
        "scope": "subject",
        "subject": "chinese",
    }
    payload.update(overrides)
    return payload


def set_lock(client, assignment_id, locked, **kwargs):
    return client.post(
        f"/api/assignments/{assignment_id}/lock",
        json={"locked": locked},
        headers=HEADERS,
        **kwargs,
    )


# ---------------------------------------------------------------------------
# Task A: assignment locking
# ---------------------------------------------------------------------------
def test_assignment_locked_defaults_false_in_db_and_api(client, hw):
    created = create_assignment(client)
    assert created.status_code == 201
    body = created.get_json()
    assert body["locked"] is False
    assignment_id = body["id"]

    board = client.get("/api/board").get_json()
    assert board["assignments"][0]["locked"] is False

    db = hw["db"]
    assert db.get_assignment(assignment_id)["locked"] is False
    assert db.list_assignments()[0]["locked"] is False

    updated = client.put(
        f"/api/assignments/{assignment_id}",
        json=assignment_payload(),
        headers=HEADERS,
    )
    assert updated.status_code == 200
    assert updated.get_json()["locked"] is False
    assert db.get_assignment(assignment_id)["locked"] is False


def test_lock_endpoint_persists_across_restart(app, client, hw):
    created = create_assignment(client, title="要锁定的作业").get_json()
    assignment_id = created["id"]

    locked = set_lock(client, assignment_id, True)
    assert locked.status_code == 200
    body = locked.get_json()
    assert body["id"] == assignment_id
    assert body["locked"] is True
    assert body["title"] == "要锁定的作业"
    assert body["attachments"] == []
    assert hw["db"].get_assignment(assignment_id)["locked"] is True
    assert client.get("/api/board").get_json()["assignments"][0]["locked"] is True

    root = hw["paths"].root
    restarted = create_app(root, port=5080, ips_provider=lambda: list(FAKE_IPS))
    with restarted.test_client() as other:
        assert other.get("/api/board").get_json()["assignments"][0]["locked"] is True
        unlocked = set_lock(other, assignment_id, False)
        assert unlocked.status_code == 200
        assert unlocked.get_json()["locked"] is False
        assert other.get("/api/board").get_json()["assignments"][0]["locked"] is False

    third = create_app(root, port=5080, ips_provider=lambda: list(FAKE_IPS))
    board = third.test_client().get("/api/board").get_json()
    assert board["assignments"][0]["locked"] is False


def test_locked_assignment_rejects_update_and_delete(client):
    created = create_assignment(client, title="锁定前").get_json()
    assignment_id = created["id"]
    assert set_lock(client, assignment_id, True).status_code == 200

    blocked_update = client.put(
        f"/api/assignments/{assignment_id}",
        json=assignment_payload(title="锁定后想改"),
        headers=HEADERS,
    )
    assert blocked_update.status_code == 409
    error = blocked_update.get_json()["error"]
    assert "已锁定" in error
    assert "解锁" in error

    blocked_delete = client.delete(
        f"/api/assignments/{assignment_id}", headers=HEADERS
    )
    assert blocked_delete.status_code == 409
    error = blocked_delete.get_json()["error"]
    assert "已锁定" in error
    assert "解锁" in error

    board = client.get("/api/board").get_json()
    assert len(board["assignments"]) == 1
    assert board["assignments"][0]["title"] == "锁定前"
    assert board["assignments"][0]["locked"] is True


def test_locked_assignment_blocks_attachment_changes(app, client):
    created = client.post(
        "/api/assignments",
        data={
            "title": "带附件的作业",
            "scope": "all",
            "files": [
                (make_png((10, 30, 200)), "A.png"),
                (make_png((200, 30, 10)), "B.png"),
            ],
        },
        content_type="multipart/form-data",
        headers=HEADERS,
    )
    assert created.status_code == 201
    body = created.get_json()
    assignment_id = body["id"]
    attachment_ids = [item["id"] for item in body["attachments"]]
    assert len(attachment_ids) == 2

    upload_dir = app.extensions["homework_board"]["paths"].uploads
    files_before = {path.name for path in upload_dir.iterdir()}
    assert len(files_before) >= 2

    assert set_lock(client, assignment_id, True).status_code == 200

    # Removing an existing attachment and adding a new one must both be refused.
    blocked_multipart = client.put(
        f"/api/assignments/{assignment_id}",
        data={
            "title": "锁定后想换附件",
            "scope": "all",
            "remove_attachment_ids": json.dumps([attachment_ids[0]]),
            "files": (make_png((30, 200, 30)), "C.png"),
        },
        content_type="multipart/form-data",
        headers=HEADERS,
        method="PUT",
    )
    assert blocked_multipart.status_code == 409
    assert "已锁定" in blocked_multipart.get_json()["error"]

    blocked_json = client.put(
        f"/api/assignments/{assignment_id}",
        json={"remove_attachment_ids": [attachment_ids[0]]},
        headers=HEADERS,
    )
    assert blocked_json.status_code == 409

    blocked_delete = client.delete(
        f"/api/assignments/{assignment_id}", headers=HEADERS
    )
    assert blocked_delete.status_code == 409

    board = client.get("/api/board").get_json()
    current = board["assignments"][0]
    assert current["title"] == "带附件的作业"
    assert [item["id"] for item in current["attachments"]] == attachment_ids
    assert {path.name for path in upload_dir.iterdir()} == files_before
    assert client.get(f"/api/attachments/{attachment_ids[0]}").status_code == 200
    assert client.get(f"/api/attachments/{attachment_ids[1]}").status_code == 200

    # After unlocking, attachment edits work again.
    unlocked = set_lock(client, assignment_id, False)
    assert unlocked.status_code == 200
    assert unlocked.get_json()["locked"] is False

    removed = client.put(
        f"/api/assignments/{assignment_id}",
        json={
            "title": "解锁后删掉一个附件",
            "remove_attachment_ids": [attachment_ids[0]],
        },
        headers=HEADERS,
    )
    assert removed.status_code == 200
    data = removed.get_json()
    assert data["title"] == "解锁后删掉一个附件"
    assert [item["id"] for item in data["attachments"]] == [attachment_ids[1]]
    assert client.get(f"/api/attachments/{attachment_ids[0]}").status_code == 404
    assert client.get(f"/api/attachments/{attachment_ids[1]}").status_code == 200

    deleted = client.delete(f"/api/assignments/{assignment_id}", headers=HEADERS)
    assert deleted.status_code == 200
    assert client.get(f"/api/attachments/{attachment_ids[1]}").status_code == 404
    assert list(upload_dir.iterdir()) == []


def test_unlock_restores_update_and_delete(app, client):
    created = client.post(
        "/api/assignments",
        data={
            "title": "带附件的作业",
            "scope": "all",
            "files": (make_png(), "题目.png"),
        },
        content_type="multipart/form-data",
        headers=HEADERS,
    ).get_json()
    assignment_id = created["id"]
    attachment = created["attachments"][0]
    db = app.extensions["homework_board"]["db"]
    upload_dir = app.extensions["homework_board"]["paths"].uploads
    record = db.get_attachment(attachment["id"])
    stored = [upload_dir / record["stored_name"], upload_dir / record["thumb_name"]]
    assert all(path.exists() for path in stored)

    assert set_lock(client, assignment_id, True).status_code == 200
    blocked = client.put(
        f"/api/assignments/{assignment_id}",
        json=assignment_payload(title="锁定中"),
        headers=HEADERS,
    )
    assert blocked.status_code == 409
    assert client.delete(f"/api/assignments/{assignment_id}", headers=HEADERS).status_code == 409
    assert client.get("/api/board").get_json()["assignments"][0]["title"] == "带附件的作业"

    unlocked = set_lock(client, assignment_id, False)
    assert unlocked.status_code == 200
    assert unlocked.get_json()["locked"] is False
    assert unlocked.get_json()["attachments"][0]["id"] == attachment["id"]

    updated = client.put(
        f"/api/assignments/{assignment_id}",
        json=assignment_payload(title="解锁后可改"),
        headers=HEADERS,
    )
    assert updated.status_code == 200
    data = updated.get_json()
    assert data["title"] == "解锁后可改"
    assert data["locked"] is False
    assert [item["id"] for item in data["attachments"]] == [attachment["id"]]

    deleted = client.delete(f"/api/assignments/{assignment_id}", headers=HEADERS)
    assert deleted.status_code == 200
    assert all(not path.exists() for path in stored)
    assert client.get(f"/api/attachments/{attachment['id']}").status_code == 404
    assert client.get("/api/board").get_json()["assignments"] == []


def test_lock_state_cannot_be_bypassed_via_create_or_put(client, hw):
    # A client cannot create a pre-locked assignment.
    created = create_assignment(client, title="创建时带 locked", locked=True)
    assert created.status_code == 201
    body = created.get_json()
    assert body["locked"] is False
    assignment_id = body["id"]
    assert hw["db"].get_assignment(assignment_id)["locked"] is False

    # Ordinary PUT ignores the "locked" field and does not lock the assignment.
    sneaky_update = client.put(
        f"/api/assignments/{assignment_id}",
        json=assignment_payload(title="普通 PUT 想锁", locked=True),
        headers=HEADERS,
    )
    assert sneaky_update.status_code == 200
    assert sneaky_update.get_json()["title"] == "普通 PUT 想锁"
    assert sneaky_update.get_json()["locked"] is False
    assert hw["db"].get_assignment(assignment_id)["locked"] is False

    assert set_lock(client, assignment_id, True).status_code == 200

    # Once locked, PUT cannot unlock (or modify) through the ordinary endpoint.
    bypass = client.put(
        f"/api/assignments/{assignment_id}",
        json=assignment_payload(title="想解锁并修改", locked=False),
        headers=HEADERS,
    )
    assert bypass.status_code == 409
    assert "已锁定" in bypass.get_json()["error"]

    db = hw["db"]
    after = db.get_assignment(assignment_id)
    assert after["locked"] is True
    assert after["title"] == "普通 PUT 想锁"

    # The DB update helper leaves the lock flag untouched.
    preserved = db.update_assignment(
        assignment_id,
        title=after["title"],
        content=after["content"],
        scope=after["scope"],
        subject=after["subject"],
        level=after["level"],
        due_date=after["due_date"],
        due_time=after["due_time"],
    )
    assert preserved is not None
    assert preserved["locked"] is True


def test_lock_endpoint_validation_404_and_access_control(client):
    assignment_id = create_assignment(client).get_json()["id"]
    url = f"/api/assignments/{assignment_id}/lock"

    bad_payloads = [
        {},
        {"locked": "true"},
        {"locked": "false"},
        {"locked": "yes"},
        {"locked": 1},
        {"locked": 0},
        {"locked": None},
        {"locked": []},
        {"locked": {}},
        {"locked": 1.0},
    ]
    for payload in bad_payloads:
        response = client.post(url, json=payload, headers=HEADERS)
        assert response.status_code == 400, payload
        assert "格式不正确" in response.get_json()["error"]
    assert client.post(url, headers=HEADERS).status_code == 400
    assert client.get("/api/board").get_json()["assignments"][0]["locked"] is False

    missing_payload = client.post(
        "/api/assignments/999999/lock", json={"locked": True}, headers=HEADERS
    )
    assert missing_payload.status_code == 404
    assert "不存在" in missing_payload.get_json()["error"]
    assert (
        client.put(
            "/api/assignments/999999", json=assignment_payload(), headers=HEADERS
        ).status_code
        == 404
    )
    assert client.delete("/api/assignments/999999", headers=HEADERS).status_code == 404

    missing_header = client.post(url, json={"locked": True})
    assert missing_header.status_code == 403
    assert missing_header.get_json()["code"] == "upload_header_required"

    remote = set_lock(client, assignment_id, True, environ_base=REMOTE)
    assert remote.status_code == 403
    assert remote.get_json()["code"] == "local_only"
    assert client.get("/api/board").get_json()["assignments"][0]["locked"] is False

    locked = set_lock(client, assignment_id, True)
    assert locked.status_code == 200
    assert locked.get_json()["locked"] is True
    # Locking twice and unlocking are both idempotent.
    assert set_lock(client, assignment_id, True).get_json()["locked"] is True
    assert set_lock(client, assignment_id, False).get_json()["locked"] is False


def test_mobile_creation_is_unlocked_and_cannot_lock(client):
    created = client.post(
        "/api/assignments",
        json={
            "title": "手机上发布的作业",
            "content": "内容",
            "scope": "all",
            "locked": True,
        },
        headers=HEADERS,
        environ_base=REMOTE,
    )
    assert created.status_code == 201
    body = created.get_json()
    assert body["locked"] is False

    lock = set_lock(client, body["id"], True, environ_base=REMOTE)
    assert lock.status_code == 403
    assert lock.get_json()["code"] == "local_only"
    board = client.get("/api/board").get_json()
    assert board["assignments"][0]["locked"] is False


def test_failed_upload_still_cleans_up_new_unlocked_assignment(app, client, hw):
    response = client.post(
        "/api/assignments",
        data={
            "title": "空附件作业",
            "scope": "all",
            "files": (io.BytesIO(b""), "empty.txt"),
        },
        content_type="multipart/form-data",
        headers=HEADERS,
    )
    assert response.status_code == 400
    assert "空文件" in response.get_json()["error"]
    assert hw["db"].list_assignments() == []
    assert list(hw["paths"].uploads.iterdir()) == []


def test_legacy_database_migration_adds_locked_column(tmp_path):
    paths = resolve_data_dir(tmp_path / "legacy-app")
    conn = sqlite3.connect(paths.db)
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
    conn.execute(
        """
        INSERT INTO assignments
            (title, content, scope, subject, level, due_date, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            "1.0.0 旧作业",
            "旧内容",
            "subject",
            "math",
            "A",
            "2026-12-24",
            "2026-12-01T08:00:00+08:00",
            "2026-12-01T08:00:00+08:00",
        ),
    )
    conn.commit()
    conn.close()

    app = create_app(paths.root, port=5080, ips_provider=lambda: list(FAKE_IPS))
    client = app.test_client()
    board = client.get("/api/board").get_json()
    assert len(board["assignments"]) == 1
    legacy = board["assignments"][0]
    assert legacy["title"] == "1.0.0 旧作业"
    assert legacy["content"] == "旧内容"
    assert legacy["subject"] == "math"
    assert legacy["level"] == "A"
    assert legacy["due_date"] == "2026-12-24"
    assert legacy["due_time"] == ""
    assert legacy["locked"] is False

    with sqlite3.connect(paths.db) as check:
        columns = {row[1] for row in check.execute("PRAGMA table_info(assignments)")}
        assert {"due_time", "locked"} <= columns
        assert check.execute("PRAGMA user_version").fetchone()[0] == 3

    locked = set_lock(client, legacy["id"], True)
    assert locked.status_code == 200
    assert locked.get_json()["locked"] is True

    # Reopening the migrated database is idempotent and keeps the lock.
    second = create_app(paths.root, port=5080, ips_provider=lambda: list(FAKE_IPS))
    with second.test_client() as other:
        board = other.get("/api/board").get_json()
        assert board["assignments"][0]["locked"] is True
        assert board["assignments"][0]["title"] == "1.0.0 旧作业"


def test_v2_database_migration_adds_locked_preserving_due_time(tmp_path):
    path = tmp_path / "v2.db"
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
            due_time TEXT,
            author TEXT NOT NULL DEFAULT '老师',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        PRAGMA user_version = 2;
        """
    )
    conn.execute(
        """
        INSERT INTO assignments
            (title, content, scope, subject, level, due_date, due_time,
             created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            "1.1.0 旧作业",
            "旧内容",
            "subject",
            "math",
            "A",
            "2026-12-24",
            "07:50",
            "2026-12-01T08:00:00+08:00",
            "2026-12-01T08:00:00+08:00",
        ),
    )
    conn.commit()
    conn.close()

    database = Database(path)
    database.initialize()
    migrated = database.get_assignment(1)
    assert migrated is not None
    assert migrated["title"] == "1.1.0 旧作业"
    assert migrated["due_time"] == "07:50"
    assert migrated["due_date"] == "2026-12-24"
    assert migrated["locked"] is False

    locked = database.set_assignment_locked(1, True)
    assert locked is not None
    assert locked["locked"] is True
    assert database.set_assignment_locked(999999, True) is None

    with sqlite3.connect(path) as check:
        columns = [row[1] for row in check.execute("PRAGMA table_info(assignments)")]
        assert columns.count("locked") == 1
        assert check.execute("PRAGMA user_version").fetchone()[0] == 3

    # A second startup runs the same migration checks without duplicating data.
    reopened = Database(path)
    reopened.initialize()
    assert reopened.get_assignment(1)["locked"] is True
    assert len(reopened.list_assignments()) == 1
    with sqlite3.connect(path) as check:
        assert check.execute("PRAGMA user_version").fetchone()[0] == 3


def test_fresh_database_schema_and_lock_helpers(tmp_path):
    path = tmp_path / "fresh.db"
    database = Database(path)
    database.initialize()
    with sqlite3.connect(path) as check:
        columns = {row[1] for row in check.execute("PRAGMA table_info(assignments)")}
        assert {"due_time", "locked"} <= columns
        assert check.execute("PRAGMA user_version").fetchone()[0] == 3

    created = database.create_assignment(
        title="新作业",
        content="",
        scope="all",
        subject=None,
        level=None,
        due_date=None,
    )
    assert created["locked"] is False
    assert isinstance(created["locked"], bool)

    locked = database.set_assignment_locked(created["id"], True)
    assert locked is not None
    assert locked["locked"] is True
    assert isinstance(locked["locked"], bool)
    assert database.list_assignments()[0]["locked"] is True
    assert database.get_assignment(created["id"])["locked"] is True
    assert database.set_assignment_locked(999999, True) is None

    unlocked = database.set_assignment_locked(created["id"], False)
    assert unlocked is not None
    assert unlocked["locked"] is False


# ---------------------------------------------------------------------------
# Task B: onboarding_seen setting
# ---------------------------------------------------------------------------
def test_onboarding_seen_defaults_false_and_is_exposed(client, hw):
    assert DEFAULT_SETTINGS["onboarding_seen"] is False
    response = client.get("/api/settings")
    assert response.status_code == 200
    payload = response.get_json()
    assert payload["onboarding_seen"] is False
    assert client.get("/api/board").get_json()["settings"]["onboarding_seen"] is False
    assert hw["settings"].snapshot()["onboarding_seen"] is False


def test_onboarding_seen_put_persists_across_restart(app, client, hw):
    client.put(
        "/api/settings", json={"class_name": "高二（3）班"}, headers=HEADERS
    )
    response = client.put(
        "/api/settings", json={"onboarding_seen": True}, headers=HEADERS
    )
    assert response.status_code == 200
    payload = response.get_json()
    assert payload["onboarding_seen"] is True
    assert payload["class_name"] == "高二（3）班"
    assert client.get("/api/settings").get_json()["onboarding_seen"] is True
    assert client.get("/api/board").get_json()["settings"]["onboarding_seen"] is True

    root = hw["paths"].root
    assert SettingsStore(root / "settings.json").snapshot()["onboarding_seen"] is True

    restarted = create_app(root, port=5080, ips_provider=lambda: list(FAKE_IPS))
    with restarted.test_client() as other:
        reloaded = other.get("/api/settings").get_json()
        assert reloaded["onboarding_seen"] is True
        assert reloaded["class_name"] == "高二（3）班"
        reset = other.put(
            "/api/settings", json={"onboarding_seen": False}, headers=HEADERS
        )
        assert reset.status_code == 200
        assert reset.get_json()["onboarding_seen"] is False

    third = create_app(root, port=5080, ips_provider=lambda: list(FAKE_IPS))
    assert third.test_client().get("/api/settings").get_json()["onboarding_seen"] is False
    assert SettingsStore(root / "settings.json").snapshot()["onboarding_seen"] is False


def test_onboarding_seen_rejects_non_booleans(client):
    invalid_values = [None, "yes", "true", "false", "1", 1, 0, 1.0, [], {}, ["yes"]]
    for value in invalid_values:
        response = client.put(
            "/api/settings", json={"onboarding_seen": value}, headers=HEADERS
        )
        assert response.status_code == 400, value
        assert "格式不正确" in response.get_json()["error"]

    # A rejected update must not persist anything or partially apply other keys.
    partial = client.put(
        "/api/settings",
        json={"font_scale": 1.2, "onboarding_seen": "yes"},
        headers=HEADERS,
    )
    assert partial.status_code == 400
    current = client.get("/api/settings").get_json()
    assert current["font_scale"] == 1.0
    assert current["onboarding_seen"] is False

    invalid_body = client.put(
        "/api/settings", json=["onboarding_seen"], headers=HEADERS
    )
    assert invalid_body.status_code == 400

    ok = client.put(
        "/api/settings", json={"onboarding_seen": True}, headers=HEADERS
    )
    assert ok.status_code == 200
    assert ok.get_json()["onboarding_seen"] is True


def test_settings_get_and_put_require_local(client):
    remote_get = client.get("/api/settings", environ_base=REMOTE)
    assert remote_get.status_code == 403
    remote_put = client.put(
        "/api/settings",
        json={"onboarding_seen": True},
        headers=HEADERS,
        environ_base=REMOTE,
    )
    assert remote_put.status_code == 403
    assert remote_put.get_json()["code"] == "local_only"
    assert client.get("/api/settings").get_json()["onboarding_seen"] is False


def test_legacy_settings_file_without_onboarding_defaults_false(tmp_path):
    root = tmp_path / "legacy-settings"
    paths = resolve_data_dir(root)
    paths.settings.write_text(
        json.dumps({"class_name": "高二（3）班", "font_scale": 1.1}, ensure_ascii=False),
        encoding="utf-8",
    )
    store = SettingsStore(paths.settings)
    snapshot = store.snapshot()
    assert snapshot["onboarding_seen"] is False
    assert snapshot["class_name"] == "高二（3）班"
    assert snapshot["font_scale"] == 1.1

    # Hand-edited or corrupted values are sanitized back to a real boolean.
    for raw, expected in (
        ("yes", False),
        (1, False),
        (None, False),
        (True, True),
        (False, False),
    ):
        paths.settings.write_text(
            json.dumps({"onboarding_seen": raw}), encoding="utf-8"
        )
        assert SettingsStore(paths.settings).snapshot()["onboarding_seen"] is expected

    # A full app start with the old settings file exposes False and preserves data.
    paths.settings.write_text(
        json.dumps({"class_name": "高二（3）班", "font_scale": 1.1}, ensure_ascii=False),
        encoding="utf-8",
    )
    app = create_app(root, port=5080, ips_provider=lambda: list(FAKE_IPS))
    client = app.test_client()
    payload = client.get("/api/settings").get_json()
    assert payload["onboarding_seen"] is False
    assert payload["class_name"] == "高二（3）班"
    assert payload["font_scale"] == 1.1

    updated = client.put(
        "/api/settings", json={"onboarding_seen": True}, headers=HEADERS
    )
    assert updated.status_code == 200
    assert updated.get_json()["onboarding_seen"] is True
    persisted = SettingsStore(paths.settings).snapshot()
    assert persisted["onboarding_seen"] is True
    assert persisted["class_name"] == "高二（3）班"
