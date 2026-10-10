from __future__ import annotations

import json
from typing import Any

from app.models import InboundMessage
from app.storage.db import Database, utc_now_iso, scope_sql


class ChannelCommentRepository:
    """Pending channel comments waiting for a CM to turn them into tickets."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def create_pending(self, message: InboundMessage) -> None:
        with self.db.connect() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO channel_comments (
                    platform, external_user_id, external_username, display_name,
                    conversation_ref, text, attachments_json, external_message_id,
                    dedup_key, sent_at_utc, received_at_utc, tournament
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    message.platform, message.external_user_id, message.external_username, message.display_name,
                    json.dumps(message.conversation_ref, ensure_ascii=False),
                    message.text,
                    json.dumps(message.attachments, ensure_ascii=False) if message.attachments else None,
                    message.external_message_id,
                    message.dedup_key,
                    message.sent_at.isoformat() if message.sent_at else None,
                    utc_now_iso(),
                    message.tournament,
                ),
            )

    def list_pending(self, tournament: str | None = None) -> list[dict[str, Any]]:
        where = ["status = 'pending'"]
        params: list = []
        if tournament:
            clause, args = scope_sql("tournament", tournament)
            where.append(clause)
            params.extend(args)
        with self.db.connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM channel_comments WHERE {' AND '.join(where)} ORDER BY received_at_utc DESC",
                params,
            ).fetchall()
            return [self._decode(r) for r in rows]

    def list_feed(self, tournament: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
        """The newest `limit` comments of any status, oldest first — the chat feed
        of the channel's comment section. Accepted ones carry their ticket code so
        the panel can mark them as already taken."""
        where = []
        params: list = []
        if tournament:
            clause, args = scope_sql("c.tournament", tournament)
            where.append(clause)
            params.extend(args)
        clause = f"WHERE {' AND '.join(where)}" if where else ""
        params.append(limit)
        with self.db.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT c.*, t.ticket_code AS ticket_code, t.status AS ticket_status
                FROM channel_comments c
                LEFT JOIN tickets t ON t.id = c.ticket_id
                {clause}
                ORDER BY COALESCE(c.sent_at_utc, c.received_at_utc) DESC, c.id DESC
                LIMIT ?
                """,
                params,
            ).fetchall()
            return [self._decode(row) for row in reversed(rows)]

    def get(self, comment_id: int) -> dict[str, Any] | None:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM channel_comments WHERE id = ?", (comment_id,)).fetchone()
            return self._decode(row) if row else None

    def claim(self, comment_id: int, cm_id: int) -> dict[str, Any] | None:
        with self.db.connect() as conn:
            cur = conn.execute(
                "UPDATE channel_comments SET status = 'processing', accepted_by_cm_id = ?, accepted_at_utc = ? "
                "WHERE id = ? AND status = 'pending'",
                (cm_id, utc_now_iso(), comment_id),
            )
            if cur.rowcount == 0:
                return None
            row = conn.execute("SELECT * FROM channel_comments WHERE id = ?", (comment_id,)).fetchone()
            return self._decode(row) if row else None

    def set_reaction(self, comment_id: int, emoji: str | None, cm_id: int) -> dict[str, Any] | None:
        """Remember the reaction shown in the panel; None clears it."""
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE channel_comments SET reaction = ?, reacted_by_cm_id = ? WHERE id = ?",
                (emoji, cm_id if emoji else None, comment_id),
            )
        return self.get(comment_id)

    def mark_deleted(self, comment_id: int, cm_id: int) -> dict[str, Any] | None:
        """Комментарий убран у пользователей. Строку не сносим: в панели должно
        остаться видно, что тут было сообщение и кто его убрал."""
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE channel_comments SET deleted_at_utc = ?, deleted_by_cm_id = ? WHERE id = ?",
                (utc_now_iso(), cm_id, comment_id),
            )
        return self.get(comment_id)

    def mark_accepted(self, comment_id: int, ticket_id: int) -> None:
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE channel_comments SET status = 'accepted', ticket_id = ? WHERE id = ?",
                (ticket_id, comment_id),
            )

    @staticmethod
    def _decode(row: Any) -> dict[str, Any]:
        data = dict(row)
        data["conversation_ref"] = json.loads(data["conversation_ref"])
        raw = data.get("attachments_json")
        data["attachments"] = json.loads(raw) if raw else []
        return data
