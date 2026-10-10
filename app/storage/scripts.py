from __future__ import annotations

from typing import Any

from app.storage.db import Database, utc_now_iso

_UNSET = object()  # distinguishes "leave unchanged" from "set to NULL"


class ScriptRepository:
    """The library: canned replies ("script") and internal instructions
    ("regulation"). Superuser edits; every CM can read them."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def list(self, kind: str | None = None) -> list[dict[str, Any]]:
        where, params = ("WHERE kind = ?", [kind]) if kind else ("", [])
        with self.db.connect() as conn:
            rows = conn.execute(f"SELECT * FROM scripts {where} ORDER BY position, id", params).fetchall()
            return [dict(r) for r in rows]

    def get(self, script_id: int) -> dict[str, Any] | None:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM scripts WHERE id = ?", (script_id,)).fetchone()
            return dict(row) if row else None

    def create(
        self, title: str, content: str, image_media_id: str | None = None, kind: str = "script",
        tournament: str = "all", source: str = "any", topic: str = "unknown", safety: str = "auto",
    ) -> dict[str, Any]:
        now = utc_now_iso()
        with self.db.connect() as conn:
            pos = conn.execute("SELECT COALESCE(MAX(position), 0) + 1 AS p FROM scripts").fetchone()["p"]
            cur = conn.execute(
                "INSERT INTO scripts (title, content, image_media_id, position, created_at_utc, updated_at_utc, "
                "kind, tournament, source, topic, safety) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (title, content, image_media_id, pos, now, now, kind, tournament, source, topic, safety),
            )
            row = conn.execute("SELECT * FROM scripts WHERE id = ?", (cur.lastrowid,)).fetchone()
            return dict(row)

    def update(
        self, script_id: int, *, title: str | None = None, content: str | None = None,
        image_media_id: Any = _UNSET, tournament: str | None = None, source: str | None = None,
        topic: str | None = None, safety: str | None = None,
    ) -> dict[str, Any] | None:
        sets, params = [], []
        if title is not None:
            sets.append("title = ?")
            params.append(title)
        if content is not None:
            sets.append("content = ?")
            params.append(content)
        if image_media_id is not _UNSET:
            sets.append("image_media_id = ?")
            params.append(image_media_id)
        if tournament is not None:
            sets.append("tournament = ?")
            params.append(tournament)
        if source is not None:
            sets.append("source = ?")
            params.append(source)
        if topic is not None:
            sets.append("topic = ?")
            params.append(topic)
        if safety is not None:
            sets.append("safety = ?")
            params.append(safety)
        if not sets:
            return self.get(script_id)
        sets.append("updated_at_utc = ?")
        params.append(utc_now_iso())
        params.append(script_id)
        with self.db.connect() as conn:
            conn.execute(f"UPDATE scripts SET {', '.join(sets)} WHERE id = ?", params)
        return self.get(script_id)

    def delete(self, script_id: int) -> int:
        with self.db.connect() as conn:
            return conn.execute("DELETE FROM scripts WHERE id = ?", (script_id,)).rowcount
