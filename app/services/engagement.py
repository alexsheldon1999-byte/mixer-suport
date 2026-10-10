"""Проверка вовлечённости: «не забудьте проверить открытые тикеты».

Показывается менеджеру в случайный момент открытой смены — не чаще раза в час
и не реже раза в три. Случайность здесь по делу: предсказуемое напоминание в
начале каждого часа перестаёт что-либо проверять.

Момент выбирает сервер. Таймер в браузере сбрасывался бы при перезагрузке
вкладки, и показатель, который обнуляется обновлением страницы, не измеряет
ничего.
"""
from __future__ import annotations

import logging
import random
from datetime import datetime, timedelta

from app.services.push import PushMessage

logger = logging.getLogger(__name__)

MIN_INTERVAL = timedelta(hours=1)
MAX_INTERVAL = timedelta(hours=3)

# Ориентир из требований: до трёх минут — норма, дольше уже плохо.
TARGET_RESPONSE_SECONDS = 180

PROMPT = "Не забудьте проверить открытые тикеты"


def next_check_at(
    now: datetime,
    rng: random.Random | None = None,
    minimum: timedelta = MIN_INTERVAL,
    maximum: timedelta = MAX_INTERVAL,
) -> str:
    """Случайный момент в заданных пределах (по умолчанию от часа до трёх)."""
    rng = rng or random
    span = max((maximum - minimum).total_seconds(), 0)
    return (now + minimum + timedelta(seconds=rng.uniform(0, span))).isoformat()


class EngagementWatcher:
    """ponytail: раз в минуту перебирает открытые смены — их единицы."""

    def __init__(self, shifts, checks, push=None, rng: random.Random | None = None,
                 *, min_minutes: int | None = None, max_minutes: int | None = None) -> None:
        self._shifts = shifts
        self._checks = checks
        self._push = push
        self._rng = rng or random
        self._min = timedelta(minutes=min_minutes) if min_minutes else MIN_INTERVAL
        self._max = timedelta(minutes=max_minutes) if max_minutes else MAX_INTERVAL

    def run(self, now: datetime) -> int:
        asked = 0
        for shift in self._shifts.open_shifts():
            due = shift.get("next_check_at_utc")
            if due is None:
                # Смена открыта до появления механики (или только что) —
                # назначаем первую проверку и ничего не показываем сразу.
                self._shifts.set_next_check(shift["id"], next_check_at(now, self._rng, self._min, self._max))
                continue
            if due > now.isoformat():
                continue

            # Незакрытая проверка уже висит — новая обнулила бы её измерение.
            if self._checks.pending(shift["cm_id"]) is None:
                self._ask(shift, now)
                asked += 1
            self._shifts.set_next_check(shift["id"], next_check_at(now, self._rng, self._min, self._max))
        return asked

    def _ask(self, shift: dict, now: datetime) -> None:
        self._checks.create(shift["cm_id"], shift["id"], now.isoformat())
        logger.info("engagement check asked", extra={"_cm_id": shift["cm_id"]})
        if self._push is not None:
            self._push.send(PushMessage(
                cm_ids=[shift["cm_id"]],
                title="Проверка вовлечённости",
                body=PROMPT,
                tag=f"engagement-{shift['cm_id']}",
                url="/tickets",
            ))


def summarize(rows: list[dict], names: dict[int, str] | None = None, target_seconds: int | None = None) -> dict:
    """Свод по проверкам: как быстро менеджеры их закрывают.

    Неотвеченные считаем отдельно и в среднее не включаем: приписать им
    условное время значило бы придумать данные, а игнорировать молча — скрыть
    самое важное.
    """
    target = TARGET_RESPONSE_SECONDS if target_seconds is None else target_seconds
    by_cm: dict[int, dict] = {}
    for row in rows:
        cm = by_cm.setdefault(row["cm_id"], {
            "cm_id": row["cm_id"],
            "display_name": row.get("display_name") or (names or {}).get(row["cm_id"]),
            "username": row.get("username"),
            "checks": 0, "answered": 0, "ignored": 0, "over_target": 0,
            "_times": [],
        })
        cm["checks"] += 1
        seconds = row.get("response_seconds")
        if row.get("acked_at_utc") and seconds is not None:
            cm["answered"] += 1
            cm["_times"].append(seconds)
            if seconds > target:
                cm["over_target"] += 1
        else:
            cm["ignored"] += 1

    for cm in by_cm.values():
        times = cm.pop("_times")
        cm["avg_seconds"] = round(sum(times) / len(times)) if times else None
        cm["worst_seconds"] = max(times) if times else None

    everything = [r["response_seconds"] for r in rows
                  if r.get("acked_at_utc") and r.get("response_seconds") is not None]
    return {
        "by_cm": sorted(by_cm.values(), key=lambda c: (c["avg_seconds"] is None, c["avg_seconds"] or 0)),
        "totals": {
            "checks": len(rows),
            "answered": len(everything),
            "ignored": len(rows) - len(everything),
            "avg_seconds": round(sum(everything) / len(everything)) if everything else None,
            "over_target": sum(1 for t in everything if t > target),
            "target_seconds": target,
        },
    }
