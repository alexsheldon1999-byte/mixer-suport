"""Подписки браузеров на push-уведомления."""
from __future__ import annotations

from typing import Any

from app.storage.db import Database, utc_now_iso


class PushSubscriptionRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    def save(self, cm_id: int, endpoint: str, p256dh: str, auth: str) -> None:
        """Одно устройство — одна строка. Повторная подписка того же браузера
        приходит с тем же endpoint, поэтому просто обновляем владельца: за одним
        компьютером могут работать разные менеджеры."""
        with self.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO push_subscriptions (cm_id, endpoint, p256dh, auth, created_at_utc)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(endpoint) DO UPDATE SET
                    cm_id = excluded.cm_id,
                    p256dh = excluded.p256dh,
                    auth = excluded.auth
                """,
                (cm_id, endpoint, p256dh, auth, utc_now_iso()),
            )

    def delete(self, endpoint: str) -> None:
        with self.db.connect() as conn:
            conn.execute("DELETE FROM push_subscriptions WHERE endpoint = ?", (endpoint,))

    def for_user(self, cm_id: int) -> list[dict[str, Any]]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM push_subscriptions WHERE cm_id = ?", (cm_id,)
            ).fetchall()
            return [dict(row) for row in rows]

    def for_users(self, cm_ids: list[int]) -> list[dict[str, Any]]:
        if not cm_ids:
            return []
        placeholders = ",".join("?" * len(cm_ids))
        with self.db.connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM push_subscriptions WHERE cm_id IN ({placeholders})", cm_ids
            ).fetchall()
            return [dict(row) for row in rows]

    def mark_ok(self, endpoint: str) -> None:
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE push_subscriptions SET last_ok_at_utc = ? WHERE endpoint = ?",
                (utc_now_iso(), endpoint),
            )
