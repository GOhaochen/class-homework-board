# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 BD1BWG
"""Measure typical parent-sync request sizes for v1.4.0 release notes.

Run from the project root (it is not collected by pytest):

    .venv/bin/python tests/measure_parent_sync_payload.py

It builds throw-away assignments/images in a temporary directory, calls the
real ``build_snapshot`` / ``_incremental_payload`` / ``_json_bytes`` helpers and
prints the exact compact-JSON request-body byte counts used for
``parent_sync_last["bytes"]`` (``json.dumps(..., ensure_ascii=False,
separators=(",", ":"))`` encoded as UTF-8).

Images used:
* ``photo``: 1600x1200 blurred noise photo-like picture compressed by
  ``_encode_image`` to about 0.20 MB.
* ``noise``: 1600x1200 raw noise picture compressed to about 0.54 MB.
"""

from __future__ import annotations

import copy
import json
import random
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from PIL import Image, ImageFilter  # noqa: E402

from homework_board.config import SettingsStore  # noqa: E402
from homework_board.db import Database  # noqa: E402
from homework_board.parent_sync import (  # noqa: E402
    DEFAULT_CLASS_NAME,
    ParentSyncService,
    _assignment_index,
    _encode_image,
    _incremental_payload,
    _json_bytes,
    build_snapshot,
)
from homework_board.paths import build_paths  # noqa: E402

FIXED_NOW = None  # populated below
FIXED_SETTINGS = {
    "class_name": "高二（3）班",
    "parent_sync_enabled": True,
    "parent_sync_url": "https://homework.fire-tnt.cn",
    "parent_sync_token": "test-push-token-report-only",
}


def make_photo(path: Path, *, kind: str) -> None:
    """Write a deterministic PNG that compresses to the target JPEG size."""

    if kind == "photo":
        # Low-resolution random pixels upscaled + blurred: a deterministic
        # "photo-like" picture that ``_encode_image`` compresses to ~0.20 MB.
        rng = random.Random(20261228)
        small = Image.frombytes("RGB", (160, 120), rng.randbytes(160 * 120 * 3))
        image = small.resize((1600, 1200), Image.Resampling.BICUBIC).filter(
            ImageFilter.GaussianBlur(3.0)
        )
    elif kind == "noise":
        # Full-resolution deterministic pixel noise: ~0.54 MB after JPEG q78.
        rng = random.Random(20261228)
        image = Image.frombytes("RGB", (1100, 825), rng.randbytes(1100 * 825 * 3))
    else:  # simple graphic (for reference)
        image = Image.linear_gradient("L").resize((1600, 1200)).convert("RGB")
    image.save(path, format="PNG")


def add_assignments(database: Database, count: int) -> list[dict]:
    created = []
    for index in range(count):
        created.append(
            database.create_assignment(
                title=f"第 {index + 1} 项作业：练习册第 {index + 1} 页",
                content=f"完成《练习册》P{index + 1} 第 1—5 题，并背诵古诗。",
                scope="subject",
                subject=("chinese", "math", "english", "physics", "chemistry")[index % 5],
                level="A" if index % 3 == 0 else None,
                due_date="2099-01-01",
                due_time="07:50",
            )
        )
    return created


def build_case(root: Path, *, assignments: int, images: int, kind: str | None, now):
    paths = build_paths(root)
    store = SettingsStore(paths.settings)
    store.update(FIXED_SETTINGS)
    database = Database(paths.db)
    database.initialize()
    created = add_assignments(database, assignments)
    upload_stem = ""
    if images:
        assert kind is not None
        source = paths.uploads / f"{kind}.png"
        if not source.is_file():
            make_photo(source, kind=kind)
        upload_stem = source.name
        for index in range(images):
            database.add_attachment(
                created[index]["id"],
                stored_name=upload_stem,
                original_name=f"作业图片{index + 1}.png",
                mime="image/png",
                size=source.stat().st_size,
                thumb_name=None,
            )
    payload, summary = build_snapshot(database, paths, store.snapshot(), now=now)
    return {
        "paths": paths,
        "store": store,
        "database": database,
        "created": created,
        "payload": payload,
        "summary": summary,
        "bytes": _json_bytes(payload),
    }


def main() -> None:
    from datetime import datetime, timedelta

    now = datetime(2026, 12, 28, 22, 45, tzinfo=__import__("datetime").timezone(timedelta(hours=8)))
    tmp = Path(tempfile.mkdtemp(prefix="parent-sync-size-"))
    jpeg_sizes = {}
    for kind in ("photo", "noise"):
        source = tmp / f"probe-{kind}.png"
        make_photo(source, kind=kind)
        encoded = _encode_image(source)
        assert encoded is not None
        jpeg_sizes[kind] = {
            "jpeg_bytes": len(encoded[0]),
            "base64_chars": (len(encoded[0]) + 2) // 3 * 4,
            "jpeg_mb": round(len(encoded[0]) / 1_000_000, 3),
        }
    report: dict = {
        "now": now.isoformat(timespec="seconds"),
        "encoding": "UTF-8 compact JSON (ensure_ascii=False, separators=(',', ':'))",
        "class_name": FIXED_SETTINGS["class_name"],
        "default_class_name": DEFAULT_CLASS_NAME,
        "images": jpeg_sizes,
    }

    # -- full payload sizes -------------------------------------------------
    full_rows = []
    no_image_bytes = {}
    for count in (5, 10, 15, 25):
        case = build_case(tmp / f"noimg-{count}", assignments=count, images=0, kind=None, now=now)
        no_image_bytes[count] = case["bytes"]
        full_rows.append(
            {
                "scenario": f"{count} assignments, no image",
                "assignments": count,
                "images": 0,
                "bytes": case["bytes"],
                "kb": round(case["bytes"] / 1024, 1),
            }
        )
    # Metadata-only linear fit: bytes(n) ~= alpha * n + beta.
    alpha = (no_image_bytes[25] - no_image_bytes[5]) / 20.0
    beta = no_image_bytes[5] - 5.0 * alpha
    report["metadata_fit"] = {
        "per_assignment_bytes": round(alpha, 1),
        "fixed_bytes": round(beta, 1),
        "formula": "full_bytes ~= fixed_bytes + assignments * per_assignment_bytes + sum(base64_chars(images)) + image_map_overhead",
        "checks": {
            str(count): {
                "measured": no_image_bytes[count],
                "predicted": round(beta + alpha * count),
            }
            for count in (5, 10, 15, 25)
        },
    }

    for kind in ("photo", "noise"):
        for scale, (count, images) in ((1, (5, 1)), (2, (10, 2)), (3, (15, 3)), (5, (25, 5))):
            case = build_case(
                tmp / f"{kind}-{scale}x", assignments=count, images=images, kind=kind, now=now
            )
            full_rows.append(
                {
                    "scenario": f"{scale}x ({count} assignments, {images} x {kind} image)",
                    "scale": scale,
                    "assignments": count,
                    "images": images,
                    "bytes": case["bytes"],
                    "mb": round(case["bytes"] / 1_000_000, 3),
                    "summary_images_bytes_base64": case["summary"]["images_bytes"],
                }
            )
    report["full_payloads"] = full_rows

    # -- incremental payload sizes -----------------------------------------
    # Baseline: 5 assignments, no images; change a single title.
    base = build_case(tmp / "inc-noimg", assignments=5, images=0, kind=None, now=now)
    payload = copy.deepcopy(base["payload"])
    payload["assignments"][0]["title"] = "第 1 项作业：练习册第 1 页（修改）"
    payload["assignments"][0]["updated_at"] = "2026-12-28T22:45:00+08:00"
    baseline = {
        "revision": 1,
        "assignments": _assignment_index(base["payload"])[1],
        "order": _assignment_index(base["payload"])[0],
        "class_name": base["payload"]["class_name"],
    }
    delta = _incremental_payload(baseline, payload)
    report["incremental_single_update_no_image"] = {
        "bytes": _json_bytes(delta),
        "upserts": len(delta["upserts"]),
        "deletes": len(delta["deletes"]),
        "order": len(delta["order"]),
        "images": len(delta["images"]),
    }
    report["incremental_new_assignment_no_image"] = {
        "bytes": _json_bytes(
            _incremental_payload(
                baseline,
                {
                    **base["payload"],
                    "assignments": base["payload"]["assignments"]
                    + [
                        {
                            **base["payload"]["assignments"][0],
                            "id": "999",
                            "title": "新增作业",
                        }
                    ],
                },
            )
        )
    }
    report["incremental_class_name_only"] = {
        "bytes": _json_bytes(
            _incremental_payload(
                baseline, {**base["payload"], "class_name": "高三（1）班"}
            )
        )
    }

    for kind in ("photo", "noise"):
        case = build_case(
            tmp / f"inc-{kind}", assignments=5, images=1, kind=kind, now=now
        )
        order, canonical = _assignment_index(case["payload"])
        inc_baseline = {
            "revision": 1,
            "assignments": canonical,
            "order": order,
            "class_name": case["payload"]["class_name"],
        }
        changed = copy.deepcopy(case["payload"])
        # The payload is in newest-first DB order, so find the image owner by
        # attachment metadata; changing its title makes the image travel with
        # the upsert.
        image_index = next(
            index
            for index, item in enumerate(changed["assignments"])
            if any(attachment.get("is_image") for attachment in item["attachments"])
        )
        changed["assignments"][image_index]["title"] = "带图作业（修改标题）"
        changed["assignments"][image_index]["updated_at"] = "2026-12-28T22:45:00+08:00"
        with_image = _incremental_payload(inc_baseline, changed)
        report[f"incremental_single_update_with_{kind}_image"] = {
            "image_jpeg_bytes": jpeg_sizes[kind]["jpeg_bytes"],
            "image_base64_chars": jpeg_sizes[kind]["base64_chars"],
            "bytes": _json_bytes(with_image),
            "upserts": len(with_image["upserts"]),
            "images": len(with_image["images"]),
        }
        # Changing an assignment without an image must not resend the image.
        other = copy.deepcopy(case["payload"])
        other_index = next(
            index
            for index, item in enumerate(other["assignments"])
            if not any(attachment.get("is_image") for attachment in item["attachments"])
        )
        other["assignments"][other_index]["title"] = "无图作业（修改标题）"
        other["assignments"][other_index]["updated_at"] = "2026-12-28T22:45:00+08:00"
        without_image = _incremental_payload(inc_baseline, other)
        report[f"incremental_single_update_without_image_but_{kind}_exists"] = {
            "bytes": _json_bytes(without_image),
            "upserts": len(without_image["upserts"]),
            "images": len(without_image["images"]),
        }

    # -- service-level verification: last["bytes"] equals request body ------
    service_case = build_case(tmp / "service", assignments=5, images=1, kind="photo", now=now)
    captured = []

    def capture_push(url, token, payload, timeout=None):
        captured.append(
            {
                "mode": payload.get("mode") or "full",
                "bytes": _json_bytes(payload),
                "payload": copy.deepcopy(payload),
            }
        )
        if captured[-1]["mode"] == "incremental":
            return {"ok": True, "mode": "incremental", "revision": len(captured)}
        return {"ok": True, "mode": "full", "revision": len(captured)}

    class ReportClock:
        value = now.timestamp()

        def __call__(self):
            return self.value

    clock = ReportClock()
    service = ParentSyncService(
        service_case["paths"],
        service_case["store"],
        service_case["database"],
        push_func=capture_push,
        clock=clock,
    )
    try:
        full_status = service.sync_now(force=True)
        full_recorded = full_status["last"]["bytes"]
        # Change the image-owning assignment -> incremental with image.
        updated = service_case["database"].get_assignment(
            service_case["created"][0]["id"]
        )
        service_case["database"].update_assignment(
            updated["id"],
            title="带图作业（服务层修改）",
            content=updated["content"],
            scope=updated["scope"],
            subject=updated["subject"],
            level=updated["level"],
            due_date=updated["due_date"],
            due_time=updated["due_time"],
        )
        clock.value += 30
        inc_status = service.sync_now(force=False)
        inc_recorded = inc_status["last"]["bytes"]
    finally:
        service.stop()
    report["service_level_bytes"] = {
        "full_5_assignments_1_photo_last_bytes": full_recorded,
        "full_captured_request_bytes": captured[0]["bytes"],
        "incremental_single_update_with_photo_last_bytes": inc_recorded,
        "incremental_captured_request_bytes": captured[1]["bytes"],
        "full_matches_capture": full_recorded == captured[0]["bytes"],
        "incremental_matches_capture": inc_recorded == captured[1]["bytes"],
        "full_message": full_status["last"]["message"],
        "incremental_message": inc_status["last"]["message"],
    }

    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
