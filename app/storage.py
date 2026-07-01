from __future__ import annotations

import json
import sqlite3
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass
class StoredMessage:
    connection_id: str
    chat_id: int
    message_id: int
    sender_id: int | None
    sender_name: str
    text: str
    media_type: str | None
    media_path: str | None
    date: int
    raw: dict[str, Any]
    deleted_at: int | None = None


class Storage:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        self._migrate()

    def _migrate(self) -> None:
        with self._db:
            self._db.executescript(
                """
                PRAGMA journal_mode=WAL;
                PRAGMA foreign_keys=ON;
                CREATE TABLE IF NOT EXISTS connections (
                    id TEXT PRIMARY KEY,
                    owner_id INTEGER NOT NULL,
                    enabled INTEGER NOT NULL,
                    can_reply INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL,
                    raw_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS messages (
                    connection_id TEXT NOT NULL,
                    chat_id INTEGER NOT NULL,
                    message_id INTEGER NOT NULL,
                    sender_id INTEGER,
                    sender_name TEXT NOT NULL,
                    text TEXT NOT NULL,
                    media_type TEXT,
                    media_path TEXT,
                    date INTEGER NOT NULL,
                    deleted_at INTEGER,
                    raw_json TEXT NOT NULL,
                    PRIMARY KEY (connection_id, chat_id, message_id)
                );
                CREATE TABLE IF NOT EXISTS revisions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    connection_id TEXT NOT NULL,
                    chat_id INTEGER NOT NULL,
                    message_id INTEGER NOT NULL,
                    text TEXT NOT NULL,
                    media_type TEXT,
                    media_path TEXT,
                    saved_at INTEGER NOT NULL,
                    raw_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS revisions_message_idx
                ON revisions(connection_id, chat_id, message_id);
                """
            )

    def save_connection(self, value: dict[str, Any], updated_at: int) -> None:
        user = value.get("user") or {}
        with self._lock, self._db:
            self._db.execute(
                """
                INSERT INTO connections(id, owner_id, enabled, can_reply, updated_at, raw_json)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    owner_id=excluded.owner_id, enabled=excluded.enabled,
                    can_reply=excluded.can_reply, updated_at=excluded.updated_at,
                    raw_json=excluded.raw_json
                """,
                (
                    value["id"],
                    int(user["id"]),
                    int(bool(value.get("is_enabled"))),
                    int(bool(value.get("rights", {}).get("can_reply"))),
                    updated_at,
                    json.dumps(value, ensure_ascii=False),
                ),
            )

    def get_message(
        self, connection_id: str, chat_id: int, message_id: int
    ) -> StoredMessage | None:
        row = self._db.execute(
            """
            SELECT * FROM messages
            WHERE connection_id=? AND chat_id=? AND message_id=?
            """,
            (connection_id, chat_id, message_id),
        ).fetchone()
        return self._row_to_message(row) if row else None

    def save_message(self, message: StoredMessage, saved_at: int) -> StoredMessage | None:
        previous = self.get_message(
            message.connection_id, message.chat_id, message.message_id
        )
        with self._lock, self._db:
            if previous:
                self._db.execute(
                    """
                    INSERT INTO revisions(
                        connection_id, chat_id, message_id, text, media_type,
                        media_path, saved_at, raw_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        previous.connection_id,
                        previous.chat_id,
                        previous.message_id,
                        previous.text,
                        previous.media_type,
                        previous.media_path,
                        saved_at,
                        json.dumps(previous.raw, ensure_ascii=False),
                    ),
                )
            self._db.execute(
                """
                INSERT INTO messages(
                    connection_id, chat_id, message_id, sender_id, sender_name,
                    text, media_type, media_path, date, deleted_at, raw_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(connection_id, chat_id, message_id) DO UPDATE SET
                    sender_id=excluded.sender_id, sender_name=excluded.sender_name,
                    text=excluded.text, media_type=excluded.media_type,
                    media_path=COALESCE(excluded.media_path, messages.media_path),
                    raw_json=excluded.raw_json
                """,
                (
                    message.connection_id,
                    message.chat_id,
                    message.message_id,
                    message.sender_id,
                    message.sender_name,
                    message.text,
                    message.media_type,
                    message.media_path,
                    message.date,
                    message.deleted_at,
                    json.dumps(message.raw, ensure_ascii=False),
                ),
            )
        return previous

    def mark_deleted(
        self, connection_id: str, chat_id: int, message_ids: list[int], deleted_at: int
    ) -> list[StoredMessage]:
        found: list[StoredMessage] = []
        with self._lock, self._db:
            for message_id in message_ids:
                row = self._db.execute(
                    """
                    SELECT * FROM messages
                    WHERE connection_id=? AND chat_id=? AND message_id=?
                    """,
                    (connection_id, chat_id, message_id),
                ).fetchone()
                if row:
                    found.append(self._row_to_message(row))
                self._db.execute(
                    """
                    UPDATE messages SET deleted_at=?
                    WHERE connection_id=? AND chat_id=? AND message_id=?
                    """,
                    (deleted_at, connection_id, chat_id, message_id),
                )
        return found

    def stats(self) -> tuple[int, int, int]:
        messages = self._db.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
        deleted = self._db.execute(
            "SELECT COUNT(*) FROM messages WHERE deleted_at IS NOT NULL"
        ).fetchone()[0]
        revisions = self._db.execute("SELECT COUNT(*) FROM revisions").fetchone()[0]
        return int(messages), int(deleted), int(revisions)

    def forget_media(self, connection_id: str, chat_id: int, message_id: int) -> None:
        with self._lock, self._db:
            self._db.execute(
                """
                UPDATE messages SET media_path=NULL
                WHERE connection_id=? AND chat_id=? AND message_id=?
                """,
                (connection_id, chat_id, message_id),
            )

    def active_connections(self) -> int:
        return int(
            self._db.execute(
                "SELECT COUNT(*) FROM connections WHERE enabled=1"
            ).fetchone()[0]
        )

    def connection_is_authorized(self, connection_id: str, owner_id: int) -> bool:
        row = self._db.execute(
            """
            SELECT 1 FROM connections
            WHERE id=? AND owner_id=? AND enabled=1
            """,
            (connection_id, owner_id),
        ).fetchone()
        return row is not None

    def clear(self) -> list[str]:
        paths = [
            row[0]
            for row in self._db.execute(
                """
                SELECT media_path FROM messages WHERE media_path IS NOT NULL
                UNION
                SELECT media_path FROM revisions WHERE media_path IS NOT NULL
                """
            ).fetchall()
        ]
        with self._lock, self._db:
            self._db.execute("DELETE FROM revisions")
            self._db.execute("DELETE FROM messages")
        return paths

    @staticmethod
    def _row_to_message(row: sqlite3.Row) -> StoredMessage:
        return StoredMessage(
            connection_id=row["connection_id"],
            chat_id=row["chat_id"],
            message_id=row["message_id"],
            sender_id=row["sender_id"],
            sender_name=row["sender_name"],
            text=row["text"],
            media_type=row["media_type"],
            media_path=row["media_path"],
            date=row["date"],
            deleted_at=row["deleted_at"],
            raw=json.loads(row["raw_json"]),
        )
