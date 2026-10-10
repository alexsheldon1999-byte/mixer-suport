from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.services.shifts import shift_start


def build_ticket_code(
    created: datetime, seq: int, tz_offset: int, day_start: int, night_start: int
) -> str:
    """Код заявки: {D|N}{ДДММ}-{номер}, например D2104-01.

    Все три части кода привязаны к смене, а не к календарным суткам. Дата — это
    день, когда смена НАЧАЛАСЬ: обращение, пришедшее в 03:00 двенадцатого,
    относится к ночной смене, стартовавшей одиннадцатого в 20:00, и получает
    N1108. Иначе одна смена разрывалась бы полуночью на две даты.

    Буква, дата и порядковый номер берутся из одной функции границ смены —
    раньше они считались по-разному и разъезжались.
    """
    tz = timezone(timedelta(hours=tz_offset))
    local = created.astimezone(tz)
    shift = "D" if day_start <= local.hour < night_start else "N"
    started = shift_start(created, tz_offset, day_start, night_start).astimezone(tz)
    return f"{shift}{started.day:02d}{started.month:02d}-{seq:02d}"
