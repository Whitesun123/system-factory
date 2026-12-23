"""Conversations of the dashboard, kept in their own database file.

They are not evidence: nothing here can change a workflow, and the audited store is not touched. A conversation may
link to workflows a person started from it."""
from __future__ import annotations

import sqlite3
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

VERSION = 1
MAX_ATTACHMENT_CHARS = 200_000
ANSWERED = ("complete", "stopped", "cut_off")
NOT_ANSWERED = "(This message was not answered.)"
SCHEMA = """
CREATE TABLE conversations (id TEXT PRIMARY KEY, title TEXT NOT NULL, project TEXT, created_at REAL NOT NULL,
    updated_at REAL NOT NULL);
CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, conversation_id TEXT NOT NULL
    REFERENCES conversations(id) ON DELETE CASCADE, role TEXT NOT NULL CHECK (role IN ('user', 'assistant', 'run')),
    content TEXT NOT NULL, status TEXT NOT NULL, target TEXT, model TEXT, input_tokens INTEGER, output_tokens INTEGER,
    first_token_seconds REAL, seconds REAL, error TEXT, workflow_id INTEGER, created_at REAL NOT NULL);
CREATE TABLE attachments (id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL REFERENCES conversations(id)
    ON DELETE CASCADE, message_id INTEGER REFERENCES messages(id) ON DELETE CASCADE, name TEXT NOT NULL,
    content TEXT NOT NULL, created_at REAL NOT NULL);
CREATE INDEX idx_messages ON messages(conversation_id, id);
"""
MESSAGE_FIELDS = frozenset({"content", "status", "model", "input_tokens", "output_tokens", "first_token_seconds",
                            "seconds", "error"})


class Conversations:
    def __init__(self, path: Path):
        self.path = path
        with self._db() as c:
            version = c.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                c.executescript(f"BEGIN IMMEDIATE; {SCHEMA} PRAGMA user_version = {VERSION}; COMMIT;")
            elif version != VERSION:
                raise RuntimeError(f"{path.name} has version {version}; this release reads version {VERSION}")
            # a reply that was being written when the application stopped is not continued
            c.execute("UPDATE messages SET status = 'interrupted' WHERE status = 'streaming'")

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        c = sqlite3.connect(self.path, timeout=15, isolation_level=None)
        c.row_factory = sqlite3.Row
        try:
            c.execute("PRAGMA foreign_keys = ON")
            c.execute("PRAGMA journal_mode = WAL")
            yield c
        finally:
            c.close()

    def all(self) -> list[dict[str, Any]]:
        with self._db() as c:
            return [dict(r) for r in c.execute(
                "SELECT c.*, (SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id) AS messages"
                " FROM conversations c ORDER BY updated_at DESC LIMIT 500")]

    def create(self, title: str, project: str | None) -> dict[str, Any]:
        now = time.time()
        ident = uuid.uuid4().hex
        with self._db() as c:
            c.execute("INSERT INTO conversations VALUES (?, ?, ?, ?, ?)", (ident, title, project, now, now))
        return self.get(ident)

    def get(self, ident: str) -> dict[str, Any]:
        with self._db() as c:
            row = c.execute("SELECT * FROM conversations WHERE id = ?", (ident,)).fetchone()
            if row is None:
                raise KeyError(f"conversation {ident} not found")
            messages = [dict(r) for r in c.execute("SELECT * FROM messages WHERE conversation_id = ? ORDER BY id",
                                                   (ident,))]
            files = [dict(r) for r in c.execute("SELECT id, message_id, name, LENGTH(content) AS characters FROM"
                                                " attachments WHERE conversation_id = ? ORDER BY created_at", (ident,))]
        return {**dict(row), "attachments": [f for f in files if f["message_id"] is None],
                "messages": [{**m, "attachments": [f for f in files if f["message_id"] == m["id"]]} for m in messages]}

    def rename(self, ident: str, title: str) -> None:
        self._change(ident, "UPDATE conversations SET title = ? WHERE id = ?", (title, ident))

    def delete(self, ident: str) -> None:
        self._change(ident, "DELETE FROM conversations WHERE id = ?", (ident,))

    def _change(self, ident: str, sql: str, args: tuple) -> None:
        with self._db() as c:
            if c.execute(sql, args).rowcount == 0:
                raise KeyError(f"conversation {ident} not found")

    def add_message(self, ident: str, role: str, content: str, *, status: str = "complete", target: str | None = None,
                    workflow_id: int | None = None, attachments: tuple[str, ...] = ()) -> int:
        now = time.time()
        with self._db() as c:
            c.execute("BEGIN IMMEDIATE")
            try:
                if c.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (now, ident)).rowcount == 0:
                    raise KeyError(f"conversation {ident} not found")
                row = c.execute("INSERT INTO messages (conversation_id, role, content, status, target, workflow_id,"
                                " created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                                (ident, role, content, status, target, workflow_id, now)).lastrowid
                for file in attachments:
                    if c.execute("UPDATE attachments SET message_id = ? WHERE id = ? AND conversation_id = ?"
                                 " AND message_id IS NULL", (row, file, ident)).rowcount == 0:
                        raise KeyError(f"attachment {file} not found")
                c.execute("COMMIT")
            except BaseException:
                c.execute("ROLLBACK")
                raise
        assert row is not None
        return row

    def update_message(self, message_id: int, **fields: Any) -> None:
        if not fields or not set(fields) <= MESSAGE_FIELDS:
            raise ValueError("unknown message field")
        names = ", ".join(f"{k} = ?" for k in fields)
        with self._db() as c:
            c.execute(f"UPDATE messages SET {names} WHERE id = ?", (*fields.values(), message_id))

    def attach(self, ident: str, name: str, content: str) -> dict[str, Any]:
        if len(content) > MAX_ATTACHMENT_CHARS:
            raise ValueError(f"an attachment may have at most {MAX_ATTACHMENT_CHARS} characters")
        self.get(ident)
        file = uuid.uuid4().hex
        with self._db() as c:
            c.execute("INSERT INTO attachments VALUES (?, ?, NULL, ?, ?, ?)", (file, ident, name, content, time.time()))
        return {"id": file, "message_id": None, "name": name, "characters": len(content)}

    def detach(self, ident: str, file: str) -> None:
        with self._db() as c:
            if c.execute("DELETE FROM attachments WHERE id = ? AND conversation_id = ? AND message_id IS NULL",
                         (file, ident)).rowcount == 0:
                raise KeyError(f"attachment {file} not found")

    def transcript(self, ident: str) -> list[dict[str, str]]:
        """User and assistant turns, attachments included, in strict alternation for a chat template.

        An unanswered question keeps its own turn with a short note as its answer. Joining it to the next question would
        make it required input, so one question that was too long would block the conversation for good."""
        with self._db() as c:
            rows = c.execute("SELECT id, role, content, status FROM messages WHERE conversation_id = ? AND role IN"
                             " ('user', 'assistant') ORDER BY id", (ident,)).fetchall()
            files = c.execute("SELECT message_id, name, content FROM attachments WHERE conversation_id = ? AND"
                              " message_id IS NOT NULL ORDER BY created_at", (ident,)).fetchall()
        turns: list[dict[str, str]] = []
        for r in rows:
            if r["role"] == "assistant" and (r["status"] not in ANSWERED or not r["content"]):
                continue
            content = r["content"] + "".join(f"\n\nAttached file {f['name']}:\n\n{f['content']}" for f in files
                                             if f["message_id"] == r["id"])
            if turns and turns[-1]["role"] == r["role"] == "user":
                turns.append({"role": "assistant", "content": NOT_ANSWERED})
            turns.append({"role": r["role"], "content": content})
        return turns
