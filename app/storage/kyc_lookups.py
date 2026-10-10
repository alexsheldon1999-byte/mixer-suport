from __future__ import annotations

from app.storage.db import Database, utc_now_iso


class KycLookupRepository:
    """Журнал обращений к данным верификации.

    Пишется на каждое обращение, включая безрезультатные: попытка найти человека
    — тоже обращение к его данным, и по журналу должно быть видно, что искали, а
    не только что нашли.
    """

    def __init__(self, db: Database) -> None:
        self.db = db

    def record(
        self,
        user_id: int,
        action: str,
        *,
        result: str = "ok",
        nickname: str | None = None,
        steam_id64: str | None = None,
        applicant_id: str | None = None,
        image_id: str | None = None,
        details: str | None = None,
    ) -> None:
        with self.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO kyc_lookups (user_id, action, nickname, steam_id64,
                                         applicant_id, image_id, result, details, at_utc)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (user_id, action, nickname, steam_id64, applicant_id, image_id,
                 result, details, utc_now_iso()),
            )

    def by_user(self, user_id: int, limit: int = 100) -> list[dict]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM kyc_lookups WHERE user_id = ? ORDER BY at_utc DESC LIMIT ?",
                (user_id, limit),
            ).fetchall()
        return [dict(row) for row in rows]

    def recent(self, limit: int = 200) -> list[dict]:
        """Весь журнал, свежее сверху. Смотрит супервайзер."""
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM kyc_lookups ORDER BY at_utc DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(row) for row in rows]
