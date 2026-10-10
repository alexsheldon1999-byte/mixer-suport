"""Пересдача смены: в 8:00 и 20:00 незакрытые тикеты возвращаются в общий пул.

Смена кончилась — менеджер ушёл, а его тикеты остались бы висеть закреплёнными
за отсутствующим человеком. Поэтому на границе смены они открепляются и падают
в пул с отметкой «в работе с прошлой смены»: заступающий видит, что обращение
уже вели, и не начинает разговор с нуля.

Границы те же, что и в кодах заявок (D/N), — берутся из одной настройки, иначе
код заявки и пересдача разъехались бы.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

logger = logging.getLogger(__name__)

SETTING_MARKER = "shift_handover_marker"

# Сколько менеджеров работает в одну смену. Настраивается супервайзером в
# разделе «Менеджеры»; 0 — без ограничения.
SETTING_SLOTS = "shift_slots"
DEFAULT_SLOTS = 4


def shift_start(now: datetime, tz_offset: int, day_start: int, night_start: int) -> datetime:
    """Начало текущей смены (в UTC). Служит и меткой: пока она не изменилась,
    пересдача уже сделана."""
    tz = timezone(timedelta(hours=tz_offset))
    local = now.astimezone(tz)
    if local.hour >= night_start:
        hour = night_start
    elif local.hour >= day_start:
        hour = day_start
    else:
        # До утренней границы — значит идёт ночная смена, начавшаяся вчера.
        local -= timedelta(days=1)
        hour = night_start
    return local.replace(hour=hour, minute=0, second=0, microsecond=0).astimezone(timezone.utc)


def shift_bounds(now: datetime, tz_offset: int, day_start: int, night_start: int) -> tuple[str, str]:
    """UTC-границы текущей смены [начало, конец) строками ISO.

    По ним считается порядковый номер в коде заявки: нумерация обязана
    сбрасываться вместе со сменой, иначе ночная смена продолжает дневную и
    номер перестаёт что-либо значить.
    """
    tz = timezone(timedelta(hours=tz_offset))
    since = shift_start(now, tz_offset, day_start, night_start)
    local = since.astimezone(tz)
    if local.hour == day_start:
        end_local = local.replace(hour=night_start)      # дневная кончается вечером
    else:
        end_local = (local + timedelta(days=1)).replace(hour=day_start)  # ночная — утром
    return since.isoformat(), end_local.astimezone(timezone.utc).isoformat()


class ShiftHandover:
    """ponytail: проверяется раз в минуту вместо точного будильника. Смена
    случается дважды в сутки, и опоздание на минуту никого не трогает; зато
    метка в настройках делает пересдачу идемпотентной и переживает перезапуск —
    если сервис лежал в 8:00, он доделает её, как только поднимется."""

    def __init__(self, tickets, settings_repo, *, tz_offset: int,
                 day_start: int, night_start: int) -> None:
        self._tickets = tickets
        self._settings = settings_repo
        self._tz = tz_offset
        self._day = day_start
        self._night = night_start

    def run(self, now: datetime) -> int:
        marker = shift_start(now, self._tz, self._day, self._night).isoformat()
        previous = self._settings.get(SETTING_MARKER)
        if previous == marker:
            return 0
        if previous is None:
            # Первый запуск: запоминаем текущую смену и ничего не трогаем, иначе
            # система отобрала бы тикеты у людей посреди рабочего дня.
            self._settings.set(SETTING_MARKER, marker)
            logger.info("shift handover armed", extra={"_shift": marker})
            return 0

        moved = self._tickets.hand_over_shift(now.isoformat())
        self._settings.set(SETTING_MARKER, marker)
        if moved:
            logger.info("shift handover", extra={"_shift": marker, "_tickets": moved})
        return moved
