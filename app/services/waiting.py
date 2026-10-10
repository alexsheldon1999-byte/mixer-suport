"""Кто кого ждёт по обращению — и напоминание, когда ожидание затянулось.

Две ситуации, каждая со своим сроком:

  * менеджер ответил, игрок молчит час — напоминание, чтобы обращение не висело
    открытым вечно: пора либо тормошить игрока, либо закрывать;
  * игрок написал, менеджер молчит 15 минут — напоминание, что ход его.

Оба уведомления разовые: они про то, что ожидание перешло границу, а не про
то, что оно продолжается. Повтор каждую минуту превратил бы их в шум, который
перестают замечать — и тогда потеряется настоящее.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta

from app.services.analytics import _parse
from app.services.push import PushMessage
from app.services.tournaments import tournament_label

logger = logging.getLogger(__name__)

AWAITING_USER_AFTER = timedelta(hours=1)      # молчит игрок
AWAITING_CM_AFTER = timedelta(minutes=15)     # молчит менеджер

# Насколько «свежим» должно быть ожидание, чтобы о нём стоило напоминать смене.
# Касается только ничейных обращений: у взятого есть адресат, и напомнить ему
# уместно всегда, а по пулу это превратилось бы в рассылку про завал.
STALE_AFTER = timedelta(hours=1)


def _humanize(delta: timedelta) -> str:
    """Срок словами. Сокращение «мин» намеренно: числительные в родительном
    падеже («в течение четырёх минут») того не стоят."""
    minutes = int(delta.total_seconds() // 60)
    if minutes >= 60 and minutes % 60 == 0:
        hours = minutes // 60
        return "часа" if hours == 1 else f"{hours} ч"
    return f"{minutes} мин"


def waiting_state(
    row: dict,
    now: datetime,
    awaiting_user: timedelta = AWAITING_USER_AFTER,
    awaiting_cm: timedelta = AWAITING_CM_AFTER,
) -> tuple[str | None, str | None]:
    """Чей ход и с какого момента: ('user' | 'cm' | None, время начала ожидания).

    Ожидание считается от последнего сообщения — чьё оно, тот и сходил
    последним. Значок и уведомление появляются только после порога: до него
    ожидание нормальное и отмечать нечего.
    """
    last_in, last_out = row.get("last_in"), row.get("last_out")
    if not last_in and not last_out:
        return None, None

    if last_out and (not last_in or last_out > last_in):
        overdue = _parse(last_out) + awaiting_user <= now
        return ("user", last_out) if overdue else (None, None)

    overdue = _parse(last_in) + awaiting_cm <= now
    return ("cm", last_in) if overdue else (None, None)


class WaitingWatcher:
    """ponytail: раз в минуту перебирает открытые взятые обращения. Их десятки,
    и запрос дешёвый; апгрейд — считать только те, где менялись сообщения."""

    TITLES = {
        "user": "Ожидаем ответа игрока",
        "cm": "Обращение ждёт вашего ответа",
    }

    def __init__(self, tickets, push=None, *, users=None, shifts=None,
                 awaiting_user_minutes: int | None = None,
                 awaiting_cm_minutes: int | None = None) -> None:
        self._tickets = tickets
        self._push = push
        self._users = users  # чтобы позвать смену, когда у обращения нет владельца
        self._shifts = shifts  # журнал смен: зовём только тех, кто на линии
        self._awaiting_user = (
            timedelta(minutes=awaiting_user_minutes) if awaiting_user_minutes else AWAITING_USER_AFTER
        )
        self._awaiting_cm = (
            timedelta(minutes=awaiting_cm_minutes) if awaiting_cm_minutes else AWAITING_CM_AFTER
        )

    def run(self, now: datetime) -> int:
        alerts = 0
        for row in self._tickets.waiting_rows():
            state, since = waiting_state(row, now, self._awaiting_user, self._awaiting_cm)

            if (row.get("waiting_for"), row.get("waiting_since_utc")) != (state, since):
                self._tickets.set_waiting(row["id"], state, since)

            if state is None or since is None:
                continue
            already = row.get(
                "alerted_awaiting_user_for_utc" if state == "user" else "alerted_awaiting_cm_for_utc"
            )
            if already == since:
                continue  # об этом сообщении уже напоминали

            if not row.get("assigned_cm_id") and _parse(since) + STALE_AFTER <= now:
                # Ничейное обращение, ждущее уже часами, — это не событие «порог
                # только что перейден», а завал в пуле. Значок и часики его
                # показывают, а будить им всю смену незачем: в первый же запуск
                # после правки такой залп ушёл бы по всему застрявшему пулу и
                # научил бы смахивать уведомления не глядя.
                continue

            self._tickets.mark_waiting_alerted(row["id"], state, since)
            self._notify(row, state)
            alerts += 1
        if alerts:
            logger.info("waiting alerts sent", extra={"_count": alerts})
        return alerts

    def _recipients(self, row: dict, state: str) -> list[int]:
        """Кому напоминать. Есть владелец — ему одному.

        Владельца нет — зовём смену, но только когда ход за нами: «ждём игрока»
        по ничейному обращению никого ни к чему не обязывает, а разослать это
        всем — верный способ приучить не смотреть на уведомления.
        """
        owner = row.get("assigned_cm_id")
        if owner:
            # Владельцу — всегда: обращение закреплено за ним, даже если смену
            # он уже закрыл.
            return [owner]
        if state != "cm":
            return []
        # Смена, а не «все активные»: напоминание тому, кто сегодня не работает,
        # ничего не меняет и только приучает не смотреть на уведомления.
        if self._shifts is not None:
            return [row["cm_id"] for row in self._shifts.open_shifts()]
        if self._users is None:
            return []
        return [u.id for u in self._users.list_by_role("cm") if u.is_active]

    def _notify(self, row: dict, state: str) -> None:
        if self._push is None:
            return
        cm_ids = self._recipients(row, state)
        if not cm_ids:
            return
        code = row.get("ticket_code") or f"#{row['id']}"
        # Срок подставляется из настройки: на демонстрации он сжат до минут, и
        # фраза «в течение часа» там была бы враньём.
        body = (
            f"По тикету {code} ожидаем ответа в течение {_humanize(self._awaiting_user)}"
            if state == "user"
            else f"Тикет {code} ожидает вашего ответа"
        )
        self._push.send(PushMessage(
            cm_ids=cm_ids,
            title=self.TITLES[state],
            body=f"{body} · {tournament_label(row.get('tournament'))}",
            # Метка своя на каждый вид ожидания: напоминание «ждём игрока» не
            # должно затирать «ответьте игроку» по тому же обращению.
            tag=f"waiting-{state}-{row['id']}",
            url=f"/tickets?ticket={row['id']}",
        ))
