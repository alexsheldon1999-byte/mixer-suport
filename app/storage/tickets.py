from __future__ import annotations

import json
import os
import secrets
import socket
from datetime import datetime, timedelta, timezone
from typing import Any

from app.models import Ticket, TicketMessage
from app.storage.db import Database, utc_now_iso, scope_sql

OPEN_STATUSES = ("open", "in_progress", "answered")

# Обращение от незарегистрированного игрока. Отдельный статус, а не флаг: вся
# статистика и вся очередь считают по 'closed' и по OPEN_STATUSES, поэтому
# такое обращение выпадает из них само — и из выгрузки в таблицу тоже.
# Смотреть его можно только через отдельный фильтр в панели.
UNAUTHORIZED = "unauthorized"

# Обращение, признанное флудом. Отдельный статус, а не «закрыт»: вся статистика
# — выплаты, KPI, «закрыто за смену», архив — считает по 'closed', поэтому
# помеченное так обращение выпадает из подсчётов само, без правки каждого места.
DISCARDED = "discarded"


class CloseRefused(Exception):
    """Закрытие отклонено: 'not_found' | 'not_closable' | 'not_owner' | 'sending' |
    'judge_pending'."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


# Финальные статусы: из них обращение не возвращается в работу ни одним
# путём — ни ответом, ни взятием, ни отказом.
FINAL_STATUSES = ("closed", DISCARDED)

# Сколько живёт резервирование отправки. Самый долгий вызов мессенджера —
# 60 с на файл; скрипт — несколько вызовов подряд. С запасом.
SEND_LEASE_SECONDS = 300

# Процесс, который ставит резервирования. Меняется при каждом запуске:
# по нему web-процесс при старте узнаёт записи своих мёртвых предшественников.
PROCESS_OWNER = f"{socket.gethostname()}:{os.getpid()}:{secrets.token_hex(4)}"


def _later(seconds: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat()

# С какого момента идёт секундомер реакции менеджера. Один текст на все запросы:
# время реакции считают и дашборд, и журнал SLA, и разойтись они не имеют права.
#
# Эскалация годится в старт, только если она раньше ответа. Отметка, вставшая
# позже, означает лишь, что менеджер обогнал воркера, пока тот ходил в модель, —
# отсчёт от неё давал отрицательное время. Такие тикеты выпадали из среднего
# молча, и выпадали самые быстрые.
_REACTION_START = """
    CASE WHEN escalated_at_utc IS NOT NULL AND escalated_at_utc <= first_response_at_utc
         THEN escalated_at_utc ELSE created_at_utc END
"""


class TicketRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    # ------------------------------------------------------------------ reads
    def get_by_id(self, ticket_id: int) -> Ticket | None:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,)).fetchone()
            return Ticket.from_row(row) if row else None

    def get_open_for_user(
        self, platform: str, external_user_id: str, tournament: str | None = None,
        source: str | None = None, statuses: tuple[str, ...] = OPEN_STATUSES,
    ) -> Ticket | None:
        """One open ticket per user PER TOURNAMENT **PER SOURCE**.

        The source has to be part of the key: a ticket stores the
        `conversation_ref` of its first message, so merging a channel comment
        into an open channel-DM ticket would send the CM's reply back to the DM
        topic instead of the comment thread the user actually wrote in.
        """
        where = [
            "platform = ?", "external_user_id = ?",
            f"status IN ({','.join('?' * len(statuses))})",
        ]
        params: list = [platform, external_user_id, *statuses]
        if tournament:
            clause, args = scope_sql("tournament", tournament)
            where.append(clause)
            params.extend(args)
        if source is not None:
            where.append("source = ?")
            params.append(source)
        with self.db.connect() as conn:
            row = conn.execute(
                f"SELECT * FROM tickets WHERE {' AND '.join(where)} ORDER BY id DESC LIMIT 1",
                params,
            ).fetchone()
            return Ticket.from_row(row) if row else None

    def list_tickets(
        self, *, scope: str = "all", cm_id: int | None = None,
        tournament: str | None = None, query: str | None = None, limit: int = 300,
    ) -> list[Ticket]:
        """Non-closed tickets. scope: 'all' | 'mine' | 'unassigned'.

        `query` ищет по коду заявки, нику, имени и тексту сообщений — включая
        переписку, а не только первое обращение: менеджер помнит фразу из
        середины разговора, а не его начало.

        ponytail: поиск идёт перебором с LIKE по ticket_messages (O(n)); на
        сотнях открытых тикетов это незаметно. Апгрейд — индекс FTS5, как и для
        архива закрытых.
        """
        statuses = (UNAUTHORIZED,) if scope == "unauthorized" else OPEN_STATUSES
        where = [f"t.status IN ({','.join('?' * len(statuses))})"]
        params: list = [*statuses]
        if scope == "mine":
            where.append("t.assigned_cm_id = ?")
            params.append(cm_id)
        elif scope == "unassigned":
            where.append("t.assigned_cm_id IS NULL")
        if tournament:
            clause, args = scope_sql("t.tournament", tournament)
            where.append(clause)
            params.extend(args)
        join = ""
        if query and query.strip():
            # Экранируем подстановочные знаки в пользовательском вводе, иначе
            # запрос «100%» превратится в «найди что угодно».
            esc = query.strip().replace("\\", r"\\").replace("%", r"\%").replace("_", r"\_")
            like = f"%{esc.lower()}%"
            join = "LEFT JOIN ticket_messages m ON m.ticket_id = t.id"
            fields = ("t.ticket_code", "t.external_username", "t.display_name",
                      "t.first_text", "m.text")
            where.append(
                "(" + " OR ".join(f"pylower({f}) LIKE ? ESCAPE '\\'" for f in fields) + ")"
            )
            params += [like] * len(fields)
        params.append(limit)
        # «Мои» — это переписки, а не очередь: менеджер уже выбрал, чем занят, и
        # ждёт продолжения разговора. Поэтому порядок как в мессенджере — сверху
        # тот, где последнее движение. В пуле наоборот: там ещё не разобранная
        # очередь, и её выстраивает приоритет темы.
        order = (
            "t.last_activity_at_utc DESC"
            if scope == "mine"
            else "CASE WHEN t.status = 'open' THEN 0 ELSE 1 END, t.priority, t.last_activity_at_utc DESC"
        )
        with self.db.connect() as conn:
            rows = conn.execute(
                # DISTINCT: соединение с сообщениями даёт строку на каждое совпадение.
                f"SELECT DISTINCT t.* FROM tickets t {join} WHERE {' AND '.join(where)} "
                f"ORDER BY {order} LIMIT ?",
                params,
            ).fetchall()
            return [Ticket.from_row(row) for row in rows]

    def last_messages(self, ticket_ids: list[int]) -> dict[int, dict]:
        """Последнее живое сообщение каждой переписки — для списка обращений.

        Список показывал первое сообщение, и у долгого разговора строка врала:
        восьмидневная переписка выглядела как новое «добрый день», на которое
        никто не ответил. Менеджеры звали такие строки фантомными.

        Удалённые пропускаем: показывать в списке то, чего в переписке уже нет,
        значит обещать сообщение, которого менеджер там не найдёт.
        """
        if not ticket_ids:
            return {}
        placeholders = ",".join("?" * len(ticket_ids))
        with self.db.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT m.ticket_id, m.text, m.direction, m.author_type, m.attachments_json
                FROM ticket_messages m
                JOIN (
                    SELECT ticket_id, MAX(id) AS last_id FROM ticket_messages
                    WHERE ticket_id IN ({placeholders}) AND deleted_at_utc IS NULL
                    GROUP BY ticket_id
                ) last ON last.last_id = m.id
                """,
                ticket_ids,
            ).fetchall()
            return {int(row["ticket_id"]): dict(row) for row in rows}

    # ------------------------------------------------------------- analytics
    def reaction_rows(
        self, since_iso: str, until_iso: str, cm_id: int | None = None, tournament: str | None = None
    ) -> list[dict]:
        """created_at / first_response_at for tickets first answered in [since, until).

        Отсчёт идёт от эскалации, если она была: пока с игроком общался ИИ,
        менеджер физически не мог ответить, и ставить ему эти минуты в минус
        нечестно. Для тикетов без ИИ `escalated_at_utc` пуст и берётся создание —
        историческая статистика не меняется (docs/AI.md §5).

        Эскалация берётся только если она **раньше** ответа. Отметка, которая
        встала позже, — не старт секундомера, а след воркера, дописавшего её,
        когда менеджер уже ответил; отсчёт от неё давал отрицательное время, а
        такие тикеты молча выпадали из среднего. Выпадали при этом самые
        быстрые: чем скорее менеджер отвечает, тем вернее он обгоняет модель.
        """
        # Перенесённые обращения из статистики времени исключены: их часы
        # ожидания не принадлежат ни одному менеджеру.
        # Отказные и безавторизационные не в счёт: и то и другое означает
        # «этой работы не было», а час ожидания у отказного обращения иначе
        # ложится менеджеру в худшую реакцию.
        where = ["first_response_at_utc >= ?", "first_response_at_utc < ?",
                 "first_response_by_cm_id IS NOT NULL", "carried_over_at_utc IS NULL",
                 f"status NOT IN ('{DISCARDED}', '{UNAUTHORIZED}')"]
        params: list = [since_iso, until_iso]
        if cm_id is not None:
            where.append("first_response_by_cm_id = ?")
            params.append(cm_id)
        if tournament:
            clause, args = scope_sql("tournament", tournament)
            where.append(clause)
            params.extend(args)
        with self.db.connect() as conn:
            rows = conn.execute(
                f"SELECT first_response_by_cm_id AS cm_id, tournament, "
                f"{_REACTION_START} AS created_at_utc, first_response_at_utc "
                f"FROM tickets WHERE {' AND '.join(where)}",
                params,
            ).fetchall()
            return [dict(r) for r in rows]

    def closed_tickets(
        self, since_iso: str, until_iso: str, cm_id: int | None = None, tournament: str | None = None
    ) -> list[Ticket]:
        where = ["status = 'closed'", "closed_at_utc >= ?", "closed_at_utc < ?"]
        params: list = [since_iso, until_iso]
        if cm_id is not None:
            where.append("closed_by_cm_id = ?")
            params.append(cm_id)
        if tournament:
            clause, args = scope_sql("tournament", tournament)
            where.append(clause)
            params.extend(args)
        with self.db.connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM tickets WHERE {' AND '.join(where)} ORDER BY closed_at_utc DESC",
                params,
            ).fetchall()
            return [Ticket.from_row(r) for r in rows]

    def search_closed(
        self,
        *,
        query: str | None = None,
        category: str | None = None,
        platform: str | None = None,
        tournament: str | None = None,
        since_iso: str | None = None,
        until_iso: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[Ticket]:
        """History archive: closed tickets, newest first, with optional filters and
        a case-insensitive search over ticket code, first message and message bodies.

        ponytail: the text search does a LIKE scan over ticket_messages (O(n));
        fine for an admin archive, upgrade to an FTS5 index if it gets slow.
        """
        where = ["t.status = 'closed'"]
        params: list = []
        join = ""
        if category:
            if category == "Другое":
                where.append("(t.category = ? OR t.category LIKE ?)")
                params += [category, f"{category}: %"]
            else:
                where.append("t.category = ?")
                params.append(category)
        if platform:
            where.append("t.platform = ?")
            params.append(platform)
        if since_iso:
            where.append("t.closed_at_utc >= ?")
            params.append(since_iso)
        if until_iso:
            where.append("t.closed_at_utc < ?")
            params.append(until_iso)
        if tournament:
            clause, args = scope_sql("t.tournament", tournament)
            where.append(clause)
            params.extend(args)
        if query:
            # Escape LIKE wildcards in user input, then match case-insensitively.
            esc = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            like = f"%{esc.lower()}%"
            join = "LEFT JOIN ticket_messages m ON m.ticket_id = t.id"
            where.append(
                "(pylower(t.ticket_code) LIKE ? ESCAPE '\\' "
                "OR pylower(t.first_text) LIKE ? ESCAPE '\\' "
                "OR pylower(m.text) LIKE ? ESCAPE '\\')"
            )
            params += [like, like, like]
        params += [limit, offset]
        with self.db.connect() as conn:
            rows = conn.execute(
                f"SELECT DISTINCT t.* FROM tickets t {join} WHERE {' AND '.join(where)} "
                f"ORDER BY t.closed_at_utc DESC LIMIT ? OFFSET ?",
                params,
            ).fetchall()
            return [Ticket.from_row(r) for r in rows]

    def open_summary(self, tournament: str | None = None) -> dict[str, int]:
        where = [f"status IN ({','.join('?' * len(OPEN_STATUSES))})"]
        params: list = [*OPEN_STATUSES]
        if tournament:
            clause, args = scope_sql("tournament", tournament)
            where.append(clause)
            params.extend(args)
        with self.db.connect() as conn:
            row = conn.execute(
                f"SELECT COUNT(*) AS total, "
                f"SUM(CASE WHEN assigned_cm_id IS NULL THEN 1 ELSE 0 END) AS unassigned "
                f"FROM tickets WHERE {' AND '.join(where)}",
                params,
            ).fetchone()
        total = int(row["total"] or 0)
        unassigned = int(row["unassigned"] or 0)
        return {"open": total, "unassigned": unassigned, "assigned": total - unassigned}

    def open_assigned_counts(self, tournament: str | None = None) -> dict[int, int]:
        where = ["assigned_cm_id IS NOT NULL", f"status IN ({','.join('?' * len(OPEN_STATUSES))})"]
        params: list = [*OPEN_STATUSES]
        if tournament:
            clause, args = scope_sql("tournament", tournament)
            where.append(clause)
            params.extend(args)
        with self.db.connect() as conn:
            rows = conn.execute(
                f"SELECT assigned_cm_id, COUNT(*) AS n FROM tickets "
                f"WHERE {' AND '.join(where)} GROUP BY assigned_cm_id",
                params,
            ).fetchall()
            return {int(r["assigned_cm_id"]): int(r["n"]) for r in rows}

    # ------------------------------------------------------------- retention
    def stale_ticket_ids(self, cutoff_iso: str) -> list[int]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT id FROM tickets WHERE last_activity_at_utc < ?", (cutoff_iso,)
            ).fetchall()
            return [int(r["id"]) for r in rows]

    def media_ids_for(self, ticket_ids: list[int]) -> list[str]:
        if not ticket_ids:
            return []
        placeholders = ",".join("?" * len(ticket_ids))
        media_ids: list[str] = []
        with self.db.connect() as conn:
            rows = conn.execute(
                f"SELECT attachments_json FROM ticket_messages WHERE ticket_id IN ({placeholders}) "
                f"AND attachments_json IS NOT NULL",
                ticket_ids,
            ).fetchall()
        for r in rows:
            try:
                for att in json.loads(r["attachments_json"]) or []:
                    if att.get("media_id"):
                        media_ids.append(att["media_id"])
            except (ValueError, TypeError, AttributeError):
                continue
        return media_ids

    def media_messages_before(self, cutoff_iso: str) -> list[dict]:
        """Messages older than the cutoff that still hold a downloadable media file.
        Once stripped the attachment has no media_id, so it stops matching here —
        the pass is naturally idempotent."""
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT id, attachments_json FROM ticket_messages "
                "WHERE created_at_utc < ? AND attachments_json LIKE '%\"media_id\"%'",
                (cutoff_iso,),
            ).fetchall()
            return [{"id": int(r["id"]), "attachments_json": r["attachments_json"]} for r in rows]

    def set_message_attachments(self, message_id: int, attachments_json: str | None) -> None:
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE ticket_messages SET attachments_json = ? WHERE id = ?",
                (attachments_json, message_id),
            )

    def delete_tickets(self, ticket_ids: list[int]) -> int:
        if not ticket_ids:
            return 0
        placeholders = ",".join("?" * len(ticket_ids))
        with self.db.connect() as conn:
            # ticket_messages cascade via FK ON DELETE CASCADE.
            cur = conn.execute(f"DELETE FROM tickets WHERE id IN ({placeholders})", ticket_ids)
            return cur.rowcount

    def closed_counts(self, since_iso: str, until_iso: str, tournament: str | None = None) -> dict[int, int]:
        where = ["status = 'closed'", "closed_by_cm_id IS NOT NULL", "closed_at_utc >= ?", "closed_at_utc < ?"]
        params: list = [since_iso, until_iso]
        if tournament:
            clause, args = scope_sql("tournament", tournament)
            where.append(clause)
            params.extend(args)
        with self.db.connect() as conn:
            rows = conn.execute(
                f"SELECT closed_by_cm_id, COUNT(*) AS n FROM tickets "
                f"WHERE {' AND '.join(where)} GROUP BY closed_by_cm_id",
                params,
            ).fetchall()
            return {int(r["closed_by_cm_id"]): int(r["n"]) for r in rows}

    def waiting_rows(self) -> list[dict]:
        """Открытые обращения с временем последних сообщений в обе стороны.

        Системные сообщения и удалённые ответы за ход менеджера не считаются:
        автоматическое «принято в работу» не отвечает игроку, а стёртый ответ
        он не видел.

        Ничейные обращения тоже здесь. Раньше стоял фильтр по владельцу, и
        обращение, которого никто не взял, оставалось без часиков и без
        напоминания навсегда — то есть ровно то, о чём напомнить важнее всего.
        """
        with self.db.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT t.id, t.ticket_code, t.tournament, t.assigned_cm_id,
                       t.waiting_for, t.waiting_since_utc,
                       t.alerted_awaiting_user_for_utc, t.alerted_awaiting_cm_for_utc,
                       (SELECT MAX(m.created_at_utc) FROM ticket_messages m
                         WHERE m.ticket_id = t.id AND m.direction = 'in') AS last_in,
                       (SELECT MAX(m.created_at_utc) FROM ticket_messages m
                         WHERE m.ticket_id = t.id AND m.direction = 'out'
                           AND m.author_type IN ('cm', 'ai')
                           AND m.deleted_at_utc IS NULL) AS last_out
                FROM tickets t
                WHERE t.status IN ({','.join('?' * len(OPEN_STATUSES))})
                """,
                OPEN_STATUSES,
            ).fetchall()
            return [dict(row) for row in rows]

    def set_waiting(self, ticket_id: int, waiting_for: str | None, since: str | None) -> None:
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE tickets SET waiting_for = ?, waiting_since_utc = ? WHERE id = ?",
                (waiting_for, since, ticket_id),
            )

    def mark_waiting_alerted(self, ticket_id: int, waiting_for: str, since: str) -> None:
        """Запомнить, о каком именно сообщении уже уведомили."""
        column = (
            "alerted_awaiting_user_for_utc" if waiting_for == "user" else "alerted_awaiting_cm_for_utc"
        )
        with self.db.connect() as conn:
            conn.execute(f"UPDATE tickets SET {column} = ? WHERE id = ?", (since, ticket_id))

    def sla_rows(self, since_iso: str, until_iso: str, cm_id: int) -> list[dict]:
        """Данные для KPI и журнала SLA.

        Берём обращения, на которые менеджер ответил первым за отрезок, плюс
        взятые им в работу и оставшиеся без ответа: в KPI они не идут, но в
        журнале обязаны быть видны — иначе «взял и бросил» никак не заметить.

        Регламент требует к 6-й минуте решение либо статус, поэтому нужен
        момент второго сообщения менеджера, а не только первого.

        Перенесённые обращения не берём: отсчёт у них идёт от сообщения игрока
        с прошлой смены, и подхвативший менеджер получил бы чужую просрочку."""
        with self.db.connect() as conn:
            rows = conn.execute(
                """
                SELECT t.id, t.ticket_code, t.display_name, t.external_username,
                       t.first_claim_at_utc,
                       t.tournament, t.source, t.platform, t.topic, t.priority,
                       t.ai_state, t.carried_over_at_utc,
                       CASE WHEN t.escalated_at_utc IS NOT NULL
                                 AND t.escalated_at_utc <= t.first_response_at_utc
                            THEN t.escalated_at_utc ELSE t.created_at_utc END AS started_at,
                       t.first_response_at_utc, t.closed_at_utc,
                       (SELECT MIN(m.created_at_utc) FROM ticket_messages m
                         WHERE m.ticket_id = t.id AND m.direction = 'out'
                           AND m.author_type IN ('cm', 'ai')
                           AND m.created_at_utc > t.first_response_at_utc) AS follow_up_at
                FROM tickets t
                WHERE t.carried_over_at_utc IS NULL
                  AND t.status NOT IN ('discarded', 'unauthorized') AND (
                        (t.first_response_by_cm_id = ?
                         AND t.first_response_at_utc >= ? AND t.first_response_at_utc < ?)
                     OR (t.assigned_cm_id = ? AND t.first_response_at_utc IS NULL
                         AND t.claimed_at_utc >= ? AND t.claimed_at_utc < ?)
                     -- Взял и отказался, не ответив: закрепления уже нет, но из
                     -- журнала это исчезать не должно — иначе отказ становится
                     -- способом убрать неудобное обращение из своей смены.
                     OR (t.released_by_cm_id = ? AND t.first_response_at_utc IS NULL
                         AND t.released_at_utc >= ? AND t.released_at_utc < ?)
                      )
                ORDER BY COALESCE(t.first_response_at_utc, t.claimed_at_utc, t.released_at_utc)
                """,
                (cm_id, since_iso, until_iso, cm_id, since_iso, until_iso,
                 cm_id, since_iso, until_iso),
            ).fetchall()
            return [dict(row) for row in rows]

    def claimed_count(self, since_iso: str, until_iso: str, cm_id: int,
                      tournament: str | None = None) -> int:
        """Сколько обращений менеджер взял в работу за отрезок — для отчёта по
        смене. Взятые считаются отдельно от закрытых: часть уходит смещику."""
        # Отказное обращение — не работа: в «взято в работу» оно не идёт, как
        # не идёт ни в закрытые, ни в KPI.
        where = ("assigned_cm_id = ? AND claimed_at_utc >= ? AND claimed_at_utc < ? "
                 f"AND status NOT IN ('{DISCARDED}', '{UNAUTHORIZED}')")
        params: list = [cm_id, since_iso, until_iso]
        if tournament:
            clause, args = scope_sql("tournament", tournament)
            where += f" AND {clause}"
            params.extend(args)
        with self.db.connect() as conn:
            row = conn.execute(f"SELECT COUNT(*) AS n FROM tickets WHERE {where}", params).fetchone()
            return int(row["n"])

    def get_messages(self, ticket_id: int) -> list[TicketMessage]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM ticket_messages WHERE ticket_id = ? ORDER BY id",
                (ticket_id,),
            ).fetchall()
            return [TicketMessage.from_row(row) for row in rows]

    def get_message(self, message_id: int) -> TicketMessage | None:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM ticket_messages WHERE id = ?", (message_id,)).fetchone()
            return TicketMessage.from_row(row) if row else None

    def mark_message_deleted(self, message_id: int, cm_id: int) -> None:
        """Пометить ответ удалённым. Текст и вложения остаются в базе: переписка
        нужна для разбора спорных ситуаций, а пользователю сообщение уже не видно."""
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE ticket_messages SET deleted_at_utc = ?, deleted_by_cm_id = ? WHERE id = ?",
                (utc_now_iso(), cm_id, message_id),
            )

    def set_topic(self, ticket_id: int, topic: str, priority: int) -> None:
        """Result of the AI classification; priority is derived from the topic."""
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE tickets SET topic = ?, priority = ? WHERE id = ?", (topic, priority, ticket_id)
            )

    def set_ai_state(self, ticket_id: int, state: str) -> None:
        with self.db.connect() as conn:
            conn.execute("UPDATE tickets SET ai_state = ? WHERE id = ?", (state, ticket_id))

    def mark_ai_replied(self, ticket_id: int) -> None:
        now = utc_now_iso()
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE tickets SET ai_state = 'answered', ai_replied_at_utc = COALESCE(ai_replied_at_utc, ?), "
                "last_activity_at_utc = ? WHERE id = ?",
                (now, now, ticket_id),
            )

    def mark_escalated(self, ticket_id: int, *, handover: bool = True) -> None:
        """Обращение ушло человеку. `handover` — была ли передача настоящей.

        Отметка времени — старт секундомера реакции менеджера, поэтому ставится
        не всегда:

        * `handover=False` — ИИ с игроком не разговаривал (режим черновиков), и
          передавать было нечего: обращение было человеческим с самого начала;
        * уже есть первый ответ — менеджер обогнал воркера, пока тот ходил в
          модель. Поставить отметку сейчас значило бы запустить секундомер после
          финиша и получить отрицательное время реакции.

        Статус `ai_state` проставляется в обоих случаях: он про то, что делал
        ИИ, и на метрики не влияет.
        """
        now = utc_now_iso()
        with self.db.connect() as conn:
            conn.execute(
                """
                UPDATE tickets
                   SET ai_state = 'escalated',
                       escalated_at_utc = CASE
                           WHEN ? AND first_response_at_utc IS NULL
                               THEN COALESCE(escalated_at_utc, ?)
                           ELSE escalated_at_utc
                       END
                 WHERE id = ?
                """,
                (1 if handover else 0, now, ticket_id),
            )

    def count_ai_replies(self, ticket_id: int) -> int:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM ticket_messages WHERE ticket_id = ? AND author_type = 'ai'",
                (ticket_id,),
            ).fetchone()
            return int(row["n"])

    def update_conversation_ref(self, ticket_id: int, ref: dict[str, Any]) -> None:
        """Always answer where the user wrote last — inside one source the exact
        thread can still change (a second comment under a different post)."""
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE tickets SET conversation_ref = ? WHERE id = ?",
                (json.dumps(ref, ensure_ascii=False), ticket_id),
            )

    def new_counts_by_tournament(self) -> dict[str, int]:
        """Tickets nobody has taken yet — the "Новый" badge — per tournament."""
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT tournament, COUNT(*) AS n FROM tickets WHERE status = 'open' GROUP BY tournament"
            ).fetchall()
            return {row["tournament"]: int(row["n"]) for row in rows}

    def unread_rows(self, cm_id: int) -> list[dict]:
        """Непрочитанные входящие, которые касаются этого менеджера.

        Два случая. Первый — его собственные тикеты: чужой непрочитанный не его
        работа, и значок обязан уметь дойти до нуля. Второй — обращения,
        вернувшиеся в пул при пересдаче смены: у них владельца нет, но диалог
        уже вели, и ответ игрока не должен остаться неуслышанным никем.
        """
        placeholders = ",".join("?" * len(OPEN_STATUSES))
        with self.db.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT t.id AS ticket_id, t.tournament AS tournament, t.ticket_code AS ticket_code,
                       t.assigned_cm_id AS assigned_cm_id,
                       t.carried_over_at_utc IS NOT NULL AS carried_over,
                       COUNT(m.id) AS unread
                FROM tickets t
                JOIN ticket_messages m ON m.ticket_id = t.id AND m.direction = 'in'
                LEFT JOIN ticket_reads r ON r.ticket_id = t.id AND r.cm_id = ?
                WHERE (
                        t.assigned_cm_id = ?
                        OR (t.assigned_cm_id IS NULL AND t.carried_over_at_utc IS NOT NULL)
                      )
                  AND t.status IN ({placeholders})
                  AND m.id > COALESCE(r.last_read_message_id, 0)
                GROUP BY t.id
                """,
                [cm_id, cm_id, *OPEN_STATUSES],
            ).fetchall()
            return [dict(row) for row in rows]

    def awaiting_cm_rows(self, cm_id: int) -> list[dict]:
        """Обращения, где ход за менеджером дольше порога (`waiting_for = 'cm'`).

        Вопрос здесь другой, чем у `unread_rows`. Тот спрашивает «чего я не
        видел», и просмотр диалога обнуляет ответ. Здесь — «что ждёт ответа»,
        поэтому прочитанное, но неотвеченное остаётся видимым, пока менеджер не
        сходит. Без этого обращение, которое все открыли и никто не ответил,
        исчезало из значков насовсем, хотя часики на карточке горели.

        Ничейные обращения считаются всем: раз владельца нет, ход за сменой.
        Кроме тех, что ещё в статусе `open` — они уже посчитаны как «новые», и
        второй раз тот же тикет в сумму попадать не должен.
        """
        placeholders = ",".join("?" * len(OPEN_STATUSES))
        with self.db.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT t.id AS ticket_id, t.tournament AS tournament
                FROM tickets t
                WHERE (t.assigned_cm_id = ? OR t.assigned_cm_id IS NULL)
                  AND t.status IN ({placeholders})
                  AND t.status != 'open'
                  AND t.waiting_for = 'cm'
                """,
                [cm_id, *OPEN_STATUSES],
            ).fetchall()
            return [dict(row) for row in rows]

    def mark_read(self, cm_id: int, ticket_id: int) -> None:
        """Opening a conversation reads it up to its newest message."""
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT MAX(id) AS last_id FROM ticket_messages WHERE ticket_id = ?", (ticket_id,)
            ).fetchone()
            conn.execute(
                """
                INSERT INTO ticket_reads (cm_id, ticket_id, last_read_message_id, updated_at_utc)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(cm_id, ticket_id) DO UPDATE
                    SET last_read_message_id = MAX(last_read_message_id, excluded.last_read_message_id),
                        updated_at_utc = excluded.updated_at_utc
                """,
                (cm_id, ticket_id, row["last_id"] or 0, utc_now_iso()),
            )

    def latest_ids_by_tournament(self) -> dict[str, int]:
        """Newest ticket id per tournament. The panel polls this to notice new
        tickets; ids grow monotonically, so a bump means "something arrived"."""
        with self.db.connect() as conn:
            rows = conn.execute("SELECT tournament, MAX(id) AS last_id FROM tickets GROUP BY tournament").fetchall()
            return {row["tournament"]: int(row["last_id"]) for row in rows}

    def messages_for_tickets(self, ticket_ids: list[int], direction: str = "out") -> list[TicketMessage]:
        """Messages of several tickets at once — used by the comments feed to
        interleave the CM answers with the users' comments."""
        if not ticket_ids:
            return []
        placeholders = ",".join("?" * len(ticket_ids))
        with self.db.connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM ticket_messages WHERE ticket_id IN ({placeholders}) AND direction = ? ORDER BY id",
                [*ticket_ids, direction],
            ).fetchall()
            return [TicketMessage.from_row(row) for row in rows]

    # ----------------------------------------------------------------- writes
    def create(
        self,
        *,
        status: str = "open",
        platform: str,
        external_user_id: str,
        external_username: str | None,
        display_name: str | None,
        conversation_ref: dict[str, Any],
        first_text: str | None,
        created_at_utc: str | None = None,
        ticket_code: str | None = None,
        tournament: str = "super_mixer",
        source: str | None = None,
    ) -> Ticket:
        now = created_at_utc or utc_now_iso()
        with self.db.connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO tickets (
                    platform, external_user_id, external_username, display_name,
                    conversation_ref, first_text, status, created_at_utc,
                    last_user_msg_at_utc, last_activity_at_utc, ticket_code, tournament, source
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    platform, external_user_id, external_username, display_name,
                    json.dumps(conversation_ref, ensure_ascii=False),
                    first_text, status, now, now, now, ticket_code, tournament, source,
                ),
            )
            row = conn.execute("SELECT * FROM tickets WHERE id = ?", (cursor.lastrowid,)).fetchone()
            return Ticket.from_row(row)

    def count_created_between(self, since_iso: str, until_iso: str, tournament: str | None = None) -> int:
        where = ["created_at_utc >= ?", "created_at_utc < ?"]
        params: list = [since_iso, until_iso]
        if tournament:
            clause, args = scope_sql("tournament", tournament)
            where.append(clause)
            params.extend(args)
        with self.db.connect() as conn:
            row = conn.execute(
                f"SELECT COUNT(*) AS n FROM tickets WHERE {' AND '.join(where)}", params
            ).fetchone()
            return int(row["n"] or 0)

    def set_sheets_row(self, ticket_id: int, row_number: int) -> None:
        with self.db.connect() as conn:
            conn.execute("UPDATE tickets SET sheets_row = ? WHERE id = ?", (row_number, ticket_id))

    def add_message(
        self,
        ticket_id: int,
        *,
        direction: str,
        author_type: str,
        text: str | None = None,
        author_cm_id: int | None = None,
        attachments: list[dict[str, Any]] | None = None,
        external_message_id: str | None = None,
        dedup_key: str | None = None,
    ) -> None:
        with self.db.connect() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO ticket_messages (
                    ticket_id, direction, author_type, author_cm_id, text,
                    attachments_json, external_message_id, dedup_key, created_at_utc
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ticket_id, direction, author_type, author_cm_id,
                    text[:4000] if text else None,
                    json.dumps(attachments, ensure_ascii=False) if attachments else None,
                    external_message_id, dedup_key, utc_now_iso(),
                ),
            )

    def touch_user_message(self, ticket_id: int, at_utc: str | None = None) -> None:
        now = at_utc or utc_now_iso()
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE tickets SET last_user_msg_at_utc = ?, last_activity_at_utc = ? WHERE id = ?",
                (now, now, ticket_id),
            )

    def hand_over_shift(self, at_utc: str) -> int:
        """Открепить незакрытые тикеты и пометить их как перешедшие со смены.

        Время реакции и историю не трогаем: обращение уже вели, и заступающий
        менеджер продолжает его, а не начинает заново."""
        with self.db.connect() as conn:
            cur = conn.execute(
                f"""
                UPDATE tickets
                SET assigned_cm_id = NULL, carried_over_at_utc = ?
                WHERE assigned_cm_id IS NOT NULL
                  AND status IN ({','.join('?' * len(OPEN_STATUSES))})
                """,
                (at_utc, *OPEN_STATUSES),
            )
            return cur.rowcount

    def claim(self, ticket_id: int, cm_id: int) -> None:
        """Взять обращение в работу.

        Отметка переноса НЕ снимается: она навсегда говорит, что обращение
        пережило границу смены. Раньше взятие её стирало — и подхваченный
        тикет выглядел свежим, а первый ответ нового менеджера считался от
        исходного сообщения игрока, давая ему часы просрочки.

        Первичная реакция (первое взятие) записывается один раз и только у
        непереносившихся обращений: у перенесённого её сделал кто-то другой
        на прошлой смене.
        """
        now = utc_now_iso()
        with self.db.connect() as conn:
            conn.execute(
                """
                UPDATE tickets
                SET assigned_cm_id = ?, claimed_at_utc = ?, status = 'in_progress',
                    last_activity_at_utc = ?,
                    first_claim_at_utc = CASE
                        WHEN first_claim_at_utc IS NULL AND carried_over_at_utc IS NULL
                        THEN ? ELSE first_claim_at_utc END,
                    first_claim_by_cm_id = CASE
                        WHEN first_claim_by_cm_id IS NULL AND carried_over_at_utc IS NULL
                        THEN ? ELSE first_claim_by_cm_id END
                WHERE id = ? AND assigned_cm_id IS NULL
                  AND status NOT IN ('unauthorized', 'closed', 'discarded')
                """,
                (cm_id, now, now, now, cm_id, ticket_id),
            )

    def release(self, ticket_id: int, cm_id: int) -> bool:
        """Отказаться от обращения — вернуть его в общий пул.

        Отдаём только своё: условие по `assigned_cm_id` не даёт менеджеру
        снять чужой тикет, а повторный отказ вернёт False вместо тихого «ок».

        Отметку об отказе оставляем в самом обращении и не снимаем при
        следующем взятии: по ней в журнале SLA видно, кто взял и бросил, даже
        когда тикет уже подхватил другой. Как только на обращение ответили,
        эта строка из журнала уходит сама — отвечать было кому.
        """
        now = utc_now_iso()
        with self.db.connect() as conn:
            cursor = conn.execute(
                """
                UPDATE tickets
                SET assigned_cm_id = NULL, status = 'open',
                    released_at_utc = ?, released_by_cm_id = ?,
                    last_activity_at_utc = ?
                WHERE id = ? AND assigned_cm_id = ?
                  AND status NOT IN ('closed', 'discarded')
                """,
                (now, cm_id, now, ticket_id, cm_id),
            )
            return cursor.rowcount > 0

    def mark_first_response(self, ticket_id: int, cm_id: int) -> None:
        now = utc_now_iso()
        with self.db.connect() as conn:
            conn.execute(
                """
                UPDATE tickets
                SET first_response_at_utc = ?, first_response_by_cm_id = ?
                WHERE id = ? AND first_response_at_utc IS NULL
                  -- Обращение перешло со смены: время реакции здесь уже ничьё.
                  -- Отсчёт идёт от сообщения игрока, которому не один час, и
                  -- приписывать это подхватившему менеджеру нечестно.
                  AND carried_over_at_utc IS NULL
                  -- И у обращений без авторизации: они вне статистики целиком.
                  AND status != 'unauthorized' 
                """,
                (now, cm_id, ticket_id),
            )

    def set_status(self, ticket_id: int, status: str) -> None:
        """Сменить статус обращения.

        Обращения без авторизации сюда не поддаются: ответ менеджера не должен
        превращать их в обычные — иначе они вернулись бы и в очередь, и в
        статистику. Время последней активности обновляем в любом случае.
        """
        now = utc_now_iso()
        with self.db.connect() as conn:
            # Закрытое и убранное тоже не трогаем: поздно завершившаяся
            # отправка не должна возвращать их в работу.
            conn.execute(
                "UPDATE tickets SET status = CASE WHEN status IN (?, 'closed', 'discarded') "
                "THEN status ELSE ? END, last_activity_at_utc = ? WHERE id = ?",
                (UNAUTHORIZED, status, now, ticket_id),
            )

    def discard(self, ticket_id: int, cm_id: int) -> bool:
        """Признать обращение флудом и убрать из работы.

        Кто и когда — пишем в те же поля, что и у закрытия: вопрос «кто это
        сделал» одинаков в обоих случаях, а отдельные колонки ради статуса
        плодить незачем. Уже закрытое или убранное второй раз не трогаем —
        менеджер должен увидеть отказ, а не тихий успех.
        """
        now = utc_now_iso()
        with self.db.connect() as conn:
            cursor = conn.execute(
                f"""
                UPDATE tickets
                SET status = ?, closed_at_utc = ?, closed_by_cm_id = ?,
                    last_activity_at_utc = ?
                WHERE id = ? AND status IN ({','.join('?' * len(OPEN_STATUSES))})
                  -- С открытым вопросом судьям — сначала отменить вопрос.
                  AND NOT EXISTS (SELECT 1 FROM judge_requests j
                                  WHERE j.ticket_id = tickets.id AND j.status = 'open')
                """,
                (DISCARDED, now, cm_id, now, ticket_id, *OPEN_STATUSES),
            )
            return cursor.rowcount > 0

    # ------------------------------------------------- отправка ответов
    def begin_send(self, ticket_id: int, cm_id: int, owner: str = PROCESS_OWNER) -> int | None:
        """Зарезервировать отправку ответа. None — обращение уже в финальном
        статусе (или его нет), отвечать нельзя.

        Короткая транзакция до сетевого вызова: сам вызов идёт без неё."""
        now = utc_now_iso()
        with self.db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT status FROM tickets WHERE id = ?", (ticket_id,)).fetchone()
            if row is None or row["status"] in FINAL_STATUSES:
                return None
            cur = conn.execute(
                "INSERT INTO ticket_send_ops (ticket_id, cm_id, owner, started_at_utc, lease_until_utc) "
                "VALUES (?, ?, ?, ?, ?)",
                (ticket_id, cm_id, owner, now, _later(SEND_LEASE_SECONDS)),
            )
            return int(cur.lastrowid)

    def finish_send(
        self, op_id: int, ticket_id: int, cm_id: int, *, text: str | None,
        attachments: list[dict[str, Any]] | None, external_message_id: str | None,
        release: bool = True,
    ) -> bool:
        """Зафиксировать отправленный ответ одной транзакцией.

        Сообщение пишется в переписку всегда: оно реально ушло человеку. А
        вот взятие, первая реакция и статус «в работе» применяются, только
        если резервирование всё ещё активно (fencing) и обращение не в
        финальном статусе. Возвращает, применились ли они."""
        now = utc_now_iso()
        with self.db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                """
                INSERT OR IGNORE INTO ticket_messages (
                    ticket_id, direction, author_type, author_cm_id, text,
                    attachments_json, external_message_id, dedup_key, created_at_utc
                ) VALUES (?, 'out', 'cm', ?, ?, ?, ?, NULL, ?)
                """,
                (
                    ticket_id, cm_id, text[:4000] if text else None,
                    json.dumps(attachments, ensure_ascii=False) if attachments else None,
                    external_message_id, now,
                ),
            )
            op = conn.execute("SELECT state FROM ticket_send_ops WHERE id = ?", (op_id,)).fetchone()
            if op is None or op["state"] != "active":
                return False
            # Взятие — только у свободного и рабочего обращения.
            conn.execute(
                """
                UPDATE tickets
                SET assigned_cm_id = ?, claimed_at_utc = ?, status = 'in_progress',
                    first_claim_at_utc = CASE
                        WHEN first_claim_at_utc IS NULL AND carried_over_at_utc IS NULL
                        THEN ? ELSE first_claim_at_utc END,
                    first_claim_by_cm_id = CASE
                        WHEN first_claim_by_cm_id IS NULL AND carried_over_at_utc IS NULL
                        THEN ? ELSE first_claim_by_cm_id END
                WHERE id = ? AND assigned_cm_id IS NULL
                  AND status NOT IN ('unauthorized', 'closed', 'discarded')
                """,
                (cm_id, now, now, cm_id, ticket_id),
            )
            conn.execute(
                """
                UPDATE tickets SET first_response_at_utc = ?, first_response_by_cm_id = ?
                WHERE id = ? AND first_response_at_utc IS NULL AND carried_over_at_utc IS NULL
                  AND status NOT IN ('unauthorized', 'closed', 'discarded')
                """,
                (now, cm_id, ticket_id),
            )
            conn.execute(
                """
                UPDATE tickets
                SET status = CASE WHEN status IN ('unauthorized', 'closed', 'discarded')
                                  THEN status ELSE 'in_progress' END,
                    last_activity_at_utc = ?,
                    waiting_for = CASE WHEN status IN ('closed', 'discarded') THEN waiting_for ELSE NULL END,
                    waiting_since_utc = CASE WHEN status IN ('closed', 'discarded') THEN waiting_since_utc ELSE NULL END
                WHERE id = ?
                """,
                (now, ticket_id),
            )
            if release:
                conn.execute(
                    "UPDATE ticket_send_ops SET state = 'done', finished_at_utc = ? WHERE id = ? AND state = 'active'",
                    (now, op_id),
                )
            return True

    def end_send(self, op_id: int, state: str = "done") -> None:
        """Снять резервирование: 'done' — успешно, 'failed' — отправка упала."""
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE ticket_send_ops SET state = ?, finished_at_utc = ? WHERE id = ? AND state = 'active'",
                (state, utc_now_iso(), op_id),
            )

    def recover_send_ops(self, owner: str = PROCESS_OWNER) -> int:
        """При старте web-процесса: резервирования прежних процессов мертвы.

        Не по таймеру, а по владельцу: прежний процесс уже не может ничего
        отправить. Если же его ответ всё-таки придёт (второй процесс на той же
        базе), finish_send увидит неактивное резервирование и статус не тронет."""
        with self.db.connect() as conn:
            cur = conn.execute(
                "UPDATE ticket_send_ops SET state = 'interrupted', finished_at_utc = ? "
                "WHERE state = 'active' AND owner != ?",
                (utc_now_iso(), owner),
            )
            return cur.rowcount

    def discord_thread_closed(self, tournament: str, thread_id: str) -> bool:
        """Тред Discord принадлежит закрытому обращению и открытого в нём нет.

        ponytail: json_extract по conversation_ref без индекса — тикетов
        Discord сотни. Если станет медленно, хранить thread_id колонкой."""
        with self.db.connect() as conn:
            rows = conn.execute(
                """
                SELECT status FROM tickets
                WHERE platform = 'discord' AND tournament = ?
                  AND CAST(json_extract(conversation_ref, '$.channel_id') AS TEXT) = ?
                """,
                (tournament, str(thread_id)),
            ).fetchall()
        statuses = {r["status"] for r in rows}
        return bool(statuses) and not (statuses & {*OPEN_STATUSES, UNAUTHORIZED})

    def discord_thread_has_no_open(self, tournament: str, thread_id: str) -> bool:
        with self.db.connect() as conn:
            row = conn.execute(
                f"""
                SELECT 1 FROM tickets
                WHERE platform = 'discord' AND tournament = ?
                  AND CAST(json_extract(conversation_ref, '$.channel_id') AS TEXT) = ?
                  AND status IN ({','.join('?' * len(OPEN_STATUSES))}, ?)
                LIMIT 1
                """,
                (tournament, str(thread_id), *OPEN_STATUSES, UNAUTHORIZED),
            ).fetchone()
        return row is None

    def close(
        self, ticket_id: int, cm_id: int, category: str | None = None, on_closed=None,
    ) -> bool:
        """Закрыть обращение. True — закрыто сейчас; False — уже было закрыто.

        Проверки и запись идут одной транзакцией (BEGIN IMMEDIATE), поэтому два
        одновременных закрытия не перезапишут друг другу время и автора:

        * обращения нет — CloseRefused('not_found');
        * убрано как флуд — CloseRefused('not_closable');
        * закреплено за другим — CloseRefused('not_owner');
        * уже закрыто — повтор безопасен: ничего не меняется, False.

        `on_closed(conn, row_before + closer_cm_id, closed_at)` выполняется внутри той же
        транзакции — так запись опроса оценки и закрытие либо случаются
        вместе, либо не случаются вовсе. Сетевых вызовов в нём быть не должно.
        """
        now = utc_now_iso()
        with self.db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,)).fetchone()
            if row is None:
                raise CloseRefused("not_found")
            if row["status"] == "closed":
                return False
            if row["status"] not in (*OPEN_STATUSES, UNAUTHORIZED):
                raise CloseRefused("not_closable")
            if row["assigned_cm_id"] is not None and row["assigned_cm_id"] != cm_id:
                raise CloseRefused("not_owner")
            # Идёт отправка ответа — закрыть сейчас значило бы получить
            # ответ после «обращение закрыто». Просроченные резервирования
            # гасятся здесь же: их итог уже не применится (см. finish_send).
            conn.execute(
                "UPDATE ticket_send_ops SET state = 'expired', finished_at_utc = ? "
                "WHERE ticket_id = ? AND state = 'active' AND lease_until_utc < ?",
                (now, ticket_id, now),
            )
            if conn.execute(
                "SELECT 1 FROM ticket_send_ops WHERE ticket_id = ? AND state = 'active' LIMIT 1",
                (ticket_id,),
            ).fetchone():
                raise CloseRefused("sending")
            # Открытый вопрос судьям — открытая пауза ожидания. Закрыть тикет
            # молча значило бы оставить её без конца; сначала вопрос отменяют
            # с причиной, и пауза закрывается прозрачно.
            if conn.execute(
                "SELECT 1 FROM judge_requests WHERE ticket_id = ? AND status = 'open' LIMIT 1",
                (ticket_id,),
            ).fetchone():
                raise CloseRefused("judge_pending")
            cur = conn.execute(
                """
                UPDATE tickets
                SET status = 'closed', closed_at_utc = ?, closed_by_cm_id = ?,
                    category = ?, last_activity_at_utc = ?
                WHERE id = ? AND status = ?
                """,
                (now, cm_id, category, now, ticket_id, row["status"]),
            )
            if not cur.rowcount:  # pragma: no cover - защищено BEGIN IMMEDIATE
                return False
            if on_closed is not None:
                on_closed(conn, {**dict(row), "closer_cm_id": cm_id}, now)
            return True

    def user_history(
        self, platform: str, external_user_id: str, exclude_id: int,
        tournament: str | None = None, limit: int = 10,
    ) -> list[Ticket]:
        """Past tickets from the same user (any status) in the same tournament —
        lets the CM see whether the player has contacted support before. Newest first."""
        where = ["platform = ?", "external_user_id = ?", "id != ?"]
        params: list = [platform, external_user_id, exclude_id]
        if tournament:
            clause, args = scope_sql("tournament", tournament)
            where.append(clause)
            params.extend(args)
        params.append(limit)
        with self.db.connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM tickets WHERE {' AND '.join(where)} "
                f"ORDER BY created_at_utc DESC LIMIT ?",
                params,
            ).fetchall()
            return [Ticket.from_row(r) for r in rows]
