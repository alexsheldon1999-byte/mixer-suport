from __future__ import annotations

import json
from typing import Any

from app.storage.db import Database, utc_now_iso


class SettingsRepository:
    """Runtime settings editable from the panel.

    Separate from `.env` on purpose: `.env` holds secrets and things that need a
    restart, this holds what a superuser flips during a shift.
    """

    def __init__(self, db: Database) -> None:
        self.db = db

    def get(self, key: str, default: Any = None) -> Any:
        with self.db.connect() as conn:
            row = conn.execute("SELECT value FROM app_settings WHERE key = ?", (key,)).fetchone()
        if row is None:
            return default
        try:
            return json.loads(row["value"])
        except json.JSONDecodeError:
            return default

    def set(self, key: str, value: Any, user_id: int | None = None) -> None:
        with self.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO app_settings (key, value, updated_at_utc, updated_by)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(key) DO UPDATE
                    SET value = excluded.value,
                        updated_at_utc = excluded.updated_at_utc,
                        updated_by = excluded.updated_by
                """,
                (key, json.dumps(value, ensure_ascii=False), utc_now_iso(), user_id),
            )
