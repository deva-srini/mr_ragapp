"""Chat sessions in `app.db` (spec §6.9): the server creates a random session id; the browser
keeps its own list of ids; there is no endpoint that lists sessions."""

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from answer_engine.rewrite import ChatTurn
from core.storage.sqlite import connect

SESSIONS_DDL = """
CREATE TABLE IF NOT EXISTS sessions (
    session_id TEXT PRIMARY KEY, title TEXT NOT NULL, created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    message_id TEXT PRIMARY KEY, session_id TEXT NOT NULL, role TEXT NOT NULL,
    content TEXT NOT NULL, response_json TEXT, created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS messages_by_session ON messages (session_id, created_at);
"""
TITLE_CHARS = 80


class SessionStore:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path

    def create(self, first_message: str) -> str:
        session_id = str(uuid.uuid4())
        now = _now()
        title = first_message.strip().replace("\n", " ")[:TITLE_CHARS]
        with connect(self.db_path, SESSIONS_DDL) as conn:
            conn.execute("INSERT INTO sessions VALUES (?,?,?,?)", (session_id, title, now, now))
        return session_id

    def exists(self, session_id: str) -> bool:
        with connect(self.db_path, SESSIONS_DDL) as conn:
            row = conn.execute(
                "SELECT 1 FROM sessions WHERE session_id = ?", (session_id,)
            ).fetchone()
        return row is not None

    def add_exchange(self, session_id: str, question: str, response: dict[str, Any]) -> str:
        """Store the user's message and the assistant's response; returns the response's id."""
        now = _now()
        message_id = str(uuid.uuid4())
        with connect(self.db_path, SESSIONS_DDL) as conn:
            conn.execute(
                "INSERT INTO messages VALUES (?,?,?,?,?,?)",
                (str(uuid.uuid4()), session_id, "user", question, None, now),
            )
            conn.execute(
                "INSERT INTO messages VALUES (?,?,?,?,?,?)",
                (
                    message_id,
                    session_id,
                    "assistant",
                    response["answer"],
                    json.dumps(response),
                    now,
                ),
            )
            conn.execute(
                "UPDATE sessions SET updated_at = ? WHERE session_id = ?", (now, session_id)
            )
        return message_id

    def history(self, session_id: str, turns: int) -> list[ChatTurn]:
        """The last `turns` exchanges, oldest first."""
        with connect(self.db_path, SESSIONS_DDL) as conn:
            rows = conn.execute(
                "SELECT role, content FROM messages WHERE session_id = ?"
                " ORDER BY created_at DESC, role ASC LIMIT ?",  # newest exchange first
                (session_id, turns * 2),
            ).fetchall()
        return [ChatTurn(role=r["role"], content=r["content"]) for r in reversed(rows)]

    def get(self, session_id: str) -> dict[str, Any] | None:
        with connect(self.db_path, SESSIONS_DDL) as conn:
            session = conn.execute(
                "SELECT * FROM sessions WHERE session_id = ?", (session_id,)
            ).fetchone()
            if session is None:
                return None
            rows = conn.execute(
                "SELECT * FROM messages WHERE session_id = ? ORDER BY created_at, role DESC",
                (session_id,),
            ).fetchall()
        messages = [
            {"role": "user", "content": r["content"]}
            if r["role"] == "user"
            else {
                "role": "assistant",
                "message_id": r["message_id"],
                **json.loads(r["response_json"] or "{}"),
            }
            for r in rows
        ]
        return {
            "session_id": session_id,
            "title": session["title"],
            "created_at": session["created_at"],
            "messages": messages,
        }

    def delete(self, session_id: str) -> bool:
        with connect(self.db_path, SESSIONS_DDL) as conn:
            deleted = conn.execute(
                "DELETE FROM sessions WHERE session_id = ?", (session_id,)
            ).rowcount
            conn.execute("DELETE FROM messages WHERE session_id = ?", (session_id,))
        return deleted > 0


def _now() -> str:
    return datetime.now(UTC).isoformat()
