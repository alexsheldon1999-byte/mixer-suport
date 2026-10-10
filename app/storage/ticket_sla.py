from __future__ import annotations

from app.storage.db import Database

# Поля, по которым можно резать статистику. Белый список, а не свободная
# строка: значения подставляются в GROUP BY, и любой другой источник здесь
# означал бы SQL-инъекцию.
DIMENSIONS = {
    "cm_id", "tournament", "source", "platform", "topic", "priority",
    "verdict", "ai_handled", "carried_over",
}

_COLUMNS = (
    "ticket_id", "shift_id", "cm_id", "ticket_code", "display_name", "tournament",
    "source", "platform", "topic", "priority", "ai_handled", "carried_over",
    "started_at_utc", "first_response_at_utc", "resolved_at_utc", "closed_at_utc",
    "reaction_seconds", "resolution_seconds", "verdict", "borderline", "shift_closed_at_utc",
)


class TicketSlaRepository:
    """Журнал SLA: строка на каждое оценённое обращение.

    Пишется при закрытии смены и переживает вычистку тикетов — статистика за
    прошлый квартал обязана сходиться с уже выплаченными деньгами.
    """

    def __init__(self, db: Database) -> None:
        self.db = db

    def replace_for_shift(self, shift_id: int, rows: list[dict]) -> int:
        """Переписать журнал смены целиком.

        Пересчёт смены (например, после правки данных) должен давать тот же
        результат, а не удваивать строки, поэтому старые сначала сносим.
        """
        with self.db.connect() as conn:
            conn.execute("DELETE FROM ticket_sla WHERE shift_id = ?", (shift_id,))
            conn.executemany(
                f"INSERT INTO ticket_sla ({', '.join(_COLUMNS)}) "
                f"VALUES ({', '.join('?' * len(_COLUMNS))})",
                [tuple(row.get(col) for col in _COLUMNS) for row in rows],
            )
        return len(rows)

    def shift_ids(self) -> set[int]:
        """Смены, по которым в журнале уже что-то есть."""
        with self.db.connect() as conn:
            return {r["shift_id"] for r in conn.execute("SELECT DISTINCT shift_id FROM ticket_sla")}

    def scored_rows(self) -> list[dict]:
        """Строки и посчитанные по ним секунды — всё, что нужно для переоценки."""
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT id, reaction_seconds, resolution_seconds, verdict, borderline FROM ticket_sla"
            ).fetchall()
            return [dict(r) for r in rows]

    def set_verdicts(self, updates: list[tuple[str, int, int]]) -> int:
        """Переписать вердикты, не трогая ни состав журнала, ни секунды.

        Строка журнала — свидетельство о том, что случилось, и удалять её из-за
        смены норматива нельзя: обращение от этого не перестаёт существовать.
        """
        if not updates:
            return 0
        with self.db.connect() as conn:
            conn.executemany(
                "UPDATE ticket_sla SET verdict = ?, borderline = ? WHERE id = ?", updates
            )
        return len(updates)

    def query(
        self,
        *,
        since: str,
        until: str,
        cm_ids: list[int] | None = None,
        tournaments: list[str] | None = None,
        sources: list[str] | None = None,
        topics: list[str] | None = None,
        verdicts: list[str] | None = None,
        priorities: list[int] | None = None,
        ai_handled: bool | None = None,
        carried_over: bool | None = None,
        borderline: bool | None = None,
        limit: int = 5000,
    ) -> list[dict]:
        """Срез журнала. Период режется по времени закрытия смены: обращение
        принадлежит той смене, в отчёт которой оно попало."""
        where = ["shift_closed_at_utc >= ?", "shift_closed_at_utc < ?"]
        params: list = [since, until]

        for column, values in (
            ("cm_id", cm_ids), ("tournament", tournaments), ("source", sources),
            ("topic", topics), ("verdict", verdicts), ("priority", priorities),
        ):
            if values:
                where.append(f"{column} IN ({', '.join('?' * len(values))})")
                params += list(values)

        for column, flag in (
            ("ai_handled", ai_handled), ("carried_over", carried_over), ("borderline", borderline),
        ):
            if flag is not None:
                where.append(f"{column} = ?")
                params.append(1 if flag else 0)

        params.append(limit)
        with self.db.connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM ticket_sla WHERE {' AND '.join(where)} "
                f"ORDER BY COALESCE(first_response_at_utc, started_at_utc) DESC LIMIT ?",
                params,
            ).fetchall()
            return [dict(row) for row in rows]

    def known_values(self, column: str) -> list[str]:
        """Какие значения вообще встречались — для наполнения фильтров."""
        if column not in DIMENSIONS:
            raise ValueError(f"неизвестное измерение: {column}")
        with self.db.connect() as conn:
            rows = conn.execute(
                f"SELECT DISTINCT {column} AS value FROM ticket_sla "
                f"WHERE {column} IS NOT NULL ORDER BY {column}"
            ).fetchall()
            return [row["value"] for row in rows]
