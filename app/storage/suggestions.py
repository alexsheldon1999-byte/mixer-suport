from __future__ import annotations

from typing import Any

from app.storage.db import Database, utc_now_iso

ACCEPTED = "accepted"  # отправлен как есть
EDITED = "edited"      # взят в поле ответа и правился
REJECTED = "rejected"  # не подошёл
OUTCOMES = (ACCEPTED, EDITED, REJECTED)


class SuggestionRepository:
    """Черновики ответов от ИИ и вердикт менеджера по каждому.

    Доля `accepted` без правок — измеримая точность модели на ваших обращениях;
    ради неё таблица и существует.
    """

    def __init__(self, db: Database) -> None:
        self.db = db

    def create(
        self, ticket_id: int, message_id: int | None, action: str, reply: str,
        confidence: float, reason: str, model: str, script_id: int | None = None,
    ) -> int:
        """`script_id` — модель не сочинила ответ, а выбрала готовый.

        Тогда пользователю уходит скрипт целиком, вместе с картинкой, а не
        пересказ: утверждённые формулировки для того и утверждались.
        """
        with self.db.connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO ai_suggestions
                    (ticket_id, message_id, action, reply, confidence, reason, model,
                     script_id, created_at_utc)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (ticket_id, message_id, action, reply, confidence, reason, model,
                 script_id, utc_now_iso()),
            )
            return int(cursor.lastrowid)

    def pending_for_ticket(self, ticket_id: int) -> dict[str, Any] | None:
        """Последняя AI-подсказка, по которой менеджер ещё не решил.

        action='answer' — готовый черновик; action='escalate' — видимая причина,
        почему ИИ не стал предлагать ответ.
        """
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM ai_suggestions WHERE ticket_id = ? AND outcome IS NULL "
                "ORDER BY id DESC LIMIT 1",
                (ticket_id,),
            ).fetchone()
            return dict(row) if row else None

    def get(self, suggestion_id: int) -> dict[str, Any] | None:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM ai_suggestions WHERE id = ?", (suggestion_id,)).fetchone()
            return dict(row) if row else None

    def decide(self, suggestion_id: int, outcome: str, cm_id: int) -> None:
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE ai_suggestions SET outcome = ?, decided_by_cm_id = ?, decided_at_utc = ? "
                "WHERE id = ? AND outcome IS NULL",
                (outcome, cm_id, utc_now_iso(), suggestion_id),
            )

    def accuracy(self, since_iso: str) -> dict[str, int]:
        """Сколько черновиков и как их оценили — метрика качества модели."""
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT outcome, COUNT(*) AS n FROM ai_suggestions "
                "WHERE created_at_utc >= ? AND action = 'answer' GROUP BY outcome",
                (since_iso,),
            ).fetchall()
        counts = {outcome: 0 for outcome in OUTCOMES}
        counts["pending"] = 0
        for row in rows:
            counts[row["outcome"] or "pending"] = int(row["n"])
        return counts
