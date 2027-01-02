# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 BD1BWG
"""In-app sync to the read-only Cloudflare three-party review portal.

This module is the in-process counterpart of
``cloudflare-parent/scripts/sync_parent.py``: it reads the same SQLite database
and uploads directory, builds a privacy-preserving snapshot, compresses images
to JPEG, and POSTs the snapshot to ``{url}/api/push`` with
``Authorization: Bearer <PUSH_TOKEN>``.

Public entry points
-------------------
``build_snapshot(database, paths, settings)``
    Return ``(payload, summary)`` without modifying the database or files.
    Overdue assignments are omitted (the parent portal only shows homework
    that can still be handed in; see ``_is_overdue``).
``push_snapshot(url, token, payload, *, timeout=45.0)``
    Upload one snapshot and return the decoded JSON response.
``ParentSyncService``
    Background scheduler used by the desktop app: full pushes on start, manual
    sync and configuration changes; incremental pushes after local edits; an
    optional hourly full recalibration; debounced wakes; manual ``sync_now()``
    and a token-free ``status()``.

Security invariants
-------------------
The push token is never returned by ``status()``, never written into
``settings["parent_sync_last"]``, never logged and never included in exception
messages.  ``_scrub`` removes literal tokens as well as ``Authorization`` /
``Bearer`` fragments from any diagnostic text, and error bodies are truncated.
The snapshot itself only carries the fields the parent page needs: teacher
``author`` metadata, attachment storage names and student/parent data are
never included.
"""

from __future__ import annotations

import base64
import copy
import hashlib
import inspect
import io
import json
import logging
import re
import socket
import threading
import time
import urllib.error
import urllib.request
from datetime import date, datetime, time as datetime_time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Mapping
from urllib.parse import quote

from .config import validate_parent_sync_url
from .constants import DEFAULT_PARENT_SYNC_URL, LEVELS, SUBJECT_BY_KEY

if TYPE_CHECKING:  # pragma: no cover - typing only
    from .config import SettingsStore
    from .db import Database
    from .paths import DataPaths

LOGGER = logging.getLogger(__name__)

#: Default parent portal origin (Cloudflare Pages deployment).
DEFAULT_PARENT_URL = DEFAULT_PARENT_SYNC_URL

# Cloudflare's bot-signature rules answer Python-urllib's default User-Agent
# with HTTP 403 / error 1010, so a descriptive UA is mandatory.  Keep this in
# sync with cloudflare-parent/scripts/sync_parent.py (verified in production).
USER_AGENT = "ClassHomeworkBoard-ParentSync/1.0"
DEFAULT_CLASS_NAME = "班级作业板"

# Image compression mirrors cloudflare-parent/scripts/sync_parent.py so the
# parent page receives predictable, small JPEG previews.
IMAGE_MAX_EDGE = 1280
IMAGE_QUALITY = 78
IMAGE_MIN_QUALITY = 45
# Keep every uploaded image under push.js's per-image 3 MB cap.
MAX_IMAGE_BYTES = 2_800_000
MAX_IMAGES = 60
# push.js rejects snapshots with more than 300 assignments; keep the newest.
MAX_ASSIGNMENTS = 300
# push.js rejects request bodies above 25 MB; images are trimmed if needed.
MAX_BODY_BYTES = 25 * 1024 * 1024

DEFAULT_INTERVAL = 60.0
#: Periodic full recalibration interval.  ``parent_sync_hourly_full`` can turn
#: the hourly full push off; when it is on, an unchanged board is re-uploaded
#: in full once the last full push is this old.
DEFAULT_FULL_INTERVAL = 3600.0
#: Backward-compatible alias for the old 4-hour ``max_age`` argument.  The
#: ``max_age`` constructor argument now maps to ``full_interval`` so existing
#: callers keep working while the default refresh cadence is hourly.
DEFAULT_MAX_AGE = DEFAULT_FULL_INTERVAL
DEFAULT_TIMEOUT = 45.0
DEFAULT_DEBOUNCE = 1.5

MESSAGE_MAX_LENGTH = 300
_ERROR_BODY_LIMIT = 8_192
_RESPONSE_BODY_LIMIT = 256 * 1024
_ERROR_DETAIL_MAX_LENGTH = 200

ALL_SUBJECT = {
    "key": "",
    "name": "全科",
    "short": "全",
    "color": "#84602f",
    "soft": "#f3e6ce",
}
FALLBACK_SUBJECT = {
    "key": "",
    "name": "作业",
    "color": "#1d4e42",
    "soft": "#e8efe9",
}

# Diagnostic scrubbing.  ``Authorization:`` headers and ``Bearer`` credentials
# are removed before any literal token replacement so a scrubbed message never
# contains the secret or the header structure it came from.
_AUTHORIZATION_RE = re.compile(
    r"(?i)\bauthorization\b[\"']?\s*[:=]\s*[\"']?(?:bearer\s+)?[^\s,;\"']+"
)
_BEARER_RE = re.compile(r"(?i)\bbearer\s+[^\s,;\"']+|\bbearer\b")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_WHITESPACE_RE = re.compile(r"\s+")
_LOOSE_TIME_RE = re.compile(r"^([0-9]{1,2}):([0-9]{2})$")


class ParentSyncError(RuntimeError):
    """Raised when a snapshot cannot be built or pushed to the parent portal."""

    def __init__(
        self,
        message: str,
        *,
        status: int | None = None,
        code: str = "",
        detail: str = "",
        revision: int | None = None,
    ) -> None:
        super().__init__(message)
        #: HTTP status code when the failure came from an HTTP error response.
        self.status = status
        #: Machine-readable error code from the response body (e.g. ``revision_conflict``).
        self.code = code
        #: Scrubbed human-readable detail parsed from the response body.
        self.detail = detail
        #: Snapshot revision reported by a 409 response, when present.
        self.revision = revision


def _scrub(text: object, token: str = "") -> str:
    """Return *text* as a single-line, truncated diagnostic without secrets.

    Literal token occurrences (raw, URL-encoded and JSON-escaped) as well as
    ``Authorization`` headers and ``Bearer`` credentials are replaced by
    ``***``.  The result is at most :data:`MESSAGE_MAX_LENGTH` characters and is
    safe to persist in ``parent_sync_last`` or write to a log file.
    """

    message = "" if text is None else str(text)
    message = _AUTHORIZATION_RE.sub("***", message)
    message = _BEARER_RE.sub("***", message)
    secret = str(token or "").strip()
    if secret:
        variants = {secret}
        quoted = quote(secret, safe="")
        if quoted:
            variants.add(quoted)
        escaped = json.dumps(secret, ensure_ascii=False)[1:-1]
        if escaped:
            variants.add(escaped)
        for variant in sorted(variants, key=len, reverse=True):
            if variant:
                message = message.replace(variant, "***")
    message = _CONTROL_RE.sub(" ", message)
    message = _WHITESPACE_RE.sub(" ", message).strip()
    if len(message) > MESSAGE_MAX_LENGTH:
        message = message[: MESSAGE_MAX_LENGTH - 1].rstrip() + "…"
    return message


def _encode_image(source: Path) -> tuple[bytes, str] | None:
    """Compress a local image to a parent-friendly JPEG.

    Returns ``(jpeg_bytes, "image/jpeg")`` or ``None`` when Pillow cannot read
    the file or the result cannot be squeezed below :data:`MAX_IMAGE_BYTES`.
    """

    try:
        from PIL import Image, ImageOps  # noqa: PLC0415 - optional at import time
    except Exception:  # pragma: no cover - Pillow is a runtime dependency
        return None
    try:
        with Image.open(source) as opened:
            image = ImageOps.exif_transpose(opened)
            if image.mode in ("RGBA", "LA") or (
                image.mode == "P" and "transparency" in image.info
            ):
                rgba = image.convert("RGBA")
                canvas = Image.new("RGB", rgba.size, (255, 253, 248))
                canvas.paste(rgba, mask=rgba.split()[-1])
                image = canvas
            else:
                image = image.convert("RGB")
            image.thumbnail((IMAGE_MAX_EDGE, IMAGE_MAX_EDGE), Image.Resampling.LANCZOS)
            quality = IMAGE_QUALITY
            while True:
                buffer = io.BytesIO()
                image.save(
                    buffer,
                    format="JPEG",
                    quality=quality,
                    optimize=True,
                    progressive=True,
                )
                data = buffer.getvalue()
                if len(data) <= MAX_IMAGE_BYTES:
                    return data, "image/jpeg"
                if quality <= IMAGE_MIN_QUALITY:
                    # Too large even at the lowest quality: never upload an
                    # image that push.js would reject for exceeding 3 MB.
                    return None
                quality -= 8
    except Exception:
        return None


def _encoded_image_for(
    uploads: Path, attachment: Mapping[str, Any]
) -> tuple[bytes, str] | None:
    """Pick the best local file for an image attachment (thumb, then original)."""

    for field in ("thumb_name", "stored_name"):
        raw_name = attachment.get(field)
        if not isinstance(raw_name, str) or not raw_name.strip():
            continue
        basename = Path(raw_name.replace("\\", "/")).name
        if not basename or basename in {".", ".."}:
            continue
        candidate = uploads / basename
        try:
            if not candidate.is_file():
                continue
        except OSError:  # pragma: no cover - defensive
            continue
        encoded = _encode_image(candidate)
        if encoded is not None:
            return encoded
    return None


def _json_bytes(value: object) -> int:
    """Exact UTF-8 size of ``json.dumps(value, ensure_ascii=False)`` compact."""

    return len(
        json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    )


def _local_naive(now: datetime | None = None) -> datetime:
    """Return *now* (or the current local time) as a naive local wall clock."""

    current = now if now is not None else datetime.now().astimezone()
    if current.tzinfo is not None:
        current = current.astimezone().replace(tzinfo=None)
    return current


def _is_overdue(assignment: Mapping[str, Any], now: datetime | None = None) -> bool:
    """Whether an assignment's deadline has already been reached.

    Mirrors :func:`homework_board.exporter.is_overdue` so the board, printed
    exports and parent page agree:

    * ``due_date`` + ``due_time``: overdue once that local date/time is reached
      (the deadline instant itself counts as overdue).
    * ``due_date`` only (or an unparseable time): overdue from the next local
      calendar day, i.e. still visible through 23:59:59 of the due date.
    * No or invalid ``due_date``: never overdue (kept in the snapshot).
    """

    raw_date = str(assignment.get("due_date") or "").strip()
    if not raw_date:
        return False
    try:
        due_day = date.fromisoformat(raw_date)
    except ValueError:
        return False
    current = _local_naive(now)
    raw_time = str(assignment.get("due_time") or "").strip()
    if raw_time:
        match = _LOOSE_TIME_RE.fullmatch(raw_time)
        if match is not None:
            hour, minute = int(match.group(1)), int(match.group(2))
            if 0 <= hour <= 23 and 0 <= minute <= 59:
                return datetime.combine(due_day, datetime_time(hour, minute)) <= current
    return due_day < current.date()


def build_snapshot(
    database: Database,
    paths: DataPaths,
    settings: Mapping[str, Any],
    *,
    now: datetime | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build the read-only parent snapshot and its summary.

    ``database`` is a :class:`homework_board.db.Database`, ``paths`` the
    :class:`homework_board.paths.DataPaths` layout and ``settings`` a
    :meth:`SettingsStore.snapshot` mapping.  Nothing in the database or uploads
    folder is modified.

    The payload matches ``cloudflare-parent/functions/api/push.js``::

        {
          "schema": 1,
          "class_name": "...",
          "generated_at": "ISO-8601",
          "assignments": [{...15 normalized fields...}],
          "images": {"<attachment id>": {"data": "<base64>", "content_type": "image/jpeg"}}
        }

    Already-overdue assignments (see :func:`_is_overdue`) are omitted together
    with their images: the parent page only shows homework that can still be
    handed in.  Locked assignments are kept.  Only teacher ``author`` metadata,
    storage paths and student/parent data are omitted.  Every image is
    re-encoded as JPEG (at most 1280 px and 2.8 MB); at most 60 images are
    attached; image data is trimmed at the end if the serialized request would
    exceed the 25 MB server limit.

    Returns ``(payload, summary)`` where ``summary`` contains ``assignments``,
    ``images`` and ``images_bytes`` (base64 size, as in ``sync_parent.py``).
    """

    settings_map: Mapping[str, Any] = settings if isinstance(settings, Mapping) else {}
    class_name = str(settings_map.get("class_name") or "").strip() or DEFAULT_CLASS_NAME
    assignments = database.list_assignments()
    if not isinstance(assignments, list):
        assignments = list(assignments or [])
    uploads = Path(paths.uploads)
    level_names = {str(item["key"]): str(item["name"]) for item in LEVELS}

    normalized: list[dict[str, Any]] = []
    images: dict[str, dict[str, str]] = {}
    image_items: dict[str, dict[str, Any]] = {}
    image_order: list[str] = []

    for assignment in assignments:
        if len(normalized) >= MAX_ASSIGNMENTS:
            break
        if not isinstance(assignment, Mapping):
            continue
        if _is_overdue(assignment, now):
            # The parent portal must not show homework after its deadline.
            continue
        scope = "all" if assignment.get("scope") == "all" else "subject"
        if scope == "all":
            meta: Mapping[str, Any] = ALL_SUBJECT
        else:
            meta = SUBJECT_BY_KEY.get(
                str(assignment.get("subject") or ""), FALLBACK_SUBJECT
            )
        raw_attachments = assignment.get("attachments") or []
        if not isinstance(raw_attachments, list):
            raw_attachments = []

        attachments: list[dict[str, Any]] = []
        for attachment in raw_attachments:
            if not isinstance(attachment, Mapping):
                continue
            attachment_id = str(attachment.get("id", ""))
            if not attachment_id:
                continue
            item: dict[str, Any] = {
                "id": attachment_id,
                "name": str(attachment.get("original_name") or "附件")[:160],
                "is_image": False,
            }
            mime = str(attachment.get("mime") or "").lower()
            if (
                mime.startswith("image/")
                and attachment_id not in images
                and len(image_order) < MAX_IMAGES
            ):
                encoded = _encoded_image_for(uploads, attachment)
                if encoded is not None:
                    data, content_type = encoded
                    images[attachment_id] = {
                        "data": base64.b64encode(data).decode("ascii"),
                        "content_type": content_type,
                    }
                    image_items[attachment_id] = item
                    image_order.append(attachment_id)
                    item["is_image"] = True
            attachments.append(item)

        normalized.append(
            {
                "id": str(assignment.get("id", "")),
                "title": str(assignment.get("title") or "")[:120],
                "content": str(assignment.get("content") or ""),
                "scope": scope,
                "subject_key": str(meta.get("key", "")) if scope == "subject" else "",
                "subject_name": str(meta.get("name", "作业")) if scope == "subject" else "全科",
                "subject_color": str(meta.get("color", "#1d4e42")),
                "subject_soft": str(meta.get("soft", "#e8efe9")),
                "level_name": level_names.get(str(assignment.get("level") or ""), ""),
                "due_date": str(assignment.get("due_date") or ""),
                "due_time": str(assignment.get("due_time") or ""),
                "locked": bool(assignment.get("locked")),
                "created_at": str(assignment.get("created_at") or ""),
                "updated_at": str(assignment.get("updated_at") or ""),
                "attachments": attachments,
            }
        )

    generated_at = (now or datetime.now()).astimezone().isoformat(timespec="seconds")
    payload: dict[str, Any] = {
        "schema": 1,
        "class_name": class_name,
        "generated_at": generated_at,
        "assignments": normalized,
        "images": images,
    }

    # "超限保护" for the 25 MB request-body cap: measure the serialized request
    # (base64 is plain ASCII, so size = metadata + sum(base64 lengths)) and drop
    # trailing images until it fits.  The dropped attachments stay in the
    # snapshot as non-image files so parents still see their names.
    if images:
        metadata = {
            "schema": payload["schema"],
            "class_name": payload["class_name"],
            "generated_at": payload["generated_at"],
            "assignments": normalized,
            "images": {
                key: {"data": "", "content_type": value["content_type"]}
                for key, value in images.items()
            },
        }
        body_bytes = _json_bytes(metadata) + sum(
            len(value["data"]) for value in images.values()
        )
        while image_order and body_bytes > MAX_BODY_BYTES:
            image_id = image_order.pop()
            removed = images.pop(image_id)
            item = image_items.pop(image_id, None)
            if item is not None:
                item["is_image"] = False
            body_bytes -= len(removed["data"])

    summary = {
        "assignments": len(normalized),
        "images": len(images),
        "images_bytes": sum(len(value["data"]) for value in images.values()),
    }
    return payload, summary


def payload_hash(payload: Mapping[str, Any]) -> str:
    """Stable SHA-256 of a payload, ignoring the volatile ``generated_at``."""

    clone = {key: value for key, value in payload.items() if key != "generated_at"}
    canonical = json.dumps(
        clone, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def _token_fingerprint(token: str) -> str:
    """Short non-reversible identifier used only for in-memory change tracking."""

    return hashlib.sha256(("parent-sync-token:" + token).encode("utf-8")).hexdigest()[:16]


# -- incremental sync helpers ------------------------------------------------
#: Values accepted for ``parent_sync_last["mode"]``.
SYNC_MODES = ("full", "incremental", "skipped")
#: HTTP statuses that mean "this server cannot apply an incremental push"
#: (old server 400/404/405 or a stale/missing snapshot 409).
FALLBACK_HTTP_STATUSES = frozenset({400, 404, 405, 409})


def _canonical_assignment(assignment: Mapping[str, Any]) -> str:
    """Canonical JSON for one normalized assignment (stable across key order)."""

    return json.dumps(assignment, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _assignment_index(payload: Mapping[str, Any]) -> tuple[list[str], dict[str, str]]:
    """Return ``(order, {id: canonical_json})`` for a snapshot payload."""

    order: list[str] = []
    canonical: dict[str, str] = {}
    assignments = payload.get("assignments")
    if not isinstance(assignments, list):
        return order, canonical
    for item in assignments:
        if not isinstance(item, Mapping):
            continue
        assignment_id = str(item.get("id", ""))
        if not assignment_id or assignment_id in canonical:
            continue
        order.append(assignment_id)
        canonical[assignment_id] = _canonical_assignment(item)
    return order, canonical


def _incremental_payload(
    baseline: Mapping[str, Any], full_payload: Mapping[str, Any]
) -> dict[str, Any]:
    """Diff *full_payload* against the last successful snapshot *baseline*.

    Produces the wire payload understood by ``cloudflare-parent/functions/api/push.js``:
    ``upserts`` are new/changed assignments (by canonical JSON, including
    ``updated_at``), ``deletes`` are ids that disappeared, ``order`` is the
    current active order, and ``images`` only carries images referenced by the
    upserted assignments (taken from the full snapshot's ``images`` map).
    """

    order, canonical = _assignment_index(full_payload)
    previous_raw = baseline.get("assignments")
    previous: Mapping[str, Any] = previous_raw if isinstance(previous_raw, Mapping) else {}
    previous_order_raw = baseline.get("order")
    if isinstance(previous_order_raw, list):
        previous_order = [str(item) for item in previous_order_raw]
    else:  # pragma: no cover - defensive for hand-built baselines
        previous_order = list(previous.keys())

    upsert_ids = [
        assignment_id
        for assignment_id in order
        if str(previous.get(assignment_id, "")) != canonical[assignment_id]
    ]
    current_ids = set(order)
    deletes: list[str] = []
    seen_deletes: set[str] = set()
    for assignment_id in [*previous_order, *previous.keys()]:
        if assignment_id in current_ids or assignment_id in seen_deletes:
            continue
        deletes.append(assignment_id)
        seen_deletes.add(assignment_id)

    assignments_by_id: dict[str, Mapping[str, Any]] = {}
    raw_assignments = full_payload.get("assignments")
    if isinstance(raw_assignments, list):
        for item in raw_assignments:
            if isinstance(item, Mapping):
                assignments_by_id.setdefault(str(item.get("id", "")), item)
    upserts = [
        dict(assignments_by_id[assignment_id])
        for assignment_id in upsert_ids
        if assignment_id in assignments_by_id
    ]

    full_images = full_payload.get("images")
    images: dict[str, Any] = {}
    if isinstance(full_images, Mapping):
        for item in upserts:
            attachments = item.get("attachments")
            if not isinstance(attachments, list):
                continue
            for attachment in attachments:
                if not isinstance(attachment, Mapping) or not attachment.get("is_image"):
                    continue
                attachment_id = str(attachment.get("id", ""))
                if (
                    attachment_id
                    and attachment_id in full_images
                    and attachment_id not in images
                ):
                    images[attachment_id] = full_images[attachment_id]

    base_revision = baseline.get("revision")
    if (
        isinstance(base_revision, bool)
        or not isinstance(base_revision, int)
        or base_revision < 0
    ):
        raise ParentSyncError("推送失败：增量同步缺少有效的基础版本号。")
    return {
        "schema": 1,
        "mode": "incremental",
        "base_revision": base_revision,
        "class_name": str(full_payload.get("class_name") or ""),
        "generated_at": str(full_payload.get("generated_at") or ""),
        "upserts": upserts,
        "deletes": deletes,
        "order": order,
        "images": images,
    }


def _response_revision(response: Mapping[str, Any] | None) -> int | None:
    """Snapshot revision from a push response, or ``None`` for old servers."""

    if not isinstance(response, Mapping):
        return None
    value = response.get("revision")
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _snapshot_changed(
    baseline: Mapping[str, Any], full_payload: Mapping[str, Any]
) -> bool:
    """Whether *full_payload* differs from *baseline* in any sync-relevant way.

    Compares assignment canonical JSON, the active id order, deletions and the
    class name without needing a server revision (so old deployments can still
    skip unchanged content and fall back to a full push when something
    changed).
    """

    order, canonical = _assignment_index(full_payload)
    previous_raw = baseline.get("assignments")
    previous: Mapping[str, Any] = previous_raw if isinstance(previous_raw, Mapping) else {}
    if set(previous.keys()) != set(canonical.keys()):
        return True
    for assignment_id, encoded in canonical.items():
        if str(previous.get(assignment_id, "")) != encoded:
            return True
    previous_order_raw = baseline.get("order")
    if isinstance(previous_order_raw, list):
        previous_order = [str(item) for item in previous_order_raw]
    else:  # pragma: no cover - defensive for hand-built baselines
        previous_order = list(previous.keys())
    if previous_order != order:
        return True
    return str(full_payload.get("class_name") or "") != str(
        baseline.get("class_name") or ""
    )


def _format_approx_bytes(size: int) -> str:
    """Human-friendly ``约 X KB`` for the status message."""

    size = max(0, int(size))
    kilobytes = size / 1024.0
    if kilobytes < 10.0:
        return f"约 {kilobytes:.1f} KB"
    return f"约 {kilobytes:.0f} KB"


def _error_detail(raw: bytes, token: str) -> str:
    """Extract a safe, truncated error detail from an HTTP error response body."""

    text = raw.decode("utf-8", errors="replace").strip()
    if not text:
        return ""
    parsed: Any = None
    try:
        parsed = json.loads(text)
    except ValueError:
        parsed = None
    detail = ""
    if isinstance(parsed, dict):
        for key in ("message", "error", "detail"):
            value = parsed.get(key)
            if isinstance(value, str) and value.strip():
                detail = value.strip()
                break
    if not detail:
        detail = text
    return _scrub(detail, token)[:_ERROR_DETAIL_MAX_LENGTH]


def push_snapshot(
    url: str,
    token: str,
    payload: Mapping[str, Any],
    *,
    timeout: float = DEFAULT_TIMEOUT,
) -> dict[str, Any]:
    """POST *payload* to ``{url}/api/push`` and return the decoded JSON response.

    Sends ``Authorization: Bearer <token>``, ``Content-Type: application/json``,
    ``Accept: application/json`` and a ``ClassHomeworkBoard-ParentSync`` user
    agent.  Every HTTP, network, timeout, serialization or invalid-response
    condition raises :class:`ParentSyncError` with a scrubbed, truncated
    message that never contains the token or authorization headers.
    """

    secret = str(token or "").strip()
    if not secret:
        raise ParentSyncError("推送失败：缺少推送令牌，无法同步到三方共阅。")
    if any(character.isspace() for character in secret):
        raise ParentSyncError("推送失败：推送令牌格式不正确。")

    try:
        base_url = validate_parent_sync_url(str(url or ""))
    except ValueError as error:
        raise ParentSyncError(
            _scrub(f"推送失败：三方共阅地址无效：{error}", secret)
        ) from None
    endpoint = base_url + "/api/push"

    if not isinstance(payload, Mapping):
        raise ParentSyncError("推送失败：快照数据格式不正确。")
    try:
        body = json.dumps(
            dict(payload), ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")
    except (TypeError, ValueError) as error:
        raise ParentSyncError(
            _scrub(f"推送失败：快照数据无法序列化：{error}", secret)
        ) from None
    if len(body) > MAX_BODY_BYTES:
        raise ParentSyncError(
            "推送失败：快照超过 25 MB 上限，请减少图片或附件后重试。"
        )

    timeout_value = float(timeout)
    if timeout_value <= 0:
        timeout_value = DEFAULT_TIMEOUT

    request = urllib.request.Request(
        endpoint,
        data=body,
        method="POST",
        headers={
            "Authorization": f"Bearer {secret}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        },
    )

    try:
        with urllib.request.urlopen(request, timeout=timeout_value) as response:
            raw = response.read(_RESPONSE_BODY_LIMIT)
    except urllib.error.HTTPError as error:
        raw_error = b""
        try:
            raw_error = error.read(_ERROR_BODY_LIMIT)
        except Exception:
            raw_error = b""
        finally:
            try:
                error.close()
            except Exception:
                pass
        code = int(getattr(error, "code", 0) or 0)
        detail = _error_detail(raw_error, secret)
        error_code = ""
        reported_revision: int | None = None
        try:
            parsed_error = json.loads(raw_error.decode("utf-8", errors="replace"))
        except ValueError:
            parsed_error = None
        if isinstance(parsed_error, dict):
            raw_code = parsed_error.get("error") or parsed_error.get("code")
            if isinstance(raw_code, str) and raw_code.strip():
                error_code = _scrub(raw_code, secret)[:64]
            raw_revision = parsed_error.get("revision")
            if (
                isinstance(raw_revision, int)
                and not isinstance(raw_revision, bool)
                and raw_revision >= 0
            ):
                reported_revision = raw_revision
        if not detail:
            detail = _scrub(str(getattr(error, "reason", "") or ""), secret)
        message = (
            f"推送失败：HTTP {code}：{detail}" if detail else f"推送失败：HTTP {code}。"
        )
        raise ParentSyncError(
            _scrub(message, secret),
            status=code,
            code=error_code,
            detail=detail,
            revision=reported_revision,
        ) from None
    except urllib.error.URLError as error:
        reason = error.reason
        if isinstance(reason, (TimeoutError, socket.timeout)):
            raise ParentSyncError(
                _scrub(
                    f"推送失败：连接三方共阅服务超时（{timeout_value:g} 秒）。", secret
                )
            ) from None
        detail = _scrub(str(reason or ""), secret) or "网络不可用"
        raise ParentSyncError(
            _scrub(f"推送失败：无法连接三方共阅服务：{detail}", secret)
        ) from None
    except (TimeoutError, socket.timeout):
        raise ParentSyncError(
            _scrub(
                f"推送失败：连接三方共阅服务超时（{timeout_value:g} 秒）。", secret
            )
        ) from None
    except OSError as error:
        detail = _scrub(str(error) or type(error).__name__, secret)
        raise ParentSyncError(
            _scrub(f"推送失败：无法连接三方共阅服务：{detail}", secret)
        ) from None
    except Exception as error:  # noqa: BLE001 - never expose raw network internals
        detail = _scrub(str(error) or type(error).__name__, secret)
        raise ParentSyncError(_scrub(f"推送失败：{detail}", secret)) from None

    text = raw.decode("utf-8", errors="replace").strip()
    if not text:
        return {"ok": True}
    try:
        data = json.loads(text)
    except ValueError:
        raise ParentSyncError(
            _scrub("推送失败：三方共阅服务返回的响应不是合法 JSON。", secret)
        ) from None
    if isinstance(data, dict):
        return data
    return {"ok": True}


def _normalize_last(raw: Any) -> dict[str, Any]:
    """Normalize a persisted ``parent_sync_last`` mapping for the UI.

    Older (v1.3.x) records have neither ``mode`` nor ``bytes``: a skipped
    record becomes ``mode="skipped"``, a legacy success was a full upload and
    becomes ``mode="full"``, and legacy failures keep ``mode=""``.  Missing
    byte counts default to ``0``.
    """

    if not isinstance(raw, Mapping) or not raw:
        return {}

    def _as_int(value: Any) -> int:
        if isinstance(value, bool):
            return 0
        try:
            return max(0, int(value))
        except (TypeError, ValueError):
            return 0

    skipped = bool(raw.get("skipped", False))
    ok = bool(raw.get("ok", False))
    raw_mode = raw.get("mode")
    mode = raw_mode if raw_mode in SYNC_MODES else ""
    if not mode:
        if skipped:
            mode = "skipped"
        elif ok:
            mode = "full"
    return {
        "at": str(raw.get("at") or ""),
        "ok": ok,
        "message": str(raw.get("message") or ""),
        "assignments": _as_int(raw.get("assignments", 0)),
        "images": _as_int(raw.get("images", 0)),
        "skipped": skipped,
        "mode": mode,
        "bytes": _as_int(raw.get("bytes", 0)),
    }


class ParentSyncService:
    """Threaded scheduler that keeps the three-party review snapshot up to date.

    The background thread (named ``parent-sync``) wakes every ``interval``
    seconds or whenever :meth:`notify` is called.  Wakes are debounced by
    ``debounce`` seconds (1.5 s by default; shortened automatically for very
    small test intervals) so a burst of edits results in a single push.

    Sync strategy:

    * Full pushes are used on start (first sync after launch), for manual
      ``sync_now(force=True)`` / ``notify(force=True)`` calls, after a
      configuration/token/URL change, when no in-memory baseline exists, and
      for the optional hourly full recalibration (``parent_sync_hourly_full``,
      on by default, every ``full_interval`` seconds which defaults to 3600).
    * Ordinary changes are pushed incrementally: the current full snapshot is
      diffed against the last successful snapshot kept in memory and only
      changed/new assignments, deleted ids, the active order, class name and
      images needed by the upserts are sent with ``base_revision``.  A
      protocol rejection (409 ``snapshot_missing`` / ``revision_conflict`` or
      old-server 400/404/405) falls back to one full push.  When the server
      never returns a ``revision`` (old deployment), changes also use full
      pushes directly.
    * When nothing changed, no full push is due and no retry/force is pending,
      the pass is skipped.
    * A failed push is retried on the next pass (same mode when possible).

    The former 4-hour ``max_age`` re-push window is replaced by the optional
    hourly full refresh; the ``max_age`` argument is still accepted as a
    backward-compatible alias for ``full_interval``.  The injected ``clock``
    drives last-sync timestamps, the full-refresh period and the overdue
    cutoff used while building snapshots (so tests can pin "now").

    ``sync_now()`` runs in the calling thread (serialized with the background
    thread by an internal mutex); :meth:`notify` never performs network I/O.
    Overdue assignments are never included in the uploaded snapshot.
    """

    def __init__(
        self,
        paths: DataPaths,
        settings_store: SettingsStore,
        database: Database,
        *,
        interval: float = DEFAULT_INTERVAL,
        max_age: float | None = None,
        timeout: float = DEFAULT_TIMEOUT,
        push_func: Callable[..., dict[str, Any]] | None = None,
        logger: logging.Logger | Callable[[str], object] | None = None,
        clock: Callable[[], float | datetime] | None = None,
        debounce: float | None = None,
        full_interval: float | None = None,
    ) -> None:
        self._paths = paths
        self._settings_store = settings_store
        self._database = database
        self._interval = max(0.01, float(interval))
        if full_interval is None:
            full_interval = max_age if max_age is not None else DEFAULT_FULL_INTERVAL
        self._full_interval = max(0.0, float(full_interval))
        # Backward-compatible alias: the old ``max_age`` re-push horizon is now
        # the optional full-refresh interval.
        self._max_age = self._full_interval
        self._timeout = float(timeout) if float(timeout) > 0 else DEFAULT_TIMEOUT
        self._push_func = push_func
        self._logger = logger
        self._clock: Callable[[], float | datetime] = clock or time.time
        if debounce is None:
            self._debounce = (
                DEFAULT_DEBOUNCE
                if self._interval >= 5.0
                else max(0.0, min(DEFAULT_DEBOUNCE, self._interval * 0.25))
            )
        else:
            self._debounce = max(0.0, float(debounce))

        self._state_lock = threading.RLock()
        self._sync_lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._pending_force = False
        self._in_progress = False
        self._current_sync_forced = False
        self._retry_pending = False
        self._last_attempt_mode = ""
        #: Last successful sync state kept in memory; a restart forces a full
        #: push because this baseline is intentionally not persisted.
        self._baseline: dict[str, Any] | None = None
        self._config_signature: tuple[bool, str, str] | None = None
        self._last: dict[str, Any] = _normalize_last(
            self._read_settings().get("parent_sync_last")
        )

    # -- lifecycle -------------------------------------------------------
    def start(self) -> None:
        """Start the daemon thread (idempotent)."""

        with self._state_lock:
            self._start_locked()

    def _start_locked(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._wake_event.clear()
        # The first sync after start is always forced, so stale notifications
        # from before the start are already covered by it.
        self._pending_force = False
        thread = threading.Thread(
            target=self._run, name="parent-sync", daemon=True
        )
        self._thread = thread
        thread.start()

    def stop(self, timeout: float = 3.0) -> None:
        """Ask the background thread to exit and join it (idempotent)."""

        with self._state_lock:
            self._stop_event.set()
            self._wake_event.set()
            thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            try:
                thread.join(timeout=max(0.0, float(timeout)))
            except Exception:  # pragma: no cover - defensive
                pass
            with self._state_lock:
                if self._thread is thread and not thread.is_alive():
                    self._thread = None

    def notify(self, force: bool = False) -> bool:
        """Wake the sync thread without doing network work in the caller.

        If sync is enabled and the thread has not been started yet, it is
        started.  When sync is disabled a running thread is still woken so it
        can observe the configuration change, but no thread is started and no
        status is written.

        Returns ``True`` when a running/started worker was signalled.
        """

        enabled, _url, _token = self._config_from(self._read_settings())
        with self._state_lock:
            thread = self._thread
            if not enabled:
                # Disabled: never start a thread, never record state.
                if thread is not None and thread.is_alive():
                    self._wake_event.set()
                return False
            if force:
                self._pending_force = True
            self._wake_event.set()
            if thread is None or not thread.is_alive():
                self._start_locked()
            return True

    # -- public status / manual sync ------------------------------------
    def status(self) -> dict[str, Any]:
        """Return UI state; the token itself is never included."""

        settings = self._read_settings()
        enabled, url, token = self._config_from(settings)
        with self._state_lock:
            last = copy.deepcopy(self._last) if self._last else {}
            in_progress = self._in_progress
        if last:
            # Defensive: a hand-edited/legacy settings file might contain a
            # stale message with a token; never echo it back to the UI.
            last["message"] = _scrub(last.get("message", ""), token)
        hourly_full = settings.get("parent_sync_hourly_full", True)
        if not isinstance(hourly_full, bool):
            hourly_full = True
        return {
            "enabled": enabled,
            "url": url,
            "token_configured": bool(token),
            "in_progress": bool(in_progress),
            "parent_sync_hourly_full": hourly_full,
            "last": last,
        }

    def sync_now(self, force: bool = True) -> dict[str, Any]:
        """Run one sync in the calling thread and return the resulting status.

        Serialized with the background thread.  ``force=True`` (the default
        used by the manual "立即同步" button) performs a full push even when
        nothing changed.  With ``force=False`` the normal selection rules apply
        (incremental diff, hourly full, skip).  Failures are recorded in
        ``parent_sync_last`` and in the returned status rather than raised.
        """

        self._sync_once(force=bool(force))
        return self.status()

    # -- background loop -------------------------------------------------
    def _run(self) -> None:
        first_iteration = True
        while not self._stop_event.is_set():
            enabled, _url, _token, _changed = self._observe_config()
            if first_iteration:
                first_iteration = False
                if enabled:
                    # The first sync after start is always a full push: the
                    # baseline (revision + canonical assignments) lives only in
                    # memory and is intentionally not restored from disk.
                    self._safe_sync(force=True)
                    continue
            woke = self._wake_event.wait(self._interval)
            if self._stop_event.is_set():
                break
            if woke and self._debounce > 0:
                if self._stop_event.wait(self._debounce):
                    break
            enabled, _url, _token, changed = self._observe_config()
            if not enabled:
                self._consume_pending()
                continue
            self._safe_sync(force=bool(changed))
        self._consume_pending()

    def _safe_sync(self, *, force: bool) -> dict[str, Any]:
        try:
            return self._sync_once(force=force)
        except Exception as error:  # pragma: no cover - thread must never die
            token = self._current_token()
            try:
                self._log(
                    "warning",
                    _scrub(f"三方共阅同步后台任务异常：{error}", token),
                )
            except Exception:
                pass
            return {"ok": False, "skipped": False, "message": "推送失败：内部错误。"}

    # -- sync internals --------------------------------------------------
    def _sync_once(self, force: bool) -> dict[str, Any]:
        with self._sync_lock:
            with self._state_lock:
                self._in_progress = True
            try:
                return self._sync_locked(force)
            except Exception as error:  # pragma: no cover - defensive boundary
                token = self._current_token()
                try:
                    detail = _scrub(error, token)
                    message = (
                        detail if detail.startswith("推送失败：") else f"推送失败：{detail}"
                    )
                    return self._fail(message, token=token)
                except Exception:
                    return {
                        "ok": False,
                        "skipped": False,
                        "message": "推送失败：内部错误。",
                    }
            finally:
                with self._state_lock:
                    self._in_progress = False
                    # A force flag raised while an already-forced sync was
                    # running is folded into the follow-up pass instead of
                    # forcing a blind duplicate upload: content/config/retry
                    # checks still push when anything actually changed, while
                    # the common start()+notify(force=True) pair pushes once.
                    # A force flag raised during a non-forced sync is kept so
                    # the follow-up pass honours it even for unchanged content.
                    if self._current_sync_forced:
                        self._pending_force = False
                    self._current_sync_forced = False

    def _sync_locked(self, force: bool) -> dict[str, Any]:
        # Notifications that arrived before this sync are satisfied by it;
        # notifications arriving during the sync set the wake event again so
        # the loop schedules another pass.
        pending_force = self._consume_pending()
        force = bool(force or pending_force)
        with self._state_lock:
            self._current_sync_forced = force
        settings = self._read_settings()
        enabled, url, token = self._config_from(settings)
        self._remember_config(enabled, url, token)
        if not enabled:
            return {"ok": False, "skipped": False, "message": "三方共阅同步未启用。"}
        if not token:
            return self._fail(
                "推送失败：未配置推送令牌，请在“设置 → 三方共阅”中填写。",
                token=token,
            )

        try:
            # Use the service clock so overdue filtering and ``generated_at``
            # agree with the injected/test clock and the last-sync timestamps.
            payload, summary = build_snapshot(
                self._database, self._paths, settings, now=self._clock_datetime()
            )
        except Exception as error:
            return self._fail(
                f"推送失败：生成快照失败：{_scrub(error, token)}", token=token
            )
        assignments = int(summary.get("assignments", 0))
        images = int(summary.get("images", 0))
        token_fp = _token_fingerprint(token)
        order, canonical = _assignment_index(payload)
        class_name = str(payload.get("class_name") or "")
        full_state: dict[str, Any] = {
            "payload": payload,
            "assignments": assignments,
            "images": images,
            "order": order,
            "canonical": canonical,
            "class_name": class_name,
            "bytes": _json_bytes(payload),
            "url": url,
            "token": token,
            "token_fp": token_fp,
        }
        hourly_full_raw = settings.get("parent_sync_hourly_full", True)
        hourly_full = hourly_full_raw if isinstance(hourly_full_raw, bool) else True
        now_epoch, _now_iso = self._now()
        with self._state_lock:
            baseline = copy.deepcopy(self._baseline) if self._baseline else None
            retry_pending = self._retry_pending
            retry_mode = self._last_attempt_mode

        target_matches = bool(
            baseline
            and baseline.get("url") == url
            and baseline.get("token_fp") == token_fp
        )
        base_revision = baseline.get("revision") if baseline else None
        has_revision = (
            isinstance(base_revision, int)
            and not isinstance(base_revision, bool)
            and base_revision >= 0
        )
        incremental_possible = bool(baseline and target_matches and has_revision)
        full_due = bool(
            hourly_full
            and baseline is not None
            and target_matches
            and (now_epoch - float(baseline.get("full_epoch") or 0.0))
            >= self._full_interval
        )

        if force or baseline is None or not target_matches:
            return self._push_full(full_state)
        if retry_pending and retry_mode != "incremental":
            return self._push_full(full_state)
        if retry_pending and retry_mode == "incremental":
            if not incremental_possible:
                return self._push_full(full_state)
            return self._push_incremental(
                full_state, baseline, _incremental_payload(baseline, payload)
            )
        if full_due:
            return self._push_full(full_state)
        if not _snapshot_changed(baseline, payload):
            return self._skip(full_state)
        if not incremental_possible:
            # Old server without a revision: changes go out as a full push.
            return self._push_full(full_state)
        return self._push_incremental(
            full_state, baseline, _incremental_payload(baseline, payload)
        )

    def _skip(self, full_state: Mapping[str, Any]) -> dict[str, Any]:
        with self._state_lock:
            baseline = dict(self._baseline) if self._baseline else {}
        now_epoch, now_iso = self._now()
        age_seconds = int(max(0.0, now_epoch - float(baseline.get("epoch") or 0.0)))
        message = f"内容未变化，已跳过同步（距上次同步 {age_seconds} 秒）。"
        last = {
            "at": now_iso,
            "ok": True,
            "message": message,
            "assignments": int(full_state["assignments"]),
            "images": int(full_state["images"]),
            "skipped": True,
            "mode": "skipped",
            "bytes": 0,
        }
        # Keep the persisted last success untouched; only refresh the in-memory
        # status so the UI can show "已跳过".
        self._record_last(last, persist=False, token=str(full_state.get("token") or ""))
        self._log("info", message)
        return {
            "ok": True,
            "skipped": True,
            "mode": "skipped",
            "message": message,
            "bytes": 0,
        }

    def _push_full(self, full_state: Mapping[str, Any]) -> dict[str, Any]:
        url = str(full_state["url"])
        token = str(full_state["token"])
        payload = full_state["payload"]
        body_bytes = int(full_state["bytes"])
        assignments = int(full_state["assignments"])
        images = int(full_state["images"])
        try:
            response = self._invoke_push(url, token, payload)
        except ParentSyncError as error:
            detail = _scrub(str(error), token) or "未知错误"
            message = (
                detail if detail.startswith("推送失败：") else f"推送失败：{detail}"
            )
            return self._fail(
                message,
                token=token,
                assignments=assignments,
                images=images,
                mode="full",
                bytes=body_bytes,
            )
        except Exception as error:
            detail = _scrub(error, token) or "未知错误"
            return self._fail(
                f"推送失败：{detail}",
                token=token,
                assignments=assignments,
                images=images,
                mode="full",
                bytes=body_bytes,
            )

        if response is None:
            response = {}
        if not isinstance(response, dict):
            return self._fail(
                "推送失败：三方共阅服务返回了无法识别的响应。",
                token=token,
                assignments=assignments,
                images=images,
                mode="full",
                bytes=body_bytes,
            )
        if response.get("ok") is False:
            detail = _scrub(
                response.get("message") or response.get("error") or "", token
            )
            suffix = f"（{detail}）" if detail else ""
            return self._fail(
                f"推送失败：三方共阅服务拒绝了同步请求{suffix}。",
                token=token,
                assignments=assignments,
                images=images,
                mode="full",
                bytes=body_bytes,
            )

        revision = _response_revision(response)
        epoch, iso = self._now()
        message = (
            f"已全量同步到三方共阅：作业 {assignments} 项，图片 {images} 张"
            f"（{_format_approx_bytes(body_bytes)}）"
        )
        baseline = {
            "revision": revision,
            "assignments": dict(full_state["canonical"]),
            "order": list(full_state["order"]),
            "class_name": str(full_state["class_name"]),
            "url": url,
            "token_fp": str(full_state["token_fp"]),
            "epoch": epoch,
            "full_epoch": epoch,
            "mode": "full",
        }
        last = {
            "at": iso,
            "ok": True,
            "message": message,
            "assignments": assignments,
            "images": images,
            "skipped": False,
            "mode": "full",
            "bytes": body_bytes,
        }
        with self._state_lock:
            self._baseline = baseline
            self._retry_pending = False
            self._last_attempt_mode = ""
        self._record_last(last, persist=True, token=token)
        self._log("info", message)
        return {
            "ok": True,
            "skipped": False,
            "mode": "full",
            "message": message,
            "bytes": body_bytes,
        }

    def _push_incremental(
        self,
        full_state: Mapping[str, Any],
        baseline: Mapping[str, Any],
        incremental: Mapping[str, Any],
    ) -> dict[str, Any]:
        url = str(full_state["url"])
        token = str(full_state["token"])
        body_bytes = _json_bytes(incremental)
        assignments = int(full_state["assignments"])
        images = int(full_state["images"])

        try:
            response = self._invoke_push(url, token, incremental)
        except ParentSyncError as error:
            if self._is_fallback_error(error):
                return self._fallback_to_full(full_state, error)
            detail = _scrub(str(error), token) or "未知错误"
            message = (
                detail if detail.startswith("推送失败：") else f"推送失败：{detail}"
            )
            return self._fail(
                message,
                token=token,
                assignments=assignments,
                images=images,
                mode="incremental",
                bytes=body_bytes,
            )
        except Exception as error:
            detail = _scrub(error, token) or "未知错误"
            return self._fail(
                f"推送失败：{detail}",
                token=token,
                assignments=assignments,
                images=images,
                mode="incremental",
                bytes=body_bytes,
            )

        fallback_reason = ""
        if response is None:
            response = {}
        if not isinstance(response, dict):
            fallback_reason = "响应格式异常"
        elif response.get("ok") is False:
            fallback_reason = "服务端拒绝了增量请求"
        elif _response_revision(response) is None:
            fallback_reason = "响应缺少 revision"
        if fallback_reason:
            return self._fallback_to_full(full_state, fallback_reason)

        revision = _response_revision(response)
        assert revision is not None  # checked above
        response_mode = response.get("mode")
        updated = len(incremental.get("upserts") or [])
        deleted = len(incremental.get("deletes") or [])
        epoch, iso = self._now()
        if response_mode == "full":
            # The server answered with a full snapshot; record it as a full
            # sync so the hourly timer restarts from now.
            message = (
                f"已全量同步到三方共阅：作业 {assignments} 项，图片 {images} 张"
                f"（{_format_approx_bytes(body_bytes)}）"
            )
            mode = "full"
            full_epoch = epoch
        else:
            message = (
                f"已增量同步到三方共阅：更新 {updated} 项，删除 {deleted} 项"
                f"（{_format_approx_bytes(body_bytes)}）"
            )
            mode = "incremental"
            full_epoch = float(baseline.get("full_epoch") or epoch)
        updated_baseline = {
            "revision": revision,
            "assignments": dict(full_state["canonical"]),
            "order": list(full_state["order"]),
            "class_name": str(full_state["class_name"]),
            "url": url,
            "token_fp": str(full_state["token_fp"]),
            "epoch": epoch,
            "full_epoch": full_epoch,
            "mode": mode,
        }
        last = {
            "at": iso,
            "ok": True,
            "message": message,
            "assignments": assignments,
            "images": images,
            "skipped": False,
            "mode": mode,
            "bytes": body_bytes,
        }
        with self._state_lock:
            self._baseline = updated_baseline
            self._retry_pending = False
            self._last_attempt_mode = ""
        self._record_last(last, persist=True, token=token)
        self._log("info", message)
        return {
            "ok": True,
            "skipped": False,
            "mode": mode,
            "message": message,
            "bytes": body_bytes,
        }

    @staticmethod
    def _is_fallback_error(error: BaseException) -> bool:
        """Whether an incremental failure should trigger one full retry."""
        if not isinstance(error, ParentSyncError):
            return False
        return error.status in FALLBACK_HTTP_STATUSES

    def _fallback_to_full(
        self, full_state: Mapping[str, Any], reason: object
    ) -> dict[str, Any]:
        token = str(full_state.get("token") or "")
        reason_text = _scrub(str(reason), token)[:120] or "协议不兼容"
        # The previous revision can no longer be trusted; if the full retry
        # also fails, the next pass starts with a full push directly.
        with self._state_lock:
            if self._baseline is not None:
                self._baseline = {**self._baseline, "revision": None}
            self._last_attempt_mode = "full"
        self._log(
            "info",
            _scrub(f"增量同步未成功（{reason_text}），回退全量同步。", token),
        )
        return self._push_full(full_state)

    def _invoke_push(
        self, url: str, token: str, payload: Mapping[str, Any]
    ) -> dict[str, Any]:
        """Call the injected push function, adapting to 3- or 4-argument fakes."""

        func = self._push_func if self._push_func is not None else push_snapshot
        accepts_timeout = True
        try:
            parameters = inspect.signature(func).parameters
            accepts_timeout = "timeout" in parameters or any(
                parameter.kind is inspect.Parameter.VAR_KEYWORD
                for parameter in parameters.values()
            )
        except (TypeError, ValueError):  # pragma: no cover - builtins/C callables
            accepts_timeout = True
        if accepts_timeout:
            return func(url, token, payload, timeout=self._timeout)
        return func(url, token, payload)

    def _fail(
        self,
        message: str,
        *,
        token: str = "",
        assignments: int = 0,
        images: int = 0,
        mode: str = "",
        bytes: int = 0,
    ) -> dict[str, Any]:
        safe_message = _scrub(message, token) or "推送失败：未知错误。"
        _epoch, iso = self._now()
        message_mode = mode if mode in {"full", "incremental"} else ""
        body_bytes = max(0, int(bytes))
        last = {
            "at": iso,
            "ok": False,
            "message": safe_message,
            "assignments": max(0, int(assignments)),
            "images": max(0, int(images)),
            "skipped": False,
            "mode": message_mode,
            "bytes": body_bytes,
        }
        with self._state_lock:
            self._retry_pending = True
            # Retry a failed push with the same mode when possible; failures
            # before a request was attempted retry as a full push.
            self._last_attempt_mode = message_mode or "full"
        self._record_last(last, persist=True, token=token)
        self._log("warning", safe_message)
        return {
            "ok": False,
            "skipped": False,
            "mode": message_mode,
            "message": safe_message,
            "bytes": body_bytes,
        }

    def _record_last(
        self, last: Mapping[str, Any], *, persist: bool, token: str = ""
    ) -> None:
        snapshot = copy.deepcopy(dict(last))
        with self._state_lock:
            self._last = snapshot
        if not persist:
            return
        try:
            self._settings_store.update(
                {"parent_sync_last": copy.deepcopy(snapshot)}
            )
        except Exception as error:
            self._log(
                "warning",
                _scrub(f"三方共阅同步状态保存失败：{error}", token),
            )

    # -- configuration / clock / logging helpers -------------------------
    def _read_settings(self) -> dict[str, Any]:
        try:
            data = self._settings_store.snapshot()
        except Exception:
            return {}
        return data if isinstance(data, dict) else {}

    @staticmethod
    def _config_from(settings: Mapping[str, Any]) -> tuple[bool, str, str]:
        enabled = bool(settings.get("parent_sync_enabled", False))
        raw_url = settings.get("parent_sync_url")
        url = str(raw_url).strip() if raw_url else ""
        if not url:
            url = DEFAULT_PARENT_URL
        else:
            url = url.rstrip("/") or DEFAULT_PARENT_URL
        raw_token = settings.get("parent_sync_token")
        token = str(raw_token).strip() if raw_token else ""
        return enabled, url, token

    @staticmethod
    def _signature(enabled: bool, url: str, token: str) -> tuple[bool, str, str]:
        return (bool(enabled), url, _token_fingerprint(token) if token else "")

    def _observe_config(self) -> tuple[bool, str, str, bool]:
        enabled, url, token = self._config_from(self._read_settings())
        signature = self._signature(enabled, url, token)
        with self._state_lock:
            previous = self._config_signature
            changed = previous is not None and previous != signature
            self._config_signature = signature
        return enabled, url, token, changed

    def _remember_config(self, enabled: bool, url: str, token: str) -> None:
        signature = self._signature(enabled, url, token)
        with self._state_lock:
            self._config_signature = signature

    def _consume_pending(self) -> bool:
        with self._state_lock:
            pending = self._pending_force
            self._pending_force = False
            self._wake_event.clear()
        return pending

    def _current_token(self) -> str:
        return self._config_from(self._read_settings())[2]

    def _clock_datetime(self) -> datetime:
        """Current time according to the injected clock (float epoch or datetime)."""

        try:
            value = self._clock()
        except Exception:
            return datetime.now().astimezone()
        if isinstance(value, datetime):
            return value
        try:
            epoch = float(value)
        except (TypeError, ValueError):
            return datetime.now().astimezone()
        return datetime.fromtimestamp(epoch).astimezone()

    def _now(self) -> tuple[float, str]:
        current = self._clock_datetime()
        return current.timestamp(), current.astimezone().isoformat(
            timespec="seconds"
        )

    def _log(self, level: str, message: str) -> None:
        logger = self._logger if self._logger is not None else LOGGER
        try:
            method = getattr(logger, level, None)
            if callable(method):
                method(message)
            elif callable(logger):
                logger(message)
        except Exception:  # pragma: no cover - logging must never break sync
            pass


__all__ = [
    "DEFAULT_FULL_INTERVAL",
    "DEFAULT_PARENT_URL",
    "FALLBACK_HTTP_STATUSES",
    "ParentSyncError",
    "ParentSyncService",
    "SYNC_MODES",
    "build_snapshot",
    "payload_hash",
    "push_snapshot",
]
