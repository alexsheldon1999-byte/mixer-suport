from __future__ import annotations

from app.storage.db import Database, utc_now_iso

# Пройденная верификация бьёт незавершённую, а та — отказ. Один игрок часто
# подаётся несколько раз, и аналитику нужна та попытка, по которой есть документ.
_RANK = {"GREEN": 0, None: 1, "": 1, "RED": 2}


class KycLinkRepository:
    """Индекс «SteamID64 → заявка в Sumsub».

    Никаких персональных данных: только идентификаторы и статусы. Паспорт
    тянется из Sumsub на лету по applicant_id и у нас не оседает.
    """

    def __init__(self, db: Database) -> None:
        self.db = db

    def upsert(
        self,
        applicant_id: str,
        steam_id64: str,
        *,
        source: str,
        review_answer: str | None = None,
        review_status: str | None = None,
        level_name: str | None = None,
        created_at_utc: str | None = None,
    ) -> None:
        """Записать связку. Повторный разбор того же аппликанта обновляет статус —
        именно так вебхук доносит «был pending, стал GREEN»."""
        with self.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO kyc_links (applicant_id, steam_id64, review_answer, review_status,
                                       level_name, source, created_at_utc, linked_at_utc)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(applicant_id) DO UPDATE
                    SET steam_id64    = excluded.steam_id64,
                        review_answer = excluded.review_answer,
                        review_status = excluded.review_status,
                        level_name    = excluded.level_name,
                        source        = excluded.source,
                        created_at_utc = excluded.created_at_utc,
                        linked_at_utc = excluded.linked_at_utc
                """,
                (applicant_id, steam_id64, review_answer, review_status,
                 level_name, source, created_at_utc, utc_now_iso()),
            )

    def by_steam(self, steam_id64: str) -> list[dict]:
        """Все попытки верификации этого игрока, лучшая первой."""
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM kyc_links WHERE steam_id64 = ?", (steam_id64,)
            ).fetchall()
        # Сортировка в Python, а не в SQL: порядок задан смыслом статусов, и
        # выражать его через CASE в запросе — прятать правило в строку.
        # Два прохода, потому что sort устойчив: сначала свежие сверху, затем
        # по статусу — внутри одного статуса порядок по дате сохраняется.
        by_date = sorted((dict(row) for row in rows),
                         key=lambda link: link["created_at_utc"] or "", reverse=True)
        return sorted(by_date, key=lambda link: _RANK.get(link["review_answer"], 1))

    def best_for_steam(self, steam_id64: str) -> dict | None:
        """Та заявка, которую стоит показать аналитику. None — связки нет."""
        links = self.by_steam(steam_id64)
        return links[0] if links else None

    def all_best(self) -> dict[str, dict]:
        """SteamID64 → лучшая заявка этого игрока, по всему индексу разом.

        Для списка игроков: их сотни, и запрос на каждого превратил бы открытие
        вкладки в сотни обращений к базе.

        ponytail: индекс читается целиком в память. Потолок — число заявок в
        Sumsub; на тысячах это доли мегабайта и миллисекунды. Станет десятки
        тысяч — заменить на GROUP BY с выбором лучшей строки прямо в SQL.
        """
        with self.db.connect() as conn:
            rows = [dict(row) for row in conn.execute("SELECT * FROM kyc_links")]

        by_steam: dict[str, list[dict]] = {}
        for row in rows:
            by_steam.setdefault(row["steam_id64"], []).append(row)

        best: dict[str, dict] = {}
        for steam_id64, links in by_steam.items():
            # Тот же порядок, что и в by_steam: пройденная проверка, потом
            # незавершённая, потом отказ; внутри статуса — свежая.
            by_date = sorted(links, key=lambda link: link["created_at_utc"] or "", reverse=True)
            best[steam_id64] = sorted(by_date, key=lambda link: _RANK.get(link["review_answer"], 1))[0]
        return best

    def count(self) -> int:
        with self.db.connect() as conn:
            return conn.execute("SELECT COUNT(*) AS n FROM kyc_links").fetchone()["n"]

    def stats(self) -> dict:
        """Состояние индекса. Показывается аналитику: пустой индекс объясняет
        безрезультатный поиск лучше, чем «ничего не найдено» без причины."""
        with self.db.connect() as conn:
            row = conn.execute(
                """
                SELECT COUNT(*) AS total,
                       COUNT(DISTINCT steam_id64) AS players,
                       SUM(CASE WHEN review_answer = 'GREEN' THEN 1 ELSE 0 END) AS verified
                FROM kyc_links
                """
            ).fetchone()
        return {
            "total": row["total"] or 0,
            "players": row["players"] or 0,
            "verified": row["verified"] or 0,
        }
