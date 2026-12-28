# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 BD1BWG
"""Integration tests for 设置 → 三方共阅 and the parent-sync API."""

from __future__ import annotations

import json
import logging
import re
import time
from types import SimpleNamespace

import pytest

from homework_board.config import SettingsStore
from homework_board.db import Database
from homework_board.parent_sync import ParentSyncService
from homework_board.paths import resolve_data_dir
from homework_board.server import create_app

HEADERS = {"X-Homework-Board": "1"}
FAKE_IPS = ["192.168.10.20"]
REMOTE = {"REMOTE_ADDR": "192.168.10.99"}
TEST_TOKEN = "test-push-token-123456"
DEFAULT_URL = "https://homework.fire-tnt.cn"
FULL_MESSAGE_RE = re.compile(
    r"^已全量同步到三方共阅：作业 \d+ 项，图片 \d+ 张（约 \d+(?:\.\d+)? KB）$"
)
INCREMENTAL_MESSAGE_RE = re.compile(
    r"^已增量同步到三方共阅：更新 \d+ 项，删除 \d+ 项（约 \d+(?:\.\d+)? KB）$"
)


def wait_until(predicate, timeout: float = 4.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return bool(predicate())


@pytest.fixture
def parent_env(tmp_path):
    paths = resolve_data_dir(tmp_path / "data")
    store = SettingsStore(paths.settings)
    db = Database(paths.db)
    db.initialize()
    calls: list[dict] = []

    def fake_push(url, token, payload, timeout=None):
        calls.append({"url": url, "token": token, "payload": payload})
        return {"ok": True}

    service = ParentSyncService(
        paths, store, db, push_func=fake_push, interval=0.2, debounce=0.05
    )
    app = create_app(
        paths,
        port=5080,
        ips_provider=lambda: list(FAKE_IPS),
        settings_store=store,
        database=db,
        parent_sync_service=service,
    )
    yield SimpleNamespace(
        app=app,
        client=app.test_client(),
        calls=calls,
        service=service,
        store=store,
        db=db,
        paths=paths,
    )
    service.stop()


def create_assignment(client, title: str, due_date: str | None, due_time: str | None = "07:50"):
    data = {"title": title, "content": "内容", "scope": "all", "due_date": due_date or ""}
    if due_time:
        data["due_time"] = due_time
    response = client.post("/api/assignments", data=data, headers=HEADERS)
    assert response.status_code == 201, response.get_json()
    return response.get_json()


def enable_sync(client, token: str = TEST_TOKEN, url: str = DEFAULT_URL):
    return client.put(
        "/api/settings",
        json={"parent_sync_token": token, "parent_sync_enabled": True, "parent_sync_url": url},
        headers=HEADERS,
    )


class ManualClock:
    """Controllable epoch-seconds clock for hourly-full API tests."""

    def __init__(self, start: float = 1_700_000_000.0) -> None:
        self.value = float(start)

    def __call__(self) -> float:
        return self.value

    def advance(self, seconds: float) -> None:
        self.value += float(seconds)


class ProtocolPush:
    """Stateful fake push function speaking the full + incremental protocol."""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.revision = 0
        self.assignments: dict[str, dict] = {}
        self.class_name = ""

    @property
    def modes(self) -> list[str]:
        return [call["mode"] for call in self.calls]

    def __call__(self, url, token, payload, timeout=None):
        mode = payload.get("mode") or "full"
        body_bytes = len(
            json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode(
                "utf-8"
            )
        )
        self.calls.append(
            {
                "url": url,
                "token": token,
                "payload": payload,
                "mode": mode,
                "bytes": body_bytes,
            }
        )
        if mode == "incremental":
            deletes = {str(item) for item in payload.get("deletes") or []}
            upserts = {str(item["id"]): item for item in payload.get("upserts") or []}
            merged = {
                key: value
                for key, value in self.assignments.items()
                if key not in deletes
            }
            merged.update(upserts)
            ordered: dict[str, dict] = {}
            for raw_id in payload.get("order") or []:
                key = str(raw_id)
                if key in merged and key not in ordered:
                    ordered[key] = merged[key]
            for key, value in merged.items():
                ordered.setdefault(key, value)
            self.assignments = ordered
            self.class_name = str(payload.get("class_name") or self.class_name)
            self.revision += 1
            return {
                "ok": True,
                "mode": "incremental",
                "revision": self.revision,
                "class_name": self.class_name,
                "assignments": len(self.assignments),
                "images": len(payload.get("images") or {}),
            }
        assignments = payload.get("assignments") or []
        self.assignments = {str(item["id"]): item for item in assignments}
        self.class_name = str(payload.get("class_name") or "")
        self.revision += 1
        return {
            "ok": True,
            "mode": "full",
            "revision": self.revision,
            "class_name": self.class_name,
            "assignments": len(self.assignments),
            "images": len(payload.get("images") or {}),
        }


@pytest.fixture
def protocol_env(tmp_path):
    paths = resolve_data_dir(tmp_path / "protocol-data")
    store = SettingsStore(paths.settings)
    db = Database(paths.db)
    db.initialize()
    push = ProtocolPush()
    clock = ManualClock()
    service = ParentSyncService(
        paths,
        store,
        db,
        push_func=push,
        interval=0.2,
        debounce=0.05,
        clock=clock,
    )
    app = create_app(
        paths,
        port=5080,
        ips_provider=lambda: list(FAKE_IPS),
        settings_store=store,
        database=db,
        parent_sync_service=service,
    )
    yield SimpleNamespace(
        app=app,
        client=app.test_client(),
        calls=push.calls,
        push=push,
        clock=clock,
        service=service,
        store=store,
        db=db,
        paths=paths,
    )
    service.stop()


def test_settings_defaults_never_expose_token(parent_env):
    client = parent_env.client
    payload = client.get("/api/settings").get_json()
    assert payload["parent_sync_enabled"] is False
    assert payload["parent_sync_url"] == DEFAULT_URL
    assert payload["parent_sync_configured"] is False
    assert payload["parent_sync_last"] == {}
    assert payload["parent_sync_hourly_full"] is True
    assert "parent_sync_token" not in payload
    # Public endpoints must not carry the private settings either.
    board = client.get("/api/board").get_json()
    assert "parent_sync_token" not in json.dumps(board, ensure_ascii=False)
    assert "test-push-token" not in json.dumps(board, ensure_ascii=False)


def test_enable_requires_token_and_rejected_updates_are_atomic(parent_env):
    client = parent_env.client
    response = client.put("/api/settings", json={"parent_sync_enabled": True}, headers=HEADERS)
    assert response.status_code == 400
    assert "推送令牌" in response.get_json()["error"]
    assert client.get("/api/settings").get_json()["parent_sync_enabled"] is False

    # A bad token must not partially apply the other keys in the same request.
    response = client.put(
        "/api/settings",
        json={"parent_sync_enabled": True, "parent_sync_token": "short", "font_scale": 1.2},
        headers=HEADERS,
    )
    assert response.status_code == 400
    current = client.get("/api/settings").get_json()
    assert current["font_scale"] == 1.0
    assert current["parent_sync_enabled"] is False
    assert current["parent_sync_configured"] is False


@pytest.mark.parametrize(
    "payload",
    [
        {"parent_sync_url": "ftp://example.com"},
        {"parent_sync_url": "https://user:pass@example.com"},
        {"parent_sync_url": "https://example.com/?token=bad"},
        {"parent_sync_url": "not a url"},
        {"parent_sync_token": 123},
        {"parent_sync_enabled": "yes"},
        {"parent_sync_hourly_full": "yes"},
        {"parent_sync_hourly_full": 0},
        {"parent_sync_hourly_full": None},
        {"parent_sync_hourly_full": 1},
    ],
)
def test_settings_validation_rejects_bad_parent_values(parent_env, payload):
    response = parent_env.client.put("/api/settings", json=payload, headers=HEADERS)
    assert response.status_code == 400
    assert client_settings_ok(parent_env)


def client_settings_ok(parent_env) -> bool:
    settings = parent_env.client.get("/api/settings").get_json()
    return (
        settings["parent_sync_enabled"] is False
        and settings["parent_sync_url"] == DEFAULT_URL
        and settings["parent_sync_configured"] is False
    )


def test_save_enable_auto_sync_and_token_masking(parent_env, caplog):
    client = parent_env.client
    response = enable_sync(client)
    assert response.status_code == 200
    body = response.get_json()
    assert body["parent_sync_enabled"] is True
    assert body["parent_sync_configured"] is True
    assert body["parent_sync_url"] == DEFAULT_URL
    assert TEST_TOKEN not in json.dumps(body, ensure_ascii=False)
    assert "parent_sync_token" not in body
    # Token is stored locally and never returned; local settings.json is the
    # only place it lives (documented in README).
    stored = json.loads(parent_env.paths.settings.read_text(encoding="utf-8"))
    assert stored["parent_sync_token"] == TEST_TOKEN

    assert wait_until(lambda: len(parent_env.calls) >= 1)
    first = parent_env.calls[0]
    assert first["url"] == DEFAULT_URL
    assert first["token"] == TEST_TOKEN

    status = client.get("/api/parent-sync/status").get_json()
    assert status["enabled"] is True
    assert status["token_configured"] is True
    assert status["last"]["ok"] is True
    assert TEST_TOKEN not in json.dumps(status, ensure_ascii=False)
    assert TEST_TOKEN not in caplog.text

    # Manual run forces another push even when nothing changed.
    before = len(parent_env.calls)
    run = client.post("/api/parent-sync/run", headers=HEADERS)
    assert run.status_code == 200
    assert len(parent_env.calls) == before + 1
    assert run.get_json()["last"]["ok"] is True
    assert TEST_TOKEN not in json.dumps(run.get_json(), ensure_ascii=False)


def test_expired_homework_is_not_pushed(parent_env):
    client = parent_env.client
    assert enable_sync(client).status_code == 200
    assert wait_until(lambda: len(parent_env.calls) >= 1)
    create_assignment(client, "未来的作业", "2099-01-01", "07:50")
    create_assignment(client, "已截止的作业", "2020-01-01", "07:50")
    create_assignment(client, "无截止日期的作业", None, None)
    # Wait for the change-triggered sync, then force one more to be sure the
    # latest payload includes all changes.
    wait_until(lambda: len(parent_env.calls) >= 2)
    run = client.post("/api/parent-sync/run", headers=HEADERS)
    assert run.status_code == 200
    payload = parent_env.calls[-1]["payload"]
    titles = {item["title"] for item in payload["assignments"]}
    assert titles == {"未来的作业", "无截止日期的作业"}
    assert all(item["title"] != "已截止的作业" for item in payload["assignments"])


def test_assignment_mutations_trigger_sync(parent_env):
    client = parent_env.client
    assert enable_sync(client).status_code == 200
    assert wait_until(lambda: len(parent_env.calls) >= 1)
    baseline = len(parent_env.calls)
    created = create_assignment(client, "会触发的作业", "2099-01-01", "07:50")
    assert wait_until(lambda: len(parent_env.calls) > baseline)
    after_create = len(parent_env.calls)

    locked = client.post(
        f"/api/assignments/{created['id']}/lock", json={"locked": True}, headers=HEADERS
    )
    assert locked.status_code == 200
    assert wait_until(lambda: len(parent_env.calls) > after_create)
    after_lock = len(parent_env.calls)

    unlocked = client.post(
        f"/api/assignments/{created['id']}/lock", json={"locked": False}, headers=HEADERS
    )
    assert unlocked.status_code == 200
    assert wait_until(lambda: len(parent_env.calls) > after_lock)
    after_unlock = len(parent_env.calls)

    deleted = client.delete(f"/api/assignments/{created['id']}", headers=HEADERS)
    assert deleted.status_code == 200
    assert wait_until(lambda: len(parent_env.calls) > after_unlock)
    titles = {item["title"] for item in parent_env.calls[-1]["payload"]["assignments"]}
    assert "会触发的作业" not in titles


def test_failure_is_reported_and_token_is_scrubbed(parent_env, caplog):
    client = parent_env.client
    assert enable_sync(client).status_code == 200
    assert wait_until(lambda: len(parent_env.calls) >= 1)

    def failing(url, token, payload, timeout=None):
        raise RuntimeError(f"连接失败 Authorization=Bearer {token}")

    parent_env.service._push_func = failing
    with caplog.at_level(logging.WARNING):
        response = client.post("/api/parent-sync/run", headers=HEADERS)
    assert response.status_code == 200
    result = response.get_json()
    assert result["last"]["ok"] is False
    assert "推送失败" in result["last"]["message"]
    serialized = json.dumps(result, ensure_ascii=False)
    assert TEST_TOKEN not in serialized
    assert TEST_TOKEN not in caplog.text
    assert "***" in result["last"]["message"] or "失败" in result["last"]["message"]

    # Failed state is persisted and visible in settings/status.
    settings = client.get("/api/settings").get_json()
    assert settings["parent_sync_last"]["ok"] is False
    status = client.get("/api/parent-sync/status").get_json()
    assert status["last"]["ok"] is False
    assert TEST_TOKEN not in json.dumps(settings, ensure_ascii=False)
    assert TEST_TOKEN not in json.dumps(status, ensure_ascii=False)


def test_manual_run_requires_enabled(parent_env):
    client = parent_env.client
    response = client.post("/api/parent-sync/run", headers=HEADERS)
    assert response.status_code == 400
    assert "尚未启用" in response.get_json()["error"]
    assert parent_env.calls == []
    # Saving a token alone does not enable or push.
    response = client.put(
        "/api/settings", json={"parent_sync_token": TEST_TOKEN}, headers=HEADERS
    )
    assert response.status_code == 200
    assert response.get_json()["parent_sync_enabled"] is False
    assert response.get_json()["parent_sync_configured"] is True
    assert parent_env.calls == []


def test_parent_sync_endpoints_are_local_only(parent_env):
    client = parent_env.client
    assert client.get("/api/parent-sync/status", environ_base=REMOTE).status_code == 403
    assert client.post("/api/parent-sync/run", environ_base=REMOTE).status_code == 403
    response = client.put(
        "/api/settings",
        json={"parent_sync_enabled": False},
        headers=HEADERS,
        environ_base=REMOTE,
    )
    assert response.status_code == 403
    assert response.get_json()["code"] == "local_only"


def test_class_name_change_triggers_sync(parent_env):
    client = parent_env.client
    assert enable_sync(client).status_code == 200
    assert wait_until(lambda: len(parent_env.calls) >= 1)
    before = len(parent_env.calls)
    response = client.put("/api/settings", json={"class_name": "高二（3）班"}, headers=HEADERS)
    assert response.status_code == 200
    assert wait_until(lambda: len(parent_env.calls) > before)
    assert parent_env.calls[-1]["payload"]["class_name"] == "高二（3）班"


def test_legacy_kit_config_is_imported_but_not_enabled(tmp_path):
    legacy_token = "legacy-kit-token-abcdef"
    paths = resolve_data_dir(tmp_path / "data")
    paths.root.parent.mkdir(parents=True, exist_ok=True)
    (paths.root.parent / "parent-sync.json").write_text(
        json.dumps({"url": "https://homework.fire-tnt.cn/", "push_token": legacy_token}),
        encoding="utf-8",
    )
    store = SettingsStore(paths.settings)
    db = Database(paths.db)
    db.initialize()
    calls: list[dict] = []

    def fake_push(url, token, payload, timeout=None):
        calls.append({"url": url, "token": token, "payload": payload})
        return {"ok": True}

    service = ParentSyncService(
        paths, store, db, push_func=fake_push, interval=0.2, debounce=0.05
    )
    app = create_app(
        paths,
        port=5080,
        ips_provider=lambda: list(FAKE_IPS),
        settings_store=store,
        database=db,
        parent_sync_service=service,
    )
    try:
        client = app.test_client()
        settings = client.get("/api/settings").get_json()
        assert settings["parent_sync_url"] == "https://homework.fire-tnt.cn"
        assert settings["parent_sync_configured"] is True
        assert settings["parent_sync_enabled"] is False
        assert legacy_token not in json.dumps(settings, ensure_ascii=False)
        assert calls == []  # imported token must not start uploading by itself
        # Manual run stays blocked until the teacher enables it.
        run = client.post("/api/parent-sync/run", headers=HEADERS)
        assert run.status_code == 400
        assert calls == []
    finally:
        service.stop()


def test_stored_last_message_with_token_is_scrubbed(tmp_path):
    paths = resolve_data_dir(tmp_path / "data")
    paths.root.mkdir(parents=True, exist_ok=True)
    paths.settings.write_text(
        json.dumps(
            {
                "parent_sync_enabled": False,
                "parent_sync_token": TEST_TOKEN,
                "parent_sync_last": {
                    "at": "2026-12-27T16:00:00+08:00",
                    "ok": False,
                    "message": f"旧错误 Authorization=Bearer {TEST_TOKEN}",
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    store = SettingsStore(paths.settings)
    db = Database(paths.db)
    db.initialize()
    service = ParentSyncService(
        paths, store, db, push_func=lambda *a, **k: {"ok": True}, interval=0.2
    )
    app = create_app(
        paths,
        port=5080,
        ips_provider=lambda: list(FAKE_IPS),
        settings_store=store,
        database=db,
        parent_sync_service=service,
    )
    try:
        client = app.test_client()
        for endpoint in ("/api/settings", "/api/parent-sync/status", "/api/board"):
            body = json.dumps(client.get(endpoint).get_json(), ensure_ascii=False)
            assert TEST_TOKEN not in body, endpoint
            if endpoint != "/api/board":
                assert "***" in body, endpoint
    finally:
        service.stop()


# ---------------------------------------------------------------------------
# v1.4.0 rename: users see "三方共阅" while internal identifiers stay unchanged
# ---------------------------------------------------------------------------
def test_backend_sources_use_three_party_review_wording_only():
    from pathlib import Path

    from homework_board import config as config_module
    from homework_board import parent_sync as parent_sync_module
    from homework_board import server as server_module

    for module in (config_module, parent_sync_module, server_module):
        source = Path(module.__file__).read_text(encoding="utf-8")
        assert "家长页" not in source, module.__name__
        assert "三方共阅" in source, module.__name__

    server_source = Path(server_module.__file__).read_text(encoding="utf-8")
    # Routes, CLI-facing identifiers and settings keys keep their old names.
    for internal in (
        "/api/parent-sync/status",
        "/api/parent-sync/run",
        "parent_sync_enabled",
        "parent_sync_url",
        "parent_sync_token",
        "parent_sync_last",
    ):
        assert internal in server_source, internal


def test_url_validation_errors_use_three_party_review_wording():
    from homework_board.config import validate_parent_sync_url

    bad_values = [
        (None, "三方共阅地址格式不正确"),
        ("", "请填写三方共阅地址"),
        ("x" * 500, "三方共阅地址过长"),
        ("https://example.com/a b", "三方共阅地址不能包含空格"),
        ("ftp://example.com", "三方共阅地址需为 http:// 或 https:// 开头的完整地址"),
        ("https://user:pass@example.com", "三方共阅地址需为 http:// 或 https:// 开头的完整地址"),
    ]
    for value, needle in bad_values:
        with pytest.raises(ValueError) as excinfo:
            validate_parent_sync_url(value)
        message = str(excinfo.value)
        assert needle in message, (value, message)
        assert "家长页" not in message


def test_settings_and_run_errors_use_three_party_review_wording(parent_env):
    client = parent_env.client

    bad_url = client.put(
        "/api/settings",
        json={"parent_sync_url": "ftp://example.com"},
        headers=HEADERS,
    )
    assert bad_url.status_code == 400
    error = bad_url.get_json()["error"]
    assert "三方共阅地址" in error
    assert "家长页" not in error

    missing_token = client.put(
        "/api/settings",
        json={"parent_sync_enabled": True},
        headers=HEADERS,
    )
    assert missing_token.status_code == 400
    error = missing_token.get_json()["error"]
    assert "推送令牌" in error
    assert "三方共阅" in error
    assert "家长页" not in error

    not_enabled = client.post("/api/parent-sync/run", headers=HEADERS)
    assert not_enabled.status_code == 400
    error = not_enabled.get_json()["error"]
    assert "三方共阅同步尚未启用" in error
    assert "设置 → 三方共阅" in error
    assert "家长页" not in error


def test_push_snapshot_errors_use_three_party_review_wording():
    from homework_board.parent_sync import ParentSyncError, push_snapshot

    with pytest.raises(ParentSyncError) as missing_url:
        push_snapshot("", "abc", {})
    assert "三方共阅地址无效" in str(missing_url.value)
    assert "家长页" not in str(missing_url.value)

    with pytest.raises(ParentSyncError) as missing_token:
        push_snapshot("https://example.test", "", {})
    assert "缺少推送令牌" in str(missing_token.value)
    assert "三方共阅" in str(missing_token.value)
    assert "家长页" not in str(missing_token.value)


# ---------------------------------------------------------------------------
# v1.4.0: incremental sync, hourly full option, last.mode/bytes
# ---------------------------------------------------------------------------
def test_hourly_full_defaults_toggle_and_persistence(protocol_env):
    client = protocol_env.client
    settings = client.get("/api/settings").get_json()
    assert settings["parent_sync_hourly_full"] is True
    board = client.get("/api/board").get_json()
    assert board["settings"]["parent_sync_hourly_full"] is True
    status = client.get("/api/parent-sync/status").get_json()
    assert status["parent_sync_hourly_full"] is True

    # Toggling while disabled never starts a sync.
    response = client.put(
        "/api/settings", json={"parent_sync_hourly_full": False}, headers=HEADERS
    )
    assert response.status_code == 200
    assert response.get_json()["parent_sync_hourly_full"] is False
    assert protocol_env.calls == []
    assert client.get("/api/settings").get_json()["parent_sync_hourly_full"] is False
    assert (
        client.get("/api/parent-sync/status").get_json()["parent_sync_hourly_full"]
        is False
    )
    stored = json.loads(protocol_env.paths.settings.read_text(encoding="utf-8"))
    assert stored["parent_sync_hourly_full"] is False

    # Enable (full push), then toggling must not trigger an extra sync by itself.
    assert enable_sync(client).status_code == 200
    assert wait_until(lambda: len(protocol_env.calls) >= 1)
    calls_before = len(protocol_env.calls)
    for value in (True, False, True):
        toggled = client.put(
            "/api/settings",
            json={"parent_sync_hourly_full": value},
            headers=HEADERS,
        )
        assert toggled.status_code == 200
        assert toggled.get_json()["parent_sync_hourly_full"] is value
    time.sleep(0.5)
    assert len(protocol_env.calls) == calls_before
    assert (
        client.get("/api/parent-sync/status").get_json()["parent_sync_hourly_full"]
        is True
    )

    # Invalid values are rejected atomically (other keys are not applied).
    for bad in ("yes", 0, 1, None, [], {}):
        rejected = client.put(
            "/api/settings",
            json={"parent_sync_hourly_full": bad, "font_scale": 1.4},
            headers=HEADERS,
        )
        assert rejected.status_code == 400, bad
        assert "每小时全量同步" in rejected.get_json()["error"]
        assert client.get("/api/settings").get_json()["font_scale"] == 1.0

    # Persists across an app restart.
    client.put(
        "/api/settings", json={"parent_sync_hourly_full": False}, headers=HEADERS
    )
    root = protocol_env.paths.root
    restarted = create_app(root, port=5080, ips_provider=lambda: list(FAKE_IPS))
    restarted_settings = restarted.test_client().get("/api/settings").get_json()
    assert restarted_settings["parent_sync_hourly_full"] is False
    restarted_status = restarted.test_client().get("/api/parent-sync/status").get_json()
    assert restarted_status["parent_sync_hourly_full"] is False


def test_incremental_api_flow_after_mutations(protocol_env):
    client = protocol_env.client
    calls = protocol_env.calls
    assert enable_sync(client).status_code == 200
    assert wait_until(lambda: len(calls) >= 1)
    first = calls[0]
    assert first["mode"] == "full"
    assert set(first["payload"]) == {
        "schema",
        "class_name",
        "generated_at",
        "assignments",
        "images",
    }
    assert first["payload"]["class_name"] == "班级作业板"

    status = client.get("/api/parent-sync/status").get_json()
    assert status["parent_sync_hourly_full"] is True
    assert status["last"]["mode"] == "full"
    assert status["last"]["skipped"] is False
    assert status["last"]["bytes"] == first["bytes"] > 0
    assert FULL_MESSAGE_RE.fullmatch(status["last"]["message"])
    settings = client.get("/api/settings").get_json()
    assert settings["parent_sync_last"] == status["last"]

    # 1) Creating an assignment -> incremental upsert.
    created = create_assignment(client, "未来作业", "2099-01-01", "07:50")
    assert wait_until(lambda: len(calls) >= 2)
    inc = calls[1]
    payload = inc["payload"]
    assert payload["mode"] == "incremental"
    assert payload["base_revision"] == 1
    assert set(payload) == {
        "schema",
        "mode",
        "base_revision",
        "class_name",
        "generated_at",
        "upserts",
        "deletes",
        "order",
        "images",
    }
    assert [item["id"] for item in payload["upserts"]] == [str(created["id"])]
    assert payload["deletes"] == []
    assert payload["order"] == [str(created["id"])]
    assert payload["images"] == {}
    status = client.get("/api/parent-sync/status").get_json()
    assert status["last"]["mode"] == "incremental"
    assert status["last"]["bytes"] == inc["bytes"]
    assert INCREMENTAL_MESSAGE_RE.fullmatch(status["last"]["message"])
    assert "更新 1 项，删除 0 项" in status["last"]["message"]
    assert status["last"]["assignments"] == 1
    assert TEST_TOKEN not in json.dumps(status, ensure_ascii=False)

    # 2) Editing the assignment -> incremental upsert with the new title.
    updated = client.put(
        f"/api/assignments/{created['id']}",
        json={"title": "更新后的作业"},
        headers=HEADERS,
    )
    assert updated.status_code == 200
    assert wait_until(lambda: len(calls) >= 3)
    payload = calls[2]["payload"]
    assert payload["mode"] == "incremental"
    assert payload["base_revision"] == 2
    assert payload["upserts"][0]["title"] == "更新后的作业"
    assert payload["deletes"] == []

    # 3) Locking the assignment -> incremental upsert carrying locked=True.
    lock = client.post(
        f"/api/assignments/{created['id']}/lock",
        json={"locked": True},
        headers=HEADERS,
    )
    assert lock.status_code == 200
    assert wait_until(lambda: len(calls) >= 4)
    payload = calls[3]["payload"]
    assert payload["mode"] == "incremental"
    assert payload["base_revision"] == 3
    assert [item["id"] for item in payload["upserts"]] == [str(created["id"])]
    assert payload["upserts"][0]["locked"] is True
    assert payload["deletes"] == []

    # 4) Unlocking -> incremental upsert with locked=False.
    unlock = client.post(
        f"/api/assignments/{created['id']}/lock",
        json={"locked": False},
        headers=HEADERS,
    )
    assert unlock.status_code == 200
    assert wait_until(lambda: len(calls) >= 5)
    payload = calls[4]["payload"]
    assert payload["mode"] == "incremental"
    assert payload["base_revision"] == 4
    assert payload["upserts"][0]["locked"] is False
    assert payload["deletes"] == []

    # 5) Class-name change -> incremental with no assignment diff.
    renamed = client.put(
        "/api/settings", json={"class_name": "高三（1）班"}, headers=HEADERS
    )
    assert renamed.status_code == 200
    assert wait_until(lambda: len(calls) >= 6)
    payload = calls[5]["payload"]
    assert payload["mode"] == "incremental"
    assert payload["base_revision"] == 5
    assert payload["class_name"] == "高三（1）班"
    assert payload["upserts"] == [] and payload["deletes"] == []
    assert payload["order"] == [str(created["id"])]
    status = client.get("/api/parent-sync/status").get_json()
    assert status["last"]["mode"] == "incremental"
    assert "更新 0 项，删除 0 项" in status["last"]["message"]
    assert status["last"]["bytes"] == calls[5]["bytes"]

    # 6) Deleting the assignment -> incremental delete, order empty.
    deleted = client.delete(f"/api/assignments/{created['id']}", headers=HEADERS)
    assert deleted.status_code == 200
    assert wait_until(lambda: len(calls) >= 7)
    payload = calls[6]["payload"]
    assert payload["mode"] == "incremental"
    assert payload["base_revision"] == 6
    assert payload["upserts"] == []
    assert payload["deletes"] == [str(created["id"])]
    assert payload["order"] == []
    status = client.get("/api/parent-sync/status").get_json()
    assert status["last"]["mode"] == "incremental"
    assert "更新 0 项，删除 1 项" in status["last"]["message"]
    assert status["last"]["assignments"] == 0
    assert status["last"]["bytes"] == calls[6]["bytes"]
    assert protocol_env.push.assignments == {}
    assert protocol_env.push.class_name == "高三（1）班"

    # 7) Manual "立即同步" always performs a full push.
    before = len(calls)
    run = client.post("/api/parent-sync/run", headers=HEADERS)
    assert run.status_code == 200
    assert len(calls) == before + 1
    full_call = calls[-1]
    assert full_call["mode"] == "full"
    assert "assignments" in full_call["payload"]
    run_status = run.get_json()
    assert run_status["last"]["mode"] == "full"
    assert run_status["last"]["bytes"] == full_call["bytes"]
    assert FULL_MESSAGE_RE.fullmatch(run_status["last"]["message"])
    assert TEST_TOKEN not in json.dumps(run_status, ensure_ascii=False)

    # Persisted status mirrors the manual full sync; no token leaked anywhere.
    settings = client.get("/api/settings").get_json()
    assert settings["parent_sync_last"]["mode"] == "full"
    assert settings["parent_sync_last"]["bytes"] == full_call["bytes"]
    for serialized in (
        json.dumps(settings, ensure_ascii=False),
        json.dumps(run_status, ensure_ascii=False),
    ):
        assert TEST_TOKEN not in serialized
    for call in calls:
        assert TEST_TOKEN not in json.dumps(call["payload"], ensure_ascii=False)


def test_hourly_full_disabled_via_api_stops_periodic_full(protocol_env):
    client = protocol_env.client
    calls = protocol_env.calls
    assert enable_sync(client).status_code == 200
    assert wait_until(lambda: len(calls) >= 1)
    assert calls[0]["mode"] == "full"

    # Disable hourly full; the next periodic tick skips unchanged content.
    assert (
        client.put(
            "/api/settings",
            json={"parent_sync_hourly_full": False},
            headers=HEADERS,
        ).status_code
        == 200
    )
    assert wait_until(
        lambda: client.get("/api/parent-sync/status").get_json()["last"].get("mode")
        == "skipped"
    )
    status = client.get("/api/parent-sync/status").get_json()
    assert status["parent_sync_hourly_full"] is False
    assert status["last"]["bytes"] == 0
    calls_before = len(calls)

    # Far past the hourly interval, unchanged content still does not full-sync.
    protocol_env.clock.advance(10 * 3600)
    time.sleep(0.5)
    assert len(calls) == calls_before
    assert (
        client.get("/api/parent-sync/status").get_json()["last"]["mode"] == "skipped"
    )

    # Assignment changes are still pushed incrementally while hourly full is off.
    created = create_assignment(client, "关闭小时全量后的作业", "2099-01-01", "07:50")
    assert wait_until(lambda: len(calls) == calls_before + 1)
    assert calls[-1]["mode"] == "incremental"
    assert calls[-1]["payload"]["base_revision"] == 1
    assert [item["id"] for item in calls[-1]["payload"]["upserts"]] == [
        str(created["id"])
    ]
    assert (
        client.get("/api/parent-sync/status").get_json()["last"]["mode"] == "incremental"
    )

    # Another hour passes; still no full recalibration while the option is off.
    protocol_env.clock.advance(3600)
    assert wait_until(
        lambda: client.get("/api/parent-sync/status").get_json()["last"].get("mode")
        == "skipped"
    )
    assert len(calls) == calls_before + 1

    # Re-enabling hourly full makes the overdue recalibration happen on the next tick.
    assert (
        client.put(
            "/api/settings",
            json={"parent_sync_hourly_full": True},
            headers=HEADERS,
        ).status_code
        == 200
    )
    assert wait_until(lambda: len(calls) == calls_before + 2, timeout=4.0)
    assert calls[-1]["mode"] == "full"
    assert "assignments" in calls[-1]["payload"]
    status = client.get("/api/parent-sync/status").get_json()
    assert status["last"]["mode"] == "full"
    assert status["last"]["bytes"] == calls[-1]["bytes"]
    assert FULL_MESSAGE_RE.fullmatch(status["last"]["message"])

    # Within the hour, unchanged content skips again.
    protocol_env.clock.advance(60)
    assert wait_until(
        lambda: client.get("/api/parent-sync/status").get_json()["last"].get("mode")
        == "skipped"
    )
    assert len(calls) == calls_before + 2

    # Manual run still forces a full push.
    run = client.post("/api/parent-sync/run", headers=HEADERS)
    assert run.status_code == 200
    assert len(calls) == calls_before + 3
    assert calls[-1]["mode"] == "full"
    assert run.get_json()["last"]["mode"] == "full"


def test_old_server_without_revision_keeps_full_pushes(parent_env):
    """The legacy fake_push returns {"ok": True} and no revision."""

    client = parent_env.client
    calls = parent_env.calls
    assert enable_sync(client).status_code == 200
    assert wait_until(lambda: len(calls) >= 1)
    assert "assignments" in calls[0]["payload"]
    status = client.get("/api/parent-sync/status").get_json()
    assert status["last"]["mode"] == "full"
    assert status["last"]["bytes"] > 0
    expected_bytes = len(
        json.dumps(
            calls[0]["payload"], ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")
    )
    assert status["last"]["bytes"] == expected_bytes
    assert FULL_MESSAGE_RE.fullmatch(status["last"]["message"])

    # Changes cannot use incremental without a revision -> full push directly,
    # without an extra failed incremental request first.
    create_assignment(client, "老服务端作业", "2099-01-01", "07:50")
    assert wait_until(lambda: len(calls) >= 2)
    assert len(calls) == 2
    assert "assignments" in calls[1]["payload"]
    assert "mode" not in calls[1]["payload"]
    assert [item["title"] for item in calls[1]["payload"]["assignments"]] == [
        "老服务端作业"
    ]
    status = client.get("/api/parent-sync/status").get_json()
    assert status["last"]["mode"] == "full"
    assert status["last"]["bytes"] == len(
        json.dumps(
            calls[1]["payload"], ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")
    )
    assert parent_env.store.snapshot()["parent_sync_last"]["mode"] == "full"


def test_status_normalizes_legacy_last_records_without_mode_or_bytes(tmp_path):
    paths = resolve_data_dir(tmp_path / "legacy-last")
    paths.root.mkdir(parents=True, exist_ok=True)
    paths.settings.write_text(
        json.dumps(
            {
                "parent_sync_enabled": False,
                "parent_sync_last": {
                    "at": "2026-01-01T00:00:00+08:00",
                    "ok": True,
                    "message": "已同步到三方共阅：作业 1 项，图片 0 张",
                    "assignments": 1,
                    "images": 0,
                    "skipped": False,
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    store = SettingsStore(paths.settings)
    db = Database(paths.db)
    db.initialize()
    service = ParentSyncService(
        paths, store, db, push_func=lambda *a, **k: {"ok": True}, interval=0.2
    )
    try:
        app = create_app(
            paths,
            port=5080,
            ips_provider=lambda: list(FAKE_IPS),
            settings_store=store,
            database=db,
            parent_sync_service=service,
        )
        client = app.test_client()
        status = client.get("/api/parent-sync/status").get_json()
        last = status["last"]
        assert last["ok"] is True
        assert last["mode"] == "full"
        assert last["bytes"] == 0
        assert last["assignments"] == 1
        assert status["parent_sync_hourly_full"] is True
        settings = client.get("/api/settings").get_json()
        assert settings["parent_sync_last"]["mode"] == "full"
        assert settings["parent_sync_last"]["bytes"] == 0
        assert settings["parent_sync_hourly_full"] is True
    finally:
        service.stop()
