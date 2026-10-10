from __future__ import annotations

import sqlite3

from app.models import User
from app.storage.db import Database, utc_now_iso


class DuplicateUsernameError(Exception):
    pass


class UserRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    def get_by_id(self, user_id: int) -> User | None:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            return User.from_row(row) if row else None

    def get_by_username(self, username: str) -> User | None:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
            return User.from_row(row) if row else None

    def list_by_role(self, role: str) -> list[User]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM users WHERE role = ? ORDER BY display_name, username", (role,)
            ).fetchall()
            return [User.from_row(row) for row in rows]

    def has_superuser(self) -> bool:
        with self.db.connect() as conn:
            row = conn.execute("SELECT 1 FROM users WHERE role = 'superuser' LIMIT 1").fetchone()
            return row is not None

    def create(
        self, *, username: str, password_hash: str, role: str,
        display_name: str | None, created_by: int | None = None, max_sessions: int = 1,
    ) -> User:
        try:
            with self.db.connect() as conn:
                now = utc_now_iso()
                cursor = conn.execute(
                    """
                    INSERT INTO users (username, password_hash, role, display_name,
                                       created_at_utc, created_by, password_set_at_utc, max_sessions)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (username, password_hash, role, display_name, now, created_by, now, max(max_sessions, 0)),
                )
                row = conn.execute("SELECT * FROM users WHERE id = ?", (cursor.lastrowid,)).fetchone()
                return User.from_row(row)
        except sqlite3.IntegrityError as exc:
            raise DuplicateUsernameError(username) from exc

    def set_active(self, user_id: int, is_active: bool) -> None:
        with self.db.connect() as conn:
            conn.execute("UPDATE users SET is_active = ? WHERE id = ?", (1 if is_active else 0, user_id))

    def set_password(self, user_id: int, password_hash: str) -> None:
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE users SET password_hash = ?, password_set_at_utc = ? WHERE id = ?",
                (password_hash, utc_now_iso(), user_id),
            )

    def set_max_sessions(self, user_id: int, max_sessions: int) -> None:
        """How many devices may hold a live session; 0 = unlimited."""
        with self.db.connect() as conn:
            conn.execute("UPDATE users SET max_sessions = ? WHERE id = ?", (max(max_sessions, 0), user_id))
