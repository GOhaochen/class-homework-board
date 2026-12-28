# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 BD1BWG
"""Incremental sync, hourly full refresh and fallback tests (v1.4.0).

Covers the client half of the ``cloudflare-parent/functions/api/push.js``
revision protocol: canonical diffing, upsert/delete/order/image payloads,
409/old-server fallback to one full push, optional hourly full recalibration,
manual/startup/config full pushes, retry semantics and byte accounting.
"""

from __future__ import annotations

import copy
import json
import re
import time
from datetime import datetime

import pytest

from homework_board.db import Database
from homework_board.parent_sync import (
    DEFAULT_FULL_INTERVAL,
    ParentSyncError,
    ParentSyncService,
    _canonical_assignment,
    _format_approx_bytes,
    _incremental_payload,
    _json_bytes,
    _snapshot_changed,
    build_snapshot,
)
from test_parent_sync import (
    FAKE_TOKEN,
    PARENT_SETTINGS,
    ROTATED_TOKEN,
    FakeClock,
    RecordingLogger,
    _PushServer,
    add_image_attachment,
    create_assignment,
    make_env,
    save_noise_png,
    save_png,
)

FULL_MESSAGE_RE = re.compile(
    r"^已全量同步到三方共阅：作业 \d+ 项，图片 \d+ 张（约 \d+(?:\.\d+)? KB）$"
)
INCREMENTAL_MESSAGE_RE = re.compile(
    r"^已增量同步到三方共阅：更新 \d+ 项，删除 \d+ 项（约 \d+(?:\.\d+)? KB）$"
)
INCREMENTAL_KEYS = {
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
FULL_KEYS = {"schema", "class_name", "generated_at", "assignments", "images"}
LAST_KEYS = {
    "at",
    "ok",
    "message",
    "assignments",
    "images",
    "skipped",
    "mode",
    "bytes",
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def rewrite_assignment(database: Database, assignment_id: int, **changes):
    """Update an assignment through the regular API (bumps updated_at)."""

    current = database.get_assignment(assignment_id)
    assert current is not None
    fields = {
        key: current[key]
        for key in ("title", "content", "scope", "subject", "level", "due_date", "due_time")
    }
    fields.update(changes)
    return database.update_assignment(assignment_id, **fields)


def compact_size(payload) -> int:
    return len(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    )


class FakeCloudPush:
    """Stateful fake ``push_func`` speaking the full + incremental protocol."""

    def __init__(self, *, old_server: bool = False, start_revision: int = 0):
        self.calls: list[dict] = []
        self.revision = start_revision
        self.assignments: dict[str, dict] = {}
        self.images: dict[str, dict] = {}
        self.class_name = ""
        self.old_server = old_server
        self.snapshot_missing = False
        self.incremental_status: int | None = None
        self.errors: list = []
        self.responses: list = []

    @property
    def modes(self) -> list[str]:
        return [call["mode"] for call in self.calls]

    def __call__(self, url, token, payload, timeout=45.0):
        body = json.dumps(
            payload, ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")
        mode = payload.get("mode") or "full"
        self.calls.append(
            {
                "url": url,
                "token": token,
                "payload": copy.deepcopy(payload),
                "mode": mode,
                "bytes": len(body),
                "timeout": timeout,
            }
        )
        if self.errors:
            error = self.errors.pop(0)
            if callable(error):
                error = error(payload)
            raise error
        if self.responses:
            response = self.responses.pop(0)
            if callable(response):
                response = response(payload)
            return response
        if mode == "incremental":
            if self.old_server:
                raise ParentSyncError(
                    "推送失败：HTTP 400：快照缺少 assignments 数组。",
                    status=400,
                    code="invalid_payload",
                    detail="快照缺少 assignments 数组。",
                )
            if self.snapshot_missing:
                raise ParentSyncError(
                    "推送失败：HTTP 409：云端还没有可用快照，请先执行全量推送。",
                    status=409,
                    code="snapshot_missing",
                    detail="云端还没有可用快照，请先执行全量推送。",
                )
            if self.incremental_status is not None:
                status = int(self.incremental_status)
                raise ParentSyncError(
                    f"推送失败：HTTP {status}：增量接口不可用。",
                    status=status,
                    code="invalid_payload",
                    detail="增量接口不可用。",
                )
            if payload.get("base_revision") != self.revision:
                raise ParentSyncError(
                    "推送失败：HTTP 409：快照版本冲突，请基于最新版本重试。",
                    status=409,
                    code="revision_conflict",
                    detail="快照版本冲突，请基于最新版本重试。",
                    revision=self.revision,
                )
            deletes = {str(item) for item in payload.get("deletes") or []}
            upserts = {str(item["id"]): item for item in payload.get("upserts") or []}
            merged: dict[str, dict] = {}
            for assignment_id, item in self.assignments.items():
                if assignment_id in deletes:
                    continue
                merged[assignment_id] = upserts.get(assignment_id, item)
            for assignment_id, item in upserts.items():
                merged.setdefault(assignment_id, item)
            ordered: dict[str, dict] = {}
            for raw_id in payload.get("order") or []:
                assignment_id = str(raw_id)
                if assignment_id in merged and assignment_id not in ordered:
                    ordered[assignment_id] = merged[assignment_id]
            for assignment_id, item in merged.items():
                ordered.setdefault(assignment_id, item)
            self.assignments = ordered
            self.images.update(payload.get("images") or {})
            if payload.get("class_name"):
                self.class_name = str(payload["class_name"])
            self.revision += 1
            return {
                "ok": True,
                "mode": "incremental",
                "revision": self.revision,
                "class_name": self.class_name,
                "assignments": len(self.assignments),
                "images": len(self.images),
            }

        assignments = payload.get("assignments") or []
        self.assignments = {str(item["id"]): item for item in assignments}
        self.images = dict(payload.get("images") or {})
        self.class_name = str(payload.get("class_name") or "")
        self.snapshot_missing = False
        self.revision += 1
        response = {
            "ok": True,
            "mode": "full",
            "class_name": self.class_name,
            "assignments": len(self.assignments),
            "images": len(self.images),
        }
        if not self.old_server:
            response["revision"] = self.revision
        return response


def make_service(
    paths,
    store,
    database,
    push,
    clock,
    *,
    logger=None,
    **kwargs,
) -> ParentSyncService:
    options = {
        "interval": 60.0,
        "debounce": 0.01,
        "push_func": push,
        "logger": logger if logger is not None else RecordingLogger(),
        "clock": clock,
    }
    options.update(kwargs)
    return ParentSyncService(paths, store, database, **options)


@pytest.fixture
def services():
    tracked: list[ParentSyncService] = []

    def track(service: ParentSyncService) -> ParentSyncService:
        tracked.append(service)
        return service

    yield track
    for service in tracked:
        service.stop()


def handler_for_cloud(cloud: FakeCloudPush):
    """Bridge a FakeCloudPush into the local HTTP push server."""

    def handler(request):
        payload = json.loads(request["body"].decode("utf-8"))
        try:
            response = cloud(None, None, payload)
        except ParentSyncError as error:
            status = int(error.status or 500)
            body = {
                "error": error.code or "error",
                "message": error.detail or str(error),
            }
            if error.revision is not None:
                body["revision"] = error.revision
            return status, body
        return 200, response

    return handler


# ---------------------------------------------------------------------------
# Full push compatibility, modes and byte accounting
# ---------------------------------------------------------------------------
def test_full_push_payload_is_unchanged_and_records_mode_and_bytes(
    tmp_path, services
):
    paths, store, database = make_env(tmp_path, PARENT_SETTINGS)
    create_assignment(database, title="语文")
    create_assignment(database, title="数学")
    cloud = FakeCloudPush()
    clock = FakeClock()
    logger = RecordingLogger()
    service = services(make_service(paths, store, database, cloud, clock, logger=logger))

    status = service.sync_now(force=True)

    assert cloud.modes == ["full"]
    call = cloud.calls[0]
    payload = call["payload"]
    # The full request body is unchanged from v1.3.x (no mode/base_revision).
    assert set(payload) == FULL_KEYS
    assert "mode" not in payload
    assert payload["schema"] == 1
    assert len(payload["assignments"]) == 2
    assert call["bytes"] == compact_size(payload)
    assert cloud.revision == 1

    last = status["last"]
    assert set(last) == LAST_KEYS
    assert last["ok"] is True and last["skipped"] is False
    assert last["mode"] == "full"
    assert last["bytes"] == call["bytes"]
    assert last["assignments"] == 2 and last["images"] == 0
    assert FULL_MESSAGE_RE.fullmatch(last["message"]), last["message"]
    assert "约 " in last["message"] and "KB）" in last["message"]
    assert store.snapshot()["parent_sync_last"] == last
    assert status["parent_sync_hourly_full"] is True
    assert "已全量同步到三方共阅" in logger.text

    # Unchanged content + not due for hourly full -> skipped, zero bytes.
    clock.advance(60)
    skipped = service.sync_now(force=False)
    assert len(cloud.calls) == 1
    assert skipped["last"]["skipped"] is True
    assert skipped["last"]["mode"] == "skipped"
    assert skipped["last"]["bytes"] == 0
    assert skipped["last"]["ok"] is True
    assert "内容未变化，已跳过同步" in skipped["last"]["message"]
    assert "距上次同步 60 秒" in skipped["last"]["message"]
    # Skip only refreshes in-memory status; the persisted last success stays.
    assert store.snapshot()["parent_sync_last"] == last


def test_format_approx_bytes():
    assert _format_approx_bytes(0) == "约 0.0 KB"
    assert _format_approx_bytes(512) == "约 0.5 KB"
    assert _format_approx_bytes(9 * 1024) == "约 9.0 KB"
    assert _format_approx_bytes(10 * 1024) == "约 10 KB"
    assert _format_approx_bytes(200 * 1024) == "约 200 KB"
    assert _format_approx_bytes(-5) == "约 0.0 KB"


# ---------------------------------------------------------------------------
# Canonical diffing and incremental payload construction
# ---------------------------------------------------------------------------
def test_canonical_assignment_is_key_order_independent():
    first = {"id": "1", "title": "语文", "content": "x"}
    second = {"content": "x", "title": "语文", "id": "1"}
    assert _canonical_assignment(first) == _canonical_assignment(second)
    assert _canonical_assignment({**first, "updated_at": "t2"}) != _canonical_assignment(
        {**first, "updated_at": "t1"}
    )


def test_incremental_payload_builder_only_sends_needed_data():
    assignment_a = {
        "id": "1",
        "title": "语文",
        "content": "A",
        "updated_at": "t1",
        "attachments": [{"id": "11", "name": "图.png", "is_image": True}],
    }
    assignment_b = {
        "id": "2",
        "title": "数学",
        "content": "B",
        "updated_at": "t1",
        "attachments": [],
    }
    full_payload = {
        "schema": 1,
        "class_name": "高二（3）班",
        "generated_at": "2026-12-28T10:00:00+08:00",
        "assignments": [assignment_a, assignment_b],
        "images": {
            "11": {"data": "AAAA", "content_type": "image/jpeg"},
            "22": {"data": "BBBB", "content_type": "image/jpeg"},
        },
    }
    baseline = {
        "revision": 4,
        "assignments": {
            "1": _canonical_assignment(assignment_a),
            "2": _canonical_assignment(assignment_b),
        },
        "order": ["1", "2"],
        "class_name": "高二（3）班",
    }

    unchanged = _incremental_payload(baseline, full_payload)
    assert unchanged == {
        "schema": 1,
        "mode": "incremental",
        "base_revision": 4,
        "class_name": "高二（3）班",
        "generated_at": "2026-12-28T10:00:00+08:00",
        "upserts": [],
        "deletes": [],
        "order": ["1", "2"],
        "images": {},
    }
    assert _snapshot_changed(baseline, full_payload) is False

    # Changing assignment 1 (image still referenced) sends only its image.
    changed_a = {**assignment_a, "title": "语文（改）"}
    changed_payload = {**full_payload, "assignments": [changed_a, assignment_b]}
    delta = _incremental_payload(baseline, changed_payload)
    assert [item["id"] for item in delta["upserts"]] == ["1"]
    assert delta["deletes"] == []
    assert delta["images"] == {"11": full_payload["images"]["11"]}
    assert _snapshot_changed(baseline, changed_payload) is True

    # Dropping assignment 2 -> delete; order follows the current snapshot.
    removed_payload = {**full_payload, "assignments": [assignment_a]}
    removed = _incremental_payload(baseline, removed_payload)
    assert removed["deletes"] == ["2"]
    assert removed["upserts"] == []
    assert removed["order"] == ["1"]
    assert removed["images"] == {}

    # Order-only change: empty upserts/deletes but the new order is sent.
    reordered_payload = {
        **full_payload,
        "assignments": [assignment_b, assignment_a],
    }
    reordered_baseline = {**baseline, "order": ["1", "2"]}
    reordered = _incremental_payload(reordered_baseline, reordered_payload)
    assert reordered["upserts"] == [] and reordered["deletes"] == []
    assert reordered["order"] == ["2", "1"]
    assert reordered["images"] == {}
    assert _snapshot_changed(reordered_baseline, reordered_payload) is True

    # Class-name-only change.
    renamed_payload = {**full_payload, "class_name": "高三（1）班"}
    renamed = _incremental_payload(baseline, renamed_payload)
    assert renamed["upserts"] == [] and renamed["deletes"] == []
    assert renamed["class_name"] == "高三（1）班"
    assert _snapshot_changed(baseline, renamed_payload) is True

    # A baseline without a revision cannot build an incremental request.
    with pytest.raises(ParentSyncError, match="基础版本号"):
        _incremental_payload({**baseline, "revision": None}, full_payload)


def test_incremental_sync_sends_upserts_deletes_order_and_no_unneeded_images(
    tmp_path, services
):
    paths, store, database = make_env(tmp_path, PARENT_SETTINGS)
    uploads = paths.uploads
    save_noise_png(uploads / "photo-a.png", (800, 600))
    save_png(uploads / "photo-c.png", (120, 90, 60), (400, 300))
    assignment_a = create_assignment(database, title="带图作业 A")
    add_image_attachment(
        database,
        assignment_a["id"],
        stored_name="photo-a.png",
        original_name="图A.png",
    )
    assignment_b = create_assignment(database, title="作业 B")
    assignment_c = create_assignment(database, title="作业 C")

    cloud = FakeCloudPush()
    clock = FakeClock()
    service = services(make_service(paths, store, database, cloud, clock))
    first = service.sync_now(force=True)
    assert first["last"]["mode"] == "full"
    assert first["last"]["images"] == 1
    full_payload = cloud.calls[0]["payload"]
    image_a_id = str(full_payload["assignments"][2]["attachments"][0]["id"])
    assert image_a_id in full_payload["images"]
    assert first["last"]["bytes"] == cloud.calls[0]["bytes"]

    # Change B, create D (with C's image file attached to C? no: see below),
    # delete C.  A keeps its image but is unchanged -> image not resent.
    new_b = rewrite_assignment(database, assignment_b["id"], title="作业 B（改）")
    assert new_b is not None
    assignment_d = create_assignment(database, title="作业 D")
    assert database.delete_assignment(assignment_c["id"]) is not None
    clock.advance(60)

    second = service.sync_now(force=False)
    assert cloud.modes == ["full", "incremental"]
    delta = cloud.calls[1]["payload"]
    assert set(delta) == INCREMENTAL_KEYS
    assert delta["mode"] == "incremental"
    assert delta["base_revision"] == 1
    assert delta["class_name"] == "高二（3）班"
    assert delta["generated_at"]
    upsert_ids = [item["id"] for item in delta["upserts"]]
    assert upsert_ids == [str(assignment_d["id"]), str(assignment_b["id"])]
    assert {item["title"] for item in delta["upserts"]} == {"作业 D", "作业 B（改）"}
    assert delta["deletes"] == [str(assignment_c["id"])]
    expected_order = [
        str(assignment_d["id"]),
        str(assignment_b["id"]),
        str(assignment_a["id"]),
    ]
    assert delta["order"] == expected_order
    assert delta["images"] == {}  # A's image is not needed by the upserts

    # Server state matches a fresh full snapshot after the merge.
    fresh_payload, _summary = build_snapshot(
        database, paths, store.snapshot(), now=datetime.fromtimestamp(clock.value)
    )
    assert [item["id"] for item in fresh_payload["assignments"]] == expected_order
    assert list(cloud.assignments.keys()) == expected_order
    assert {key: value["title"] for key, value in cloud.assignments.items()} == {
        item["id"]: item["title"] for item in fresh_payload["assignments"]
    }
    assert cloud.revision == 2

    last = second["last"]
    assert last["ok"] is True and last["skipped"] is False
    assert last["mode"] == "incremental"
    assert last["bytes"] == cloud.calls[1]["bytes"] == compact_size(delta)
    assert last["assignments"] == 3 and last["images"] == 1
    assert INCREMENTAL_MESSAGE_RE.fullmatch(last["message"]), last["message"]
    assert "更新 2 项，删除 1 项" in last["message"]
    assert store.snapshot()["parent_sync_last"] == last
    assert service._baseline["revision"] == 2

    # Nothing changed since -> skip, no request.
    clock.advance(60)
    third = service.sync_now(force=False)
    assert len(cloud.calls) == 2
    assert third["last"]["skipped"] is True and third["last"]["mode"] == "skipped"
    assert third["last"]["bytes"] == 0


def test_incremental_sends_images_only_for_upserted_assignments(tmp_path, services):
    paths, store, database = make_env(tmp_path, PARENT_SETTINGS)
    uploads = paths.uploads
    save_noise_png(uploads / "img-a.png", (800, 600))
    save_noise_png(uploads / "img-b.png", (640, 480))
    save_png(uploads / "img-c.png", (20, 140, 80), (500, 400))

    assignment_a = create_assignment(database, title="带图 A")
    attachment_a = add_image_attachment(
        database, assignment_a["id"], stored_name="img-a.png", original_name="A.png"
    )
    assignment_b = create_assignment(database, title="带图 B")
    attachment_b = add_image_attachment(
        database, assignment_b["id"], stored_name="img-b.png", original_name="B.png"
    )
    cloud = FakeCloudPush()
    clock = FakeClock()
    service = services(make_service(paths, store, database, cloud, clock))
    service.sync_now(force=True)
    full_payload = cloud.calls[0]["payload"]
    image_a_id = str(attachment_a["id"])
    image_b_id = str(attachment_b["id"])
    assert set(full_payload["images"]) == {image_a_id, image_b_id}

    # Update only A -> only A's image is resent.
    rewrite_assignment(database, assignment_a["id"], content="更新后的内容")
    clock.advance(30)
    service.sync_now(force=False)
    delta = cloud.calls[-1]["payload"]
    assert [item["id"] for item in delta["upserts"]] == [str(assignment_a["id"])]
    assert set(delta["images"]) == {image_a_id}
    assert delta["images"][image_a_id] == full_payload["images"][image_a_id]

    # Add a fresh image attachment to B -> B is upserted, so only B's images
    # (its existing one plus the new one) are sent; A's unchanged image is not.
    attachment_c = add_image_attachment(
        database,
        assignment_b["id"],
        stored_name="img-c.png",
        original_name="C.png",
        mime="image/png",
    )
    image_c_id = str(attachment_c["id"])
    clock.advance(30)
    service.sync_now(force=False)
    delta2 = cloud.calls[-1]["payload"]
    assert delta2["base_revision"] == 2
    assert [item["id"] for item in delta2["upserts"]] == [str(assignment_b["id"])]
    assert set(delta2["images"]) == {image_b_id, image_c_id}
    assert image_a_id not in delta2["images"]
    assert delta2["images"][image_c_id]["content_type"] == "image/jpeg"
    assert delta2["images"][image_b_id] == full_payload["images"][image_b_id]
    assert cloud.assignments[str(assignment_b["id"])]["attachments"][-1]["is_image"] is True

    # Deleting A removes it via deletes and sends no images.
    database.delete_assignment(assignment_a["id"])
    clock.advance(30)
    service.sync_now(force=False)
    delta3 = cloud.calls[-1]["payload"]
    assert delta3["deletes"] == [str(assignment_a["id"])]
    assert delta3["upserts"] == []
    assert delta3["images"] == {}
    assert str(assignment_a["id"]) not in cloud.assignments


def test_class_name_only_change_sends_incremental_then_skips(tmp_path, services):
    paths, store, database = make_env(tmp_path, PARENT_SETTINGS)
    assignment = create_assignment(database, title="作业")
    cloud = FakeCloudPush()
    clock = FakeClock()
    service = services(make_service(paths, store, database, cloud, clock))
    service.sync_now(force=True)
    assert cloud.calls[0]["payload"]["class_name"] == "高二（3）班"

    store.update({"class_name": "高三（1）班"})
    clock.advance(30)
    status = service.sync_now(force=False)
    assert cloud.modes == ["full", "incremental"]
    delta = cloud.calls[1]["payload"]
    assert delta["class_name"] == "高三（1）班"
    assert delta["upserts"] == [] and delta["deletes"] == []
    assert delta["order"] == [str(assignment["id"])]
    assert delta["images"] == {}
    assert "更新 0 项，删除 0 项" in status["last"]["message"]
    assert status["last"]["mode"] == "incremental"
    assert cloud.class_name == "高三（1）班"

    # Baseline now stores the new class name: unchanged content skips.
    clock.advance(30)
    skipped = service.sync_now(force=False)
    assert len(cloud.calls) == 2
    assert skipped["last"]["skipped"] is True
    assert skipped["last"]["mode"] == "skipped"


def test_locked_changes_trigger_upserts_even_without_updated_at(tmp_path, services):
    paths, store, database = make_env(tmp_path, PARENT_SETTINGS)
    first = create_assignment(database, title="作业一")
    second = create_assignment(database, title="作业二")
    cloud = FakeCloudPush()
    clock = FakeClock()
    service = services(make_service(paths, store, database, cloud, clock))
    service.sync_now(force=True)

    # set_assignment_locked only flips the locked flag (updated_at unchanged).
    database.set_assignment_locked(first["id"], True)
    clock.advance(10)
    service.sync_now(force=False)
    delta = cloud.calls[-1]["payload"]
    assert delta["mode"] == "incremental"
    assert [item["id"] for item in delta["upserts"]] == [str(first["id"])]
    assert delta["upserts"][0]["locked"] is True

    rewrite_assignment(database, second["id"], due_date="2099-01-01", due_time="07:50")
    clock.advance(10)
    service.sync_now(force=False)
    delta2 = cloud.calls[-1]["payload"]
    assert delta2["base_revision"] == 2
    assert [item["id"] for item in delta2["upserts"]] == [str(second["id"])]
    assert delta2["upserts"][0]["due_date"] == "2099-01-01"


def test_overdue_assignment_is_removed_by_incremental_delete(tmp_path, services):
    settings = {**PARENT_SETTINGS, "parent_sync_hourly_full": False}
    paths, store, database = make_env(tmp_path, settings)
    # FakeClock starts at 2023-11-15 06:13:20 +08:00.
    due = create_assignment(
        database,
        title="早晨截止的作业",
        due_date="2023-11-15",
        due_time="07:50",
    )
    cloud = FakeCloudPush()
    clock = FakeClock()
    service = services(make_service(paths, store, database, cloud, clock))
    first = service.sync_now(force=True)
    assert first["last"]["assignments"] == 1
    assert str(due["id"]) in cloud.assignments

    # Cross the deadline: the snapshot drops the assignment -> incremental delete.
    clock.advance(2 * 3600)
    status = service.sync_now(force=False)
    assert cloud.modes == ["full", "incremental"]
    delta = cloud.calls[1]["payload"]
    assert delta["deletes"] == [str(due["id"])]
    assert delta["upserts"] == []
    assert delta["order"] == []
    assert status["last"]["mode"] == "incremental"
    assert status["last"]["assignments"] == 0
    assert cloud.assignments == {}


# ---------------------------------------------------------------------------
# Hourly full recalibration (optional, 3600 s by default, injectable)
# ---------------------------------------------------------------------------
def test_hourly_full_refreshes_unchanged_content_at_3600_seconds(tmp_path, services):
    paths, store, database = make_env(tmp_path, PARENT_SETTINGS)
    create_assignment(database, title="作业")
    cloud = FakeCloudPush()
    clock = FakeClock()
    service = services(make_service(paths, store, database, cloud, clock))
    assert DEFAULT_FULL_INTERVAL == 3600.0

    service.sync_now(force=True)
    assert cloud.modes == ["full"]

    clock.advance(3599)
    service.sync_now(force=False)
    assert cloud.modes == ["full"]  # still fresh enough to skip

    clock.advance(1)  # exactly at the 3600 s boundary
    hourly = service.sync_now(force=False)
    assert cloud.modes == ["full", "full"]
    assert cloud.calls[1]["payload"]["assignments"]
    assert hourly["last"]["mode"] == "full"
    assert hourly["last"]["skipped"] is False
    assert FULL_MESSAGE_RE.fullmatch(hourly["last"]["message"])
    assert hourly["last"]["bytes"] == cloud.calls[1]["bytes"]
    assert service._baseline["full_epoch"] == clock.value

    # The hourly timer restarted; 3599 s later it skips again.
    clock.advance(3599)
    service.sync_now(force=False)
    assert cloud.modes == ["full", "full"]
    clock.advance(1)
    service.sync_now(force=False)
    assert cloud.modes == ["full", "full", "full"]
    assert cloud.revision == 3


def test_hourly_full_interval_is_injectable_and_max_age_is_an_alias(
    tmp_path, services
):
    paths, store, database = make_env(tmp_path, PARENT_SETTINGS)
    create_assignment(database, title="作业")
    cloud = FakeCloudPush()
    clock = FakeClock()
    service = services(
        make_service(paths, store, database, cloud, clock, full_interval=120.0)
    )
    service.sync_now(force=True)
    clock.advance(119)
    service.sync_now(force=False)
    assert cloud.modes == ["full"]
    clock.advance(1)
    service.sync_now(force=False)
    assert cloud.modes == ["full", "full"]

    # The deprecated max_age argument maps to the same full interval.
    paths2, store2, database2 = make_env(tmp_path / "alias", PARENT_SETTINGS)
    create_assignment(database2, title="作业")
    cloud2 = FakeCloudPush()
    clock2 = FakeClock()
    service2 = services(
        make_service(paths2, store2, database2, cloud2, clock2, max_age=120.0)
    )
    service2.sync_now(force=True)
    clock2.advance(60)
    service2.sync_now(force=False)
    assert cloud2.modes == ["full"]
    clock2.advance(60)
    service2.sync_now(force=False)
    assert cloud2.modes == ["full", "full"]


def test_hourly_full_can_be_disabled_and_changes_still_sync_incrementally(
    tmp_path, services
):
    settings = {**PARENT_SETTINGS, "parent_sync_hourly_full": False}
    paths, store, database = make_env(tmp_path, settings)
    assignment = create_assignment(database, title="作业")
    cloud = FakeCloudPush()
    clock = FakeClock()
    service = services(make_service(paths, store, database, cloud, clock))
    status = service.sync_now(force=True)
    assert status["parent_sync_hourly_full"] is False
    assert cloud.modes == ["full"]

    # Disabled: unchanged content never re-pushes, even after many hours.
    clock.advance(3600)
    first = service.sync_now(force=False)
    assert len(cloud.calls) == 1
    assert first["last"]["mode"] == "skipped"
    clock.advance(10 * 3600)
    second = service.sync_now(force=False)
    assert len(cloud.calls) == 1
    assert second["last"]["mode"] == "skipped"

    # Changes still go out incrementally.
    rewrite_assignment(database, assignment["id"], title="作业（改）")
    clock.advance(60)
    incremental = service.sync_now(force=False)
    assert cloud.modes == ["full", "incremental"]
    assert incremental["last"]["mode"] == "incremental"
    assert incremental["last"]["skipped"] is False

    # Manual force and startup/config changes still perform a full push.
    clock.advance(60)
    forced = service.sync_now(force=True)
    assert cloud.modes == ["full", "incremental", "full"]
    assert forced["last"]["mode"] == "full"

    # Re-enabling the option makes the next due window fill again after 3600 s.
    store.update({"parent_sync_hourly_full": True})
    clock.advance(3600)
    reenabled = service.sync_now(force=False)
    assert cloud.modes == ["full", "incremental", "full", "full"]
    assert reenabled["last"]["mode"] == "full"


def test_hourly_full_disabled_with_old_server_still_skips_and_falls_back_to_full(
    tmp_path, services
):
    settings = {**PARENT_SETTINGS, "parent_sync_hourly_full": False}
    paths, store, database = make_env(tmp_path, settings)
    create_assignment(database, title="原始作业")
    cloud = FakeCloudPush(old_server=True)
    clock = FakeClock()
    service = services(make_service(paths, store, database, cloud, clock))
    first = service.sync_now(force=True)
    assert cloud.modes == ["full"]
    assert first["last"]["mode"] == "full"
    assert service._baseline["revision"] is None

    # Unchanged: skip (old server has no revision, but nothing needs sending).
    clock.advance(7200)
    skipped = service.sync_now(force=False)
    assert cloud.modes == ["full"]
    assert skipped["last"]["mode"] == "skipped"

    # A change on an old server goes straight to a full push (no 400 detour).
    create_assignment(database, title="新增作业")
    clock.advance(60)
    second = service.sync_now(force=False)
    assert cloud.modes == ["full", "full"]
    assert second["last"]["mode"] == "full"
    assert len(cloud.calls[1]["payload"]["assignments"]) == 2


# ---------------------------------------------------------------------------
# Force / manual / config changes / restart
# ---------------------------------------------------------------------------
def test_manual_force_config_and_restart_use_full_while_class_change_is_incremental(
    tmp_path, services
):
    paths, store, database = make_env(tmp_path, PARENT_SETTINGS)
    assignment = create_assignment(database, title="原始作业")
    cloud = FakeCloudPush()
    clock = FakeClock()
    service = services(make_service(paths, store, database, cloud, clock))
    service.sync_now(force=True)
    assert cloud.modes == ["full"]

    # Manual force with pending changes still sends the full snapshot.
    rewrite_assignment(database, assignment["id"], title="手动同步前修改")
    clock.advance(10)
    manual = service.sync_now(force=True)
    assert cloud.modes == ["full", "full"]
    assert manual["last"]["mode"] == "full"
    assert "assignments" in cloud.calls[-1]["payload"]

    # URL change -> full push to the new target, baseline reset.
    create_assignment(database, title="改地址前新增")
    store.update({"parent_sync_url": "https://other.example.test"})
    clock.advance(10)
    url_status = service.sync_now(force=False)
    assert cloud.modes[-1] == "full"
    assert cloud.calls[-1]["url"] == "https://other.example.test"
    assert url_status["url"] == "https://other.example.test"
    assert url_status["last"]["mode"] == "full"

    # Token rotation -> full push with the rotated token.
    create_assignment(database, title="换令牌前新增")
    store.update({"parent_sync_token": ROTATED_TOKEN})
    clock.advance(10)
    service.sync_now(force=False)
    assert cloud.modes[-1] == "full"
    assert cloud.calls[-1]["token"] == ROTATED_TOKEN

    # Class-name change alone is incremental (target/revision still valid).
    store.update({"class_name": "高三（1）班"})
    clock.advance(10)
    class_status = service.sync_now(force=False)
    assert cloud.modes[-1] == "incremental"
    assert class_status["last"]["mode"] == "incremental"

    # A new service instance (app restart) has no in-memory baseline -> full.
    create_assignment(database, title="重启前新增")
    restarted = services(make_service(paths, store, database, cloud, clock))
    clock.advance(10)
    restarted_status = restarted.sync_now(force=False)
    assert cloud.modes[-1] == "full"
    assert restarted_status["last"]["mode"] == "full"
    assert "更新" not in restarted_status["last"]["message"]

    # The restarted service can then continue incrementally with fresh baseline.
    rewrite_assignment(database, assignment["id"], title="重启后再修改")
    clock.advance(10)
    after = restarted.sync_now(force=False)
    assert cloud.modes[-1] == "incremental"
    assert after["last"]["mode"] == "incremental"
    assert cloud.calls[-1]["payload"]["base_revision"] == cloud.revision - 1


# ---------------------------------------------------------------------------
# 409 conflict / snapshot missing / old-server fallback
# ---------------------------------------------------------------------------
def test_revision_conflict_falls_back_to_full_once_and_recovers(tmp_path, services):
    paths, store, database = make_env(tmp_path, PARENT_SETTINGS)
    assignment = create_assignment(database, title="作业")
    cloud = FakeCloudPush()
    clock = FakeClock()
    service = services(make_service(paths, store, database, cloud, clock))
    service.sync_now(force=True)
    assert cloud.modes == ["full"]

    # Another writer advanced the server snapshot to revision 5.
    cloud.revision = 5
    rewrite_assignment(database, assignment["id"], title="冲突后的修改")
    clock.advance(30)
    status = service.sync_now(force=False)

    assert cloud.modes == ["full", "incremental", "full"]
    assert cloud.calls[1]["payload"]["base_revision"] == 1
    assert "assignments" in cloud.calls[2]["payload"]
    assert status["last"]["ok"] is True
    assert status["last"]["mode"] == "full"
    assert FULL_MESSAGE_RE.fullmatch(status["last"]["message"])
    assert status["last"]["bytes"] == cloud.calls[2]["bytes"]
    assert cloud.revision == 6
    assert service._baseline["revision"] == 6
    assert cloud.assignments[str(assignment["id"])]["title"] == "冲突后的修改"

    # Recovery: the next change uses base_revision 6 and succeeds incrementally.
    rewrite_assignment(database, assignment["id"], title="恢复后的修改")
    clock.advance(30)
    recovered = service.sync_now(force=False)
    assert cloud.modes == ["full", "incremental", "full", "incremental"]
    assert cloud.calls[-1]["payload"]["base_revision"] == 6
    assert recovered["last"]["mode"] == "incremental"
    assert cloud.revision == 7


def test_snapshot_missing_falls_back_to_full_once(tmp_path, services):
    paths, store, database = make_env(tmp_path, PARENT_SETTINGS)
    assignment = create_assignment(database, title="作业")
    cloud = FakeCloudPush()
    clock = FakeClock()
    service = services(make_service(paths, store, database, cloud, clock))
    service.sync_now(force=True)

    # The cloud snapshot was deleted (e.g. KV reset) while we kept revision 1.
    cloud.snapshot_missing = True
    rewrite_assignment(database, assignment["id"], title="重建快照")
    clock.advance(30)
    status = service.sync_now(force=False)
    assert cloud.modes == ["full", "incremental", "full"]
    assert status["last"]["mode"] == "full"
    assert status["last"]["ok"] is True
    assert cloud.revision == 2
    assert cloud.assignments[str(assignment["id"])]["title"] == "重建快照"

    # Next change is incremental again against the rebuilt snapshot.
    rewrite_assignment(database, assignment["id"], title="重建后修改")
    clock.advance(30)
    service.sync_now(force=False)
    assert cloud.modes[-1] == "incremental"


@pytest.mark.parametrize("status_code", [400, 404, 405])
def test_old_server_incremental_errors_fall_back_to_full(
    tmp_path, services, status_code
):
    paths, store, database = make_env(tmp_path, PARENT_SETTINGS)
    assignment = create_assignment(database, title="作业")
    cloud = FakeCloudPush()
    clock = FakeClock()
    service = services(make_service(paths, store, database, cloud, clock))
    service.sync_now(force=True)

    cloud.incremental_status = status_code
    rewrite_assignment(database, assignment["id"], title="旧服务端修改")
    clock.advance(30)
    status = service.sync_now(force=False)
    assert cloud.modes == ["full", "incremental", "full"]
    assert status["last"]["ok"] is True
    assert status["last"]["mode"] == "full"
    assert status["last"]["bytes"] == cloud.calls[2]["bytes"]
    assert status["last"]["message"].startswith("已全量同步到三方共阅")
    assert cloud.assignments[str(assignment["id"])]["title"] == "旧服务端修改"


@pytest.mark.parametrize(
    "response",
    [
        {"ok": False, "message": "暂不支持增量"},
        {"ok": True},
        {"ok": True, "revision": "not-an-int"},
        {"ok": True, "revision": -1},
        {"ok": True, "revision": True},
    ],
)
def test_incremental_response_rejection_or_missing_revision_falls_back_to_full(
    tmp_path, services, response
):
    paths, store, database = make_env(tmp_path, PARENT_SETTINGS)
    assignment = create_assignment(database, title="作业")
    cloud = FakeCloudPush()
    clock = FakeClock()
    logger = RecordingLogger()
    service = services(make_service(paths, store, database, cloud, clock, logger=logger))
    service.sync_now(force=True)

    cloud.responses = [copy.deepcopy(response)]
    rewrite_assignment(database, assignment["id"], title="回退测试")
    clock.advance(30)
    status = service.sync_now(force=False)
    assert cloud.modes == ["full", "incremental", "full"]
    assert status["last"]["ok"] is True
    assert status["last"]["mode"] == "full"
    assert status["last"]["bytes"] == cloud.calls[2]["bytes"]
    assert "回退全量同步" in logger.text
    assert FAKE_TOKEN not in logger.text
    assert cloud.assignments[str(assignment["id"])]["title"] == "回退测试"


def test_fallback_full_failure_then_full_retry_succeeds(tmp_path, services):
    paths, store, database = make_env(tmp_path, PARENT_SETTINGS)
    assignment = create_assignment(database, title="作业")
    cloud = FakeCloudPush()
    clock = FakeClock()
    logger = RecordingLogger()
    service = services(make_service(paths, store, database, cloud, clock, logger=logger))
    service.sync_now(force=True)

    # Incremental hits a conflict; the fallback full push then hits a network error.
    cloud.errors = [
        ParentSyncError(
            f"推送失败：HTTP 409：冲突 token={FAKE_TOKEN}",
            status=409,
            code="revision_conflict",
            detail="冲突",
        ),
        RuntimeError(f"network down token={FAKE_TOKEN}"),
    ]
    rewrite_assignment(database, assignment["id"], title="失败后重试")
    clock.advance(30)
    failed = service.sync_now(force=False)
    assert cloud.modes == ["full", "incremental", "full"]
    assert failed["last"]["ok"] is False
    assert failed["last"]["mode"] == "full"
    assert failed["last"]["bytes"] == cloud.calls[2]["bytes"]
    assert FAKE_TOKEN not in failed["last"]["message"]
    assert FAKE_TOKEN not in logger.text
    assert "***" in failed["last"]["message"]
    # The old revision is discarded so the next pass goes straight to full.
    assert service._baseline["revision"] is None
    assert service._retry_pending is True

    clock.advance(30)
    retried = service.sync_now(force=False)
    assert cloud.modes == ["full", "incremental", "full", "full"]
    assert retried["last"]["ok"] is True
    assert retried["last"]["mode"] == "full"
    assert cloud.assignments[str(assignment["id"])]["title"] == "失败后重试"


def test_incremental_network_failure_retries_incrementally(tmp_path, services):
    paths, store, database = make_env(tmp_path, PARENT_SETTINGS)
    assignment = create_assignment(database, title="作业")
    cloud = FakeCloudPush()
    clock = FakeClock()
    logger = RecordingLogger()
    service = services(make_service(paths, store, database, cloud, clock, logger=logger))
    service.sync_now(force=True)

    cloud.errors = [RuntimeError(f"connection reset token={FAKE_TOKEN}")]
    rewrite_assignment(database, assignment["id"], title="网络抖动")
    clock.advance(30)
    failed = service.sync_now(force=False)
    assert cloud.modes == ["full", "incremental"]
    assert failed["last"]["ok"] is False
    assert failed["last"]["mode"] == "incremental"
    assert failed["last"]["bytes"] == cloud.calls[1]["bytes"]
    assert FAKE_TOKEN not in failed["last"]["message"]
    assert "***" in failed["last"]["message"]
    assert "回退全量同步" not in logger.text
    assert cloud.revision == 1  # server never applied the failed incremental

    # The next pass retries the incremental push (same base revision 1).
    clock.advance(30)
    retried = service.sync_now(force=False)
    assert cloud.modes == ["full", "incremental", "incremental"]
    assert cloud.calls[2]["payload"]["base_revision"] == 1
    assert retried["last"]["ok"] is True
    assert retried["last"]["mode"] == "incremental"
    assert cloud.assignments[str(assignment["id"])]["title"] == "网络抖动"


def test_incremental_failure_retries_even_after_content_reverts(tmp_path, services):
    paths, store, database = make_env(tmp_path, PARENT_SETTINGS)
    create_assignment(database, title="作业")
    cloud = FakeCloudPush()
    clock = FakeClock()
    service = services(make_service(paths, store, database, cloud, clock))
    service.sync_now(force=True)

    store.update({"class_name": "高三（1）班"})
    cloud.errors = [RuntimeError("temporary failure")]
    clock.advance(30)
    failed = service.sync_now(force=False)
    assert cloud.modes == ["full", "incremental"]
    assert failed["last"]["ok"] is False
    assert failed["last"]["mode"] == "incremental"

    # Content returns to the previous baseline, so the retry has an empty diff;
    # the retry flag must still push an incremental request instead of skipping.
    store.update({"class_name": "高二（3）班"})
    clock.advance(30)
    retried = service.sync_now(force=False)
    assert cloud.modes == ["full", "incremental", "incremental"]
    payload = cloud.calls[2]["payload"]
    assert payload["upserts"] == [] and payload["deletes"] == []
    assert payload["class_name"] == "高二（3）班"
    assert retried["last"]["ok"] is True
    assert retried["last"]["mode"] == "incremental"
    assert "更新 0 项，删除 0 项" in retried["last"]["message"]

    # Once successful, unchanged content skips again.
    clock.advance(30)
    skipped = service.sync_now(force=False)
    assert len(cloud.calls) == 3
    assert skipped["last"]["skipped"] is True


def test_incremental_auth_failure_is_not_retried_as_full(tmp_path, services):
    paths, store, database = make_env(tmp_path, PARENT_SETTINGS)
    assignment = create_assignment(database, title="作业")
    cloud = FakeCloudPush()
    clock = FakeClock()
    service = services(make_service(paths, store, database, cloud, clock))
    service.sync_now(force=True)

    cloud.errors = [
        ParentSyncError(
            "推送失败：HTTP 401：推送令牌无效。",
            status=401,
            code="unauthorized",
            detail="推送令牌无效。",
        )
    ]
    rewrite_assignment(database, assignment["id"], title="鉴权失败")
    clock.advance(30)
    failed = service.sync_now(force=False)
    assert cloud.modes == ["full", "incremental"]
    assert failed["last"]["ok"] is False
    assert failed["last"]["mode"] == "incremental"
    assert "401" in failed["last"]["message"]
    assert cloud.revision == 1

    clock.advance(30)
    retried = service.sync_now(force=False)
    assert cloud.modes == ["full", "incremental", "incremental"]
    assert retried["last"]["mode"] == "incremental"
    assert cloud.assignments[str(assignment["id"])]["title"] == "鉴权失败"


def test_fallback_reason_is_logged_without_token(tmp_path, services):
    paths, store, database = make_env(tmp_path, PARENT_SETTINGS)
    assignment = create_assignment(database, title="作业")
    cloud = FakeCloudPush()
    clock = FakeClock()
    logger = RecordingLogger()
    service = services(make_service(paths, store, database, cloud, clock, logger=logger))
    service.sync_now(force=True)

    cloud.errors = [
        ParentSyncError(
            f"推送失败：HTTP 409：token={FAKE_TOKEN} Authorization: Bearer {FAKE_TOKEN}",
            status=409,
            code="revision_conflict",
            revision=9,
        )
    ]
    rewrite_assignment(database, assignment["id"], title="日志脱敏")
    clock.advance(30)
    status = service.sync_now(force=False)
    assert status["last"]["ok"] is True
    assert status["last"]["mode"] == "full"
    assert "回退全量同步" in logger.text
    assert "增量同步未成功" in logger.text
    assert FAKE_TOKEN not in logger.text
    assert "Bearer" not in logger.text and "Authorization" not in logger.text
    assert "***" in logger.text
    assert FAKE_TOKEN not in json.dumps(status, ensure_ascii=False)


# ---------------------------------------------------------------------------
# Real HTTP round trip against the local push server
# ---------------------------------------------------------------------------
def test_http_incremental_round_trip_bytes_messages_and_conflict_fallback(
    tmp_path, services
):
    server = _PushServer()
    server.start()
    try:
        cloud = FakeCloudPush()
        server.on_request(handler_for_cloud(cloud))
        paths, store, database = make_env(
            tmp_path, {**PARENT_SETTINGS, "parent_sync_url": server.url}
        )
        first = create_assignment(database, title="语文")
        second = create_assignment(database, title="数学")
        clock = FakeClock()
        service = services(
            make_service(
                paths, store, database, None, clock, push_func=None
            )
        )

        # Full sync over HTTP: old request shape, revision captured, bytes exact.
        full_status = service.sync_now(force=True)
        assert len(server.requests) == 1
        request0 = server.requests[0]
        body0 = json.loads(request0["body"].decode("utf-8"))
        assert set(body0) == FULL_KEYS
        assert request0["headers"]["authorization"] == f"Bearer {FAKE_TOKEN}"
        full_last = full_status["last"]
        assert full_last["mode"] == "full"
        assert full_last["bytes"] == len(request0["body"])
        assert full_last["bytes"] == compact_size(body0)
        assert FULL_MESSAGE_RE.fullmatch(full_last["message"])
        assert service._baseline["revision"] == 1

        # Change one assignment -> incremental over HTTP.
        rewrite_assignment(database, first["id"], title="语文（改）")
        english = create_assignment(database, title="英语")
        clock.advance(30)
        inc_status = service.sync_now(force=False)
        assert len(server.requests) == 2
        request1 = server.requests[1]
        body1 = json.loads(request1["body"].decode("utf-8"))
        assert set(body1) == INCREMENTAL_KEYS
        assert body1["mode"] == "incremental"
        assert body1["base_revision"] == 1
        assert [item["id"] for item in body1["upserts"]] == [
            str(english["id"]),
            str(first["id"]),
        ]
        assert body1["deletes"] == []
        assert body1["order"] == [
            str(english["id"]),
            str(second["id"]),
            str(first["id"]),
        ]
        inc_last = inc_status["last"]
        assert inc_last["mode"] == "incremental"
        assert inc_last["bytes"] == len(request1["body"])
        assert inc_last["bytes"] == compact_size(body1)
        assert INCREMENTAL_MESSAGE_RE.fullmatch(inc_last["message"])
        assert cloud.revision == 2
        assert server.requests[1]["headers"]["authorization"] == f"Bearer {FAKE_TOKEN}"

        # Another writer bumps the server revision -> 409 then one full fallback.
        cloud.revision = 9
        rewrite_assignment(database, first["id"], title="冲突后")
        clock.advance(30)
        fallback = service.sync_now(force=False)
        assert [call["mode"] for call in cloud.calls] == [
            "full",
            "incremental",
            "incremental",
            "full",
        ]
        assert len(server.requests) == 4
        request2 = server.requests[2]
        body2 = json.loads(request2["body"].decode("utf-8"))
        assert body2["mode"] == "incremental" and body2["base_revision"] == 2
        request3 = server.requests[3]
        body3 = json.loads(request3["body"].decode("utf-8"))
        assert set(body3) == FULL_KEYS
        assert fallback["last"]["ok"] is True
        assert fallback["last"]["mode"] == "full"
        assert fallback["last"]["bytes"] == len(request3["body"])
        assert cloud.revision == 10
        assert service._baseline["revision"] == 10

        # Stored settings mirror the last status; no token leaked anywhere.
        persisted = store.snapshot()["parent_sync_last"]
        assert persisted["mode"] == "full"
        assert persisted["bytes"] == len(request3["body"])
        assert FAKE_TOKEN not in json.dumps(fallback, ensure_ascii=False)
        assert FAKE_TOKEN not in json.dumps(persisted, ensure_ascii=False)
    finally:
        server.close()


def test_http_old_server_400_on_incremental_falls_back_to_full(tmp_path, services):
    server = _PushServer()
    server.start()
    try:
        cloud = FakeCloudPush()
        server.on_request(handler_for_cloud(cloud))
        paths, store, database = make_env(
            tmp_path, {**PARENT_SETTINGS, "parent_sync_url": server.url}
        )
        assignment = create_assignment(database, title="作业")
        clock = FakeClock()
        service = services(
            make_service(paths, store, database, None, clock, push_func=None)
        )
        service.sync_now(force=True)
        assert cloud.revision == 1

        # Old deployment: full works, incremental returns HTTP 400.
        cloud.incremental_status = 400
        rewrite_assignment(database, assignment["id"], title="旧服务端")
        clock.advance(30)
        status = service.sync_now(force=False)
        assert len(server.requests) == 3
        assert cloud.modes == ["full", "incremental", "full"]
        assert status["last"]["ok"] is True
        assert status["last"]["mode"] == "full"
        assert status["last"]["bytes"] == len(server.requests[2]["body"])
        assert cloud.assignments[str(assignment["id"])]["title"] == "旧服务端"
    finally:
        server.close()


def test_startup_sync_and_notify_force_still_full(tmp_path, services):
    paths, store, database = make_env(tmp_path, PARENT_SETTINGS)
    create_assignment(database, title="作业")
    cloud = FakeCloudPush()
    clock = FakeClock()
    service = services(make_service(paths, store, database, cloud, clock))
    assert service._thread is None

    # Startup: the first background sync is a full push.
    service.start()
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline and not cloud.calls:
        time.sleep(0.01)
    assert len(cloud.calls) == 1
    assert cloud.modes == ["full"]
    assert set(cloud.calls[0]["payload"]) == FULL_KEYS
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline and not service.status()["last"].get("ok"):
        time.sleep(0.01)
    assert service.status()["last"]["mode"] == "full"

    # A forced notification (e.g. config save) triggers another full push.
    before = len(cloud.calls)
    assert service.notify(force=True) is True
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline and len(cloud.calls) <= before:
        time.sleep(0.01)
    assert len(cloud.calls) == before + 1
    assert cloud.modes[-1] == "full"
    assert set(cloud.calls[-1]["payload"]) == FULL_KEYS
    service.stop()


def test_background_loop_uses_incremental_for_edits_and_hourly_full(tmp_path, services):
    paths, store, database = make_env(tmp_path, PARENT_SETTINGS)
    assignment = create_assignment(database, title="原始作业")
    cloud = FakeCloudPush()
    clock = FakeClock()
    service = services(
        make_service(
            paths,
            store,
            database,
            cloud,
            clock,
            interval=0.05,
            debounce=0.01,
        )
    )
    service.start()
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline and len(cloud.calls) < 1:
        time.sleep(0.01)
    assert cloud.modes == ["full"]

    # Polling with unchanged content skips instead of re-uploading.
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline and service.status()["last"].get("mode") != "skipped":
        time.sleep(0.01)
    assert cloud.modes == ["full"]

    # An edit is picked up by the periodic loop as an incremental push.
    rewrite_assignment(database, assignment["id"], title="后台增量")
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline and len(cloud.calls) < 2:
        time.sleep(0.01)
    assert cloud.modes == ["full", "incremental"]
    assert cloud.calls[1]["payload"]["base_revision"] == 1
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline and service.status()["last"].get("mode") != "incremental":
        time.sleep(0.01)
    assert cloud.assignments[str(assignment["id"])]["title"] == "后台增量"
    service.stop()


# ---------------------------------------------------------------------------
# Byte accounting with images, force during incremental, config sanitising
# ---------------------------------------------------------------------------
def test_bytes_include_base64_images_and_match_recorded_last_bytes(tmp_path, services):
    paths, store, database = make_env(tmp_path, PARENT_SETTINGS)
    uploads = paths.uploads
    save_noise_png(uploads / "big.png", (1100, 825))
    first = create_assignment(database, title="带图作业")
    second = create_assignment(database, title="无图作业")
    add_image_attachment(
        database, first["id"], stored_name="big.png", original_name="大图.png"
    )
    cloud = FakeCloudPush()
    clock = FakeClock()
    service = services(make_service(paths, store, database, cloud, clock))

    full_status = service.sync_now(force=True)
    full_call = cloud.calls[0]
    full_bytes = full_status["last"]["bytes"]
    assert full_bytes == full_call["bytes"] == _json_bytes(full_call["payload"])
    assert full_bytes == compact_size(full_call["payload"])
    image_payload = full_call["payload"]["images"]
    image_id = next(iter(image_payload))
    base64_size = len(image_payload[image_id]["data"])
    assert base64_size > 20_000  # a real JPEG, not a tiny file
    assert full_bytes > base64_size

    # Updating the image-owning assignment resends the image in incremental mode.
    rewrite_assignment(database, first["id"], title="带图作业（改）")
    clock.advance(30)
    inc_status = service.sync_now(force=False)
    inc_call = cloud.calls[1]
    inc_bytes = inc_status["last"]["bytes"]
    assert inc_call["mode"] == "incremental"
    assert inc_bytes == inc_call["bytes"] == _json_bytes(inc_call["payload"])
    assert inc_bytes == compact_size(inc_call["payload"])
    assert inc_bytes < full_bytes
    assert set(inc_call["payload"]["images"]) == {image_id}
    assert inc_bytes > base64_size
    assert inc_status["last"]["message"].endswith("KB）")

    # Updating the other assignment does not resend the image, so bytes are tiny.
    rewrite_assignment(database, second["id"], title="无图作业（改）")
    clock.advance(30)
    small_status = service.sync_now(force=False)
    small_call = cloud.calls[2]
    assert small_call["payload"]["images"] == {}
    assert small_status["last"]["bytes"] == small_call["bytes"] == _json_bytes(
        small_call["payload"]
    )
    assert small_status["last"]["bytes"] < 2_000
    assert small_status["last"]["bytes"] < base64_size


def test_force_notification_during_incremental_sync_triggers_full_followup(
    tmp_path, services
):
    import threading

    paths, store, database = make_env(tmp_path, PARENT_SETTINGS)
    assignment = create_assignment(database, title="原始作业")
    cloud = FakeCloudPush()
    clock = FakeClock()
    started = threading.Event()
    release = threading.Event()

    def blocking_push(url, token, payload, timeout=45.0):
        if payload.get("mode") == "incremental" and not started.is_set():
            started.set()
            assert release.wait(5.0), "test never released the incremental push"
        return cloud(url, token, payload, timeout=timeout)

    service = services(
        make_service(
            paths,
            store,
            database,
            blocking_push,
            clock,
            interval=0.05,
            debounce=0.01,
        )
    )
    service.start()
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline and len(cloud.calls) < 1:
        time.sleep(0.01)
    assert cloud.modes == ["full"]

    # A background edit produces a non-forced incremental push; while it is in
    # flight a forced notification arrives and must trigger a full follow-up.
    rewrite_assignment(database, assignment["id"], title="后台增量")
    assert started.wait(3.0), "incremental background push did not start"
    assert service.notify(force=True) is True
    release.set()
    deadline = time.monotonic() + 4.0
    while time.monotonic() < deadline and len(cloud.calls) < 3:
        time.sleep(0.01)
    assert cloud.modes == ["full", "incremental", "full"]
    assert set(cloud.calls[2]["payload"]) == FULL_KEYS
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline and service.status()["last"].get("mode") != "full":
        time.sleep(0.01)
    assert service.status()["last"]["mode"] == "full"
    assert cloud.assignments[str(assignment["id"])]["title"] == "后台增量"
    service.stop()


def test_hourly_full_setting_is_sanitized_on_load(tmp_path):
    from homework_board.config import DEFAULT_SETTINGS, SettingsStore
    from homework_board.paths import build_paths

    assert DEFAULT_SETTINGS["parent_sync_hourly_full"] is True
    paths = build_paths(tmp_path / "hourly-load")
    paths.settings.write_text(
        json.dumps({"parent_sync_hourly_full": "false"}), encoding="utf-8"
    )
    assert SettingsStore(paths.settings).snapshot()["parent_sync_hourly_full"] is True

    paths.settings.write_text(
        json.dumps({"parent_sync_hourly_full": False}), encoding="utf-8"
    )
    assert SettingsStore(paths.settings).snapshot()["parent_sync_hourly_full"] is False

    paths.settings.write_text(json.dumps({}), encoding="utf-8")
    assert SettingsStore(paths.settings).snapshot()["parent_sync_hourly_full"] is True
