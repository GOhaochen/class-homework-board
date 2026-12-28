# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 BD1BWG
"""Unit tests for the school-side parent portal snapshot sync tool."""

from __future__ import annotations

import json
import sys
import threading
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
PARENT_DIR = ROOT / "cloudflare-parent"
if str(PARENT_DIR / "scripts") not in sys.path:
    sys.path.insert(0, str(PARENT_DIR / "scripts"))
import sync_parent  # noqa: E402

# Relative deadlines keep the snapshot tests stable on any run date:
# the school PC only uploads unexpired homework.
TODAY = date.today()
PHYSICS_DUE = (TODAY + timedelta(days=2)).isoformat()
READING_DUE = (TODAY + timedelta(days=3)).isoformat()
EXPIRED_DUE = (TODAY - timedelta(days=3)).isoformat()


def make_data_dir(tmp_path: Path) -> tuple[Path, object]:
    Database, SettingsStore, resolve_data_dir, _, _ = sync_parent.load_app_modules(ROOT)
    paths = resolve_data_dir(tmp_path)
    SettingsStore(paths.settings).update({"class_name": "高二（3）班"})
    database = Database(paths.db)
    return paths.root, database


def save_image(path: Path, color: tuple[int, int, int], size: tuple[int, int] = (1600, 1200)) -> None:
    image = Image.new("RGB", size, color)
    image.save(path, format="PNG")


def build_sample(tmp_path: Path):
    data_dir, database = make_data_dir(tmp_path)
    uploads = data_dir / "uploads"
    save_image(uploads / "photo.png", (220, 230, 240))
    save_image(uploads / "thumb.jpg", (220, 230, 240), (640, 480))
    first = database.create_assignment(
        title="物理实验报告",
        content="完成实验报告，附数据表格。",
        scope="subject",
        subject="physics",
        level=None,
        due_date=PHYSICS_DUE,
        due_time="07:50",
    )
    database.add_attachment(
        first["id"],
        stored_name="photo.png",
        original_name="实验数据.png",
        mime="image/png",
        size=(uploads / "photo.png").stat().st_size,
        thumb_name="thumb.jpg",
    )
    database.add_attachment(
        first["id"],
        stored_name="notes.pdf",
        original_name="实验讲义.pdf",
        mime="application/pdf",
        size=100,
        thumb_name=None,
    )
    second = database.create_assignment(
        title="寒假阅读清单",
        content="任选一本，800 字读后感。",
        scope="all",
        subject=None,
        level=None,
        due_date=READING_DUE,
        due_time="18:00",
    )
    database.create_assignment(
        title="已截止作业",
        content="旧作业",
        scope="subject",
        subject="math",
        level="A",
        due_date=EXPIRED_DUE,
        due_time="07:50",
    )
    database.set_assignment_locked(second["id"], True)
    return data_dir, database


def test_build_snapshot_shape_and_privacy(tmp_path):
    data_dir, database = build_sample(tmp_path)
    Database, SettingsStore, resolve_data_dir, subject_map, levels = sync_parent.load_app_modules(ROOT)
    paths = resolve_data_dir(data_dir)
    payload, summary = sync_parent.build_snapshot(Database, SettingsStore, paths, subject_map, levels)
    assert payload["schema"] == 1
    assert payload["class_name"] == "高二（3）班"
    assert summary["assignments"] == 2 and summary["images"] == 1
    by_title = {item["title"]: item for item in payload["assignments"]}
    assert "已截止作业" not in by_title
    physics = by_title["物理实验报告"]
    assert physics["scope"] == "subject" and physics["subject_name"] == "物理"
    assert physics["due_date"] == PHYSICS_DUE and physics["due_time"] == "07:50"
    images = [a for a in physics["attachments"] if a["is_image"]]
    assert len(images) == 1 and images[0]["id"] in payload["images"]
    assert payload["images"][images[0]["id"]]["content_type"] == "image/jpeg"
    files = [a for a in physics["attachments"] if not a["is_image"]]
    assert len(files) == 1 and files[0]["name"] == "实验讲义.pdf"
    reading = by_title["寒假阅读清单"]
    assert reading["scope"] == "all" and reading["subject_name"] == "全科"
    assert reading["locked"] is True
    assert "author" not in json.dumps(payload, ensure_ascii=False)
    assert "teacher" not in json.dumps(payload, ensure_ascii=False).lower()


def test_image_is_compressed_to_jpeg(tmp_path):
    data_dir, _ = build_sample(tmp_path)
    Database, SettingsStore, resolve_data_dir, subject_map, levels = sync_parent.load_app_modules(ROOT)
    paths = resolve_data_dir(data_dir)
    payload, _ = sync_parent.build_snapshot(Database, SettingsStore, paths, subject_map, levels)
    encoded = next(iter(payload["images"].values()))["data"]
    import base64
    raw = base64.b64decode(encoded)
    assert raw[:3] == b"\xff\xd8\xff"
    assert len(raw) < (data_dir / "uploads" / "photo.png").stat().st_size


def test_payload_hash_ignores_generated_at(tmp_path):
    data_dir, _ = build_sample(tmp_path)
    Database, SettingsStore, resolve_data_dir, subject_map, levels = sync_parent.load_app_modules(ROOT)
    paths = resolve_data_dir(data_dir)
    first, _ = sync_parent.build_snapshot(Database, SettingsStore, paths, subject_map, levels)
    second, _ = sync_parent.build_snapshot(Database, SettingsStore, paths, subject_map, levels)
    second["generated_at"] = "2030-01-01T00:00:00+08:00"
    assert sync_parent.payload_hash(first) == sync_parent.payload_hash(second)


def test_expired_boundary_and_no_due_kept(tmp_path):
    """Only unexpired homework is uploaded; date-only keeps the whole day."""
    from datetime import datetime

    data_dir, database = make_data_dir(tmp_path)
    database.create_assignment(
        title="今天稍晚截止", content="", scope="all", subject=None, level=None,
        due_date="2026-12-27", due_time="21:00",
    )
    database.create_assignment(
        title="今天已过截止", content="", scope="all", subject=None, level=None,
        due_date="2026-12-27", due_time="15:00",
    )
    database.create_assignment(
        title="只有日期今天", content="", scope="all", subject=None, level=None,
        due_date="2026-12-27", due_time=None,
    )
    database.create_assignment(
        title="无截止日期", content="", scope="all", subject=None, level=None,
        due_date=None, due_time=None,
    )
    assert sync_parent.is_expired_assignment(
        {"due_date": "2026-12-27", "due_time": "15:00"},
        datetime(2026, 12, 27, 15, 0).astimezone(),
    )
    assert not sync_parent.is_expired_assignment(
        {"due_date": "2026-12-27", "due_time": "15:01"},
        datetime(2026, 12, 27, 15, 0).astimezone(),
    )
    assert not sync_parent.is_expired_assignment(
        {"due_date": "2026-12-27", "due_time": ""},
        datetime(2026, 12, 27, 23, 59).astimezone(),
    )
    assert sync_parent.is_expired_assignment(
        {"due_date": "2026-12-27", "due_time": ""},
        datetime(2026, 12, 28, 0, 0).astimezone(),
    )
    Database, SettingsStore, resolve_data_dir, subject_map, levels = sync_parent.load_app_modules(ROOT)
    paths = resolve_data_dir(data_dir)
    payload, summary = sync_parent.build_snapshot(
        Database, SettingsStore, paths, subject_map, levels,
        now=datetime(2026, 12, 27, 16, 0).astimezone(),
    )
    titles = {item["title"] for item in payload["assignments"]}
    assert titles == {"今天稍晚截止", "只有日期今天", "无截止日期"}
    assert summary["assignments"] == 3


class _PushHandler(BaseHTTPRequestHandler):
    received: list[dict] = []
    status = 200

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length).decode("utf-8"))
        type(self).received.append({"path": self.path, "auth": self.headers.get("Authorization"), "body": body})
        status = type(self).status
        if status != 200:
            payload = {"error": "unauthorized"}
        else:
            payload = {"ok": True, "assignments": len(body["assignments"]), "images": len(body["images"])}
        data = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):  # noqa: D401
        return


@pytest.fixture()
def push_server():
    _PushHandler.received = []
    _PushHandler.status = 200
    server = ThreadingHTTPServer(("127.0.0.1", 0), _PushHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}", _PushHandler
    finally:
        server.shutdown()
        server.server_close()


def test_main_pushes_and_skips_unchanged(tmp_path, push_server, monkeypatch):
    data_dir, _ = build_sample(tmp_path)
    url, handler = push_server
    monkeypatch.setattr(sync_parent, "DEFAULT_URL", url)
    args = [
        "--app-root", str(ROOT),
        "--data-dir", str(data_dir),
        "--url", url,
        "--token", "test-push-token-123456",
        "--force",
    ]
    assert sync_parent.main(args) == 0
    assert len(handler.received) == 1
    assert handler.received[0]["path"] == "/api/push"
    assert handler.received[0]["auth"] == "Bearer test-push-token-123456"
    assert len(handler.received[0]["body"]["assignments"]) == 2
    # Same content and fresh state: skip.
    assert sync_parent.main([a for a in args if a != "--force"]) == 0
    assert len(handler.received) == 1
    # Force pushes again.
    assert sync_parent.main(args) == 0
    assert len(handler.received) == 2


def test_main_does_not_record_state_on_failure(tmp_path, push_server, monkeypatch):
    data_dir, _ = build_sample(tmp_path)
    url, handler = push_server
    handler.status = 401
    state_path = data_dir / "parent-sync-state.json"
    code = sync_parent.main([
        "--app-root", str(ROOT), "--data-dir", str(data_dir),
        "--url", url, "--token", "wrong-token-123456", "--force",
    ])
    assert code == 1
    assert not state_path.exists()


def test_save_config_and_dry_run(tmp_path, capsys):
    data_dir, _ = build_sample(tmp_path)
    config_path = data_dir / "parent-sync.json"
    assert sync_parent.main([
        "--app-root", str(ROOT), "--data-dir", str(data_dir),
        "--url", "https://homework.fire-tnt.cn", "--token", "token-123456789",
        "--save-config",
    ]) == 1  # save succeeds, then tries to push and fails (no network use in CI? we stop by no URL)
    saved = json.loads(config_path.read_text(encoding="utf-8"))
    assert saved["url"] == "https://homework.fire-tnt.cn"
    assert saved["push_token"] == "token-123456789"
    # dry-run does not require token and does not contact network
    assert sync_parent.main([
        "--app-root", str(ROOT), "--data-dir", str(data_dir), "--dry-run",
    ]) == 0
    output = capsys.readouterr().out
    assert '"assignments": 2' in output and '"images": 1' in output
