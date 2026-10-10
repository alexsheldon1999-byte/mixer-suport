"""Свод по сменам: KPI, выплаты и последствия нарушений SLA (регламент §8).

Ставка смены, доплата за нагрузку и её порог задаются супервайзером в панели:
цифры в регламенте меняются чаще, чем код, и зашивать их сюда нельзя.
"""
from __future__ import annotations

from app.services.engagement import TARGET_RESPONSE_SECONDS as ENGAGEMENT_TARGET_SECONDS
from app.services.kpi import (
    BORDERLINE_MARGIN_SECONDS, DEFAULT_HIGH_LOAD_BONUS_RUB, DEFAULT_HIGH_LOAD_TICKETS,
    PAYOUT_TIERS, SLA_BREACH_PERCENT, SLA_FIRST_RESPONSE_SECONDS, SLA_RESOLUTION_SECONDS,
    SlaRules, WARNING_LABELS, payout, warning_level,
)

SETTING_RATE = "shift_rate_rub"
SETTING_BONUS = "high_load_bonus_rub"
SETTING_THRESHOLD = "high_load_tickets"
SETTING_BELOW_SHARE = "kpi_below_share"
# Пороги самого SLA: регламент их называет, но пересматривает чаще, чем код.
SETTING_FIRST_RESPONSE = "sla_first_response_seconds"
SETTING_RESOLUTION = "sla_resolution_seconds"
SETTING_BORDERLINE = "sla_borderline_seconds"
SETTING_BREACH = "kpi_breach_percent"
SETTING_TIERS = "kpi_payout_tiers"
# Эталон отклика на проверку вовлечённости — та же оценка работы человека.
SETTING_ENGAGEMENT = "engagement_target_seconds"

DEFAULTS = {
    # Ставка не угадывается: пока супервайзер её не задал, выплаты нулевые и
    # панель об этом прямо говорит.
    SETTING_RATE: 0,
    SETTING_BONUS: DEFAULT_HIGH_LOAD_BONUS_RUB,
    SETTING_THRESHOLD: DEFAULT_HIGH_LOAD_TICKETS,
    # Регламент не называет выплату при KPI ниже 80% — там речь о последствиях.
    # Поэтому доля настраиваемая, по умолчанию ноль.
    SETTING_BELOW_SHARE: 0.0,
    SETTING_FIRST_RESPONSE: SLA_FIRST_RESPONSE_SECONDS,
    SETTING_RESOLUTION: SLA_RESOLUTION_SECONDS,
    SETTING_BORDERLINE: BORDERLINE_MARGIN_SECONDS,
    SETTING_BREACH: SLA_BREACH_PERCENT,
    # Шкала выплаты: [порог KPI, доля ставки], от лучшего к худшему.
    SETTING_TIERS: [{"percent": percent, "share": share} for percent, share in PAYOUT_TIERS],
    SETTING_ENGAGEMENT: ENGAGEMENT_TARGET_SECONDS,
}


def read_settings(repo) -> dict:
    values = {key: repo.get(key, default) for key, default in DEFAULTS.items()}
    return {
        "rate_rub": float(values[SETTING_RATE] or 0),
        "bonus_rub": float(values[SETTING_BONUS] or 0),
        "high_load_tickets": int(values[SETTING_THRESHOLD] or 0),
        "below_share": float(values[SETTING_BELOW_SHARE] or 0),
        "first_response_seconds": int(values[SETTING_FIRST_RESPONSE] or SLA_FIRST_RESPONSE_SECONDS),
        "resolution_seconds": int(values[SETTING_RESOLUTION] or SLA_RESOLUTION_SECONDS),
        "borderline_seconds": int(values[SETTING_BORDERLINE] or 0),
        "breach_percent": float(values[SETTING_BREACH] or 0),
        "payout_tiers": _tiers(values[SETTING_TIERS]),
        "engagement_target_seconds": int(values[SETTING_ENGAGEMENT] or ENGAGEMENT_TARGET_SECONDS),
    }


def _tiers(raw) -> list[dict]:
    """Шкала выплаты из настроек, отсортированная от лучшего порога к худшему.

    Наружу всегда отдаём пары «порог — доля» полями, а не парой чисел: панель
    рисует по ним подписи и поля ввода, и безымянный массив уже приводил к
    `undefined%` на экране и отказу при сохранении.

    На входе принимаем оба вида: в базе могли остаться записи, сохранённые
    массивами.

    Порядок важен: доля берётся по первому подошедшему порогу, и перепутанная
    шкала молча платила бы половину там, где положено целое.
    """
    tiers = []
    try:
        for item in raw or []:
            if isinstance(item, dict):
                percent, share = item["percent"], item["share"]
            else:
                percent, share = item
            tiers.append({"percent": float(percent), "share": float(share)})
    except (KeyError, TypeError, ValueError):
        tiers = [{"percent": float(p), "share": float(s)} for p, s in PAYOUT_TIERS]
    return sorted(tiers, key=lambda tier: tier["percent"], reverse=True)


def rules_of(settings: dict) -> SlaRules:
    """Правила SLA из прочитанных настроек — то, чем считают KPI и выплату.

    Отсутствующие ключи падают на значения регламента: настройки приходят и от
    старых вызовов, где про пороги SLA ещё не знали.
    """
    tiers = _tiers(settings.get("payout_tiers")) or _tiers(PAYOUT_TIERS)
    return SlaRules(
        first_response_seconds=int(settings.get("first_response_seconds") or SLA_FIRST_RESPONSE_SECONDS),
        resolution_seconds=int(settings.get("resolution_seconds") or SLA_RESOLUTION_SECONDS),
        borderline_seconds=int(settings.get("borderline_seconds", BORDERLINE_MARGIN_SECONDS) or 0),
        payout_tiers=tuple((tier["percent"], tier["share"]) for tier in tiers),
        breach_percent=float(settings.get("breach_percent", SLA_BREACH_PERCENT) or 0),
    )


def shift_row(shift: dict, settings: dict) -> dict:
    """Одна закрытая смена: показатели отчёта плюс расчёт выплаты."""
    report = shift.get("report") or {}
    kpi = report.get("kpi") or {}
    percent = kpi.get("percent")
    claimed = report.get("claimed", 0)
    money = payout(
        percent, claimed,
        rate_rub=settings["rate_rub"],
        below_share=settings["below_share"],
        high_load_tickets=settings["high_load_tickets"],
        high_load_bonus_rub=settings["bonus_rub"],
        rules=rules_of(settings),
    )
    return {
        "id": shift["id"],
        "cm_id": shift["cm_id"],
        "display_name": shift.get("display_name"),
        "username": shift.get("username"),
        "opened_at_utc": shift["opened_at_utc"],
        "closed_at_utc": shift["closed_at_utc"],
        "auto_closed": shift["auto_closed"],
        "duration_seconds": report.get("duration_seconds"),
        "claimed": claimed,
        "answered": report.get("answered", 0),
        "closed": report.get("closed", 0),
        "avg_reaction_seconds": report.get("avg_reaction_seconds"),
        "worst_reaction_seconds": report.get("worst_reaction_seconds"),
        "kpi_percent": percent,
        "kpi_total": kpi.get("total", 0),
        "kpi_passed": kpi.get("passed", 0),
        "failed_first_response": kpi.get("failed_first_response", 0),
        "failed_resolution": kpi.get("failed_resolution", 0),
        "payout": money,
        # Смены, закрытые до появления KPI в отчёте, помечаем явно — иначе
        # пустой показатель читался бы как «ноль обращений».
        "kpi_available": bool(kpi),
    }


def summarize(shifts: list[dict], settings: dict) -> dict:
    """Свод по списку закрытых смен (уже отфильтрованному по периоду)."""
    rows = [shift_row(s, settings) for s in shifts]
    by_cm: dict[int, dict] = {}

    # Смены идут от новых к старым — для подсчёта серий нарушений нужен
    # хронологический порядок.
    for row in sorted(rows, key=lambda r: r["closed_at_utc"] or ""):
        cm = by_cm.setdefault(row["cm_id"], {
            "cm_id": row["cm_id"],
            "display_name": row["display_name"],
            "username": row["username"],
            "shifts": 0, "claimed": 0, "closed": 0,
            "kpi_total": 0, "kpi_passed": 0,
            "payout_rub": 0.0, "high_load_shifts": 0, "breaches": 0,
            "_streak": 0,
        })
        cm["shifts"] += 1
        cm["claimed"] += row["claimed"]
        cm["closed"] += row["closed"]
        cm["kpi_total"] += row["kpi_total"]
        cm["kpi_passed"] += row["kpi_passed"]
        cm["payout_rub"] = round(cm["payout_rub"] + row["payout"]["total_rub"], 2)
        cm["high_load_shifts"] += 1 if row["payout"]["high_load"] else 0
        if row["payout"]["sla_breach"]:
            cm["breaches"] += 1
            cm["_streak"] += 1
        elif row["kpi_percent"] is not None:
            # Смена без обращений серию не прерывает: человек не виноват, что
            # вопросов не было, но и «исправлением» это назвать нельзя.
            cm["_streak"] = 0

    for cm in by_cm.values():
        streak = cm.pop("_streak")
        cm["consecutive_breaches"] = streak
        cm["warning"] = warning_level(streak)
        cm["warning_label"] = WARNING_LABELS.get(cm["warning"] or "", None)
        cm["kpi_percent"] = (
            round(cm["kpi_passed"] / cm["kpi_total"] * 100, 1) if cm["kpi_total"] else None
        )

    kpi_total = sum(r["kpi_total"] for r in rows)
    kpi_passed = sum(r["kpi_passed"] for r in rows)
    return {
        "shifts": sorted(rows, key=lambda r: r["closed_at_utc"] or "", reverse=True),
        "by_cm": sorted(by_cm.values(), key=lambda c: -c["payout_rub"]),
        "totals": {
            "shifts": len(rows),
            "cms": len(by_cm),
            "claimed": sum(r["claimed"] for r in rows),
            "closed": sum(r["closed"] for r in rows),
            "kpi_total": kpi_total,
            "kpi_passed": kpi_passed,
            "kpi_percent": round(kpi_passed / kpi_total * 100, 1) if kpi_total else None,
            "payout_rub": round(sum(r["payout"]["total_rub"] for r in rows), 2),
            "high_load_shifts": sum(1 for r in rows if r["payout"]["high_load"]),
            "breach_shifts": sum(1 for r in rows if r["payout"]["sla_breach"]),
            "breach_percent": settings.get("breach_percent", SLA_BREACH_PERCENT),
        },
        "settings": settings,
    }
