"""Хранилище оценок поддержки: опросы, ответы, журнал событий.

Каждый переход состояния — один UPDATE с условием на прежнее состояние. Так
два процесса (web и шлюз Discord) и два одновременных нажатия не могут
провести опрос через один переход дважды: второй получает rowcount 0.
"""
from __future__ import annotations

import json
import secrets
import sqlite3
from typing import Any

from app.storage.db import Database

# Что считается «опрос ещё идёт» для треда Discord: пока он не архивирован,
# сообщения игрока в нём — не новое обращение.
_THREAD_ACTIVE = ("open", "archive_due", "failed")


def new_token() -> str:
    """10 символов base64url ≈ 60 бит: угадать чужой опрос нельзя, а
    callback_data Telegram (64 байта) вмещает его с запасом."""
    return secrets.token_urlsafe(8)[:10]


def _row(row) -> dict | None:
    return dict(row) if row is not None else None


class CsatRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    # ------------------------------------------------------------ creation
    @staticmethod
    def create_in(conn: sqlite3.Connection, *, ticket: dict, cm_id: int, shift_id: int | None,
                  closed_at: str, now: str, thread_id: str | None) -> int:
        """Завести опрос внутри уже открытой транзакции закрытия тикета.

        `episode_key` уникален: повторный вызов по тому же эпизоду ничего не
        создаёт и возвращает существующий опрос.
        """
        episode = f"{ticket['id']}:{closed_at}"
        existing = conn.execute(
            "SELECT id FROM csat_surveys WHERE episode_key = ?", (episode,)
        ).fetchone()
        if existing is not None:
            return int(existing["id"])
        chat = json.loads(ticket["conversation_ref"]).get("chat_id")
        cursor = conn.execute(
            """
            INSERT INTO csat_surveys (
                token, episode_key, ticket_id, ticket_code, platform, tournament, source,
                external_user_id, cm_id, shift_id, closed_at_utc, created_at_utc,
                conversation_ref, thread_id, next_attempt_at_utc, thread_state, chat_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                new_token(), episode, ticket["id"], ticket.get("ticket_code"), ticket["platform"],
                ticket["tournament"], ticket.get("source"), ticket["external_user_id"], cm_id,
                shift_id, closed_at, now, ticket["conversation_ref"], thread_id, now,
                "open" if thread_id else "none",
                str(chat) if chat is not None and ticket["platform"] == "telegram" else None,
            ),
        )
        survey_id = int(cursor.lastrowid)
        conn.execute(
            "INSERT INTO csat_events (survey_id, event, at_utc) VALUES (?, 'created', ?)",
            (survey_id, now),
        )
        return survey_id

    # --------------------------------------------------------------- reads
    def get(self, survey_id: int) -> dict | None:
        with self.db.connect() as conn:
            return _row(conn.execute("SELECT * FROM csat_surveys WHERE id = ?", (survey_id,)).fetchone())

    def get_by_token(self, token: str) -> dict | None:
        with self.db.connect() as conn:
            return _row(conn.execute("SELECT * FROM csat_surveys WHERE token = ?", (token,)).fetchone())

    def for_ticket(self, ticket_id: int) -> list[dict]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM csat_surveys WHERE ticket_id = ? ORDER BY id", (ticket_id,)
            ).fetchall()
            return [dict(r) for r in rows]

    def response_for(self, survey_id: int) -> dict | None:
        with self.db.connect() as conn:
            return _row(conn.execute(
                "SELECT * FROM csat_responses WHERE survey_id = ?", (survey_id,)
            ).fetchone())

    def active_thread(self, platform: str, tournament: str, thread_id: str) -> dict | None:
        """Опрос, который ещё держит тред открытым. Пока он есть, сообщения
        игрока в треде — не новое обращение."""
        placeholders = ",".join("?" * len(_THREAD_ACTIVE))
        with self.db.connect() as conn:
            return _row(conn.execute(
                f"SELECT * FROM csat_surveys WHERE platform = ? AND tournament = ? AND thread_id = ? "
                f"AND thread_state IN ({placeholders}) ORDER BY id DESC LIMIT 1",
                (platform, tournament, str(thread_id), *_THREAD_ACTIVE),
            ).fetchone())

    def any_thread_survey(self, platform: str, tournament: str, thread_id: str) -> bool:
        """Был ли опрос в этом треде — в любом состоянии. Опросы переживают
        удаление тикетов, поэтому по ним тред узнаётся и через полгода."""
        with self.db.connect() as conn:
            return conn.execute(
                "SELECT 1 FROM csat_surveys WHERE platform = ? AND tournament = ? AND thread_id = ? LIMIT 1",
                (platform, tournament, str(thread_id)),
            ).fetchone() is not None

    def find_comment_prompt(self, platform: str, tournament: str, chat_id: str,
                            prompt_message_id: str) -> list[dict]:
        """Опросы, чьё приглашение — сообщение `prompt_message_id` в чате
        `chat_id`. message_id в Telegram уникален только внутри чата, поэтому
        чат — часть ключа. Отдаём все совпадения: выбор по автору и состоянию
        делает сервис, а не «последний по id»."""
        with self.db.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM csat_surveys
                WHERE platform = ? AND tournament = ? AND comment_prompt_message_id = ?
                  AND (chat_id = ?
                       -- опросы до миграции 055, если заполнение их не задело
                       OR (chat_id IS NULL
                           AND CAST(json_extract(conversation_ref, '$.chat_id') AS TEXT) = ?))
                ORDER BY id DESC
                """,
                (platform, tournament, str(prompt_message_id), str(chat_id), str(chat_id)),
            ).fetchall()
            return [dict(r) for r in rows]

    # ------------------------------------------------------------ delivery
    #
    # Каждая попытка получает своё поколение (delivery_attempt_id). Все записи
    # итога условны по нему: обработчик, у которого попытку отобрали
    # (восстановление после сбоя), уже ничего не перепишет.
    #
    # Зависшая отправка (`sending` с истёкшей арендой) НЕ отправляется снова:
    # запрос мог дойти, и карточка уже у человека. Она уходит в `unknown`, а
    # для Discord — на сверку с историей треда (см. сервис).

    def claim_deliveries(self, now: str, lease_until: str, limit: int = 20) -> list[dict]:
        """Захватить ещё не начатые отправки."""
        with self.db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            ids = [int(r["id"]) for r in conn.execute(
                "SELECT id FROM csat_surveys WHERE delivery_state = 'pending' "
                "AND COALESCE(next_attempt_at_utc, '') <= ? ORDER BY id LIMIT ?",
                (now, limit),
            ).fetchall()]
            claimed = []
            for survey_id in ids:
                cur = conn.execute(
                    """
                    UPDATE csat_surveys
                       SET delivery_state = 'sending', delivery_lease_until = ?,
                           delivery_attempts = delivery_attempts + 1, delivery_attempt_id = ?
                     WHERE id = ? AND delivery_state = 'pending'
                    """,
                    (lease_until, new_token(), survey_id),
                )
                if cur.rowcount:
                    claimed.append(dict(conn.execute(
                        "SELECT * FROM csat_surveys WHERE id = ?", (survey_id,)
                    ).fetchone()))
            return claimed

    def recover_stale_sending(self, now: str, expires_for) -> list[dict]:
        """Отправки, чей обработчик пропал посреди запроса, → `unknown`.

        Поколение сбрасывается — поздний ответ пропавшего обработчика не
        запишется. Срок голоса отсчитывается от восстановления: карточка
        могла дойти, и игрок должен успеть по ней проголосовать.
        `expires_for(platform)` — срок голоса для платформы."""
        done = []
        with self.db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            rows = conn.execute(
                "SELECT id, platform FROM csat_surveys WHERE delivery_state = 'sending' "
                "AND delivery_lease_until < ?",
                (now,),
            ).fetchall()
            for row in rows:
                cur = conn.execute(
                    """
                    UPDATE csat_surveys
                       SET delivery_state = 'unknown', delivery_attempt_id = NULL,
                           delivery_lease_until = NULL, next_attempt_at_utc = ?,
                           sent_at_utc = COALESCE(sent_at_utc, ?),
                           expires_at_utc = COALESCE(expires_at_utc, ?),
                           last_error = 'обработчик отправки прервался, исход неизвестен'
                     WHERE id = ? AND delivery_state = 'sending' AND delivery_lease_until < ?
                    """,
                    (now, now, expires_for(row["platform"]), row["id"], now),
                )
                if cur.rowcount:
                    self._event(conn, int(row["id"]), "delivery_unknown", now=now,
                                details={"reason": "stale_lease"})
                    done.append(dict(conn.execute(
                        "SELECT * FROM csat_surveys WHERE id = ?", (row["id"],)
                    ).fetchone()))
        return done

    def mark_sent(self, survey_id: int, attempt_id: str, *, message_id: str | None, sent_at: str,
                  expires_at: str, now: str) -> bool:
        """Платформа подтвердила отправку. Игрок мог уже проголосовать по
        карточке (тогда состояние уже `sent`) — id сообщения всё равно нужен."""
        with self.db.connect() as conn:
            cur = conn.execute(
                """
                UPDATE csat_surveys
                   SET delivery_state = 'sent', message_id = ?, sent_at_utc = ?,
                       expires_at_utc = COALESCE(expires_at_utc, ?),
                       delivery_lease_until = NULL, last_error = NULL
                 WHERE id = ? AND delivery_attempt_id = ? AND delivery_state IN ('sending', 'sent')
                """,
                (message_id, sent_at, expires_at, survey_id, attempt_id),
            )
            if cur.rowcount:
                self._event(conn, survey_id, "sent", now=now, details={"message_id": message_id})
            return cur.rowcount > 0

    def mark_unknown(self, survey_id: int, attempt_id: str, *, error: str, sent_at: str,
                     expires_at: str, now: str) -> bool:
        """Запрос ушёл, подтверждения нет: опрос, скорее всего, у человека,
        и повторять его без проверки нельзя."""
        with self.db.connect() as conn:
            cur = conn.execute(
                """
                UPDATE csat_surveys
                   SET delivery_state = 'unknown', sent_at_utc = ?, expires_at_utc = ?,
                       delivery_lease_until = NULL, last_error = ?, next_attempt_at_utc = ?
                 WHERE id = ? AND delivery_attempt_id = ? AND delivery_state = 'sending'
                """,
                (sent_at, expires_at, error[:500], now, survey_id, attempt_id),
            )
            if cur.rowcount:
                self._event(conn, survey_id, "delivery_unknown", now=now, details={"error": error[:500]})
            return cur.rowcount > 0

    def mark_delivery_retry(self, survey_id: int, attempt_id: str, *, error: str, next_at: str,
                            now: str) -> bool:
        """Отказ, при котором запрос заведомо не обработан, — можно повторить."""
        with self.db.connect() as conn:
            cur = conn.execute(
                """
                UPDATE csat_surveys
                   SET delivery_state = 'pending', next_attempt_at_utc = ?,
                       delivery_lease_until = NULL, last_error = ?
                 WHERE id = ? AND delivery_attempt_id = ? AND delivery_state = 'sending'
                """,
                (next_at, error[:500], survey_id, attempt_id),
            )
            if cur.rowcount:
                self._event(conn, survey_id, "delivery_failed", now=now,
                            details={"error": error[:500], "retry": True})
            return cur.rowcount > 0

    def mark_delivery_failed(self, survey_id: int, attempt_id: str | None, *, error: str, now: str,
                             gone: bool = False) -> bool:
        """Попытки кончились или отказ окончательный. Опрос остаётся для
        разбора; тред Discord, который ради него держали открытым, уходит в
        архив (а если треда больше нет — помечается `gone`)."""
        if gone:
            thread = "'gone'"
        else:
            thread = "CASE WHEN thread_state = 'open' THEN 'archive_due' ELSE thread_state END"
        if attempt_id is None:
            fence, fence_args = "delivery_attempt_id IS NULL", []
        else:
            fence, fence_args = "delivery_attempt_id = ?", [attempt_id]
        with self.db.connect() as conn:
            cur = conn.execute(
                f"""
                UPDATE csat_surveys
                   SET delivery_state = 'failed', delivery_lease_until = NULL, last_error = ?,
                       vote_state = CASE WHEN vote_state = 'awaiting' THEN 'cancelled' ELSE vote_state END,
                       archive_due_at_utc = CASE WHEN thread_state = 'open' THEN ? ELSE archive_due_at_utc END,
                       thread_state = CASE WHEN thread_state IN ('open', 'archive_due', 'failed')
                                           THEN {thread} ELSE thread_state END
                 WHERE id = ? AND {fence} AND delivery_state IN ('sending', 'unknown')
                """,
                (error[:500], now, survey_id, *fence_args),
            )
            if cur.rowcount:
                self._event(conn, survey_id, "delivery_failed", now=now,
                            details={"error": error[:500], "retry": False, "gone": gone})
            return cur.rowcount > 0

    def claim_reconciles(self, now: str, lease_until: str, max_attempts: int,
                         limit: int = 10) -> list[dict]:
        """Опросы Discord с неизвестным исходом, которые пора сверить с тредом."""
        with self.db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            ids = [int(r["id"]) for r in conn.execute(
                """
                SELECT id FROM csat_surveys
                WHERE platform = 'discord' AND delivery_state = 'unknown'
                  AND vote_state = 'awaiting' AND reconcile_attempts < ?
                  AND COALESCE(next_attempt_at_utc, '') <= ?
                  AND COALESCE(delivery_lease_until, '') < ?
                ORDER BY id LIMIT ?
                """,
                (max_attempts, now, now, limit),
            ).fetchall()]
            claimed = []
            for survey_id in ids:
                cur = conn.execute(
                    """
                    UPDATE csat_surveys
                       SET delivery_lease_until = ?, delivery_attempt_id = ?,
                           reconcile_attempts = reconcile_attempts + 1
                     WHERE id = ? AND delivery_state = 'unknown'
                       AND COALESCE(delivery_lease_until, '') < ?
                    """,
                    (lease_until, new_token(), survey_id, now),
                )
                if cur.rowcount:
                    claimed.append(dict(conn.execute(
                        "SELECT * FROM csat_surveys WHERE id = ?", (survey_id,)
                    ).fetchone()))
            return claimed

    def resolve_unknown(self, survey_id: int, attempt_id: str, *, found: bool, message_id: str | None,
                        sent_at: str | None, expires_at: str | None, now: str) -> bool:
        """Итог сверки: карточка найдена → `sent` с её временем; достоверно
        не найдена → обратно в `pending` (повтор безопасен)."""
        with self.db.connect() as conn:
            if found:
                cur = conn.execute(
                    """
                    UPDATE csat_surveys
                       SET delivery_state = 'sent', message_id = ?, sent_at_utc = ?, expires_at_utc = ?,
                           delivery_lease_until = NULL, last_error = NULL
                     WHERE id = ? AND delivery_attempt_id = ? AND delivery_state = 'unknown'
                    """,
                    (message_id, sent_at, expires_at, survey_id, attempt_id),
                )
            else:
                cur = conn.execute(
                    """
                    UPDATE csat_surveys
                       SET delivery_state = 'pending', next_attempt_at_utc = ?, sent_at_utc = NULL,
                           expires_at_utc = NULL, delivery_lease_until = NULL,
                           last_error = 'карточки в треде нет — отправка повторится'
                     WHERE id = ? AND delivery_attempt_id = ? AND delivery_state = 'unknown'
                       AND vote_state = 'awaiting'
                    """,
                    (now, survey_id, attempt_id),
                )
            if cur.rowcount:
                self._event(conn, survey_id, "reconciled", now=now,
                            details={"found": found, "message_id": message_id})
            return cur.rowcount > 0

    def release_reconcile(self, survey_id: int, attempt_id: str, *, error: str, next_at: str) -> None:
        """Сверка не удалась (сеть) — попробуем позже, исход остаётся неизвестным."""
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE csat_surveys SET delivery_lease_until = NULL, next_attempt_at_utc = ?, last_error = ? "
                "WHERE id = ? AND delivery_attempt_id = ? AND delivery_state = 'unknown'",
                (next_at, error[:500], survey_id, attempt_id),
            )

    def retry_delivery(self, survey_id: int, *, actor: int, now: str) -> bool:
        """Ручной повтор неудачной отправки — того же опроса, не нового."""
        with self.db.connect() as conn:
            cur = conn.execute(
                """
                UPDATE csat_surveys
                   SET delivery_state = 'pending', next_attempt_at_utc = ?, delivery_attempts = 0,
                       vote_state = 'awaiting', last_error = NULL,
                       thread_state = CASE WHEN thread_state = 'archive_due' THEN 'open' ELSE thread_state END,
                       archive_due_at_utc = CASE WHEN thread_state = 'archive_due' THEN NULL ELSE archive_due_at_utc END
                 WHERE id = ? AND delivery_state = 'failed'
                   AND thread_state NOT IN ('archived', 'gone')
                   AND NOT EXISTS (SELECT 1 FROM csat_responses r WHERE r.survey_id = csat_surveys.id)
                """,
                (now, survey_id),
            )
            if cur.rowcount:
                self._event(conn, survey_id, "delivery_retry", now=now, actor=actor)
            return cur.rowcount > 0

    def cancel_pending(self, now: str) -> int:
        """Функцию выключили: неотправленные опросы отменяются, их треды
        Discord архивируются — голосовать в них уже некому предложить."""
        with self.db.connect() as conn:
            ids = [int(r["id"]) for r in conn.execute(
                "SELECT id FROM csat_surveys WHERE delivery_state = 'pending'"
            ).fetchall()]
            for survey_id in ids:
                cur = conn.execute(
                    """
                    UPDATE csat_surveys
                       SET delivery_state = 'cancelled', vote_state = 'cancelled',
                           thread_state = CASE WHEN thread_state = 'open' THEN 'archive_due' ELSE thread_state END,
                           archive_due_at_utc = CASE WHEN thread_state = 'open' THEN ? ELSE archive_due_at_utc END
                     WHERE id = ? AND delivery_state = 'pending'
                    """,
                    (now, survey_id),
                )
                if cur.rowcount:
                    self._event(conn, survey_id, "cancelled", now=now)
            return len(ids)

    # -------------------------------------------------------------- voting
    def record_vote(self, survey_id: int, *, score: int, voter: str, event_id: str | None,
                    now: str, comment_due: str | None, cm_id: int) -> tuple[str, dict | None]:
        """Принять оценку. Атомарно: проверка, запись ответа и смена состояния
        опроса идут одной транзакцией.

        Возвращает (исход, ответ): 'accepted' | 'duplicate' | 'expired' | 'closed'.
        `comment_due` задан — после оценки ждём необязательный комментарий.
        """
        with self.db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            survey = conn.execute("SELECT * FROM csat_surveys WHERE id = ?", (survey_id,)).fetchone()
            existing = conn.execute(
                "SELECT * FROM csat_responses WHERE survey_id = ?", (survey_id,)
            ).fetchone()
            if existing is not None:
                return "duplicate", dict(existing)
            if survey is None:
                return "closed", None
            # Срок проверяется здесь же, под той же блокировкой: фоновое
            # истечение и нажатие не должны разойтись на долю секунды.
            if survey["vote_state"] == "expired" or (
                survey["expires_at_utc"] and survey["expires_at_utc"] < now
            ):
                return "expired", None
            if survey["vote_state"] != "awaiting":
                return "closed", None
            try:
                cur = conn.execute(
                    """
                    INSERT INTO csat_responses (survey_id, cm_id, score, voter_external_id,
                                                received_at_utc, event_id)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (survey_id, cm_id, score, voter, now, event_id),
                )
            except sqlite3.IntegrityError:
                # То же нажатие пришло второй раз (event_id) — оценка уже есть.
                return "duplicate", None
            response_id = int(cur.lastrowid)
            if comment_due:
                conn.execute(
                    "UPDATE csat_surveys SET vote_state = 'voted', comment_state = 'awaiting', "
                    "comment_due_at_utc = ? WHERE id = ?",
                    (comment_due, survey_id),
                )
            else:
                conn.execute(
                    """
                    UPDATE csat_surveys
                       SET vote_state = 'voted',
                           thread_state = CASE WHEN thread_state = 'open' THEN 'archive_due' ELSE thread_state END,
                           archive_due_at_utc = CASE WHEN thread_state = 'open' THEN ? ELSE archive_due_at_utc END
                     WHERE id = ?
                    """,
                    (now, survey_id),
                )
            # Отправка могла «потеряться» (unknown), а человек проголосовал —
            # значит, опрос до него дошёл.
            conn.execute(
                "UPDATE csat_surveys SET delivery_state = 'sent' WHERE id = ? "
                "AND delivery_state IN ('unknown', 'sending', 'pending')",
                (survey_id,),
            )
            self._event(conn, survey_id, "voted", now=now, response_id=response_id,
                        details={"score": score})
            return "accepted", dict(conn.execute(
                "SELECT * FROM csat_responses WHERE id = ?", (response_id,)
            ).fetchone())

    def set_comment_prompt(self, survey_id: int, message_id: str | None) -> None:
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE csat_surveys SET comment_prompt_message_id = ? WHERE id = ?",
                (message_id, survey_id),
            )

    def record_comment(self, survey_id: int, text: str, now: str) -> bool:
        """Комментарий к уже принятой оценке. Только пока его ждём."""
        with self.db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            cur = conn.execute(
                """
                UPDATE csat_surveys
                   SET comment_state = 'received',
                       thread_state = CASE WHEN thread_state = 'open' THEN 'archive_due' ELSE thread_state END,
                       archive_due_at_utc = CASE WHEN thread_state = 'open' THEN ? ELSE archive_due_at_utc END
                 WHERE id = ? AND comment_state = 'awaiting' AND comment_due_at_utc >= ?
                """,
                (now, survey_id, now),
            )
            if not cur.rowcount:
                return False
            conn.execute(
                "UPDATE csat_responses SET comment = ?, comment_at_utc = ? WHERE survey_id = ?",
                (text, now, survey_id),
            )
            response = conn.execute("SELECT id FROM csat_responses WHERE survey_id = ?", (survey_id,)).fetchone()
            self._event(conn, survey_id, "comment", now=now,
                        response_id=int(response["id"]) if response else None,
                        details={"length": len(text)})
            return True

    def skip_comment(self, survey_id: int, now: str) -> bool:
        with self.db.connect() as conn:
            cur = conn.execute(
                """
                UPDATE csat_surveys
                   SET comment_state = 'skipped',
                       thread_state = CASE WHEN thread_state = 'open' THEN 'archive_due' ELSE thread_state END,
                       archive_due_at_utc = CASE WHEN thread_state = 'open' THEN ? ELSE archive_due_at_utc END
                 WHERE id = ? AND comment_state = 'awaiting'
                """,
                (now, survey_id),
            )
            if cur.rowcount:
                self._event(conn, survey_id, "comment_skipped", now=now)
            return cur.rowcount > 0

    # -------------------------------------------------------------- expiry
    def expire_votes(self, now: str) -> list[dict]:
        """Опросы, по которым оценки не дождались. Отсутствие оценки ничего не
        значит для рейтинга — опрос просто закрывается."""
        return self._expire(
            now,
            select="vote_state = 'awaiting' AND expires_at_utc IS NOT NULL AND expires_at_utc < ?",
            update="vote_state = 'expired'",
            guard="vote_state = 'awaiting'",
            event="expired",
        )

    def expire_comments(self, now: str) -> list[dict]:
        return self._expire(
            now,
            select="comment_state = 'awaiting' AND comment_due_at_utc < ?",
            update="comment_state = 'expired'",
            guard="comment_state = 'awaiting'",
            event="comment_expired",
        )

    def _expire(self, now: str, *, select: str, update: str, guard: str, event: str) -> list[dict]:
        done = []
        with self.db.connect() as conn:
            rows = conn.execute(f"SELECT id FROM csat_surveys WHERE {select}", (now,)).fetchall()
            for row in rows:
                cur = conn.execute(
                    f"""
                    UPDATE csat_surveys
                       SET {update},
                           thread_state = CASE WHEN thread_state = 'open' THEN 'archive_due' ELSE thread_state END,
                           archive_due_at_utc = CASE WHEN thread_state = 'open' THEN ? ELSE archive_due_at_utc END
                     WHERE id = ? AND {guard}
                    """,
                    (now, row["id"]),
                )
                if cur.rowcount:
                    self._event(conn, int(row["id"]), event, now=now)
                    done.append(dict(conn.execute(
                        "SELECT * FROM csat_surveys WHERE id = ?", (row["id"],)
                    ).fetchone()))
        return done

    # ----------------------------------------------------------- archiving
    def claim_archives(self, now: str, lease_until: str, limit: int = 20,
                       survey_id: int | None = None) -> list[dict]:
        where = ("thread_state = 'archive_due' AND archive_due_at_utc <= ? "
                 "AND COALESCE(archive_lease_until, '') < ?")
        params: list[Any] = [now, now]
        if survey_id is not None:
            where += " AND id = ?"
            params.append(survey_id)
        with self.db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            ids = [int(r["id"]) for r in conn.execute(
                f"SELECT id FROM csat_surveys WHERE {where} ORDER BY id LIMIT ?", (*params, limit)
            ).fetchall()]
            claimed = []
            for sid in ids:
                cur = conn.execute(
                    "UPDATE csat_surveys SET archive_lease_until = ?, archive_attempts = archive_attempts + 1 "
                    "WHERE id = ? AND thread_state = 'archive_due' AND COALESCE(archive_lease_until, '') < ?",
                    (lease_until, sid, now),
                )
                if cur.rowcount:
                    claimed.append(dict(conn.execute("SELECT * FROM csat_surveys WHERE id = ?", (sid,)).fetchone()))
            return claimed

    def mark_archived(self, survey_id: int, *, gone: bool, now: str) -> None:
        with self.db.connect() as conn:
            cur = conn.execute(
                "UPDATE csat_surveys SET thread_state = ?, archived_at_utc = ?, archive_lease_until = NULL "
                "WHERE id = ? AND thread_state = 'archive_due'",
                ("gone" if gone else "archived", now, survey_id),
            )
            if cur.rowcount:
                self._event(conn, survey_id, "archived", now=now, details={"gone": gone})

    def mark_archive_retry(self, survey_id: int, *, error: str, retry_at: str | None, now: str) -> None:
        """Архив не удался. retry_at=None — попытки кончились: тред помечается
        failed и остаётся видимым в диагностике."""
        with self.db.connect() as conn:
            if retry_at is None:
                conn.execute(
                    "UPDATE csat_surveys SET thread_state = 'failed', archive_lease_until = NULL, last_error = ? "
                    "WHERE id = ? AND thread_state = 'archive_due'",
                    (error[:500], survey_id),
                )
            else:
                conn.execute(
                    "UPDATE csat_surveys SET archive_due_at_utc = ?, archive_lease_until = NULL, last_error = ? "
                    "WHERE id = ? AND thread_state = 'archive_due'",
                    (retry_at, error[:500], survey_id),
                )
            self._event(conn, survey_id, "archive_failed", now=now,
                        details={"error": error[:500], "retry": retry_at is not None})

    def retry_archive(self, survey_id: int, *, actor: int, now: str) -> str:
        """Ручной повтор архивирования треда после исчерпания попыток.

        'queued' — поставлен снова; 'already' — уже в очереди (повтор ничего
        не меняет); 'not_allowed' — не Discord, тред уже архивирован или
        пропал. Оценки, опросы и KPI не трогаются."""
        with self.db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT platform, thread_state FROM csat_surveys WHERE id = ?", (survey_id,)
            ).fetchone()
            if row is None:
                return "not_found"
            if row["platform"] != "discord" or row["thread_state"] not in ("failed", "archive_due"):
                return "not_allowed"
            if row["thread_state"] == "archive_due":
                return "already"
            conn.execute(
                "UPDATE csat_surveys SET thread_state = 'archive_due', archive_due_at_utc = ?, "
                "archive_attempts = 0, archive_lease_until = NULL WHERE id = ? AND thread_state = 'failed'",
                (now, survey_id),
            )
            self._event(conn, survey_id, "archive_retry", now=now, actor=actor)
            return "queued"

    # ------------------------------------------------------------- ratings
    def ratings(self, cm_ids: list[int] | None = None) -> dict[int, dict]:
        """Сумма, количество и распределение действительных оценок — за всю
        историю и по всем турнирам. Одним запросом на любой список КМ."""
        where = "is_valid = 1"
        params: list[Any] = []
        if cm_ids is not None:
            if not cm_ids:
                return {}
            where += f" AND cm_id IN ({','.join('?' * len(cm_ids))})"
            params.extend(cm_ids)
        with self.db.connect() as conn:
            rows = conn.execute(
                f"SELECT cm_id, score, COUNT(*) AS n FROM csat_responses WHERE {where} "
                f"GROUP BY cm_id, score",
                params,
            ).fetchall()
        result: dict[int, dict] = {}
        for row in rows:
            entry = result.setdefault(int(row["cm_id"]), {str(s): 0 for s in range(1, 6)})
            entry[str(int(row["score"]))] = int(row["n"])
        return result

    def reviews(self, cm_id: int, *, score: int | None = None, tournament: str | None = None,
                order: str = "desc", limit: int = 20, offset: int = 0) -> tuple[list[dict], int]:
        where = ["r.cm_id = ?"]
        params: list[Any] = [cm_id]
        if score is not None:
            where.append("r.score = ?")
            params.append(score)
        if tournament:
            where.append("s.tournament = ?")
            params.append(tournament)
        direction = "ASC" if order == "asc" else "DESC"
        clause = " AND ".join(where)
        with self.db.connect() as conn:
            total = conn.execute(
                f"SELECT COUNT(*) AS n FROM csat_responses r JOIN csat_surveys s ON s.id = r.survey_id "
                f"WHERE {clause}",
                params,
            ).fetchone()["n"]
            rows = conn.execute(
                f"""
                SELECT r.id, r.survey_id, r.score, r.comment, r.comment_at_utc, r.received_at_utc,
                       r.is_valid, r.excluded_reason, r.excluded_at_utc, r.excluded_by,
                       ex.display_name AS excluded_by_name,
                       s.ticket_id, s.ticket_code, s.platform, s.tournament, s.source,
                       s.closed_at_utc,
                       EXISTS(SELECT 1 FROM tickets t WHERE t.id = s.ticket_id) AS ticket_exists
                FROM csat_responses r
                JOIN csat_surveys s ON s.id = r.survey_id
                LEFT JOIN users ex ON ex.id = r.excluded_by
                WHERE {clause}
                ORDER BY r.received_at_utc {direction}, r.id {direction}
                LIMIT ? OFFSET ?
                """,
                (*params, limit, offset),
            ).fetchall()
        return [dict(r) for r in rows], int(total)

    def get_response(self, response_id: int) -> dict | None:
        with self.db.connect() as conn:
            return _row(conn.execute("SELECT * FROM csat_responses WHERE id = ?", (response_id,)).fetchone())

    def set_validity(self, response_id: int, *, valid: bool, reason: str, actor: int, now: str) -> bool:
        """Исключить оценку из рейтинга или вернуть её. Звёзды не трогаются,
        каждое решение пишется в журнал с автором и причиной."""
        with self.db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM csat_responses WHERE id = ?", (response_id,)).fetchone()
            if row is None or bool(row["is_valid"]) == valid:
                return False
            if valid:
                conn.execute(
                    "UPDATE csat_responses SET is_valid = 1, excluded_reason = NULL, excluded_by = NULL, "
                    "excluded_at_utc = NULL WHERE id = ?",
                    (response_id,),
                )
            else:
                conn.execute(
                    "UPDATE csat_responses SET is_valid = 0, excluded_reason = ?, excluded_by = ?, "
                    "excluded_at_utc = ? WHERE id = ?",
                    (reason, actor, now, response_id),
                )
            self._event(conn, int(row["survey_id"]), "restored" if valid else "excluded", now=now,
                        response_id=response_id, actor=actor,
                        details={"reason": reason, "score": int(row["score"])})
            return True

    def events_for_response(self, response_id: int) -> list[dict]:
        with self.db.connect() as conn:
            survey = conn.execute(
                "SELECT survey_id FROM csat_responses WHERE id = ?", (response_id,)
            ).fetchone()
            if survey is None:
                return []
            rows = conn.execute(
                """
                SELECT e.id, e.event, e.actor_user_id, u.display_name AS actor_name, e.details, e.at_utc
                FROM csat_events e LEFT JOIN users u ON u.id = e.actor_user_id
                WHERE e.survey_id = ? ORDER BY e.id
                """,
                (survey["survey_id"],),
            ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["details"] = json.loads(item["details"]) if item["details"] else None
            result.append(item)
        return result

    # ---------------------------------------------------------- diagnostics
    def problems(self, limit: int = 50) -> list[dict]:
        """Опросы, требующие внимания: отправка не удалась или не подтверждена,
        тред не удалось архивировать."""
        with self.db.connect() as conn:
            rows = conn.execute(
                """
                SELECT id, ticket_id, ticket_code, platform, tournament, cm_id, created_at_utc,
                       delivery_state, delivery_attempts, thread_state, archive_attempts, last_error
                FROM csat_surveys
                WHERE delivery_state IN ('failed', 'unknown') OR thread_state = 'failed'
                ORDER BY id DESC LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    def state_counts(self) -> dict[str, int]:
        with self.db.connect() as conn:
            row = conn.execute(
                """
                SELECT
                  SUM(delivery_state IN ('pending', 'sending')) AS queued,
                  SUM(vote_state = 'awaiting' AND delivery_state IN ('sent', 'unknown')) AS awaiting,
                  SUM(delivery_state = 'failed') AS failed,
                  SUM(delivery_state = 'unknown') AS unknown,
                  SUM(thread_state = 'failed') AS archive_failed
                FROM csat_surveys
                """
            ).fetchone()
            return {key: int(row[key] or 0) for key in row.keys()}

    # -------------------------------------------------------------- events
    @staticmethod
    def _event(conn: sqlite3.Connection, survey_id: int, event: str, *, now: str,
               response_id: int | None = None, actor: int | None = None,
               details: dict | None = None) -> None:
        conn.execute(
            "INSERT INTO csat_events (survey_id, response_id, event, actor_user_id, details, at_utc) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (survey_id, response_id, event, actor,
             json.dumps(details, ensure_ascii=False) if details else None, now),
        )
