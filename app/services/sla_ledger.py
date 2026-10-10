"""Запись журнала SLA по смене.

Строки собираются один раз — в момент закрытия смены, из тех же данных, по
которым посчитан KPI. Это гарантия, что таблица обращений и цифра, за которую
заплачены деньги, никогда не разойдутся.
"""
from __future__ import annotations

from app.services.kpi import evaluate_ticket


def build_rows(tickets, shift: dict, opened_at: str, closed_at: str, rules=None) -> list[dict]:
    """Журнальные строки по одной смене."""
    rows = []
    for raw in tickets.sla_rows(opened_at, closed_at, shift["cm_id"]):
        verdict = evaluate_ticket(raw, rules)
        rows.append({
            "ticket_id": raw["id"],
            "shift_id": shift["id"],
            "cm_id": shift["cm_id"],
            "ticket_code": raw.get("ticket_code"),
            "display_name": raw.get("display_name") or raw.get("external_username"),
            "tournament": raw.get("tournament"),
            "source": raw.get("source"),
            "platform": raw.get("platform"),
            "topic": raw.get("topic") or "unknown",
            "priority": raw.get("priority"),
            # Обращение вёл ИИ до передачи человеку — время до эскалации
            # менеджеру не засчитывается, и такие случаи полезно уметь отделять.
            "ai_handled": 1 if raw.get("ai_state") in ("handling", "answered", "escalated") else 0,
            "carried_over": 1 if raw.get("carried_over_at_utc") else 0,
            "started_at_utc": raw.get("started_at"),
            "first_response_at_utc": raw.get("first_response_at_utc"),
            "resolved_at_utc": raw.get("follow_up_at"),
            "closed_at_utc": raw.get("closed_at_utc"),
            "reaction_seconds": verdict["reaction_seconds"],
            "resolution_seconds": verdict["resolution_seconds"],
            "verdict": verdict["verdict"],
            "borderline": 1 if verdict["borderline"] else 0,
            "shift_closed_at_utc": closed_at,
        })
    return rows


def write_shift(ledger, tickets, shift: dict, opened_at: str, closed_at: str, rules=None) -> int:
    return ledger.replace_for_shift(
        shift["id"], build_rows(tickets, shift, opened_at, closed_at, rules)
    )


def refresh_open(ledger, tickets, shifts, now_iso: str, rules=None) -> int:
    """Досчитать журнал по ещё не закрытым сменам.

    Строки пишутся при закрытии смены, но смотрят статистику как раз во время
    смены — и до первого закрытия весь раздел выглядел пустым, будто ничего не
    считается. Поэтому идущие смены пересчитываются по состоянию «на сейчас».

    Пересчёт идемпотентен (`replace_for_shift` заменяет строки смены целиком),
    поэтому его можно делать на каждый показ.

    ponytail: пересчёт на каждый запрос статистики — по паре SQL-запросов на
    каждую открытую смену, а их единицы. Если смен станет много, переносить в
    фоновый цикл с шагом в минуту.
    """
    written = 0
    for shift in shifts.open_shifts():
        written += write_shift(ledger, tickets, shift, shift["opened_at_utc"], now_iso, rules)
    return written


def revaluate(ledger, rules=None) -> int:
    """Переоценить journal по новым порогам SLA, не трогая его состав.

    Смена норматива меняет **вердикт**, а не то, какие обращения были. Секунды
    в строке — уже случившийся факт, и пересчитывать их не из чего.

    Раньше на смену порога вызывалась `rebuild`, и она собирала журнал заново
    из сегодняшнего состояния тикетов. Обращения, успевшие с тех пор стать
    перенесёнными, из выборки выпадали — и молча исчезали из отчёта закрытой
    смены вместе со своими вердиктами. Один такой прогон стёр 25 обращений и
    сдвинул KPI, по которому платят деньги.
    """
    from app.services.kpi import verdict_of

    updates = []
    for row in ledger.scored_rows():
        scored = verdict_of(row["reaction_seconds"], row["resolution_seconds"], rules)
        if (scored["verdict"], int(scored["borderline"])) != (row["verdict"], row["borderline"]):
            updates.append((scored["verdict"], int(scored["borderline"]), row["id"]))
    return ledger.set_verdicts(updates)


def rebuild(ledger, tickets, shifts, rules=None) -> int:
    """Досчитать журнал по закрытым сменам, которых в нём ещё нет.

    Нужен при переходе: смены, закрытые до появления журнала, иначе выпали бы
    из статистики. Работает, пока живы сами тикеты (полгода по политике
    хранения) — по более старым сменам останется только отчёт.

    Смены, уже записанные в журнал, пропускаются. Пересобрать их «поверх»
    нельзя: выборка отбрасывает перенесённые обращения, а перенос мог случиться
    уже после закрытия смены — и запись, сделанная тогда честно, исчезла бы
    задним числом. Журнал только дополняется; переоценка порогов — `revaluate`.
    """
    known = ledger.shift_ids()
    written = 0
    for shift in shifts.history(limit=10_000):
        if not shift.get("closed_at_utc") or shift["id"] in known:
            continue
        written += write_shift(
            ledger, tickets, shift, shift["opened_at_utc"], shift["closed_at_utc"], rules
        )
    return written
