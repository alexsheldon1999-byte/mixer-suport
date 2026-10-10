"""KPI менеджера и расчёт выплаты за смену — по регламенту (§8).

KPI — доля обращений, отработанных в рамках SLA. Обращение засчитывается,
когда выполнены оба условия:

  1. первая реакция не позже 3 минут (ответ по FAQ или подтверждение приёма);
  2. не позже 6-й минуты ушёл второй ответ — решение, окончательный ответ либо
     статус о ходе разбирательства.

Второе условие мы проверяем по факту второго сообщения менеджера (или по
закрытию обращения раньше этого срока). Отличить «решение» от «статуса»
машинно нельзя, да и не нужно: регламент требует, чтобы человек к 6-й минуте
что-то написал, — это и проверяется.

Отсчёт идёт от эскалации, если она была: пока с игроком говорил ИИ, менеджер
физически не мог ответить.
"""
from __future__ import annotations

from dataclasses import dataclass

from app.services.analytics import _parse

SLA_FIRST_RESPONSE_SECONDS = 180   # 3 минуты на первую реакцию
SLA_RESOLUTION_SECONDS = 360       # 6 минут на решение или статус

# Запас, при котором обращение считается пройденным «впритык». Смена, набитая
# такими, формально в норме, но держится на честном слове.
BORDERLINE_MARGIN_SECONDS = 30

@dataclass(frozen=True)
class SlaRules:
    """Пороги, по которым обращение считается отработанным, и шкала выплаты.

    Значения по умолчанию — из регламента. Супервайзер меняет их в панели:
    цифры в регламенте меняются чаще, чем код, и зашивать их сюда нельзя.
    """

    first_response_seconds: int = SLA_FIRST_RESPONSE_SECONDS
    resolution_seconds: int = SLA_RESOLUTION_SECONDS
    borderline_seconds: int = BORDERLINE_MARGIN_SECONDS
    payout_tiers: tuple[tuple[float, float], ...] = ()
    breach_percent: float = 0.0


VERDICTS = {
    "passed": "В рамках SLA",
    "failed_first": "Провал первой реакции",
    "failed_resolution": "Нет решения к 6-й минуте",
    "failed_both": "Провал по обоим срокам",
    "unanswered": "Без ответа",
}

# Пороги KPI и доля выплаты от смены (§8.3). Порядок — от лучшего к худшему,
# берётся первый подошедший.
PAYOUT_TIERS: tuple[tuple[float, float], ...] = ((92.0, 1.0), (88.0, 0.75), (80.0, 0.5))
SLA_BREACH_PERCENT = 80.0

# §8.5: смена с таким числом обращений считается высоконагруженной.
DEFAULT_HIGH_LOAD_TICKETS = 20
DEFAULT_HIGH_LOAD_BONUS_RUB = 1000

# §8.4: сколько смен подряд ниже порога — таков и уровень последствий.
WARNING_LEVELS = {1: "warning", 2: "final_warning", 3: "termination"}
WARNING_LABELS = {
    "warning": "Предупреждение",
    "final_warning": "Последнее предупреждение",
    "termination": "Прекращение сотрудничества",
}


def verdict_of(reaction: float | None, resolution: float | None,
               rules: "SlaRules | None" = None) -> dict:
    """Оценка по уже посчитанным секундам.

    Отдельно от `evaluate_ticket` намеренно: пороги SLA меняют **только** эту
    часть. Сами секунды — факт, который случился и переоценке не подлежит,
    поэтому пересчёт нормативов не должен трогать ни их, ни состав отчёта.
    """
    rules = rules or DEFAULT_RULES
    if reaction is None:
        # Взяли и не ответили. В KPI не идёт (знаменатель — те, на которые
        # ответили), но в журнале обязано быть видно.
        return {"first_response_ok": False, "resolution_ok": False,
                "passed": False, "verdict": "unanswered", "borderline": False}

    in_time = reaction <= rules.first_response_seconds
    resolved = resolution is not None and resolution <= rules.resolution_seconds
    passed = in_time and resolved
    if passed:
        verdict = "passed"
    elif not in_time and not resolved:
        verdict = "failed_both"
    elif not in_time:
        verdict = "failed_first"
    else:
        verdict = "failed_resolution"
    borderline = passed and (
        reaction > rules.first_response_seconds - rules.borderline_seconds
        or (resolution or 0) > rules.resolution_seconds - rules.borderline_seconds
    )
    return {"first_response_ok": in_time, "resolution_ok": resolved,
            "passed": passed, "verdict": verdict, "borderline": borderline}


def evaluate_ticket(row: dict, rules: "SlaRules | None" = None) -> dict:
    """Проверить одно обращение по обоим условиям SLA."""
    started = _parse(row["started_at"])
    if not row.get("first_response_at_utc"):
        return {
            "ticket_id": row["id"], "ticket_code": row.get("ticket_code"),
            "tournament": row.get("tournament"),
            "reaction_seconds": None, "resolution_seconds": None,
            **verdict_of(None, None, rules),
        }
    first = _parse(row["first_response_at_utc"])
    reaction = (first - started).total_seconds()

    # Второй ответ или закрытие — что случилось раньше.
    marks = [row.get("follow_up_at"), row.get("closed_at_utc")]
    times = [(_parse(m) - started).total_seconds() for m in marks if m]
    resolution = min(times) if times else None

    return {
        "ticket_id": row["id"],
        "ticket_code": row.get("ticket_code"),
        # Контур: коды, выданные до починки нумерации, повторяются в обоих
        # турнирах, и две строки отчёта иначе неотличимы друг от друга.
        "tournament": row.get("tournament"),
        "reaction_seconds": round(reaction),
        "resolution_seconds": round(resolution) if resolution is not None else None,
        **verdict_of(reaction, resolution, rules),
    }


def evaluate(rows: list[dict], rules: "SlaRules | None" = None) -> dict:
    """KPI по обращениям, на которые менеджер ответил первым за смену.

    Взятые, но оставшиеся без ответа, в знаменатель не идут: регламент считает
    долю обработанных, а не всех тронутых. В журнале они видны отдельно.
    """
    tickets = [evaluate_ticket(row, rules) for row in rows if row.get("first_response_at_utc")]
    total = len(tickets)
    passed = sum(1 for t in tickets if t["passed"])
    return {
        "total": total,
        "passed": passed,
        # Без обращений KPI не определён: ноль здесь означал бы провал смены,
        # хотя человек просто не получил ни одного вопроса.
        "percent": round(passed / total * 100, 1) if total else None,
        "failed_first_response": sum(1 for t in tickets if not t["first_response_ok"]),
        "failed_resolution": sum(1 for t in tickets if t["first_response_ok"] and not t["resolution_ok"]),
        # Список провалов — чтобы разбор смены не превращался в поиск вслепую.
        "failures": [t for t in tickets if not t["passed"]],
    }


def payout_share(percent: float | None, below_share: float, rules: "SlaRules | None" = None) -> float:
    """Доля выплаты от ставки смены по значению KPI."""
    rules = rules or DEFAULT_RULES
    if percent is None:
        return 1.0  # обращений не было — смена отработана, вычитать не за что
    for threshold, share in rules.payout_tiers:
        if percent >= threshold:
            return share
    return below_share


def payout(
    percent: float | None,
    claimed: int,
    *,
    rate_rub: float,
    below_share: float,
    high_load_tickets: int = DEFAULT_HIGH_LOAD_TICKETS,
    high_load_bonus_rub: float = DEFAULT_HIGH_LOAD_BONUS_RUB,
    rules: "SlaRules | None" = None,
) -> dict:
    """Оплата смены: доля по KPI плюс доплата за высокую нагрузку.

    Доплата за нагрузку начисляется независимо от KPI — регламент называет её
    обязательной, а последствия низкого KPI живут отдельно (§8.4).
    """
    rules = rules or DEFAULT_RULES
    share = payout_share(percent, below_share, rules)
    base = round(rate_rub * share, 2)
    high_load = claimed >= high_load_tickets > 0
    bonus = high_load_bonus_rub if high_load else 0
    return {
        "share": share,
        "base_rub": base,
        "high_load": high_load,
        "bonus_rub": bonus,
        "total_rub": round(base + bonus, 2),
        "sla_breach": percent is not None and percent < rules.breach_percent,
    }


def warning_level(consecutive_breaches: int) -> str | None:
    """Последствия по числу смен подряд с KPI ниже 80% (§8.4)."""
    if consecutive_breaches <= 0:
        return None
    return WARNING_LEVELS.get(min(consecutive_breaches, 3))


# Значения регламента как есть — ими пользуются код и тесты, пока супервайзер
# ничего не переопределил.
DEFAULT_RULES = SlaRules(
    payout_tiers=PAYOUT_TIERS,
    breach_percent=SLA_BREACH_PERCENT,
)
