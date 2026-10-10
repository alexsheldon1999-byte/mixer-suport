"""Отчёт по смене менеджера — то, что он видит при нажатии «Закрыть смену».

Считается один раз, в момент закрытия, и складывается в саму смену. Пересчёт
задним числом невозможен принципиально: политика хранения вычищает тикеты, а
отчёт за прошлый месяц должен читаться и через год.
"""
from __future__ import annotations


from app.services.analytics import _parse, average_reaction
from app.services.kpi import evaluate
from app.services.sources import SOURCE_LABELS
from app.services.topics import TOPICS
from app.services.tournaments import TOURNAMENTS

PLATFORM_LABELS = {"telegram": "Telegram", "discord": "Discord"}

# Пороги времени реакции — те же, что рисует панель (frontend/src/lib/sla.ts).
# Держим их и здесь, потому что отчёт складывается в базу навсегда: пересчитать
# его по новым порогам всё равно будет нечем.
SLA_TARGET_SECONDS = 180
SLA_WARN_SECONDS = 300
REACTION_BUCKETS = (
    ("target", "В норме · до 3 мин"),
    ("warn", "Выше нормы · 3–5 мин"),
    ("over", "Критично · дольше 5 мин"),
)


def _bucket(seconds: float) -> str:
    if seconds <= SLA_TARGET_SECONDS:
        return "target"
    if seconds <= SLA_WARN_SECONDS:
        return "warn"
    return "over"


def _seconds(row: dict) -> float:
    # created_at_utc здесь — уже с поправкой на эскалацию: репозиторий отдаёт
    # момент передачи, если она была раньше ответа. Пока с игроком говорил ИИ,
    # время менеджеру не идёт.
    #
    # Разбор через общий _parse, а не fromisoformat: одна отметка без часового
    # пояса (старый импорт, ручная правка) роняла закрытие смены целиком, и
    # менеджер оставался без отчёта.
    return (_parse(row["first_response_at_utc"]) - _parse(row["created_at_utc"])).total_seconds()


def _counts(values, labels: dict[str, str], order: tuple[str, ...] | None = None) -> list[dict]:
    """Разбивка «ключ → сколько».

    По умолчанию сортируется по убыванию. `order` задаёт свой порядок — время
    реакции читается только от лучшего к худшему, а не по величине долей.

    Пустые категории не показываем: в отчёте важно, что было, а не полный
    перечень возможного."""
    tally: dict[str, int] = {}
    for value in values:
        tally[value] = tally.get(value, 0) + 1
    keys = [k for k in order if k in tally] if order else sorted(tally, key=lambda k: -tally[k])
    return [{"key": key, "label": labels.get(key, key), "count": tally[key]} for key in keys]


def build_report(tickets, cm_id: int, opened_at: str, closed_at: str, rules=None,
                 tournament: str | None = None) -> dict:
    """Собрать отчёт за отрезок [opened_at, closed_at) по конкретному менеджеру.

    `tournament` сужает отчёт до одного контура; None — оба сразу.
    """
    closed = tickets.closed_tickets(opened_at, closed_at, cm_id=cm_id, tournament=tournament)
    reactions = tickets.reaction_rows(opened_at, closed_at, cm_id=cm_id, tournament=tournament)
    seconds = [_seconds(row) for row in reactions]
    tails = tickets.list_tickets(scope="mine", cm_id=cm_id, tournament=tournament)
    # Отбор по контуру здесь, а не в запросе: строки и так несут турнир, а
    # запрос за журналом SLA длинный и общий с выплатами — трогать его ради
    # разбивки отчёта значит рисковать деньгами.
    sla = [row for row in tickets.sla_rows(opened_at, closed_at, cm_id)
           if tournament is None or row["tournament"] == tournament]

    opened_dt = _parse(opened_at)
    closed_dt = _parse(closed_at)

    return {
        "opened_at_utc": opened_at,
        "closed_at_utc": closed_at,
        "duration_seconds": round((closed_dt - opened_dt).total_seconds()),
        "claimed": tickets.claimed_count(opened_at, closed_at, cm_id, tournament),
        "answered": len(reactions),
        "closed": len(closed),
        # Худшее время реакции честнее среднего показывает провалы: одно
        # обращение, забытое на час, в среднем по смене почти не видно.
        "avg_reaction_seconds": average_reaction(reactions),
        "worst_reaction_seconds": round(max(seconds)) if seconds else None,
        # KPI ложится в тот же сохранённый отчёт: от него зависит выплата, а
        # пересчитывать его потом по вычищенным тикетам было бы нечем.
        "kpi": evaluate(sla, rules),
        # Разбивка ответов по времени реакции: среднее прячет провалы, а
        # доля «критично» видна сразу.
        "by_reaction": _counts(
            [_bucket(sec) for sec in seconds],
            dict(REACTION_BUCKETS),
            order=tuple(key for key, _ in REACTION_BUCKETS),
        ),
        "by_source": _counts([t.source or t.platform for t in closed], {**SOURCE_LABELS, **PLATFORM_LABELS}),
        "by_topic": _counts([t.topic or "unknown" for t in closed], {**TOPICS, "unknown": "Без темы"}),
        # Хвосты — то, что менеджер передаёт смещику. Со списком кодов, иначе
        # «осталось 4 обращения» никому ничего не говорит.
        "open_tails": [
            {
                "id": t.id,
                "ticket_code": t.ticket_code,
                "display_name": t.display_name or t.external_username,
                "status": t.status,
                "last_activity_at_utc": t.last_activity_at_utc,
            }
            for t in tails
        ],
    }


def build_full_report(tickets, cm_id: int, opened_at: str, closed_at: str, rules=None) -> dict:
    """Отчёт по обоим контурам плюс разбивка по каждому.

    Разбивка считается сразу, вместе с общим отчётом, и ложится в ту же запись
    смены. Позже её не собрать: политика хранения вычищает обращения, а отчёт
    за прошлый месяц читается и через год — фильтр по контуру должен работать
    и тогда.
    """
    report = build_report(tickets, cm_id, opened_at, closed_at, rules)
    report["by_tournament"] = {
        tournament: build_report(tickets, cm_id, opened_at, closed_at, rules, tournament)
        for tournament in TOURNAMENTS
    }
    return report
