"""Хранилище судейских вопросов: вопросы, ответы, замечания, интервалы
ожидания, уведомления, публикации в служебную группу.

Каждый переход — одна транзакция BEGIN IMMEDIATE с условием на прежний
статус. Интервал ожидания, событие журнала, уведомления и задание публикации
пишутся в той же транзакции, что и сам переход: либо всё, либо ничего.
Сетевых вызовов внутри транзакций нет.
"""
from __future__ import annotations

import json
import secrets
import sqlite3
from typing import Any

from app.storage.db import Database

OPEN_TICKET_STATUSES = ("open", "in_progress", "answered")

WAIT = "judge_wait"
SOURCE = "judge_request"


def _row(row) -> dict | None:
    return dict(row) if row is not None else None


class JudgeRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    # ------------------------------------------------------------ helpers
    @staticmethod
    def _event(conn, request_id: int, event: str, now: str, actor: int | None = None,
               details: dict | None = None) -> None:
        conn.execute(
            "INSERT INTO judge_events (judge_request_id, event, actor_user_id, details, at_utc) "
            "VALUES (?, ?, ?, ?, ?)",
            (request_id, event, actor, json.dumps(details, ensure_ascii=False) if details else None, now),
        )

    @staticmethod
    def _notify(conn, user_ids, kind: str, request_id: int, ticket_id: int | None, now: str,
                remark_id: int | None = None) -> list[int]:
        recipients = sorted({int(u) for u in user_ids if u is not None})
        conn.executemany(
            "INSERT INTO judge_notifications (user_id, kind, judge_request_id, judge_remark_id, ticket_id, "
            "created_at_utc) VALUES (?, ?, ?, ?, ?, ?)",
            [(u, kind, request_id, remark_id, ticket_id, now) for u in recipients],
        )
        return recipients

    @staticmethod
    def _active_judges(conn) -> list[int]:
        return [int(r["id"]) for r in conn.execute(
            "SELECT id FROM users WHERE role = 'judge' AND is_active = 1"
        ).fetchall()]

    @staticmethod
    def _enqueue(conn, kind: str, request_id: int, answer_id: int | None, tournament: str, now: str) -> None:
        conn.execute(
            "INSERT OR IGNORE INTO judge_outbox (kind, judge_request_id, judge_answer_id, tournament, "
            "next_attempt_at_utc, created_at_utc) VALUES (?, ?, ?, ?, ?, ?)",
            (kind, request_id, answer_id, tournament, now, now),
        )

    @staticmethod
    def _close_wait(conn, request_id: int, now: str, by: int | None, reason: str) -> None:
        conn.execute(
            "UPDATE ticket_time_intervals SET ended_at_utc = ?, ended_by_user_id = ?, end_reason = ? "
            "WHERE interval_type = ? AND source_type = ? AND source_id = ? AND ended_at_utc IS NULL",
            (now, by, reason, WAIT, SOURCE, request_id),
        )

    # ------------------------------------------------------------ create
    def create_request(self, *, ticket_id: int, cm_id: int, text: str, idempotency_key: str | None,
                       now: str, publish: bool, parent_id: int | None = None) -> tuple[str, dict | None]:
        """Завести вопрос и начать паузу ожидания — одной транзакцией.

        Исходы: 'created' | 'duplicate' (тот же ключ — тот же вопрос) |
        'not_found' | 'not_open' | 'not_owner' | 'no_first_response' |
        'already_open' | 'bad_parent'.
        """
        with self.db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if idempotency_key:
                existing = conn.execute(
                    "SELECT * FROM judge_requests WHERE idempotency_key = ?", (idempotency_key,)
                ).fetchone()
                if existing is not None:
                    if existing["ticket_id"] != ticket_id or existing["cm_id"] != cm_id:
                        return "bad_parent", None  # чужой ключ — не отдаём чужой вопрос
                    return "duplicate", dict(existing)
            ticket = conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,)).fetchone()
            if ticket is None:
                return "not_found", None
            if ticket["status"] not in OPEN_TICKET_STATUSES:
                return "not_open", None
            if ticket["assigned_cm_id"] != cm_id:
                return "not_owner", None
            # Первичная реакция — настоящий ответ игроку. Вопрос судьям
            # реакцией не считается, а пауза без начатого обслуживания
            # позволила бы «остановить часы» до всякой работы. Смотрим на
            # сам ответ КМ в переписке: у подхваченного со смены обращения
            # отметки первой реакции может не быть, а ответ есть.
            answered = conn.execute(
                "SELECT 1 FROM ticket_messages WHERE ticket_id = ? AND direction = 'out' "
                "AND author_type = 'cm' AND deleted_at_utc IS NULL LIMIT 1",
                (ticket_id,),
            ).fetchone()
            if not answered and not ticket["first_response_at_utc"]:
                return "no_first_response", None
            round_no = 1
            if parent_id is not None:
                parent = conn.execute("SELECT * FROM judge_requests WHERE id = ?", (parent_id,)).fetchone()
                if parent is None or parent["ticket_id"] != ticket_id or parent["status"] != "answered":
                    return "bad_parent", None
                round_no = int(parent["round"]) + 1
                # Уточнение — продолжение того же вопроса: его номер и
                # следующий номер уточнения.
                question_no = int(parent["question_no"])
                clarification_no = int(parent["clarification_no"]) + 1
            else:
                # Сквозной номер самостоятельного вопроса в тикете. Под
                # BEGIN IMMEDIATE: двое не получат один номер.
                question_no = int(conn.execute(
                    "SELECT COALESCE(MAX(question_no), 0) FROM judge_requests WHERE ticket_id = ?",
                    (ticket_id,),
                ).fetchone()[0]) + 1
                clarification_no = 0
            if conn.execute(
                "SELECT 1 FROM judge_requests WHERE ticket_id = ? AND status = 'open'", (ticket_id,)
            ).fetchone():
                return "already_open", None
            shift = conn.execute(
                "SELECT id FROM cm_shifts WHERE cm_id = ? AND closed_at_utc IS NULL", (cm_id,)
            ).fetchone()
            cur = conn.execute(
                """
                INSERT INTO judge_requests (ticket_id, ticket_code, tournament, cm_id, original_shift_id,
                    parent_request_id, round, question_no, clarification_no, question_text, created_at_utc,
                    idempotency_key, updated_at_utc)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (ticket_id, ticket["ticket_code"], ticket["tournament"], cm_id,
                 shift["id"] if shift else None, parent_id, round_no, question_no, clarification_no,
                 text, now, idempotency_key, now),
            )
            request_id = int(cur.lastrowid)
            # Пауза начинается в момент сохранения вопроса — ни раньше, ни
            # в момент публикации в Telegram, ни когда судья его откроет.
            conn.execute(
                "INSERT INTO ticket_time_intervals (ticket_id, interval_type, source_type, source_id, "
                "started_at_utc, created_by_user_id, metadata) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (ticket_id, WAIT, SOURCE, request_id, now, cm_id,
                 json.dumps({"round": round_no, "tournament": ticket["tournament"]})),
            )
            self._event(conn, request_id, "clarify" if parent_id else "created", now, cm_id,
                        {"round": round_no, "parent": parent_id})
            self._notify(conn, self._active_judges(conn), "clarify" if parent_id else "question",
                         request_id, ticket_id, now)
            if publish:
                self._enqueue(conn, "question", request_id, None, ticket["tournament"], now)
            return "created", dict(conn.execute(
                "SELECT * FROM judge_requests WHERE id = ?", (request_id,)
            ).fetchone())

    # ------------------------------------------------------------ answer
    def answer(self, request_id: int, *, judge_id: int, text: str, now: str,
               publish: bool) -> tuple[str, dict | None]:
        """Ответ судьи. Закрывает паузу в той же транзакции.

        'answered' | 'not_found' | 'already_answered' | 'cancelled'."""
        with self.db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            request = conn.execute("SELECT * FROM judge_requests WHERE id = ?", (request_id,)).fetchone()
            if request is None:
                return "not_found", None
            cur = conn.execute(
                "UPDATE judge_requests SET status = 'answered', answered_at_utc = ?, updated_at_utc = ? "
                "WHERE id = ? AND status = 'open'",
                (now, now, request_id),
            )
            if not cur.rowcount:
                return ("already_answered" if request["status"] == "answered" else "cancelled"), None
            answer_id = int(conn.execute(
                "INSERT INTO judge_answers (judge_request_id, judge_id, answer_text, created_at_utc) "
                "VALUES (?, ?, ?, ?)",
                (request_id, judge_id, text, now),
            ).lastrowid)
            self._close_wait(conn, request_id, now, judge_id, "answered")
            self._event(conn, request_id, "answered", now, judge_id, {"answer_id": answer_id})
            # Ответ ждёт автор вопроса и тот, кто ведёт тикет сейчас: за время
            # ожидания обращение могло перейти на другую смену.
            ticket = conn.execute(
                "SELECT assigned_cm_id FROM tickets WHERE id = ?", (request["ticket_id"],)
            ).fetchone()
            recipients = [request["cm_id"], ticket["assigned_cm_id"] if ticket else None]
            self._notify(conn, recipients, "answer", request_id, request["ticket_id"], now)
            if publish:
                self._enqueue(conn, "judge_answer", request_id, answer_id, request["tournament"], now)
            return "answered", dict(conn.execute(
                "SELECT * FROM judge_answers WHERE id = ?", (answer_id,)
            ).fetchone())

    # ------------------------------------------------------------ cancel
    def cancel(self, request_id: int, *, user_id: int, reason: str, now: str,
               owner_check) -> str:
        """Отмена с обязательной причиной. Закрывает паузу; история остаётся.

        `owner_check(request_row, ticket_row) -> bool` — вправе ли отменять.
        'cancelled' | 'not_found' | 'forbidden' | 'not_open'."""
        with self.db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            request = conn.execute("SELECT * FROM judge_requests WHERE id = ?", (request_id,)).fetchone()
            if request is None:
                return "not_found"
            ticket = conn.execute("SELECT * FROM tickets WHERE id = ?", (request["ticket_id"],)).fetchone()
            if not owner_check(dict(request), dict(ticket) if ticket else None):
                return "forbidden"
            cur = conn.execute(
                "UPDATE judge_requests SET status = 'cancelled', cancelled_at_utc = ?, cancelled_by = ?, "
                "cancellation_reason = ?, updated_at_utc = ? WHERE id = ? AND status = 'open'",
                (now, user_id, reason, now, request_id),
            )
            if not cur.rowcount:
                return "not_open"
            self._close_wait(conn, request_id, now, user_id, "cancelled")
            self._event(conn, request_id, "cancelled", now, user_id, {"reason": reason})
            self._notify(conn, self._active_judges(conn), "cancelled", request_id, request["ticket_id"], now)
            return "cancelled"

    # ------------------------------------------------------------ remarks
    def find_answer_message(self, chat_id: str, message_id: str) -> dict | None:
        with self.db.connect() as conn:
            return _row(conn.execute(
                "SELECT * FROM judge_telegram_messages WHERE chat_id = ? AND message_id = ?",
                (str(chat_id), str(message_id)),
            ).fetchone())

    def add_telegram_remark(self, *, link: dict, chat_id: str, message_id: str, user_id: str,
                            author: str | None, text: str, now: str) -> tuple[str, dict | None]:
        """Замечание по ответу судьи. Пауза ожидания при этом НЕ начинается:
        замечание — комментарий, а не новый вопрос. 'created' | 'duplicate'."""
        with self.db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                cur = conn.execute(
                    """
                    INSERT INTO judge_remarks (judge_answer_id, judge_request_id, source, telegram_chat_id,
                        telegram_message_id, telegram_user_id, author_display_name, remark_text, created_at_utc)
                    VALUES (?, ?, 'telegram', ?, ?, ?, ?, ?, ?)
                    """,
                    (link["judge_answer_id"], link["judge_request_id"], str(chat_id), str(message_id),
                     str(user_id), author, text, now),
                )
            except sqlite3.IntegrityError:
                return "duplicate", None
            remark_id = int(cur.lastrowid)
            answer = conn.execute(
                "SELECT a.judge_id, u.is_active FROM judge_answers a LEFT JOIN users u ON u.id = a.judge_id "
                "WHERE a.id = ?",
                (link["judge_answer_id"],),
            ).fetchone()
            request = conn.execute(
                "SELECT ticket_id FROM judge_requests WHERE id = ?", (link["judge_request_id"],)
            ).fetchone()
            # Адресат — автор ответа. Отключён — замечание не теряется:
            # уведомление получают все действующие судьи.
            recipients = [answer["judge_id"]] if answer and answer["is_active"] else self._active_judges(conn)
            self._notify(conn, recipients, "remark", link["judge_request_id"],
                         request["ticket_id"] if request else None, now, remark_id=remark_id)
            self._event(conn, link["judge_request_id"], "remark", now, None,
                        {"remark_id": remark_id, "telegram_user_id": str(user_id)})
            return "created", dict(conn.execute(
                "SELECT * FROM judge_remarks WHERE id = ?", (remark_id,)
            ).fetchone())

    def acknowledge_remark(self, remark_id: int, *, judge_id: int, now: str) -> str:
        """Подтвердить замечание. Право — у автора ответа, у назначенного
        супервайзером замещающего и (только пока автор отключён) у любого
        действующего судьи как замещающего. Проверка — в той же транзакции.

        'acknowledged' | 'already' | 'forbidden' | 'not_found'."""
        with self.db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                """
                SELECT m.*, a.judge_id AS author_id, u.is_active AS author_active
                FROM judge_remarks m JOIN judge_answers a ON a.id = m.judge_answer_id
                LEFT JOIN users u ON u.id = a.judge_id WHERE m.id = ?
                """,
                (remark_id,),
            ).fetchone()
            if row is None:
                return "not_found"
            if row["status"] != "new":
                return "already"
            if judge_id == row["author_id"]:
                role = "author"
            elif row["delegate_judge_id"] is not None and judge_id == row["delegate_judge_id"]:
                role = "delegate"
            elif not row["author_active"]:
                role = "substitute"
            else:
                return "forbidden"
            conn.execute(
                "UPDATE judge_remarks SET status = 'acknowledged', acknowledged_at_utc = ?, acknowledged_by = ?, "
                "acknowledged_as = ? WHERE id = ? AND status = 'new'",
                (now, judge_id, role, remark_id),
            )
            details = {"remark_id": remark_id, "as": role}
            if role != "author":
                details.update({"author_id": row["author_id"],
                                "reason": row["delegation_reason"] if role == "delegate" else "автор ответа отключён"})
            self._event(conn, int(row["judge_request_id"]), "remark_acknowledged", now, judge_id, details)
            conn.execute(
                "UPDATE judge_notifications SET read_at_utc = ? WHERE judge_remark_id = ? "
                "AND user_id = ? AND read_at_utc IS NULL",
                (now, remark_id, judge_id),
            )
            return "acknowledged"

    def delegate_remark(self, remark_id: int, *, delegate_id: int, actor: int, reason: str, now: str) -> str:
        """Супервайзер назначает замещающего судью для подтверждения замечания.
        'delegated' | 'not_found' | 'already' | 'bad_delegate'."""
        with self.db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM judge_remarks WHERE id = ?", (remark_id,)).fetchone()
            if row is None:
                return "not_found"
            if row["status"] != "new":
                return "already"
            judge = conn.execute(
                "SELECT 1 FROM users WHERE id = ? AND role = 'judge' AND is_active = 1", (delegate_id,)
            ).fetchone()
            if judge is None:
                return "bad_delegate"
            conn.execute(
                "UPDATE judge_remarks SET delegate_judge_id = ?, delegated_by = ?, delegation_reason = ? WHERE id = ?",
                (delegate_id, actor, reason, remark_id),
            )
            self._event(conn, int(row["judge_request_id"]), "remark_delegated", now, actor,
                        {"remark_id": remark_id, "delegate_id": delegate_id, "reason": reason})
            self._notify(conn, [delegate_id], "remark", int(row["judge_request_id"]), None, now,
                         remark_id=remark_id)
            return "delegated"

    # ------------------------------------------------------------ reads
    def get(self, request_id: int) -> dict | None:
        with self.db.connect() as conn:
            return _row(conn.execute("SELECT * FROM judge_requests WHERE id = ?", (request_id,)).fetchone())

    def has_open(self, ticket_id: int) -> bool:
        with self.db.connect() as conn:
            return conn.execute(
                "SELECT 1 FROM judge_requests WHERE ticket_id = ? AND status = 'open'", (ticket_id,)
            ).fetchone() is not None

    def details(self, request_ids: list[int]) -> dict[int, dict]:
        """Ответы, замечания и имена — для показа пачки вопросов."""
        if not request_ids:
            return {}
        marks = ",".join("?" * len(request_ids))
        with self.db.connect() as conn:
            answers = conn.execute(
                f"SELECT a.*, u.display_name AS judge_name, u.is_active AS judge_active FROM judge_answers a "
                f"LEFT JOIN users u ON u.id = a.judge_id WHERE a.judge_request_id IN ({marks})",
                request_ids,
            ).fetchall()
            remarks = conn.execute(
                f"SELECT * FROM judge_remarks WHERE judge_request_id IN ({marks}) ORDER BY id",
                request_ids,
            ).fetchall()
        result: dict[int, dict] = {rid: {"answer": None, "remarks": []} for rid in request_ids}
        for a in answers:
            result[int(a["judge_request_id"])]["answer"] = dict(a)
        for r in remarks:
            result[int(r["judge_request_id"])]["remarks"].append(dict(r))
        return result

    def for_ticket(self, ticket_id: int) -> list[dict]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT r.*, u.display_name AS cm_name FROM judge_requests r "
                "LEFT JOIN users u ON u.id = r.cm_id WHERE r.ticket_id = ? ORDER BY r.id",
                (ticket_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def queue(self, *, user_id: int, view: str, tournament: str | None, order: str,
              limit: int = 200) -> list[dict]:
        """Очередь судей. view: new | open | answered | remarks | all."""
        where, params = [], []
        if view in ("new", "open"):
            where.append("r.status = 'open'")
        elif view == "answered":
            where.append("r.status = 'answered'")
        elif view == "remarks":
            where.append("EXISTS (SELECT 1 FROM judge_remarks m WHERE m.judge_request_id = r.id)")
        if view == "new":
            # «Новое» — персонально: просмотр одним судьёй не снимает отметку
            # у другого. Отметка просмотра пишется по одной на судью.
            where.append("NOT EXISTS (SELECT 1 FROM judge_events e WHERE e.judge_request_id = r.id "
                         "AND e.event = 'viewed' AND e.actor_user_id = ?)")
            params.append(user_id)
        if tournament:
            where.append("r.tournament = ?")
            params.append(tournament)
        clause = f"WHERE {' AND '.join(where)}" if where else ""
        direction = "ASC" if order == "asc" else "DESC"
        with self.db.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT r.*, u.display_name AS cm_name,
                  (SELECT COUNT(*) FROM judge_notifications n WHERE n.judge_request_id = r.id
                     AND n.user_id = ? AND n.read_at_utc IS NULL) AS unread,
                  (SELECT COUNT(*) FROM judge_remarks m WHERE m.judge_request_id = r.id) AS remarks_total,
                  (SELECT COUNT(*) FROM judge_remarks m WHERE m.judge_request_id = r.id
                     AND m.status = 'new') AS remarks_new
                  ,
                  NOT EXISTS (SELECT 1 FROM judge_events e WHERE e.judge_request_id = r.id
                     AND e.event = 'viewed' AND e.actor_user_id = ?) AS is_new
                FROM judge_requests r LEFT JOIN users u ON u.id = r.cm_id
                {clause}
                ORDER BY r.created_at_utc {direction}, r.id {direction}
                LIMIT ?
                """,
                (user_id, user_id, *params, limit),
            ).fetchall()
            return [dict(r) for r in rows]

    def events(self, request_id: int) -> list[dict]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT e.*, u.display_name AS actor_name FROM judge_events e "
                "LEFT JOIN users u ON u.id = e.actor_user_id WHERE e.judge_request_id = ? ORDER BY e.id",
                (request_id,),
            ).fetchall()
        result = []
        for r in rows:
            item = dict(r)
            item["details"] = json.loads(item["details"]) if item["details"] else None
            result.append(item)
        return result

    def mark_viewed(self, request_id: int, user_id: int, now: str) -> None:
        """Судья открыл вопрос: его уведомления по нему прочитаны, а в журнале
        — отметка просмотра (вопрос перестаёт быть «новым»)."""
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE judge_notifications SET read_at_utc = ? WHERE judge_request_id = ? AND user_id = ? "
                "AND read_at_utc IS NULL AND kind != 'remark'",
                (now, request_id, user_id),
            )
            if not conn.execute(
                "SELECT 1 FROM judge_events WHERE judge_request_id = ? AND event = 'viewed' AND actor_user_id = ?",
                (request_id, user_id),
            ).fetchone():
                self._event(conn, request_id, "viewed", now, user_id)

    def mark_read_for_ticket(self, ticket_id: int, user_id: int, now: str) -> int:
        with self.db.connect() as conn:
            return conn.execute(
                "UPDATE judge_notifications SET read_at_utc = ? WHERE ticket_id = ? AND user_id = ? "
                "AND read_at_utc IS NULL",
                (now, ticket_id, user_id),
            ).rowcount

    # ------------------------------------------------------- notifications
    def notifications(self, user_id: int, *, unread_only: bool, limit: int = 50) -> list[dict]:
        where = "n.user_id = ?" + (" AND n.read_at_utc IS NULL" if unread_only else "")
        with self.db.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT n.*, r.ticket_code, r.tournament, r.question_text, r.status AS request_status
                FROM judge_notifications n JOIN judge_requests r ON r.id = n.judge_request_id
                WHERE {where} ORDER BY n.id DESC LIMIT ?
                """,
                (user_id, limit),
            ).fetchall()
            unread = conn.execute(
                "SELECT COUNT(*) FROM judge_notifications WHERE user_id = ? AND read_at_utc IS NULL", (user_id,)
            ).fetchone()[0]
        return [dict(r) for r in rows], int(unread)

    def mark_notification_read(self, notification_id: int, user_id: int, now: str) -> bool:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT user_id FROM judge_notifications WHERE id = ?", (notification_id,)
            ).fetchone()
            if row is None or int(row["user_id"]) != user_id:
                return False
            conn.execute(
                "UPDATE judge_notifications SET read_at_utc = COALESCE(read_at_utc, ?) WHERE id = ?",
                (now, notification_id),
            )
            return True

    # ------------------------------------------------------------ intervals
    def intervals(self, ticket_id: int) -> list[dict]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM ticket_time_intervals WHERE ticket_id = ? ORDER BY started_at_utc, id",
                (ticket_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    # ------------------------------------------------------------ overdue
    def overdue(self, cutoff: str, now: str) -> list[dict]:
        """Вопросы без ответа дольше срока — уведомить судей один раз."""
        done = []
        with self.db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            rows = conn.execute(
                "SELECT * FROM judge_requests WHERE status = 'open' AND created_at_utc < ? "
                "AND overdue_notified_at_utc IS NULL",
                (cutoff,),
            ).fetchall()
            judges = self._active_judges(conn)
            for row in rows:
                conn.execute(
                    "UPDATE judge_requests SET overdue_notified_at_utc = ? WHERE id = ?", (now, row["id"])
                )
                self._notify(conn, judges, "overdue", int(row["id"]), int(row["ticket_id"]), now)
                self._event(conn, int(row["id"]), "overdue", now)
                done.append(dict(row))
        return done

    # ------------------------------------------------------------ outbox
    def claim_outbox(self, now: str, lease_until: str, limit: int = 20) -> list[dict]:
        with self.db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            ids = [int(r["id"]) for r in conn.execute(
                """
                SELECT o.id FROM judge_outbox o
                WHERE o.state = 'pending' AND COALESCE(o.next_attempt_at_utc, '') <= ?
                  -- Ответ не обгоняет свой вопрос: пока вопрос ждёт или
                  -- отправляется, ответ того же вопроса стоит. Остальные
                  -- вопросы и тикеты это не задерживает.
                  AND NOT (o.kind = 'judge_answer' AND EXISTS (
                      SELECT 1 FROM judge_outbox q WHERE q.kind = 'question'
                         AND q.judge_request_id = o.judge_request_id AND q.state IN ('pending', 'sending')))
                ORDER BY o.id LIMIT ?
                """,
                (now, limit),
            ).fetchall()]
            claimed = []
            for job_id in ids:
                cur = conn.execute(
                    "UPDATE judge_outbox SET state = 'sending', attempts = attempts + 1, attempt_id = ?, "
                    "lease_until_utc = ? WHERE id = ? AND state = 'pending'",
                    (secrets.token_hex(8), lease_until, job_id),
                )
                if cur.rowcount:
                    claimed.append(dict(conn.execute("SELECT * FROM judge_outbox WHERE id = ?", (job_id,)).fetchone()))
            return claimed

    def outbox_release(self, job: dict) -> bool:
        """Вернуть захваченное, но не начатое задание в очередь (журнал в
        группе выключили между захватом и отправкой). Попытка не засчитывается."""
        with self.db.connect() as conn:
            return conn.execute(
                "UPDATE judge_outbox SET state = 'pending', attempts = MAX(attempts - 1, 0), attempt_id = NULL, "
                "lease_until_utc = NULL WHERE id = ? AND attempt_id = ? AND state = 'sending'",
                (job["id"], job["attempt_id"]),
            ).rowcount > 0

    def question_job(self, request_id: int) -> dict | None:
        with self.db.connect() as conn:
            return _row(conn.execute(
                "SELECT * FROM judge_outbox WHERE kind = 'question' AND judge_request_id = ?", (request_id,)
            ).fetchone())

    def recover_stale_outbox(self, now: str) -> int:
        """Захваченная публикация без живого обработчика → unknown: сообщение
        могло уйти, вслепую не повторяем."""
        with self.db.connect() as conn:
            cur = conn.execute(
                "UPDATE judge_outbox SET state = 'unknown', attempt_id = NULL, lease_until_utc = NULL, "
                "last_error = 'обработчик публикации прервался, исход неизвестен' "
                "WHERE state = 'sending' AND lease_until_utc < ?",
                (now,),
            )
            return cur.rowcount

    def outbox_sent(self, job: dict, *, chat_id: str, message_id: str, thread_id: str | None,
                    now: str) -> bool:
        with self.db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            cur = conn.execute(
                "UPDATE judge_outbox SET state = 'sent', chat_id = ?, message_id = ?, sent_at_utc = ?, "
                "lease_until_utc = NULL, last_error = NULL WHERE id = ? AND attempt_id = ? AND state = 'sending'",
                (str(chat_id), str(message_id), now, job["id"], job["attempt_id"]),
            )
            if not cur.rowcount:
                return False
            conn.execute(
                "INSERT OR IGNORE INTO judge_telegram_messages (chat_id, message_id, message_thread_id, tournament, "
                "judge_request_id, judge_answer_id, message_type, sent_at_utc) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (str(chat_id), str(message_id), str(thread_id) if thread_id is not None else None,
                 job["tournament"], job["judge_request_id"], job["judge_answer_id"], job["kind"], now),
            )
            self._event(conn, job["judge_request_id"], "published", now, None,
                        {"kind": job["kind"], "message_id": str(message_id)})
            return True

    def outbox_failed(self, job: dict, *, state: str, error: str, next_at: str | None, now: str) -> bool:
        """state: 'pending' (повтор), 'unknown' или 'failed'."""
        with self.db.connect() as conn:
            cur = conn.execute(
                "UPDATE judge_outbox SET state = ?, last_error = ?, next_attempt_at_utc = COALESCE(?, next_attempt_at_utc), "
                "lease_until_utc = NULL WHERE id = ? AND attempt_id = ? AND state = 'sending'",
                (state, error[:500], next_at, job["id"], job["attempt_id"]),
            )
            if cur.rowcount:
                self._event(conn, job["judge_request_id"], "publish_failed", now, None,
                            {"kind": job["kind"], "state": state, "error": error[:500]})
            return cur.rowcount > 0

    def question_message(self, request_id: int) -> dict | None:
        with self.db.connect() as conn:
            return _row(conn.execute(
                "SELECT * FROM judge_telegram_messages WHERE judge_request_id = ? AND message_type = 'question' "
                "ORDER BY id LIMIT 1",
                (request_id,),
            ).fetchone())

    def outbox_problems(self, limit: int = 50) -> list[dict]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT o.*, r.ticket_code FROM judge_outbox o JOIN judge_requests r ON r.id = o.judge_request_id "
                "WHERE o.state IN ('failed', 'unknown') ORDER BY o.id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    def retry_outbox(self, job_id: int, *, actor: int, now: str) -> bool:
        """Ручной повтор публикации после окончательного отказа. `unknown`
        вслепую не повторяем — сообщение могло уже быть в группе."""
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM judge_outbox WHERE id = ?", (job_id,)).fetchone()
            if row is None:
                return False
            cur = conn.execute(
                "UPDATE judge_outbox SET state = 'pending', attempts = 0, next_attempt_at_utc = ?, "
                "last_error = NULL WHERE id = ? AND state = 'failed'",
                (now, job_id),
            )
            if cur.rowcount:
                self._event(conn, int(row["judge_request_id"]), "publish_retry", now, actor, {"job": job_id})
            return cur.rowcount > 0

    def outbox_state(self, request_id: int) -> list[dict]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT kind, state, last_error, sent_at_utc FROM judge_outbox WHERE judge_request_id = ?",
                (request_id,),
            ).fetchall()
            return [dict(r) for r in rows]
