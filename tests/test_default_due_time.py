# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 BD1BWG
"""Tests for the configurable default deadline time and stricter date/time input."""

from __future__ import annotations

import json
from datetime import date

from homework_board.config import DEFAULT_SETTINGS, SettingsStore
from homework_board.paths import resolve_data_dir
from homework_board.server import _default_due_date, create_app

from conftest import FAKE_IPS, HEADERS


def create_assignment(client, **overrides):
    payload = {
        "title": "练习册",
        "content": "P12 第 1—5 题",
        "scope": "subject",
        "subject": "chinese",
    }
    payload.update(overrides)
    return client.post("/api/assignments", json=payload, headers=HEADERS)


def test_default_due_time_defaults_to_0750_everywhere(client):
    assert DEFAULT_SETTINGS["default_due_time"] == "07:50"

    settings = client.get("/api/settings")
    assert settings.status_code == 200
    assert settings.get_json()["default_due_time"] == "07:50"

    board = client.get("/api/board").get_json()
    assert board["settings"]["default_due_time"] == "07:50"
    assert board["default_due_time"] == "07:50"
    assert board["default_due_date"] == _default_due_date().isoformat()

    public = client.get("/api/public").get_json()
    assert public["default_due_time"] == "07:50"
    assert public["default_due_date"] == _default_due_date().isoformat()


def test_default_due_time_put_applies_to_board_public_and_persists(app, client, hw):
    client.put(
        "/api/settings",
        json={"class_name": "高二（3）班", "font_scale": 1.15},
        headers=HEADERS,
    )
    updated = client.put(
        "/api/settings", json={"default_due_time": "08:30"}, headers=HEADERS
    )
    assert updated.status_code == 200
    body = updated.get_json()
    assert body["default_due_time"] == "08:30"
    assert body["class_name"] == "高二（3）班"
    assert body["font_scale"] == 1.15

    assert client.get("/api/settings").get_json()["default_due_time"] == "08:30"

    board = client.get("/api/board").get_json()
    assert board["settings"]["default_due_time"] == "08:30"
    assert board["default_due_time"] == "08:30"
    # The default date still follows the holiday-aware next-workday rule.
    assert board["default_due_date"] == _default_due_date().isoformat()

    # The mobile upload page reads /api/public, not /api/board.
    public = client.get("/api/public").get_json()
    assert public["default_due_time"] == "08:30"
    assert public["class_name"] == "高二（3）班"

    root = hw["paths"].root
    assert SettingsStore(root / "settings.json").snapshot()["default_due_time"] == "08:30"

    restarted = create_app(root, port=5080, ips_provider=lambda: list(FAKE_IPS))
    with restarted.test_client() as other:
        assert other.get("/api/settings").get_json()["default_due_time"] == "08:30"
        restarted_board = other.get("/api/board").get_json()
        assert restarted_board["default_due_time"] == "08:30"
        assert restarted_board["settings"]["class_name"] == "高二（3）班"
        assert other.get("/api/public").get_json()["default_due_time"] == "08:30"

    # Boundary values are accepted and persisted; setting it back to 07:50 works.
    for value in ("00:00", "23:59", "07:50"):
        response = client.put(
            "/api/settings", json={"default_due_time": value}, headers=HEADERS
        )
        assert response.status_code == 200, value
        assert response.get_json()["default_due_time"] == value
    assert client.get("/api/board").get_json()["default_due_time"] == "07:50"


def test_default_due_time_rejects_invalid_values_without_partial_update(client):
    client.put(
        "/api/settings", json={"class_name": "原班级"}, headers=HEADERS
    )
    invalid_times = [
        "24:00",
        "07:60",
        "25:00",
        "7:50",
        "07:5",
        "8:30",
        "0750",
        "202601",
        "2026-12-26",
        "08:30:00",
        "ab:cd",
        "07:5０",
        "０７:50",
        "07：50",
        "",
        "   ",
    ]
    for value in invalid_times:
        response = client.put(
            "/api/settings", json={"default_due_time": value}, headers=HEADERS
        )
        assert response.status_code == 400, value
        assert "格式不正确" in response.get_json()["error"]

    for value in (None, True, False, 830, 8.5, ["08:30"], {"value": "08:30"}):
        response = client.put(
            "/api/settings", json={"default_due_time": value}, headers=HEADERS
        )
        assert response.status_code == 400, value
        assert "格式不正确" in response.get_json()["error"]

    current = client.get("/api/settings").get_json()
    assert current["default_due_time"] == "07:50"
    assert current["class_name"] == "原班级"

    # Validation happens before persisting: other fields in the same request
    # must not be applied when one field is invalid.
    partial = client.put(
        "/api/settings",
        json={"font_scale": 1.25, "default_due_time": "24:00"},
        headers=HEADERS,
    )
    assert partial.status_code == 400
    after_partial = client.get("/api/settings").get_json()
    assert after_partial["font_scale"] == 1.0
    assert after_partial["default_due_time"] == "07:50"

    ok = client.put(
        "/api/settings", json={"default_due_time": "08:30"}, headers=HEADERS
    )
    assert ok.status_code == 200
    assert ok.get_json()["default_due_time"] == "08:30"


def test_legacy_settings_without_default_due_time_falls_back_to_0750(tmp_path):
    root = tmp_path / "legacy-settings"
    paths = resolve_data_dir(root)
    paths.settings.write_text(
        json.dumps({"class_name": "高二（3）班", "font_scale": 1.1}, ensure_ascii=False),
        encoding="utf-8",
    )

    store = SettingsStore(paths.settings)
    snapshot = store.snapshot()
    assert snapshot["default_due_time"] == "07:50"
    assert snapshot["class_name"] == "高二（3）班"
    assert snapshot["font_scale"] == 1.1

    app = create_app(root, port=5080, ips_provider=lambda: list(FAKE_IPS))
    client = app.test_client()
    assert client.get("/api/settings").get_json()["default_due_time"] == "07:50"
    assert client.get("/api/board").get_json()["default_due_time"] == "07:50"
    assert client.get("/api/public").get_json()["default_due_time"] == "07:50"

    updated = client.put(
        "/api/settings", json={"default_due_time": "08:30"}, headers=HEADERS
    )
    assert updated.status_code == 200
    persisted = SettingsStore(paths.settings).snapshot()
    assert persisted["default_due_time"] == "08:30"
    assert persisted["class_name"] == "高二（3）班"

    restarted = create_app(root, port=5080, ips_provider=lambda: list(FAKE_IPS))
    assert restarted.test_client().get("/api/settings").get_json()["default_due_time"] == "08:30"


def test_settings_store_sanitizes_default_due_time(tmp_path):
    path = tmp_path / "settings.json"
    for raw, expected in (
        ("25:00", "07:50"),
        ("7:50", "07:50"),
        ("202601", "07:50"),
        ("2026-12-26", "07:50"),
        ("", "07:50"),
        (None, "07:50"),
        (830, "07:50"),
        (True, "07:50"),
        (" 08:30 ", "08:30"),
        ("00:00", "00:00"),
        ("23:59", "23:59"),
    ):
        path.write_text(
            json.dumps({"default_due_time": raw}), encoding="utf-8"
        )
        assert SettingsStore(path).snapshot()["default_due_time"] == expected, raw


def test_due_date_and_due_time_validation_for_assignments(client):
    # Sane boundaries are accepted.
    earliest = create_assignment(
        client, due_date="2000-01-01", due_time="00:00"
    )
    assert earliest.status_code == 201
    assert earliest.get_json()["due_date"] == "2000-01-01"
    assert earliest.get_json()["due_time"] == "00:00"

    latest = create_assignment(
        client, title="最晚日期", due_date="2100-12-31", due_time="23:59"
    )
    assert latest.status_code == 201
    assert latest.get_json()["due_date"] == "2100-12-31"
    assert latest.get_json()["due_time"] == "23:59"

    # Existing clients may still send single-digit times; they normalize to HH:MM.
    legacy_time = create_assignment(
        client, title="旧格式时间", due_date="2026-12-26", due_time="7:50"
    )
    assert legacy_time.status_code == 201
    assert legacy_time.get_json()["due_time"] == "07:50"

    date_only = create_assignment(client, title="只有日期", due_date="2026-12-26")
    assert date_only.status_code == 201
    assert date_only.get_json()["due_time"] == ""

    # A due_time without a due_date is ignored, but it is still validated.
    time_without_date = create_assignment(
        client, title="无日期带时间", due_time="08:30"
    )
    assert time_without_date.status_code == 201
    assert time_without_date.get_json()["due_time"] == ""
    bad_time_without_date = create_assignment(
        client, title="无日期坏时间", due_time="24:00"
    )
    assert bad_time_without_date.status_code == 400

    bad_dates = [
        "1999-12-31",
        "2101-01-01",
        "0000-01-01",
        "9999-12-31",
        "20261226",
        "2026-W52-1",
        "2026-2-3",
        "2026-02-30",
        "2026-13-01",
        "02026-01-01",
        "202601-01-01",
        "2026",
        "not-a-date",
        20261226,
        "２０２６-12-26",
        "2026-１２-26",
    ]
    for value in bad_dates:
        response = create_assignment(client, title="坏日期", due_date=value)
        assert response.status_code == 400, value
        assert "格式不正确" in response.get_json()["error"]

    bad_times = [
        "24:00",
        "07:60",
        "25:00",
        "0750",
        "202601",
        "2026-12-26",
        "08:30:00",
        "ab:cd",
        "-1:00",
        "8:60",
        "7:5:0",
        "7:5",
        "07:5",
        "7:050",
    ]
    for value in bad_times:
        response = create_assignment(
            client,
            title="坏时间",
            due_date="2026-12-26",
            due_time=value,
        )
        assert response.status_code == 400, value
        assert "格式不正确" in response.get_json()["error"]

    # PUT uses the same validation and leaves the stored assignment untouched.
    created = create_assignment(
        client,
        title="待修改",
        due_date="2026-12-26",
        due_time="07:50",
    ).get_json()
    bad_update_date = client.put(
        f"/api/assignments/{created['id']}",
        json={"title": "待修改", "due_date": "20261226", "due_time": "07:50"},
        headers=HEADERS,
    )
    assert bad_update_date.status_code == 400
    bad_update_time = client.put(
        f"/api/assignments/{created['id']}",
        json={"title": "待修改", "due_date": "2026-12-26", "due_time": "24:00"},
        headers=HEADERS,
    )
    assert bad_update_time.status_code == 400
    current = client.get("/api/board").get_json()["assignments"][0]
    assert current["title"] == "待修改"
    assert current["due_date"] == "2026-12-26"
    assert current["due_time"] == "07:50"


def test_countdown_target_date_uses_the_same_strict_range(client):
    for value in (
        "1999-12-31",
        "2101-01-01",
        "20261228",
        "2026-2-3",
        "2026-02-30",
        "202601",
        "not-a-date",
    ):
        response = client.post(
            "/api/countdowns",
            json={"title": "坏日期", "target_date": value},
            headers=HEADERS,
        )
        assert response.status_code == 400, value

    first = client.post(
        "/api/countdowns",
        json={"title": "元旦", "target_date": "2027-01-01"},
        headers=HEADERS,
    )
    assert first.status_code == 201
    last = client.post(
        "/api/countdowns",
        json={"title": "世纪末", "target_date": "2100-12-31"},
        headers=HEADERS,
    )
    assert last.status_code == 201
    assert last.get_json()["target_date"] == "2100-12-31"
