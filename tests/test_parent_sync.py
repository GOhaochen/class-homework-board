# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 BD1BWG
"""Unit tests for the in-app parent portal sync.

Covers the snapshot builder (shape, privacy, JPEG compression, overdue
filtering, upload limits), the HTTP push function (headers including the
Cloudflare-safe User-Agent, response parsing, scrubbed errors) and the
threaded :class:`ParentSyncService` (persisted status, skip/force/retry logic,
thread lifecycle, debounced notifications, token hygiene).  Incremental sync,
hourly full refresh and 409 fallback live in
``test_parent_sync_incremental.py``.

All tokens below are fictional test values; no real credential is used and no
test talks to a non-local network endpoint.
"""

from __future__ import annotations

import base64
import copy
import io
import json
import socket
import threading
import time
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import quote

import pytest
from PIL import Image

from homework_board import parent_sync
from homework_board.config import SettingsStore
from homework_board.db import Database
from homework_board.paths import DataPaths, build_paths
from homework_board.parent_sync import (
    DEFAULT_PARENT_URL,
    ParentSyncError,
    ParentSyncService,
    build_snapshot,
    payload_hash,
    push_snapshot,
)

# Fictional test credentials only.
FAKE_TOKEN = "test-push-token-0123456789"
ROTATED_TOKEN = "test-push-token-rotated-98765"
PARENT_URL = "https://parent.example.test"
PARENT_SETTINGS = {
    "class_name": "高二（3）班",
    "parent_sync_enabled": True,
    "parent_sync_url": PARENT_URL,
    "parent_sync_token": FAKE_TOKEN,
}
SNAPSHOT_NOW = datetime(2026, 12, 27, 12, 0, 0)  # naive local wall clock

ASSIGNMENT_KEYS = {
    "id",
    "title",
    "content",
    "scope",
    "subject_key",
    "subject_name",
    "subject_color",
    "subject_soft",
    "level_name",
    "due_date",
    "due_time",
    "locked",
    "created_at",
    "updated_at",
    "attachments",
}
ATTACHMENT_KEYS = {"id", "name", "is_image"}


# ---------------------------------------------------------------------------
# Helpers and fixtures
# ---------------------------------------------------------------------------
def make_env(
    tmp_path: Path, settings: dict[str, Any] | None = None
) -> tuple[DataPaths, SettingsStore, Database]:
    paths = build_paths(tmp_path / "data")
    store = SettingsStore(paths.settings)
    if settings:
        store.update(settings)
    database = Database(paths.db)
    database.initialize()
    return paths, store, database


def create_assignment(database: Database, **overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "title": "数学练习",
        "content": "完成《练习册》P12 第 1—5 题。",
        "scope": "subject",
        "subject": "math",
        "level": None,
        "due_date": None,
        "due_time": None,
    }
    payload.update(overrides)
    return database.create_assignment(**payload)


def save_png(path: Path, color: tuple[int, int, int], size: tuple[int, int]) -> None:
    Image.new("RGB", size, color).save(path, format="PNG")


def save_noise_png(path: Path, size: tuple[int, int]) -> None:
    Image.effect_noise(size, 64).convert("RGB").save(path, format="PNG")


def save_noise_jpeg(path: Path, size: tuple[int, int]) -> None:
    Image.effect_noise(size, 48).convert("RGB").save(path, format="JPEG", quality=85)


def add_image_attachment(
    database: Database,
    assignment_id: int,
    *,
    stored_name: str,
    original_name: str,
    thumb_name: str | None = None,
    mime: str = "image/png",
) -> dict[str, Any]:
    return database.add_attachment(
        assignment_id,
        stored_name=stored_name,
        original_name=original_name,
        mime=mime,
        size=100,
        thumb_name=thumb_name,
    )


def wait_until(predicate, timeout: float = 3.0, message: str = "condition not met"):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    raise AssertionError(message)


class RecordingLogger:
    """Minimal logger double capturing every message for token-hygiene checks."""

    def __init__(self) -> None:
        self.records: list[tuple[str, str]] = []
        self._lock = threading.Lock()

    def _record(self, level: str, message: str) -> None:
        with self._lock:
            self.records.append((level, str(message)))

    def info(self, message: str) -> None:  # noqa: D102
        self._record("info", message)

    def warning(self, message: str) -> None:  # noqa: D102
        self._record("warning", message)

    def error(self, message: str) -> None:  # noqa: D102
        self._record("error", message)

    def debug(self, message: str) -> None:  # noqa: D102
        self._record("debug", message)

    @property
    def text(self) -> str:
        with self._lock:
            return "\n".join(message for _level, message in self.records)


class FakeClock:
    """Controllable epoch-seconds clock (callable, like ``time.time``)."""

    def __init__(self, start: float = 1_700_000_000.0) -> None:
        self.start = float(start)
        self.value = float(start)

    def __call__(self) -> float:
        return self.value

    def advance(self, seconds: float) -> None:
        self.value += float(seconds)


def make_push_recorder(
    *,
    errors: list[BaseException] | None = None,
    result: dict[str, Any] | None = None,
    on_call=None,
):
    """Build a fake ``push_func`` recording calls, thread name and timing."""

    calls: list[dict[str, Any]] = []
    pending = list(errors or [])

    def push(url: str, token: str, payload: dict[str, Any], timeout: float = 45.0):
        call = {
            "url": url,
            "token": token,
            "payload": payload,
            "timeout": timeout,
            "thread": threading.current_thread().name,
            "monotonic": time.monotonic(),
        }
        calls.append(call)
        if on_call is not None:
            on_call(call)
        if pending:
            raise pending.pop(0)
        if result is not None:
            return result
        return {
            "ok": True,
            "assignments": len(payload.get("assignments", [])),
            "images": len(payload.get("images", {})),
        }

    return calls, push


@pytest.fixture
def tracked_services():
    """Instantiate services in tests and guarantee they are stopped afterwards."""

    services: list[ParentSyncService] = []

    def track(service: ParentSyncService) -> ParentSyncService:
        services.append(service)
        return service

    yield track
    for service in services:
        service.stop()


class _QuietThreadingHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request, client_address) -> None:  # noqa: D401
        return


class _PushRequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_POST(self) -> None:  # noqa: N802
        state = self.server.state  # type: ignore[attr-defined]
        length = int(self.headers.get("Content-Length", "0") or "0")
        raw = self.rfile.read(length) if length > 0 else b""
        headers = {key.lower(): value for key, value in self.headers.items()}
        state["requests"].append(
            {
                "path": self.path,
                "headers": headers,
                "body": raw,
            }
        )
        handler = state.get("handler")
        if handler is not None:
            result = handler({"path": self.path, "headers": headers, "body": raw})
            if isinstance(result, dict):
                status = int(result.get("status", 200))
                body = result.get("body", {})
                content_type = str(
                    result.get("content_type") or "application/json; charset=utf-8"
                )
            else:
                status = int(result[0])
                body = result[1]
                content_type = "application/json; charset=utf-8"
        else:
            delay = float(state.get("delay") or 0.0)
            if delay > 0:
                time.sleep(delay)
            status = int(state.get("status", 200))
            body = state.get("body", b"{}")
            content_type = str(
                state.get("content_type") or "application/json; charset=utf-8"
            )
        if isinstance(body, str):
            body_bytes = body.encode("utf-8")
        elif isinstance(body, (bytes, bytearray)):
            body_bytes = bytes(body)
        else:
            body_bytes = json.dumps(body, ensure_ascii=False).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body_bytes)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body_bytes)
        except OSError:
            pass
        self.close_connection = True

    def log_message(self, format, *args) -> None:  # noqa: A002, D401
        return


class _PushServer:
    """Local HTTP server standing in for the Cloudflare Pages Function."""

    def __init__(self) -> None:
        self.state: dict[str, Any] = {
            "status": 200,
            "body": {"ok": True, "assignments": 0, "images": 0},
            "content_type": "application/json; charset=utf-8",
            "delay": 0.0,
            "requests": [],
            "handler": None,
        }
        self.httpd = _QuietThreadingHTTPServer(("127.0.0.1", 0), _PushRequestHandler)
        self.httpd.state = self.state  # type: ignore[attr-defined]
        self.thread = threading.Thread(
            target=self.httpd.serve_forever,
            kwargs={"poll_interval": 0.02},
            daemon=True,
        )

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.httpd.server_address[1]}"

    @property
    def requests(self) -> list[dict[str, Any]]:
        return self.state["requests"]

    def respond(
        self,
        *,
        status: int = 200,
        body: Any = None,
        content_type: str = "application/json; charset=utf-8",
        delay: float = 0.0,
    ) -> None:
        self.state["status"] = status
        self.state["body"] = {"ok": True} if body is None else body
        self.state["content_type"] = content_type
        self.state["delay"] = delay
        self.state["handler"] = None

    def on_request(self, handler) -> None:
        """Install a callable ``handler(request: dict) -> (status, body)``."""
        self.state["handler"] = handler

    def clear_handler(self) -> None:
        self.state["handler"] = None

    def start(self) -> None:
        self.thread.start()

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2.0)


@pytest.fixture
def push_server():
    server = _PushServer()
    server.start()
    try:
        yield server
    finally:
        server.close()


# ---------------------------------------------------------------------------
# Constants / protocol compatibility
# ---------------------------------------------------------------------------
def test_protocol_constants_match_cloudflare_limits():
    assert DEFAULT_PARENT_URL == "https://homework.fire-tnt.cn"
    assert parent_sync.USER_AGENT == "ClassHomeworkBoard-ParentSync/1.0"
    assert parent_sync.USER_AGENT.startswith("ClassHomeworkBoard-ParentSync/")
    assert "Python-urllib" not in parent_sync.USER_AGENT
    assert parent_sync.MAX_IMAGES == 60
    assert parent_sync.MAX_ASSIGNMENTS == 300
    assert parent_sync.MAX_IMAGE_BYTES <= 3 * 1024 * 1024
    assert parent_sync.MAX_BODY_BYTES <= 25 * 1024 * 1024


# ---------------------------------------------------------------------------
# Overdue rules (parent page must not show handed-in / expired homework)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("assignment", "now", "expected"),
    [
        # Missing / invalid dates are kept.
        ({}, SNAPSHOT_NOW, False),
        ({"due_date": None}, SNAPSHOT_NOW, False),
        ({"due_date": ""}, SNAPSHOT_NOW, False),
        ({"due_date": "not-a-date"}, SNAPSHOT_NOW, False),
        ({"due_date": "2026-13-40"}, SNAPSHOT_NOW, False),
        # Date-only deadlines stay visible through the whole local due day.
        ({"due_date": "2026-12-26"}, SNAPSHOT_NOW, True),
        ({"due_date": "2026-12-27"}, SNAPSHOT_NOW, False),
        ({"due_date": "2026-12-27"}, datetime(2026, 12, 27, 23, 59, 59), False),
        ({"due_date": "2026-12-27"}, datetime(2026, 12, 28, 0, 0, 0), True),
        ({"due_date": "2026-12-28"}, SNAPSHOT_NOW, False),
        # Date + time: overdue as soon as the moment is reached.
        ({"due_date": "2026-12-27", "due_time": "11:59"}, SNAPSHOT_NOW, True),
        ({"due_date": "2026-12-27", "due_time": "12:00"}, SNAPSHOT_NOW, True),
        ({"due_date": "2026-12-27", "due_time": "12:01"}, SNAPSHOT_NOW, False),
        (
            {"due_date": "2026-12-27", "due_time": "12:01"},
            datetime(2026, 12, 27, 12, 1, 0),
            True,
        ),
        # Legacy loose time (7:05) is parsed; invalid times fall back to date-only.
        ({"due_date": "2026-12-27", "due_time": "7:05"}, SNAPSHOT_NOW, True),
        ({"due_date": "2026-12-27", "due_time": "bogus"}, SNAPSHOT_NOW, False),
        ({"due_date": "2026-12-26", "due_time": "bogus"}, SNAPSHOT_NOW, True),
        ({"due_date": "2026-12-27", "due_time": "25:00"}, SNAPSHOT_NOW, False),
    ],
)
def test_is_overdue_rules(assignment, now, expected):
    assert parent_sync._is_overdue(assignment, now) is expected


# ---------------------------------------------------------------------------
# build_snapshot
# ---------------------------------------------------------------------------
def _build_snapshot_sample(tmp_path: Path):
    paths, store, database = make_env(tmp_path, {"class_name": "高二（3）班"})
    uploads = paths.uploads
    save_noise_png(uploads / "photo.png", (1600, 1200))
    save_noise_jpeg(uploads / "thumb.jpg", (640, 480))
    save_noise_png(uploads / "old.png", (800, 600))

    physics = create_assignment(
        database,
        title="物理实验报告",
        content="完成实验报告，附数据表格。",
        scope="subject",
        subject="physics",
        level=None,
        due_date="2026-12-28",
        due_time="07:50",
    )
    add_image_attachment(
        database,
        physics["id"],
        stored_name="photo.png",
        original_name="实验数据.png",
        thumb_name="thumb.jpg",
    )
    database.add_attachment(
        physics["id"],
        stored_name="notes.pdf",
        original_name="实验讲义.pdf",
        mime="application/pdf",
        size=100,
        thumb_name=None,
    )

    reading = create_assignment(
        database,
        title="寒假阅读清单",
        content="任选一本，800 字读后感。",
        scope="all",
        subject=None,
        level=None,
        due_date="2026-12-29",
        due_time="18:00",
    )
    database.set_assignment_locked(reading["id"], True)

    undated = create_assignment(
        database,
        title="长期任务",
        content="每天朗读十分钟。",
        scope="subject",
        subject="chinese",
        level=None,
        due_date=None,
        due_time=None,
    )

    overdue = create_assignment(
        database,
        title="已截止作业",
        content="旧作业，不应出现在家长页。",
        scope="subject",
        subject="math",
        level="A",
        due_date="2026-12-25",
        due_time="07:50",
    )
    overdue_image = add_image_attachment(
        database,
        overdue["id"],
        stored_name="old.png",
        original_name="旧图.png",
    )
    return paths, store, database, {
        "physics": physics,
        "reading": reading,
        "undated": undated,
        "overdue": overdue,
        "overdue_image": overdue_image,
    }


def test_build_snapshot_shape_privacy_compression_and_no_mutation(tmp_path):
    paths, store, database, items = _build_snapshot_sample(tmp_path)
    settings = store.snapshot()
    settings_before = copy.deepcopy(settings)
    assignments_before = database.list_assignments()
    uploads_before = {
        path.name: path.stat().st_mtime_ns for path in paths.uploads.iterdir()
    }

    payload, summary = build_snapshot(
        database, paths, settings, now=SNAPSHOT_NOW
    )

    # Top-level shape matches cloudflare-parent/functions/api/push.js.
    assert set(payload) == {"schema", "class_name", "generated_at", "assignments", "images"}
    assert payload["schema"] == 1
    assert payload["class_name"] == "高二（3）班"
    assert payload["generated_at"] == SNAPSHOT_NOW.astimezone().isoformat(
        timespec="seconds"
    )
    assert summary["assignments"] == 3
    assert summary["images"] == 1
    assert summary["images_bytes"] == len(
        next(iter(payload["images"].values()))["data"]
    )

    by_title = {item["title"]: item for item in payload["assignments"]}
    # Overdue homework is omitted; undated and future/other-scope items remain.
    assert set(by_title) == {"物理实验报告", "寒假阅读清单", "长期任务"}
    assert "已截止作业" not in by_title
    assert len(payload["assignments"]) == 3

    physics = by_title["物理实验报告"]
    assert set(physics) == ASSIGNMENT_KEYS
    assert physics["id"] == str(items["physics"]["id"])
    assert physics["content"] == "完成实验报告，附数据表格。"
    assert physics["scope"] == "subject"
    assert physics["subject_key"] == "physics"
    assert physics["subject_name"] == "物理"
    assert physics["subject_color"] == "#24747f"
    assert physics["subject_soft"] == "#dff0f2"
    assert physics["level_name"] == ""
    assert physics["due_date"] == "2026-12-28"
    assert physics["due_time"] == "07:50"
    assert physics["locked"] is False
    assert physics["created_at"] and physics["updated_at"]

    attachments = physics["attachments"]
    assert [item["name"] for item in attachments] == ["实验数据.png", "实验讲义.pdf"]
    for item in attachments:
        assert set(item) == ATTACHMENT_KEYS
    image_attachment, file_attachment = attachments
    assert image_attachment["is_image"] is True
    assert file_attachment["is_image"] is False

    image_entry = payload["images"][image_attachment["id"]]
    assert set(image_entry) == {"data", "content_type"}
    assert image_entry["content_type"] == "image/jpeg"
    raw = base64.b64decode(image_entry["data"])
    assert raw[:3] == b"\xff\xd8\xff"
    with Image.open(io.BytesIO(raw)) as decoded:
        assert decoded.format == "JPEG"
        # The thumbnail (640x480) is preferred over the 1600x1200 original.
        assert decoded.size == (640, 480)
    # Noise PNG -> JPEG thumbnail is dramatically smaller than the source file.
    assert len(raw) < (paths.uploads / "photo.png").stat().st_size

    reading = by_title["寒假阅读清单"]
    assert reading["scope"] == "all"
    assert reading["subject_key"] == ""
    assert reading["subject_name"] == "全科"
    assert reading["subject_color"] == "#84602f"
    assert reading["subject_soft"] == "#f3e6ce"
    assert reading["level_name"] == ""
    assert reading["locked"] is True
    assert reading["attachments"] == []

    undated = by_title["长期任务"]
    assert undated["due_date"] == "" and undated["due_time"] == ""
    assert undated["level_name"] == ""

    # The overdue assignment's image must not be uploaded.
    overdue_image_id = str(items["overdue_image"]["id"])
    assert overdue_image_id not in payload["images"]
    assert "旧图.png" not in json.dumps(payload, ensure_ascii=False)

    # Privacy: no author / storage metadata / student-parent data in payload.
    serialized = json.dumps(payload, ensure_ascii=False)
    for forbidden in (
        "author",
        "老师",
        "stored_name",
        "thumb_name",
        "original_name",
        "assignment_id",
        "mime",
        "photo.png",
        "thumb.jpg",
        "notes.pdf",
        "old.png",
    ):
        assert forbidden not in serialized
    assert FAKE_TOKEN not in serialized

    # Building a snapshot must not touch DB, uploads or the settings mapping.
    assert database.list_assignments() == assignments_before
    assert {
        path.name: path.stat().st_mtime_ns for path in paths.uploads.iterdir()
    } == uploads_before
    assert settings == settings_before
    assert store.snapshot() == settings_before


def test_build_snapshot_filters_overdue_with_boundaries(tmp_path):
    paths, store, database = make_env(tmp_path, {"class_name": "高三（1）班"})
    cases = [
        ("无截止", None, None),
        ("今天仅日期", "2026-12-27", None),
        ("今天11:59", "2026-12-27", "11:59"),
        ("今天12:00", "2026-12-27", "12:00"),
        ("今天12:01", "2026-12-27", "12:01"),
        ("明天仅日期", "2026-12-28", None),
        ("昨天仅日期", "2026-12-26", None),
        ("无效日期", "2026-13-40", None),
        ("今天无效时间", "2026-12-27", "bogus"),
        ("上周作业", "2026-12-20", "07:50"),
    ]
    for title, due_date, due_time in cases:
        create_assignment(
            database, title=title, due_date=due_date, due_time=due_time
        )

    def included_titles(now: datetime) -> set[str]:
        payload, summary = build_snapshot(database, paths, store.snapshot(), now=now)
        assert summary["assignments"] == len(payload["assignments"])
        return {item["title"] for item in payload["assignments"]}

    noon = included_titles(SNAPSHOT_NOW)
    assert noon == {"无截止", "今天仅日期", "今天12:01", "明天仅日期", "无效日期", "今天无效时间"}
    assert "今天11:59" not in noon
    assert "今天12:00" not in noon  # reaching the deadline hides homework
    assert "昨天仅日期" not in noon
    assert "上周作业" not in noon

    # Date-only deadlines remain visible through 23:59:59 and vanish at 00:00.
    late_evening = included_titles(datetime(2026, 12, 27, 23, 59, 59))
    assert "今天仅日期" in late_evening
    assert "今天11:59" not in late_evening
    assert "今天12:00" not in late_evening
    assert "明天仅日期" in late_evening

    next_midnight = included_titles(datetime(2026, 12, 28, 0, 0, 0))
    assert "今天仅日期" not in next_midnight
    assert "今天无效时间" not in next_midnight  # invalid time -> date-only
    assert "明天仅日期" in next_midnight
    assert "无效日期" in next_midnight
    assert "无截止" in next_midnight

    # One second before a timed deadline it is still visible.
    before_noon = included_titles(datetime(2026, 12, 27, 11, 59, 59))
    assert "今天12:00" in before_noon
    assert "今天11:59" not in before_noon
    assert "今天12:01" in before_noon


def test_build_snapshot_default_now_filters_old_dates(tmp_path):
    paths, store, database = make_env(tmp_path)
    create_assignment(database, title="远古作业", due_date="2000-01-01", due_time="07:50")
    create_assignment(database, title="未来作业", due_date="2999-12-31", due_time="07:50")
    payload, summary = build_snapshot(database, paths, store.snapshot())
    assert [item["title"] for item in payload["assignments"]] == ["未来作业"]
    assert summary["assignments"] == 1


def test_overdue_assignment_images_are_not_uploaded(tmp_path):
    paths, store, database = make_env(tmp_path)
    save_png(paths.uploads / "expired.png", (200, 100, 100), (64, 64))
    save_png(paths.uploads / "active.png", (100, 200, 100), (64, 64))
    expired = create_assignment(
        database, title="过期带图", due_date="2026-12-20", due_time="07:50"
    )
    active = create_assignment(
        database, title="有效带图", due_date="2026-12-30", due_time="07:50"
    )
    add_image_attachment(
        database, expired["id"], stored_name="expired.png", original_name="过期图.png"
    )
    add_image_attachment(
        database, active["id"], stored_name="active.png", original_name="有效图.png"
    )
    payload, summary = build_snapshot(database, paths, store.snapshot(), now=SNAPSHOT_NOW)
    assert [item["title"] for item in payload["assignments"]] == ["有效带图"]
    assert summary["images"] == 1
    assert len(payload["images"]) == 1
    assert "过期图.png" not in json.dumps(payload, ensure_ascii=False)
    active_attachment = payload["assignments"][0]["attachments"][0]
    assert active_attachment["is_image"] is True
    assert active_attachment["id"] in payload["images"]


def test_build_snapshot_empty_board_and_default_class_name(tmp_path):
    paths, store, database = make_env(tmp_path)
    payload, summary = build_snapshot(database, paths, {"class_name": "   "}, now=SNAPSHOT_NOW)
    assert payload["schema"] == 1
    assert payload["class_name"] == "班级作业板"
    assert payload["assignments"] == []
    assert payload["images"] == {}
    assert summary == {"assignments": 0, "images": 0, "images_bytes": 0}
    datetime.fromisoformat(payload["generated_at"])


def test_payload_hash_ignores_generated_at_and_tracks_changes(tmp_path):
    paths, store, database = make_env(tmp_path, {"class_name": "高二（3）班"})
    create_assignment(database, title="作业一")
    first, _ = build_snapshot(database, paths, store.snapshot(), now=SNAPSHOT_NOW)
    later, _ = build_snapshot(
        database, paths, store.snapshot(), now=datetime(2026, 12, 27, 13, 0, 0)
    )
    assert first["generated_at"] != later["generated_at"]
    assert payload_hash(first) == payload_hash(later)

    create_assignment(database, title="作业二")
    changed, _ = build_snapshot(database, paths, store.snapshot(), now=SNAPSHOT_NOW)
    assert payload_hash(changed) != payload_hash(first)


def test_image_cap_fallback_for_corrupt_or_missing_thumbnails(tmp_path, monkeypatch):
    paths, store, database = make_env(tmp_path)
    save_png(paths.uploads / "a.png", (10, 20, 30), (48, 48))
    save_png(paths.uploads / "b.png", (40, 50, 60), (48, 48))
    save_png(paths.uploads / "c.png", (70, 80, 90), (48, 48))
    (paths.uploads / "corrupt.png").write_bytes(b"this is not an image")

    assignment = create_assignment(database, title="多图作业")
    add_image_attachment(
        database, assignment["id"], stored_name="a.png", original_name="正常图.png"
    )
    # Thumbnail is missing; the original must be used as fallback.
    add_image_attachment(
        database,
        assignment["id"],
        stored_name="b.png",
        original_name="缺缩略图.png",
        thumb_name="does-not-exist.jpg",
    )
    add_image_attachment(
        database,
        assignment["id"],
        stored_name="corrupt.png",
        original_name="损坏图.png",
    )
    add_image_attachment(
        database, assignment["id"], stored_name="c.png", original_name="超出上限图.png"
    )

    monkeypatch.setattr(parent_sync, "MAX_IMAGES", 2)
    payload, summary = build_snapshot(database, paths, store.snapshot(), now=SNAPSHOT_NOW)
    attachments = payload["assignments"][0]["attachments"]
    assert [item["name"] for item in attachments] == [
        "正常图.png",
        "缺缩略图.png",
        "损坏图.png",
        "超出上限图.png",
    ]
    assert [item["is_image"] for item in attachments] == [True, True, False, False]
    assert summary["images"] == 2
    assert len(payload["images"]) == 2
    for entry in payload["images"].values():
        assert entry["content_type"] == "image/jpeg"
        assert base64.b64decode(entry["data"])[:3] == b"\xff\xd8\xff"

    # Raising the cap allows the fourth (valid) image through; corrupt stays out.
    monkeypatch.setattr(parent_sync, "MAX_IMAGES", 10)
    payload, summary = build_snapshot(database, paths, store.snapshot(), now=SNAPSHOT_NOW)
    attachments = payload["assignments"][0]["attachments"]
    assert [item["is_image"] for item in attachments] == [True, True, False, True]
    assert summary["images"] == 3


def test_body_limit_trims_trailing_images_to_stay_under_server_cap(tmp_path, monkeypatch):
    paths, store, database = make_env(tmp_path)
    assignment = create_assignment(database, title="多图作业")
    for index, color in enumerate([(10, 20, 30), (40, 50, 60), (70, 80, 90)], start=1):
        name = f"pic{index}.png"
        save_png(paths.uploads / name, color, (48, 48))
        add_image_attachment(
            database, assignment["id"], stored_name=name, original_name=f"图{index}.png"
        )

    full_payload, full_summary = build_snapshot(
        database, paths, store.snapshot(), now=SNAPSHOT_NOW
    )
    assert full_summary["images"] == 3
    full_size = len(
        json.dumps(full_payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    )
    base_size = full_size - sum(
        len(entry["data"]) for entry in full_payload["images"].values()
    )

    # One byte below the full size -> only the last image is dropped.
    monkeypatch.setattr(parent_sync, "MAX_BODY_BYTES", full_size - 1)
    payload, summary = build_snapshot(database, paths, store.snapshot(), now=SNAPSHOT_NOW)
    assert summary["images"] == 2
    assert [item["is_image"] for item in payload["assignments"][0]["attachments"]] == [
        True,
        True,
        False,
    ]
    trimmed_size = len(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    )
    assert trimmed_size <= full_size - 1

    # Below the metadata size no image fits; attachments keep their names.
    monkeypatch.setattr(parent_sync, "MAX_BODY_BYTES", base_size - 1)
    payload, summary = build_snapshot(database, paths, store.snapshot(), now=SNAPSHOT_NOW)
    assert summary["images"] == 0
    assert payload["images"] == {}
    assert [item["name"] for item in payload["assignments"][0]["attachments"]] == [
        "图1.png",
        "图2.png",
        "图3.png",
    ]
    assert all(item["is_image"] is False for item in payload["assignments"][0]["attachments"])


def test_assignment_count_capped_for_server_limit(tmp_path, monkeypatch):
    paths, store, database = make_env(tmp_path)
    for index in range(1, 4):
        create_assignment(database, title=f"作业{index}")
    monkeypatch.setattr(parent_sync, "MAX_ASSIGNMENTS", 2)
    payload, summary = build_snapshot(database, paths, store.snapshot(), now=SNAPSHOT_NOW)
    assert [item["title"] for item in payload["assignments"]] == ["作业3", "作业2"]
    assert summary["assignments"] == 2


# ---------------------------------------------------------------------------
# Diagnostic scrubbing
# ---------------------------------------------------------------------------
def test_scrub_removes_tokens_headers_and_bounds_length():
    token = FAKE_TOKEN
    assert parent_sync._scrub(None, token) == ""
    assert parent_sync._scrub("", token) == ""

    message = parent_sync._scrub(
        f"bad token {token} Authorization: Bearer {token} Bearer other-secret",
        token,
    )
    assert token not in message
    assert "other-secret" not in message
    assert "Bearer" not in message
    assert "Authorization" not in message
    assert "***" in message

    # Header-only / Bearer-only redaction works even without a known token.
    header_only = parent_sync._scrub("Authorization: Bearer some-secret-123", "")
    assert "some-secret-123" not in header_only
    assert "Bearer" not in header_only
    assert "***" in header_only
    assert "Bearer" not in parent_sync._scrub("Bearer some-secret-123", "")

    # URL-encoded / JSON-escaped token variants are scrubbed as well.
    tricky = "fake token/with+special=chars"
    encoded = quote(tricky, safe="")
    assert tricky not in parent_sync._scrub(f"q={encoded}", tricky)
    assert encoded not in parent_sync._scrub(f"q={encoded}", tricky)
    assert tricky not in parent_sync._scrub(
        f"json={json.dumps({'token': tricky})}", tricky
    )

    long_message = parent_sync._scrub("x" * 1500, token)
    assert len(long_message) <= parent_sync.MESSAGE_MAX_LENGTH
    assert long_message.endswith("…")
    assert "\n" not in parent_sync._scrub("line1\nline2\tline3", token)
    assert "line1 line2 line3" == parent_sync._scrub("line1\nline2\tline3", token)


# ---------------------------------------------------------------------------
# push_snapshot
# ---------------------------------------------------------------------------
def test_push_snapshot_sends_required_headers_and_parses_response(push_server):
    response_body = {
        "ok": True,
        "class_name": "高二（3）班",
        "assignments": 1,
        "images": 0,
        "synced_at": "2026-12-27T04:00:00.000Z",
    }
    push_server.respond(status=200, body=response_body)
    payload = {
        "schema": 1,
        "class_name": "高二（3）班",
        "generated_at": "2026-12-27T12:00:00+08:00",
        "assignments": [],
        "images": {},
    }

    result = push_snapshot(push_server.url + "/", FAKE_TOKEN, payload, timeout=5.0)

    assert result == response_body
    assert len(push_server.requests) == 1
    request = push_server.requests[0]
    assert request["path"] == "/api/push"
    headers = request["headers"]
    assert headers["authorization"] == f"Bearer {FAKE_TOKEN}"
    assert headers["content-type"] == "application/json"
    assert headers["accept"] == "application/json"
    # Cloudflare rejects Python-urllib's default UA (403 / error 1010), so the
    # custom User-Agent header is mandatory and must be asserted here.
    assert headers["user-agent"] == "ClassHomeworkBoard-ParentSync/1.0"
    assert headers["user-agent"] == parent_sync.USER_AGENT
    assert "Python-urllib" not in headers["user-agent"]
    assert json.loads(request["body"].decode("utf-8")) == payload


def test_push_snapshot_http_errors_are_scrubbed_and_truncated(push_server):
    payload = {"schema": 1, "class_name": "班级", "assignments": [], "images": {}}

    push_server.respond(
        status=401,
        body={"error": "unauthorized", "message": "推送令牌无效。"},
    )
    with pytest.raises(ParentSyncError) as excinfo:
        push_snapshot(push_server.url, FAKE_TOKEN, payload)
    message = str(excinfo.value)
    assert "401" in message
    assert "推送令牌无效" in message
    assert FAKE_TOKEN not in message

    # Server echoes the token and authorization header back: scrub everything.
    push_server.respond(
        status=500,
        body={
            "message": (
                f"boom token={FAKE_TOKEN} header Authorization: Bearer {FAKE_TOKEN} "
                "Bearer other-secret"
            )
        },
    )
    with pytest.raises(ParentSyncError) as excinfo:
        push_snapshot(push_server.url, FAKE_TOKEN, payload)
    message = str(excinfo.value)
    assert "500" in message
    assert "***" in message
    assert FAKE_TOKEN not in message
    assert "other-secret" not in message
    assert "Bearer" not in message
    assert "Authorization" not in message
    assert len(message) <= parent_sync.MESSAGE_MAX_LENGTH

    # Non-JSON error page with a huge body: truncated, token-free.
    push_server.respond(
        status=502,
        body=(f"<html>{FAKE_TOKEN} " + "x" * 5000 + "</html>").encode("utf-8"),
        content_type="text/html; charset=utf-8",
    )
    with pytest.raises(ParentSyncError) as excinfo:
        push_snapshot(push_server.url, FAKE_TOKEN, payload)
    message = str(excinfo.value)
    assert "502" in message
    assert "***" in message
    assert FAKE_TOKEN not in message
    assert len(message) <= parent_sync.MESSAGE_MAX_LENGTH


def test_push_snapshot_exposes_http_error_metadata_for_incremental_fallback(push_server):
    payload = {
        "schema": 1,
        "mode": "incremental",
        "base_revision": 1,
        "class_name": "班级",
        "generated_at": "2026-12-27T12:00:00+08:00",
        "upserts": [],
        "deletes": [],
        "order": [],
        "images": {},
    }

    # 409 revision_conflict carries the server's latest revision.
    push_server.respond(
        status=409,
        body={
            "error": "revision_conflict",
            "message": "快照版本冲突，请基于最新版本重试。",
            "revision": 7,
        },
    )
    with pytest.raises(ParentSyncError) as excinfo:
        push_snapshot(push_server.url, FAKE_TOKEN, payload)
    error = excinfo.value
    assert error.status == 409
    assert error.code == "revision_conflict"
    assert error.revision == 7
    assert "409" in str(error) and "版本冲突" in str(error)
    assert FAKE_TOKEN not in str(error)
    assert error.detail == "快照版本冲突，请基于最新版本重试。"

    # 409 snapshot_missing has no revision.
    push_server.respond(
        status=409,
        body={"error": "snapshot_missing", "message": "云端还没有可用快照。"},
    )
    with pytest.raises(ParentSyncError) as excinfo:
        push_snapshot(push_server.url, FAKE_TOKEN, payload)
    error = excinfo.value
    assert error.status == 409
    assert error.code == "snapshot_missing"
    assert error.revision is None

    # Old-server style errors (plain 400/404/405) still expose the status.
    for status in (400, 404, 405):
        push_server.respond(
            status=status,
            body={"error": "invalid_payload", "message": "快照缺少 assignments 数组。"},
        )
        with pytest.raises(ParentSyncError) as excinfo:
            push_snapshot(push_server.url, FAKE_TOKEN, payload)
        error = excinfo.value
        assert error.status == status
        assert error.code == "invalid_payload"
        assert error.revision is None
        assert FAKE_TOKEN not in str(error)

    # A non-JSON error page still records the HTTP status but no code/revision.
    push_server.respond(status=405, body="Method Not Allowed", content_type="text/plain")
    with pytest.raises(ParentSyncError) as excinfo:
        push_snapshot(push_server.url, FAKE_TOKEN, payload)
    error = excinfo.value
    assert error.status == 405
    assert error.code == ""
    assert error.revision is None


def test_normalize_last_accepts_legacy_and_new_records():
    # v1.3.x persisted records had no mode/bytes.
    legacy_success = parent_sync._normalize_last(
        {
            "at": "2026-01-01T00:00:00+08:00",
            "ok": True,
            "message": "已同步到三方共阅：作业 1 项，图片 0 张",
            "assignments": 1,
            "images": 0,
            "skipped": False,
        }
    )
    assert legacy_success["mode"] == "full"
    assert legacy_success["bytes"] == 0
    assert legacy_success["skipped"] is False
    assert legacy_success["ok"] is True

    legacy_skip = parent_sync._normalize_last(
        {
            "at": "2026-01-01T00:00:00+08:00",
            "ok": True,
            "message": "内容未变化，已跳过推送。",
            "assignments": 1,
            "images": 0,
            "skipped": True,
        }
    )
    assert legacy_skip["mode"] == "skipped"
    assert legacy_skip["bytes"] == 0

    legacy_failure = parent_sync._normalize_last(
        {
            "at": "2026-01-01T00:00:00+08:00",
            "ok": False,
            "message": "推送失败：HTTP 401。",
            "skipped": False,
        }
    )
    assert legacy_failure["mode"] == ""
    assert legacy_failure["bytes"] == 0
    assert legacy_failure["assignments"] == 0

    # New records keep their mode/bytes; bad values are sanitised.
    current = parent_sync._normalize_last(
        {
            "at": "2026-01-01T00:00:00+08:00",
            "ok": True,
            "message": "已增量同步到三方共阅：更新 1 项，删除 0 项（约 1.2 KB）",
            "assignments": 2,
            "images": 1,
            "skipped": False,
            "mode": "incremental",
            "bytes": 1234,
        }
    )
    assert current["mode"] == "incremental"
    assert current["bytes"] == 1234
    assert set(current) == {
        "at",
        "ok",
        "message",
        "assignments",
        "images",
        "skipped",
        "mode",
        "bytes",
    }

    for raw_bytes in (-5, "oops", True, None):
        sanitized = parent_sync._normalize_last(
            {"ok": True, "mode": "full", "bytes": raw_bytes}
        )
        assert sanitized["bytes"] == 0, raw_bytes
    weird_mode = parent_sync._normalize_last({"ok": True, "mode": "weird"})
    assert weird_mode["mode"] == "full"
    assert parent_sync._normalize_last(None) == {}
    assert parent_sync._normalize_last({"ok": True, "mode": "skipped"})["mode"] == "skipped"


def test_push_snapshot_invalid_json_response_raises_safe_error(push_server):
    push_server.respond(status=200, body="<html>not json</html>", content_type="text/html")
    with pytest.raises(ParentSyncError) as excinfo:
        push_snapshot(push_server.url, FAKE_TOKEN, {"schema": 1})
    message = str(excinfo.value)
    assert "JSON" in message
    assert FAKE_TOKEN not in message


def test_push_snapshot_network_timeout_and_bad_inputs(push_server):
    payload = {"schema": 1, "class_name": "班级", "assignments": [], "images": {}}

    # Connection refused on an unused local port.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        unused_port = probe.getsockname()[1]
    with pytest.raises(ParentSyncError) as excinfo:
        push_snapshot(f"http://127.0.0.1:{unused_port}", FAKE_TOKEN, payload, timeout=1.0)
    message = str(excinfo.value)
    assert "推送失败" in message
    assert "无法连接" in message or "超时" in message
    assert FAKE_TOKEN not in message

    # Slow server -> timeout error, scrubbed.
    push_server.respond(status=200, body={"ok": True}, delay=0.5)
    with pytest.raises(ParentSyncError) as excinfo:
        push_snapshot(push_server.url, FAKE_TOKEN, payload, timeout=0.1)
    message = str(excinfo.value)
    assert "超时" in message
    assert FAKE_TOKEN not in message

    # Bad inputs never reach the network.
    before = len(push_server.requests)
    with pytest.raises(ParentSyncError) as excinfo:
        push_snapshot("", FAKE_TOKEN, payload)
    assert "地址" in str(excinfo.value)
    with pytest.raises(ParentSyncError) as excinfo:
        push_snapshot(push_server.url, "", payload)
    assert "令牌" in str(excinfo.value)
    with pytest.raises(ParentSyncError):
        push_snapshot("ftp://parent.example.test", FAKE_TOKEN, payload)
    invalid_payload = ["not", "a", "mapping"]
    with pytest.raises(ParentSyncError) as excinfo:
        push_snapshot(push_server.url, FAKE_TOKEN, invalid_payload)  # type: ignore[arg-type]
    assert "快照" in str(excinfo.value)
    assert len(push_server.requests) == before


# ---------------------------------------------------------------------------
# ParentSyncService: manual sync, skip/force, config changes, failure/retry
# ---------------------------------------------------------------------------
def test_sync_now_success_persists_last_and_never_exposes_token(
    tmp_path, tracked_services
):
    paths, store, database = make_env(tmp_path, PARENT_SETTINGS)
    create_assignment(database)
    calls, push = make_push_recorder()
    logger = RecordingLogger()
    clock = FakeClock()
    service = tracked_services(
        ParentSyncService(
            paths,
            store,
            database,
            interval=60.0,
            debounce=0.01,
            max_age=3600.0,
            push_func=push,
            logger=logger,
            clock=clock,
        )
    )
    assert service.status() == {
        "enabled": True,
        "url": PARENT_URL,
        "token_configured": True,
        "in_progress": False,
        "parent_sync_hourly_full": True,
        "last": {},
    }

    status = service.sync_now(force=True)

    assert len(calls) == 1
    call = calls[0]
    assert call["url"] == PARENT_URL
    assert call["token"] == FAKE_TOKEN  # fictional test token, in-memory only
    assert call["timeout"] == 45.0
    payload = call["payload"]
    assert payload["schema"] == 1
    assert payload["class_name"] == "高二（3）班"
    assert payload["generated_at"] == datetime.fromtimestamp(
        clock.value
    ).astimezone().isoformat(timespec="seconds")
    assert [item["title"] for item in payload["assignments"]] == ["数学练习"]

    assert set(status) == {
        "enabled",
        "url",
        "token_configured",
        "in_progress",
        "parent_sync_hourly_full",
        "last",
    }
    assert status["enabled"] is True
    assert status["url"] == PARENT_URL
    assert status["token_configured"] is True
    assert status["in_progress"] is False
    last = status["last"]
    assert set(last) == {
        "at",
        "ok",
        "message",
        "assignments",
        "images",
        "skipped",
        "mode",
        "bytes",
    }
    assert last["ok"] is True
    assert last["skipped"] is False
    assert last["mode"] == "full"
    assert last["bytes"] > 0
    assert last["assignments"] == 1
    assert last["images"] == 0
    assert last["at"] == datetime.fromtimestamp(clock.value).astimezone().isoformat(
        timespec="seconds"
    )
    assert "已全量同步到三方共阅" in last["message"]
    persisted = store.snapshot()["parent_sync_last"]
    assert persisted == last

    exposed = json.dumps(status, ensure_ascii=False) + json.dumps(
        persisted, ensure_ascii=False
    )
    for forbidden in (FAKE_TOKEN, "Authorization", "Bearer"):
        assert forbidden not in exposed
        assert forbidden not in logger.text
    assert "已全量同步到三方共阅" in logger.text
    assert FAKE_TOKEN not in json.dumps(calls[0]["payload"], ensure_ascii=False)


def test_sync_now_skips_unchanged_content_without_rewriting_settings(
    tmp_path, tracked_services
):
    paths, store, database = make_env(tmp_path, PARENT_SETTINGS)
    create_assignment(database)
    calls, push = make_push_recorder()
    clock = FakeClock()
    service = tracked_services(
        ParentSyncService(
            paths,
            store,
            database,
            interval=60.0,
            debounce=0.01,
            max_age=3600.0,
            push_func=push,
            logger=RecordingLogger(),
            clock=clock,
        )
    )

    # Even force=False pushes on the very first sync (no prior snapshot).
    first = service.sync_now(force=False)
    assert len(calls) == 1
    assert first["last"]["ok"] is True and first["last"]["skipped"] is False
    first_at = first["last"]["at"]
    persisted_first = copy.deepcopy(store.snapshot()["parent_sync_last"])
    assert persisted_first["message"] == first["last"]["message"]

    # Same content within the full-refresh interval -> skip; in-memory status
    # updates, persisted last success is left untouched so settings are not
    # written every minute.
    clock.advance(60)
    second = service.sync_now(force=False)
    assert len(calls) == 1
    assert second["last"]["ok"] is True
    assert second["last"]["skipped"] is True
    assert "跳过" in second["last"]["message"]
    assert second["last"]["at"] != first_at
    assert store.snapshot()["parent_sync_last"] == persisted_first
    assert store.snapshot()["parent_sync_last"]["at"] == first_at

    # Full-refresh boundary: after 3600 s the hourly full push is due even
    # though the content is unchanged (``max_age`` is an alias for the interval).
    clock.value = clock.start + 3600.0
    third = service.sync_now(force=False)
    assert len(calls) == 2
    assert third["last"]["skipped"] is False
    assert third["last"]["ok"] is True

    # Explicit force ignores the unchanged hash.
    clock.advance(5)
    fourth = service.sync_now(force=True)
    assert len(calls) == 3
    assert fourth["last"]["skipped"] is False
    assert store.snapshot()["parent_sync_last"]["at"] == fourth["last"]["at"]

    # Fresh success -> skip resumes.
    clock.advance(5)
    fifth = service.sync_now(force=False)
    assert len(calls) == 3
    assert fifth["last"]["skipped"] is True
    persisted = store.snapshot()["parent_sync_last"]
    assert persisted["skipped"] is False
    assert persisted["at"] == fourth["last"]["at"]
    assert FAKE_TOKEN not in json.dumps(persisted, ensure_ascii=False)


def test_content_and_config_changes_repush_without_force(tmp_path, tracked_services):
    paths, store, database = make_env(tmp_path, PARENT_SETTINGS)
    create_assignment(database, title="原始作业")
    calls, push = make_push_recorder()
    clock = FakeClock()
    service = tracked_services(
        ParentSyncService(
            paths,
            store,
            database,
            interval=60.0,
            debounce=0.01,
            max_age=3600.0,
            push_func=push,
            logger=RecordingLogger(),
            clock=clock,
        )
    )

    assert service.sync_now(force=True)["last"]["ok"] is True
    assert len(calls) == 1

    # Content change -> hash changes -> push without force.
    create_assignment(database, title="新增作业")
    status = service.sync_now(force=False)
    assert len(calls) == 2
    assert status["last"]["ok"] is True and status["last"]["assignments"] == 2
    assert {item["title"] for item in calls[-1]["payload"]["assignments"]} == {
        "原始作业",
        "新增作业",
    }

    # URL change -> target differs -> push even though content is unchanged.
    store.update({"parent_sync_url": "https://other-parent.example.test/"})
    status = service.sync_now(force=False)
    assert len(calls) == 3
    assert status["last"]["ok"] is True
    assert status["url"] == "https://other-parent.example.test"
    assert calls[-1]["url"] == "https://other-parent.example.test"

    # Token rotation -> push with the new token.
    store.update({"parent_sync_token": ROTATED_TOKEN})
    status = service.sync_now(force=False)
    assert len(calls) == 4
    assert calls[-1]["token"] == ROTATED_TOKEN
    assert status["token_configured"] is True
    assert ROTATED_TOKEN not in json.dumps(status, ensure_ascii=False)
    assert ROTATED_TOKEN not in json.dumps(
        store.snapshot()["parent_sync_last"], ensure_ascii=False
    )

    # Class name change -> hash changes -> push.
    store.update({"class_name": "高三（1）班"})
    status = service.sync_now(force=False)
    assert len(calls) == 5
    assert calls[-1]["payload"]["class_name"] == "高三（1）班"
    assert status["last"]["ok"] is True

    # Once fresh, unchanged content skips again.
    clock.advance(10)
    status = service.sync_now(force=False)
    assert len(calls) == 5
    assert status["last"]["skipped"] is True


def test_failure_is_persisted_scrubbed_and_retried(tmp_path, tracked_services):
    paths, store, database = make_env(tmp_path, PARENT_SETTINGS)
    create_assignment(database)
    errors = [
        ParentSyncError(
            f"推送失败：HTTP 401：令牌 {FAKE_TOKEN} 无效"
            f"（Authorization: Bearer {FAKE_TOKEN}）"
        ),
        RuntimeError(f"连接异常 token={FAKE_TOKEN} Bearer {FAKE_TOKEN}"),
    ]
    calls, push = make_push_recorder(errors=errors)
    logger = RecordingLogger()
    clock = FakeClock()
    service = tracked_services(
        ParentSyncService(
            paths,
            store,
            database,
            interval=60.0,
            debounce=0.01,
            max_age=3600.0,
            push_func=push,
            logger=logger,
            clock=clock,
        )
    )

    first = service.sync_now(force=True)
    assert len(calls) == 1
    last = first["last"]
    assert last["ok"] is False
    assert last["skipped"] is False
    assert last["assignments"] == 1
    assert last["images"] == 0
    assert "401" in last["message"]
    assert "***" in last["message"]
    persisted = store.snapshot()["parent_sync_last"]
    assert persisted == last
    for forbidden in (FAKE_TOKEN, "Bearer", "Authorization"):
        assert forbidden not in last["message"]
        assert forbidden not in json.dumps(persisted, ensure_ascii=False)
        assert forbidden not in logger.text

    # Same content and a fresh clock must still retry after a failure.
    second = service.sync_now(force=False)
    assert len(calls) == 2
    assert second["last"]["ok"] is False
    assert "***" in second["last"]["message"]
    assert FAKE_TOKEN not in second["last"]["message"]
    assert FAKE_TOKEN not in logger.text
    assert store.snapshot()["parent_sync_last"]["ok"] is False

    # Third attempt succeeds; retry flag clears and later unchanged syncs skip.
    third = service.sync_now(force=False)
    assert len(calls) == 3
    assert third["last"]["ok"] is True
    assert third["last"]["skipped"] is False
    assert store.snapshot()["parent_sync_last"]["ok"] is True
    assert "已全量同步到三方共阅" in logger.text
    assert FAKE_TOKEN not in logger.text

    clock.advance(10)
    fourth = service.sync_now(force=False)
    assert len(calls) == 3
    assert fourth["last"]["skipped"] is True


def test_build_failure_is_recorded_without_push(tmp_path, tracked_services, monkeypatch):
    paths, store, database = make_env(tmp_path, PARENT_SETTINGS)
    calls, push = make_push_recorder()
    logger = RecordingLogger()
    service = tracked_services(
        ParentSyncService(
            paths,
            store,
            database,
            interval=60.0,
            debounce=0.01,
            push_func=push,
            logger=logger,
            clock=FakeClock(),
        )
    )

    def broken_build(*args, **kwargs):
        raise RuntimeError(f"database broken token={FAKE_TOKEN}")

    monkeypatch.setattr(parent_sync, "build_snapshot", broken_build)

    status = service.sync_now(force=True)
    assert calls == []
    assert status["last"]["ok"] is False
    assert "生成快照失败" in status["last"]["message"]
    assert FAKE_TOKEN not in status["last"]["message"]
    assert "***" in status["last"]["message"]
    assert FAKE_TOKEN not in logger.text
    assert store.snapshot()["parent_sync_last"]["ok"] is False


def test_missing_token_disabled_and_stale_last_are_safe(tmp_path, tracked_services):
    # Disabled service: notify never starts a thread and never writes state.
    paths, store, database = make_env(
        tmp_path / "disabled",
        {
            "parent_sync_enabled": False,
            "parent_sync_url": "",
            "parent_sync_token": FAKE_TOKEN,
        },
    )
    calls, push = make_push_recorder()
    service = tracked_services(
        ParentSyncService(
            paths,
            store,
            database,
            interval=0.05,
            debounce=0.01,
            push_func=push,
            logger=RecordingLogger(),
        )
    )
    status = service.status()
    assert status == {
        "enabled": False,
        "url": DEFAULT_PARENT_URL,
        "token_configured": True,
        "in_progress": False,
        "parent_sync_hourly_full": True,
        "last": {},
    }
    assert service.notify(force=True) is False
    time.sleep(0.15)
    assert service._thread is None
    assert calls == []
    assert store.snapshot()["parent_sync_last"] == {}

    disabled_status = service.sync_now(force=True)
    assert calls == []
    assert disabled_status["last"] == {}
    assert store.snapshot()["parent_sync_last"] == {}

    # Enabled but without a token: failure is persisted, no network, no token.
    paths2, store2, database2 = make_env(
        tmp_path / "no-token",
        {
            "class_name": "高二（3）班",
            "parent_sync_enabled": True,
            "parent_sync_url": PARENT_URL,
            "parent_sync_token": "",
        },
    )
    create_assignment(database2)
    calls2, push2 = make_push_recorder()
    logger2 = RecordingLogger()
    service2 = tracked_services(
        ParentSyncService(
            paths2,
            store2,
            database2,
            interval=60.0,
            debounce=0.01,
            push_func=push2,
            logger=logger2,
            clock=FakeClock(),
        )
    )
    status2 = service2.sync_now(force=True)
    assert calls2 == []
    assert status2["token_configured"] is False
    assert status2["last"]["ok"] is False
    assert "令牌" in status2["last"]["message"]
    assert store2.snapshot()["parent_sync_last"] == status2["last"]
    assert FAKE_TOKEN not in json.dumps(status2, ensure_ascii=False)
    assert FAKE_TOKEN not in logger2.text

    # A legacy/hand-edited parent_sync_last containing a token is scrubbed
    # before status() returns it.
    paths3, store3, database3 = make_env(tmp_path / "stale", PARENT_SETTINGS)
    store3.update(
        {
            "parent_sync_last": {
                "at": "2026-01-01T00:00:00+08:00",
                "ok": True,
                "message": f"旧消息 {FAKE_TOKEN} Authorization: Bearer {FAKE_TOKEN}",
                "assignments": 2,
                "images": 1,
                "skipped": False,
            }
        }
    )
    service3 = tracked_services(
        ParentSyncService(
            paths3,
            store3,
            database3,
            interval=60.0,
            debounce=0.01,
            push_func=push2,
            logger=RecordingLogger(),
        )
    )
    status3 = service3.status()
    assert status3["last"]["ok"] is True
    assert status3["last"]["assignments"] == 2
    assert FAKE_TOKEN not in json.dumps(status3, ensure_ascii=False)
    assert "Bearer" not in status3["last"]["message"]
    assert "Authorization" not in status3["last"]["message"]
    assert "***" in status3["last"]["message"]
    assert service3._thread is None


def test_service_default_push_func_posts_to_local_server(
    tmp_path, push_server, tracked_services
):
    push_server.respond(
        status=200,
        body={
            "ok": True,
            "class_name": "高二（3）班",
            "assignments": 1,
            "images": 0,
            "generated_at": "2026-12-27T04:00:00.000Z",
            "synced_at": "2026-12-27T04:00:01.000Z",
        },
    )
    settings = {**PARENT_SETTINGS, "parent_sync_url": push_server.url}
    paths, store, database = make_env(tmp_path, settings)
    create_assignment(database)
    logger = RecordingLogger()
    service = tracked_services(
        ParentSyncService(
            paths,
            store,
            database,
            interval=60.0,
            debounce=0.01,
            logger=logger,
        )
    )

    status = service.sync_now(force=True)

    assert status["last"]["ok"] is True
    assert status["last"]["skipped"] is False
    assert len(push_server.requests) == 1
    request = push_server.requests[0]
    assert request["path"] == "/api/push"
    headers = request["headers"]
    assert headers["authorization"] == f"Bearer {FAKE_TOKEN}"
    assert headers["content-type"] == "application/json"
    assert headers["user-agent"] == "ClassHomeworkBoard-ParentSync/1.0"
    assert "Python-urllib" not in headers["user-agent"]
    body = json.loads(request["body"].decode("utf-8"))
    assert body["schema"] == 1
    assert len(body["assignments"]) == 1
    persisted = store.snapshot()["parent_sync_last"]
    assert persisted["ok"] is True
    for forbidden in (FAKE_TOKEN, "Authorization", "Bearer"):
        assert forbidden not in json.dumps(status, ensure_ascii=False)
        assert forbidden not in logger.text
        assert forbidden not in json.dumps(persisted, ensure_ascii=False)


def test_three_argument_push_func_is_supported(tmp_path, tracked_services):
    paths, store, database = make_env(tmp_path, PARENT_SETTINGS)
    create_assignment(database)
    calls: list[tuple[str, str, dict[str, Any]]] = []

    def three_arg_push(url: str, token: str, payload: dict[str, Any]) -> dict[str, Any]:
        calls.append((url, token, payload))
        return {"ok": True}

    service = tracked_services(
        ParentSyncService(
            paths,
            store,
            database,
            interval=60.0,
            debounce=0.01,
            push_func=three_arg_push,
            logger=RecordingLogger(),
            clock=FakeClock(),
        )
    )
    status = service.sync_now(force=True)
    assert len(calls) == 1
    assert calls[0][0] == PARENT_URL
    assert calls[0][1] == FAKE_TOKEN
    assert status["last"]["ok"] is True


def test_concurrent_sync_now_calls_are_serialized(tmp_path, tracked_services):
    paths, store, database = make_env(tmp_path, PARENT_SETTINGS)
    create_assignment(database)
    lock = threading.Lock()
    state = {"active": 0, "max_active": 0, "calls": 0}

    def push(url, token, payload, timeout=45.0):
        with lock:
            state["active"] += 1
            state["max_active"] = max(state["max_active"], state["active"])
            state["calls"] += 1
        time.sleep(0.05)
        with lock:
            state["active"] -= 1
        return {"ok": True}

    service = tracked_services(
        ParentSyncService(
            paths,
            store,
            database,
            interval=60.0,
            debounce=0.01,
            push_func=push,
            logger=RecordingLogger(),
            clock=FakeClock(),
        )
    )
    results: list[dict[str, Any]] = []
    results_lock = threading.Lock()

    def worker() -> None:
        result = service.sync_now(force=True)
        with results_lock:
            results.append(result)

    threads = [threading.Thread(target=worker) for _ in range(3)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5.0)
        assert not thread.is_alive()
    assert state["calls"] == 3
    assert state["max_active"] == 1
    assert len(results) == 3
    assert all(item["last"]["ok"] is True for item in results)
    assert service.status()["in_progress"] is False


# ---------------------------------------------------------------------------
# ParentSyncService: background thread lifecycle and notifications
# ---------------------------------------------------------------------------
def test_start_runs_initial_sync_and_is_idempotent(tmp_path, tracked_services):
    paths, store, database = make_env(tmp_path, PARENT_SETTINGS)
    create_assignment(database)
    done = threading.Event()
    calls, push = make_push_recorder(on_call=lambda call: done.set())
    service = tracked_services(
        ParentSyncService(
            paths,
            store,
            database,
            interval=60.0,
            debounce=0.01,
            push_func=push,
            logger=RecordingLogger(),
        )
    )

    service.start()
    assert done.wait(3.0), "initial sync after start() did not run"
    service.start()  # idempotent: no second thread / no duplicate initial push
    wait_until(lambda: service.status()["last"].get("ok") is True)
    thread = service._thread
    assert thread is not None
    assert thread.name == "parent-sync"
    assert thread.daemon is True
    time.sleep(0.2)
    assert len(calls) == 1
    assert calls[0]["thread"] == "parent-sync"

    service.stop()
    assert not thread.is_alive()
    service.stop()  # idempotent
    assert service._thread is None


def test_notify_starts_thread_and_never_blocks_caller(tmp_path, tracked_services):
    paths, store, database = make_env(tmp_path, PARENT_SETTINGS)
    create_assignment(database)
    started = threading.Event()
    release = threading.Event()
    calls: list[dict[str, Any]] = []

    def push(url, token, payload, timeout=45.0):
        calls.append({"thread": threading.current_thread().name})
        started.set()
        assert release.wait(5.0), "test never released the fake push"
        return {"ok": True}

    service = tracked_services(
        ParentSyncService(
            paths,
            store,
            database,
            interval=60.0,
            debounce=0.01,
            push_func=push,
            logger=RecordingLogger(),
        )
    )
    assert service._thread is None

    begun = time.monotonic()
    signalled = service.notify(force=True)
    elapsed = time.monotonic() - begun
    assert signalled is True
    # notify() must return immediately; the fake push blocks until we release it.
    assert elapsed < 0.5, f"notify() blocked for {elapsed:.2f}s"
    assert service._thread is not None
    assert service._thread.name == "parent-sync"
    assert started.wait(3.0), "notify() did not start the background sync"
    assert service.status()["in_progress"] is True

    release.set()
    wait_until(lambda: service.status()["last"].get("ok") is True)
    assert calls == [{"thread": "parent-sync"}]
    service.stop()


def test_notify_debounces_and_coalesces_bursts(tmp_path, tracked_services):
    paths, store, database = make_env(tmp_path, PARENT_SETTINGS)
    create_assignment(database)
    calls, push = make_push_recorder()
    service = tracked_services(
        ParentSyncService(
            paths,
            store,
            database,
            interval=60.0,
            debounce=0.15,
            push_func=push,
            logger=RecordingLogger(),
        )
    )
    service.start()
    wait_until(lambda: len(calls) == 1, message="initial sync did not happen")
    assert calls[0]["thread"] == "parent-sync"
    time.sleep(0.05)  # let the loop settle into its wait

    notified_at = time.monotonic()
    for _ in range(3):
        service.notify(force=True)

    wait_until(lambda: len(calls) == 2, timeout=3.0, message="debounced push missing")
    second = calls[1]
    assert second["monotonic"] - notified_at >= 0.10  # debounce (~0.15 s) applied
    assert second["thread"] == "parent-sync"
    time.sleep(0.25)
    assert len(calls) == 2  # the burst coalesced into a single push
    service.stop()


def test_notify_during_inflight_sync_does_not_double_push(tmp_path, tracked_services):
    """start() + notify(force=True) (the settings-save path) pushes once."""

    paths, store, database = make_env(tmp_path, PARENT_SETTINGS)
    create_assignment(database)
    started = threading.Event()
    release = threading.Event()
    calls: list[str] = []

    def push(url, token, payload, timeout=45.0):
        calls.append(threading.current_thread().name)
        started.set()
        assert release.wait(5.0), "test never released the fake push"
        return {"ok": True}

    service = tracked_services(
        ParentSyncService(
            paths,
            store,
            database,
            interval=60.0,
            debounce=0.01,
            push_func=push,
            logger=RecordingLogger(),
        )
    )
    service.start()
    assert started.wait(3.0), "initial sync did not start"
    # Settings save calls start() and notify(force=True) back to back while the
    # initial forced sync may still be uploading.  The in-flight sync already
    # carries the new configuration, so the extra force must not cause a blind
    # duplicate upload; the follow-up pass re-checks and skips instead.
    service.notify(force=True)
    release.set()
    wait_until(lambda: service.status()["last"].get("ok") is True, timeout=3.0)
    wait_until(
        lambda: service.status()["last"].get("skipped") is True,
        timeout=2.0,
        message="follow-up pass after the in-flight sync did not run",
    )
    time.sleep(0.15)
    assert calls == ["parent-sync"]
    service.stop()


def test_force_notification_during_non_forced_sync_is_honoured(
    tmp_path, tracked_services
):
    """A force raised during a periodic (non-forced) push still re-pushes."""

    paths, store, database = make_env(tmp_path, PARENT_SETTINGS)
    create_assignment(database, title="原始作业")
    second_started = threading.Event()
    release_second = threading.Event()
    calls: list[dict[str, Any]] = []

    def push(url, token, payload, timeout=45.0):
        index = len(calls)
        calls.append({"thread": threading.current_thread().name, "payload": payload})
        if index == 1:
            second_started.set()
            assert release_second.wait(5.0), "test never released the periodic push"
        return {"ok": True}

    service = tracked_services(
        ParentSyncService(
            paths,
            store,
            database,
            interval=0.05,
            debounce=0.01,
            max_age=3600.0,
            push_func=push,
            logger=RecordingLogger(),
        )
    )
    service.start()
    wait_until(lambda: len(calls) == 1, message="initial push missing")
    wait_until(
        lambda: store.snapshot()["parent_sync_last"].get("ok") is True,
        message="initial sync did not persist",
    )
    time.sleep(0.05)  # let the loop settle into its periodic wait

    create_assignment(database, title="新增作业")
    assert second_started.wait(3.0), "periodic change-triggered push did not start"
    # The periodic push is non-forced; a force raised while it is uploading
    # must still force a follow-up push even though the content hash now
    # matches what that push just uploaded.
    service.notify(force=True)
    release_second.set()
    wait_until(
        lambda: len(calls) == 3,
        timeout=3.0,
        message="force raised during a non-forced sync was dropped",
    )
    assert all(call["thread"] == "parent-sync" for call in calls)
    assert {
        item["title"] for item in calls[2]["payload"]["assignments"]
    } == {"原始作业", "新增作业"}
    service.stop()


def test_background_loop_skips_unchanged_and_picks_up_edits_and_config(
    tmp_path, tracked_services
):
    paths, store, database = make_env(tmp_path, PARENT_SETTINGS)
    create_assignment(database, title="原始作业")
    calls, push = make_push_recorder()
    service = tracked_services(
        ParentSyncService(
            paths,
            store,
            database,
            interval=0.05,
            debounce=0.01,
            max_age=3600.0,
            push_func=push,
            logger=RecordingLogger(),
        )
    )
    service.start()
    wait_until(
        lambda: store.snapshot()["parent_sync_last"].get("ok") is True,
        message="initial background sync did not persist success",
    )
    assert len(calls) == 1
    first_persisted = copy.deepcopy(store.snapshot()["parent_sync_last"])

    # Periodic ticks with unchanged content skip without rewriting settings.
    wait_until(
        lambda: service.status()["last"].get("skipped") is True,
        timeout=2.0,
        message="unchanged background content was not skipped",
    )
    time.sleep(0.15)
    assert len(calls) == 1
    assert store.snapshot()["parent_sync_last"] == first_persisted

    # A DB change is picked up by the periodic loop without any notify().
    create_assignment(database, title="新增作业")
    wait_until(lambda: len(calls) == 2, timeout=3.0, message="content change not pushed")
    assert {item["title"] for item in calls[-1]["payload"]["assignments"]} == {
        "原始作业",
        "新增作业",
    }
    assert calls[-1]["thread"] == "parent-sync"

    # Changing the target URL forces a push even though content is unchanged.
    store.update({"parent_sync_url": "https://second-parent.example.test"})
    wait_until(lambda: len(calls) == 3, timeout=3.0, message="config change not pushed")
    assert calls[-1]["url"] == "https://second-parent.example.test"
    assert service.status()["url"] == "https://second-parent.example.test"
    service.stop()


def test_thread_survives_failures_and_retries_until_success(tmp_path, tracked_services):
    paths, store, database = make_env(tmp_path, PARENT_SETTINGS)
    create_assignment(database)
    calls, push = make_push_recorder(errors=[RuntimeError(f"boom token={FAKE_TOKEN}")])
    logger = RecordingLogger()
    service = tracked_services(
        ParentSyncService(
            paths,
            store,
            database,
            interval=0.25,
            debounce=0.01,
            max_age=3600.0,
            push_func=push,
            logger=logger,
        )
    )
    service.start()

    # First background attempt fails and is persisted with ok=False, scrubbed.
    wait_until(
        lambda: store.snapshot()["parent_sync_last"].get("ok") is False,
        timeout=2.0,
        message="failure was not persisted",
    )
    failed_last = store.snapshot()["parent_sync_last"]
    assert "***" in failed_last["message"]
    assert FAKE_TOKEN not in json.dumps(failed_last, ensure_ascii=False)
    assert FAKE_TOKEN not in logger.text
    assert "Authorization" not in logger.text and "Bearer" not in logger.text
    thread = service._thread
    assert thread is not None and thread.is_alive()

    # The loop keeps running and retries (failure sets a retry flag).
    wait_until(
        lambda: store.snapshot()["parent_sync_last"].get("ok") is True,
        timeout=3.0,
        message="retry after failure did not succeed",
    )
    assert service._thread is not None and service._thread.is_alive()
    assert len(calls) >= 2
    assert calls[1]["thread"] == "parent-sync"
    assert FAKE_TOKEN not in json.dumps(
        store.snapshot()["parent_sync_last"], ensure_ascii=False
    )
    assert FAKE_TOKEN not in logger.text

    service.stop()
    assert service._thread is None
    assert not thread.is_alive()


def test_start_when_disabled_waits_until_enabled(tmp_path, tracked_services):
    paths, store, database = make_env(
        tmp_path,
        {
            "class_name": "高二（3）班",
            "parent_sync_enabled": False,
            "parent_sync_url": PARENT_URL,
            "parent_sync_token": FAKE_TOKEN,
        },
    )
    create_assignment(database)
    calls, push = make_push_recorder()
    service = tracked_services(
        ParentSyncService(
            paths,
            store,
            database,
            interval=0.05,
            debounce=0.01,
            push_func=push,
            logger=RecordingLogger(),
        )
    )
    service.start()
    time.sleep(0.2)
    assert calls == []
    assert store.snapshot()["parent_sync_last"] == {}
    assert service.status()["last"] == {}

    # Enabling the feature notifies the running loop; config change forces a push.
    store.update({"parent_sync_enabled": True})
    assert service.notify(force=False) is True
    wait_until(lambda: len(calls) == 1, timeout=3.0, message="enabled sync did not push")
    assert calls[0]["thread"] == "parent-sync"
    wait_until(lambda: service.status()["last"].get("ok") is True)
    assert store.snapshot()["parent_sync_last"]["ok"] is True
    service.stop()
