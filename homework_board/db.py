# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 BD1BWG
"""SQLite persistence for assignments, presets and countdowns."""

from __future__ import annotations

import logging
import sqlite3
import threading
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterable, Iterator, Sequence

from .constants import DEFAULT_PRESETS

logger = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS app_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS assignments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    content TEXT NOT NULL DEFAULT '',
    scope TEXT NOT NULL CHECK (scope IN ('subject', 'all')),
    subject TEXT,
    level TEXT,
    due_date TEXT,
    due_time TEXT,
    locked INTEGER NOT NULL DEFAULT 0,
    author TEXT NOT NULL DEFAULT '老师',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    CHECK (
        (scope = 'all' AND subject IS NULL AND level IS NULL)
        OR (scope = 'subject' AND subject IS NOT NULL)
    )
);

CREATE INDEX IF NOT EXISTS idx_assignments_created
    ON assignments (created_at DESC, id DESC);

CREATE TABLE IF NOT EXISTS attachments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    assignment_id INTEGER NOT NULL,
    stored_name TEXT NOT NULL,
    original_name TEXT NOT NULL,
    mime TEXT NOT NULL,
    size INTEGER NOT NULL,
    thumb_name TEXT,
    created_at TEXT NOT NULL,
    FOREIGN KEY (assignment_id) REFERENCES assignments (id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_attachments_assignment
    ON attachments (assignment_id, id);

CREATE TABLE IF NOT EXISTS presets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    scope TEXT NOT NULL CHECK (scope IN ('subject', 'all')),
    subject TEXT,
    level TEXT,
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS countdowns (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    target_date TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


class Database:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._init_lock = threading.Lock()
        self._initialized = False

    # -- low level -------------------------------------------------------
    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("PRAGMA busy_timeout = 15000")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def initialize(self) -> None:
        with self._init_lock:
            if self._initialized:
                return
            with self._connection() as conn:
                conn.execute("PRAGMA journal_mode = WAL")
                conn.execute("PRAGMA synchronous = NORMAL")
                conn.executescript(SCHEMA)
                columns = {
                    str(row[1])
                    for row in conn.execute("PRAGMA table_info(assignments)").fetchall()
                }
                if "due_time" not in columns:
                    # Add the deadline time to databases created by 1.0.0.
                    conn.execute("ALTER TABLE assignments ADD COLUMN due_time TEXT")
                if "locked" not in columns:
                    # Add the lock flag to databases created before 1.1.1.
                    conn.execute(
                        "ALTER TABLE assignments "
                        "ADD COLUMN locked INTEGER NOT NULL DEFAULT 0"
                    )
                conn.execute("PRAGMA user_version = 3")
                seeded = conn.execute(
                    "SELECT value FROM app_meta WHERE key = 'presets_seeded'"
                ).fetchone()
                if seeded is None:
                    created = now_iso()
                    for order, preset in enumerate(DEFAULT_PRESETS):
                        conn.execute(
                            """
                            INSERT INTO presets
                                (name, scope, subject, level, sort_order, created_at, updated_at)
                            VALUES (?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                preset["name"],
                                preset["scope"],
                                preset["subject"],
                                preset["level"],
                                order,
                                created,
                                created,
                            ),
                        )
                    conn.execute(
                        "INSERT INTO app_meta (key, value) VALUES ('presets_seeded', '1')"
                    )
            self._initialized = True

    def _ensure_ready(self) -> None:
        if not self._initialized:
            self.initialize()

    # -- assignments -----------------------------------------------------
    def _attachments_for(
        self, conn: sqlite3.Connection, assignment_ids: Sequence[int]
    ) -> dict[int, list[dict[str, Any]]]:
        result: dict[int, list[dict[str, Any]]] = {aid: [] for aid in assignment_ids}
        if not assignment_ids:
            return result
        placeholders = ",".join("?" for _ in assignment_ids)
        rows = conn.execute(
            f"""
            SELECT id, assignment_id, stored_name, original_name, mime, size,
                   thumb_name, created_at
            FROM attachments
            WHERE assignment_id IN ({placeholders})
            ORDER BY id ASC
            """,
            list(assignment_ids),
        ).fetchall()
        for row in rows:
            item = dict(row)
            result.setdefault(item["assignment_id"], []).append(item)
        return result

    @staticmethod
    def _assignment_from_row(
        row: sqlite3.Row, attachments: list[dict[str, Any]]
    ) -> dict[str, Any]:
        data = dict(row)
        data["locked"] = bool(data.get("locked", 0))
        data["attachments"] = attachments
        return data

    def list_assignments(self) -> list[dict[str, Any]]:
        self._ensure_ready()
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT * FROM assignments ORDER BY created_at DESC, id DESC"
            ).fetchall()
            grouped = self._attachments_for(conn, [row["id"] for row in rows])
            return [
                self._assignment_from_row(row, grouped.get(row["id"], []))
                for row in rows
            ]

    def get_assignment(self, assignment_id: int) -> dict[str, Any] | None:
        self._ensure_ready()
        with self._connection() as conn:
            row = conn.execute(
                "SELECT * FROM assignments WHERE id = ?", (assignment_id,)
            ).fetchone()
            if row is None:
                return None
            grouped = self._attachments_for(conn, [assignment_id])
            return self._assignment_from_row(row, grouped.get(assignment_id, []))

    def create_assignment(
        self,
        *,
        title: str,
        content: str,
        scope: str,
        subject: str | None,
        level: str | None,
        due_date: str | None,
        due_time: str | None = None,
        author: str = "老师",
    ) -> dict[str, Any]:
        self._ensure_ready()
        timestamp = now_iso()
        with self._connection() as conn:
            cursor = conn.execute(
                """
                INSERT INTO assignments
                    (title, content, scope, subject, level, due_date, due_time, locked,
                     author, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    title,
                    content,
                    scope,
                    subject,
                    level,
                    due_date,
                    due_time,
                    0,
                    author,
                    timestamp,
                    timestamp,
                ),
            )
            assignment_id = int(cursor.lastrowid)
        assignment = self.get_assignment(assignment_id)
        assert assignment is not None
        return assignment

    def update_assignment(
        self,
        assignment_id: int,
        *,
        title: str,
        content: str,
        scope: str,
        subject: str | None,
        level: str | None,
        due_date: str | None,
        due_time: str | None = None,
        author: str = "老师",
    ) -> dict[str, Any] | None:
        self._ensure_ready()
        with self._connection() as conn:
            cursor = conn.execute(
                """
                UPDATE assignments
                SET title = ?, content = ?, scope = ?, subject = ?, level = ?,
                    due_date = ?, due_time = ?, author = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    title,
                    content,
                    scope,
                    subject,
                    level,
                    due_date,
                    due_time,
                    author,
                    now_iso(),
                    assignment_id,
                ),
            )
            if cursor.rowcount == 0:
                return None
        return self.get_assignment(assignment_id)

    def set_assignment_locked(
        self, assignment_id: int, locked: bool
    ) -> dict[str, Any] | None:
        """Lock or unlock an assignment without touching its content fields."""
        self._ensure_ready()
        with self._connection() as conn:
            cursor = conn.execute(
                "UPDATE assignments SET locked = ? WHERE id = ?",
                (1 if locked else 0, assignment_id),
            )
            if cursor.rowcount == 0:
                return None
        return self.get_assignment(assignment_id)

    def delete_assignment(self, assignment_id: int) -> list[dict[str, Any]] | None:
        """Delete an assignment and return its attachment file records.

        Returns ``None`` when the assignment did not exist so callers can send a
        404; an existing assignment with no files returns an empty list.
        """
        self._ensure_ready()
        with self._connection() as conn:
            existing = conn.execute(
                "SELECT id FROM assignments WHERE id = ?", (assignment_id,)
            ).fetchone()
            if existing is None:
                return None
            rows = conn.execute(
                "SELECT id, stored_name, thumb_name FROM attachments WHERE assignment_id = ?",
                (assignment_id,),
            ).fetchall()
            conn.execute("DELETE FROM assignments WHERE id = ?", (assignment_id,))
            return [dict(row) for row in rows]

    # -- attachments -----------------------------------------------------
    def add_attachment(
        self,
        assignment_id: int,
        *,
        stored_name: str,
        original_name: str,
        mime: str,
        size: int,
        thumb_name: str | None,
    ) -> dict[str, Any]:
        self._ensure_ready()
        timestamp = now_iso()
        with self._connection() as conn:
            cursor = conn.execute(
                """
                INSERT INTO attachments
                    (assignment_id, stored_name, original_name, mime, size,
                     thumb_name, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    assignment_id,
                    stored_name,
                    original_name,
                    mime,
                    size,
                    thumb_name,
                    timestamp,
                ),
            )
            attachment_id = int(cursor.lastrowid)
            row = conn.execute(
                "SELECT * FROM attachments WHERE id = ?", (attachment_id,)
            ).fetchone()
        assert row is not None
        return dict(row)

    def get_attachment(self, attachment_id: int) -> dict[str, Any] | None:
        self._ensure_ready()
        with self._connection() as conn:
            row = conn.execute(
                "SELECT * FROM attachments WHERE id = ?", (attachment_id,)
            ).fetchone()
        return dict(row) if row else None

    def delete_attachments(
        self, assignment_id: int, attachment_ids: Iterable[int]
    ) -> list[dict[str, Any]]:
        ids = sorted({int(value) for value in attachment_ids})
        if not ids:
            return []
        self._ensure_ready()
        placeholders = ",".join("?" for _ in ids)
        with self._connection() as conn:
            rows = conn.execute(
                f"""
                SELECT id, stored_name, thumb_name FROM attachments
                WHERE assignment_id = ? AND id IN ({placeholders})
                """,
                [assignment_id, *ids],
            ).fetchall()
            conn.execute(
                f"""
                DELETE FROM attachments
                WHERE assignment_id = ? AND id IN ({placeholders})
                """,
                [assignment_id, *ids],
            )
        return [dict(row) for row in rows]

    # -- presets ---------------------------------------------------------
    def list_presets(self) -> list[dict[str, Any]]:
        self._ensure_ready()
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT * FROM presets ORDER BY sort_order ASC, id ASC"
            ).fetchall()
        return [dict(row) for row in rows]

    def get_preset(self, preset_id: int) -> dict[str, Any] | None:
        self._ensure_ready()
        with self._connection() as conn:
            row = conn.execute(
                "SELECT * FROM presets WHERE id = ?", (preset_id,)
            ).fetchone()
        return dict(row) if row else None

    def create_preset(
        self, *, name: str, scope: str, subject: str | None, level: str | None
    ) -> dict[str, Any]:
        self._ensure_ready()
        timestamp = now_iso()
        with self._connection() as conn:
            next_order = conn.execute(
                "SELECT COALESCE(MAX(sort_order), -1) + 1 FROM presets"
            ).fetchone()[0]
            cursor = conn.execute(
                """
                INSERT INTO presets
                    (name, scope, subject, level, sort_order, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    name,
                    scope,
                    subject,
                    level,
                    int(next_order),
                    timestamp,
                    timestamp,
                ),
            )
            preset_id = int(cursor.lastrowid)
        preset = self.get_preset(preset_id)
        assert preset is not None
        return preset

    def update_preset(
        self,
        preset_id: int,
        *,
        name: str,
        scope: str,
        subject: str | None,
        level: str | None,
    ) -> dict[str, Any] | None:
        self._ensure_ready()
        with self._connection() as conn:
            cursor = conn.execute(
                """
                UPDATE presets
                SET name = ?, scope = ?, subject = ?, level = ?, updated_at = ?
                WHERE id = ?
                """,
                (name, scope, subject, level, now_iso(), preset_id),
            )
            if cursor.rowcount == 0:
                return None
        return self.get_preset(preset_id)

    def delete_preset(self, preset_id: int) -> bool:
        self._ensure_ready()
        with self._connection() as conn:
            cursor = conn.execute("DELETE FROM presets WHERE id = ?", (preset_id,))
            return cursor.rowcount > 0

    # -- countdowns ------------------------------------------------------
    def list_countdowns(self) -> list[dict[str, Any]]:
        self._ensure_ready()
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT * FROM countdowns ORDER BY target_date ASC, id ASC"
            ).fetchall()
        return [dict(row) for row in rows]

    def get_countdown(self, countdown_id: int) -> dict[str, Any] | None:
        self._ensure_ready()
        with self._connection() as conn:
            row = conn.execute(
                "SELECT * FROM countdowns WHERE id = ?", (countdown_id,)
            ).fetchone()
        return dict(row) if row else None

    def create_countdown(self, *, title: str, target_date: date) -> dict[str, Any]:
        self._ensure_ready()
        timestamp = now_iso()
        with self._connection() as conn:
            cursor = conn.execute(
                """
                INSERT INTO countdowns (title, target_date, created_at, updated_at)
                VALUES (?, ?, ?, ?)
                """,
                (title, target_date.isoformat(), timestamp, timestamp),
            )
            countdown_id = int(cursor.lastrowid)
        countdown = self.get_countdown(countdown_id)
        assert countdown is not None
        return countdown

    def update_countdown(
        self, countdown_id: int, *, title: str, target_date: date
    ) -> dict[str, Any] | None:
        self._ensure_ready()
        with self._connection() as conn:
            cursor = conn.execute(
                """
                UPDATE countdowns
                SET title = ?, target_date = ?, updated_at = ?
                WHERE id = ?
                """,
                (title, target_date.isoformat(), now_iso(), countdown_id),
            )
            if cursor.rowcount == 0:
                return None
        return self.get_countdown(countdown_id)

    def delete_countdown(self, countdown_id: int) -> bool:
        self._ensure_ready()
        with self._connection() as conn:
            cursor = conn.execute("DELETE FROM countdowns WHERE id = ?", (countdown_id,))
            return cursor.rowcount > 0
