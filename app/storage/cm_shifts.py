from __future__ import annotations

import json

from app.storage.db import Database, utc_now_iso


class CmShiftRepository:
    """Смены менеджеров: кто когда заступил, кто сдал и с каким отчётом.

    Смена — не сессия. Менеджер может закрыть вкладку, пересесть за другой
    компьютер, переоткрыть панель — смена всё это переживает и кончается
    только осознанным «Закрыть смену» либо автоматически на границе суток.
    """

    def __init__(self, db: Database) -> None:
        self.db = db

    def open(self, cm_id: int) -> dict:
        """Открыть смену. Повторный вызов возвращает уже открытую — двух
        одновременных смен у одного человека быть не может (уникальный индекс)."""
        current = self.current(cm_id)
        if current is not None:
            return current
        with self.db.connect() as conn:
            cursor = conn.execute(
                "INSERT INTO cm_shifts (cm_id, opened_at_utc) VALUES (?, ?)",
                (cm_id, utc_now_iso()),
            )
            shift_id = int(cursor.lastrowid)
        return self.get(shift_id)  # type: ignore[return-value]

    def close(self, shift_id: int, report: dict) -> dict | None:
        """Сдать смену. Закрытие только ручное: система сама смену не кончает.

        Колонка auto_closed остаётся ради смен, которые успела закрыть
        автоматика, пока она существовала, — в истории их видно как есть.
        """
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE cm_shifts SET closed_at_utc = ?, report_json = ? "
                "WHERE id = ? AND closed_at_utc IS NULL",
                (utc_now_iso(), json.dumps(report, ensure_ascii=False), shift_id),
            )
        return self.get(shift_id)

    def set_next_check(self, shift_id: int, at_utc: str) -> None:
        """Когда показать следующее напоминание о вовлечённости."""
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE cm_shifts SET next_check_at_utc = ? WHERE id = ?", (at_utc, shift_id)
            )

    def current(self, cm_id: int) -> dict | None:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM cm_shifts WHERE cm_id = ? AND closed_at_utc IS NULL", (cm_id,)
            ).fetchone()
        return _row(row)

    def get(self, shift_id: int) -> dict | None:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM cm_shifts WHERE id = ?", (shift_id,)).fetchone()
        return _row(row)

    def open_shifts(self) -> list[dict]:
        """Все открытые смены с именами — состав, который сейчас на линии."""
        with self.db.connect() as conn:
            rows = conn.execute(
                """
                SELECT s.*, u.display_name, u.username
                FROM cm_shifts s
                JOIN users u ON u.id = s.cm_id
                WHERE s.closed_at_utc IS NULL AND u.is_active = 1
                ORDER BY s.opened_at_utc
                """
            ).fetchall()
        return [_row(row) for row in rows]  # type: ignore[misc]

    def history(
        self, cm_id: int | None = None, limit: int = 30,
        since: str | None = None, until: str | None = None,
    ) -> list[dict]:
        """Закрытые смены. Период задаётся по времени закрытия: смена
        принадлежит тому дню, когда её сдали, — по нему и считают выплату."""
        where = "WHERE s.closed_at_utc IS NOT NULL"
        params: list = []
        if cm_id is not None:
            where += " AND s.cm_id = ?"
            params.append(cm_id)
        if since:
            where += " AND s.closed_at_utc >= ?"
            params.append(since)
        if until:
            where += " AND s.closed_at_utc < ?"
            params.append(until)
        with self.db.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT s.*, u.display_name, u.username
                FROM cm_shifts s JOIN users u ON u.id = s.cm_id
                {where}
                ORDER BY s.closed_at_utc DESC
                LIMIT ?
                """,
                (*params, limit),
            ).fetchall()
        return [_row(row) for row in rows]  # type: ignore[misc]

def _row(row) -> dict | None:
    if row is None:
        return None
    data = dict(row)
    raw = data.pop("report_json", None)
    data["report"] = json.loads(raw) if raw else None
    data["auto_closed"] = bool(data.get("auto_closed"))
    return data
