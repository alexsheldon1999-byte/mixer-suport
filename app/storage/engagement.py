from __future__ import annotations

from app.storage.db import Database, utc_now_iso


class EngagementRepository:
    """Проверки вовлечённости: когда спросили и как быстро ответили."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def create(self, cm_id: int, shift_id: int | None, asked_at: str) -> dict | None:
        with self.db.connect() as conn:
            cursor = conn.execute(
                "INSERT INTO engagement_checks (cm_id, shift_id, asked_at_utc) VALUES (?, ?, ?)",
                (cm_id, shift_id, asked_at),
            )
            row = conn.execute(
                "SELECT * FROM engagement_checks WHERE id = ?", (cursor.lastrowid,)
            ).fetchone()
        return dict(row) if row else None

    def pending(self, cm_id: int) -> dict | None:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM engagement_checks WHERE cm_id = ? AND acked_at_utc IS NULL",
                (cm_id,),
            ).fetchone()
        return dict(row) if row else None

    def ack(self, check_id: int, cm_id: int, now: str | None = None) -> dict | None:
        """Отметить нажатие. Время ответа считаем здесь же: пересчитывать его
        потом из двух отметок пришлось бы в каждом отчёте."""
        now = now or utc_now_iso()
        with self.db.connect() as conn:
            conn.execute(
                """
                UPDATE engagement_checks
                   SET acked_at_utc = ?,
                       response_seconds = CAST(
                           (julianday(?) - julianday(asked_at_utc)) * 86400 AS INTEGER)
                 WHERE id = ? AND cm_id = ? AND acked_at_utc IS NULL
                """,
                (now, now, check_id, cm_id),
            )
            row = conn.execute("SELECT * FROM engagement_checks WHERE id = ?", (check_id,)).fetchone()
        return dict(row) if row else None

    def rows(self, since: str, until: str, cm_ids: list[int] | None = None) -> list[dict]:
        where = ["e.asked_at_utc >= ?", "e.asked_at_utc < ?"]
        params: list = [since, until]
        if cm_ids:
            where.append(f"e.cm_id IN ({', '.join('?' * len(cm_ids))})")
            params += list(cm_ids)
        with self.db.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT e.*, u.display_name, u.username
                FROM engagement_checks e JOIN users u ON u.id = e.cm_id
                WHERE {' AND '.join(where)}
                ORDER BY e.asked_at_utc DESC
                """,
                params,
            ).fetchall()
            return [dict(row) for row in rows]
