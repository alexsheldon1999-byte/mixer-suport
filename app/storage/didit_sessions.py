from __future__ import annotations

from typing import Any

from app.storage.db import Database, utc_now_iso

# Пройденная проверка бьёт незавершённую, а та — отказ. Один игрок часто
# подаётся несколько раз, и аналитику нужна та попытка, по которой есть документ.
_RANK = {"Approved": 0, "In Review": 1, "Resubmitted": 1, "In Progress": 2,
         "Awaiting User": 2, "Not Started": 3, "Declined": 4,
         "Expired": 5, "Kyc Expired": 5, "Abandoned": 5}


class DiditSessionRepository:
    """След проверок в Didit: кого отправляли и чем кончилось.

    Никаких персональных данных: только идентификаторы и статусы. Паспорт
    тянется из Didit на лету по session_id и у нас не оседает.
    """

    def __init__(self, db: Database) -> None:
        self.db = db

    def upsert(self, session_id: str, *, vendor_data: str | None = None,
               status: str | None = None, workflow_id: str | None = None,
               created_at_utc: str | None = None, wallet: str | None = None,
               source: str) -> None:
        """Записать или обновить. Повторное уведомление о той же сессии меняет
        статус — именно так вебхук доносит «был In Review, стал Approved».

        Пустые значения не затирают уже известные: уведомление о смене статуса
        не обязано нести `vendor_data`, а терять связку с игроком нельзя.
        """
        with self.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO didit_sessions (session_id, vendor_data, status, workflow_id,
                                            created_at_utc, wallet, seen_at_utc, source)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(session_id) DO UPDATE
                    SET vendor_data    = COALESCE(excluded.vendor_data, didit_sessions.vendor_data),
                        status         = COALESCE(excluded.status, didit_sessions.status),
                        workflow_id    = COALESCE(excluded.workflow_id, didit_sessions.workflow_id),
                        created_at_utc = COALESCE(excluded.created_at_utc, didit_sessions.created_at_utc),
                        wallet         = COALESCE(excluded.wallet, didit_sessions.wallet),
                        seen_at_utc    = excluded.seen_at_utc,
                        source         = excluded.source
                """,
                (session_id, vendor_data or None, status or None, workflow_id or None,
                 created_at_utc or None, wallet or None, utc_now_iso(), source),
            )

    def by_vendor_data(self, vendor_data: str) -> list[dict[str, Any]]:
        """Все проверки игрока, лучшая первой."""
        with self.db.connect() as conn:
            rows = [dict(r) for r in conn.execute(
                "SELECT * FROM didit_sessions WHERE vendor_data = ?", (vendor_data,))]
        return sorted(rows, key=lambda r: (_RANK.get(r["status"], 9),
                                           r.get("created_at_utc") or ""))

    def all_best(self) -> dict[str, dict[str, Any]]:
        """SteamID64 → лучшая проверка этого игрока, одним запросом.

        Для списка игроков: он строится по всему составу турниров, и ходить в
        базу на каждого — это сотни запросов на одну отрисовку страницы.
        """
        best: dict[str, dict[str, Any]] = {}
        with self.db.connect() as conn:
            rows = [dict(r) for r in conn.execute(
                "SELECT * FROM didit_sessions WHERE vendor_data IS NOT NULL AND vendor_data != ''")]
        for row in rows:
            key = row["vendor_data"]
            current = best.get(key)
            if current is None or _RANK.get(row["status"], 9) < _RANK.get(current["status"], 9):
                best[key] = row
        return best

    def get(self, session_id: str) -> dict[str, Any] | None:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM didit_sessions WHERE session_id = ?",
                               (session_id,)).fetchone()
        return dict(row) if row else None

    def known_ids(self) -> set[str]:
        """Что мы уже видели — по этому сверка понимает, чего не хватает."""
        with self.db.connect() as conn:
            return {r[0] for r in conn.execute("SELECT session_id FROM didit_sessions")}

    def search(self, needle: str, limit: int = 50) -> list[dict[str, Any]]:
        """Поиск по кошельку или Steam ID — по подстроке, без учёта регистра.

        Кошелёк люди диктуют по телефону и пишут с ошибками, поэтому подстрока,
        а не точное совпадение: по «honeyb» найдётся «honeyb.pcash».
        """
        like = f"%{needle.strip().casefold()}%"
        with self.db.connect() as conn:
            rows = [dict(r) for r in conn.execute(
                "SELECT * FROM didit_sessions "
                "WHERE LOWER(COALESCE(wallet, '')) LIKE ? "
                "   OR LOWER(COALESCE(vendor_data, '')) LIKE ? "
                "ORDER BY created_at_utc DESC LIMIT ?", (like, like, limit))]
        return sorted(rows, key=lambda r: _RANK.get(r["status"], 9))

    def approved(self) -> list[dict[str, Any]]:
        """Все пройденные проверки, от старых к новым."""
        with self.db.connect() as conn:
            return [dict(r) for r in conn.execute(
                "SELECT * FROM didit_sessions WHERE status = 'Approved' "
                "ORDER BY created_at_utc")]

    def counts_by_source(self) -> dict[str, int]:
        """Откуда узнавали о сессиях. Если всё приходит сверкой, а не вебхуком —
        уведомления опять не доходят, и это видно без чтения логов."""
        with self.db.connect() as conn:
            return {r[0]: r[1] for r in conn.execute(
                "SELECT source, COUNT(*) FROM didit_sessions GROUP BY source")}
