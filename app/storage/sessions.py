from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.storage.db import Database, utc_now_iso

# A live session's last_seen is refreshed at most this often: the panel polls
# every few seconds, and without the throttle every request would write to SQLite.
_TOUCH_INTERVAL_SECONDS = 60


class SessionRepository:
    """Live login sessions — one row per issued token.

    A plain stateless JWT cannot be counted or kicked, so each login is recorded
    here; that is what makes the per-account device limit and the superuser's
    "reset sessions" button possible.
    """

    def __init__(self, db: Database) -> None:
        self.db = db

    def create(self, jti: str, user_id: int, ttl_hours: int) -> None:
        now = datetime.now(timezone.utc)
        with self.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO user_sessions (jti, user_id, created_at_utc, last_seen_at_utc, expires_at_utc)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    jti, user_id, now.isoformat(), now.isoformat(),
                    (now + timedelta(hours=ttl_hours)).isoformat(),
                ),
            )

    def active_count(self, user_id: int) -> int:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM user_sessions WHERE user_id = ? AND expires_at_utc > ?",
                (user_id, utc_now_iso()),
            ).fetchone()
            return int(row["n"])

    def active_counts(self) -> dict[int, int]:
        """user_id → live sessions, for the roster (one query instead of N)."""
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT user_id, COUNT(*) AS n FROM user_sessions WHERE expires_at_utc > ? GROUP BY user_id",
                (utc_now_iso(),),
            ).fetchall()
            return {int(row["user_id"]): int(row["n"]) for row in rows}

    def touch(self, jti: str) -> bool:
        """Validate a session and refresh its last_seen. False means revoked or
        expired — the request is then treated as logged out."""
        now = datetime.now(timezone.utc)
        stale_before = (now - timedelta(seconds=_TOUCH_INTERVAL_SECONDS)).isoformat()
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT last_seen_at_utc FROM user_sessions WHERE jti = ? AND expires_at_utc > ?",
                (jti, now.isoformat()),
            ).fetchone()
            if row is None:
                return False
            if row["last_seen_at_utc"] < stale_before:
                conn.execute(
                    "UPDATE user_sessions SET last_seen_at_utc = ? WHERE jti = ?", (now.isoformat(), jti)
                )
            return True

    def delete(self, jti: str) -> None:
        with self.db.connect() as conn:
            conn.execute("DELETE FROM user_sessions WHERE jti = ?", (jti,))

    def delete_for_user(self, user_id: int) -> int:
        """Free every device slot of an account. Returns how many were dropped."""
        with self.db.connect() as conn:
            cursor = conn.execute("DELETE FROM user_sessions WHERE user_id = ?", (user_id,))
            return cursor.rowcount

    def purge_expired(self) -> None:
        with self.db.connect() as conn:
            conn.execute("DELETE FROM user_sessions WHERE expires_at_utc <= ?", (utc_now_iso(),))
