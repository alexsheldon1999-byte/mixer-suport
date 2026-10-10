"""Агрегаты по журналу SLA: сводка, разбивки, графики.

Считаем в Python по уже отфильтрованным строкам, а не десятком SQL-запросов:
за квартал их несколько тысяч, один проход дешевле пяти обходов таблицы, а
код читается как описание отчёта.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

from app.services.analytics import _parse
from app.services.kpi import DEFAULT_RULES, VERDICTS
from app.services.sources import SOURCE_LABELS
from app.services.topics import TOPICS
from app.services.tournaments import TOURNAMENTS

PLATFORM_LABELS = {"telegram": "Telegram", "discord": "Discord"}
PRIORITY_LABELS = {1: "1 — критичный", 2: "2 — высокий", 3: "3 — обычный", 4: "4 — низкий"}
FLAG_LABELS = {1: "да", 0: "нет"}
WEEKDAYS = ("Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс")

# Границы гистограммы времени реакции. Пороги 3 и 6 минут стоят отдельными
# точками — по ним читается регламент, а не круглые числа.
HISTOGRAM_EDGES = (30, 60, 120, 180, 300, 360, 600, 1800)


def _labels_for(dimension: str) -> dict:
    return {
        "verdict": VERDICTS,
        "source": SOURCE_LABELS,
        "platform": PLATFORM_LABELS,
        "topic": {**TOPICS, "unknown": "Без темы"},
        "priority": PRIORITY_LABELS,
        "ai_handled": FLAG_LABELS,
        "tournament": TOURNAMENTS,
    }.get(dimension, {})


def _kpi(rows) -> float | None:
    """Доля SLA среди отвеченных. Без ответа в знаменатель не идут — так же,
    как в расчёте выплаты."""
    answered = [r for r in rows if r["verdict"] != "unanswered"]
    if not answered:
        return None
    return round(sum(1 for r in answered if r["verdict"] == "passed") / len(answered) * 100, 1)


def totals(rows: list[dict]) -> dict:
    reactions = [r["reaction_seconds"] for r in rows if r["reaction_seconds"] is not None]
    resolutions = [r["resolution_seconds"] for r in rows if r["resolution_seconds"] is not None]
    verdicts = Counter(r["verdict"] for r in rows)
    return {
        "tickets": len(rows),
        "answered": len(rows) - verdicts.get("unanswered", 0),
        "kpi_percent": _kpi(rows),
        "passed": verdicts.get("passed", 0),
        "borderline": sum(1 for r in rows if r["borderline"]),
        "unanswered": verdicts.get("unanswered", 0),
        "failed_first": verdicts.get("failed_first", 0) + verdicts.get("failed_both", 0),
        "failed_resolution": verdicts.get("failed_resolution", 0) + verdicts.get("failed_both", 0),
        "avg_reaction_seconds": round(sum(reactions) / len(reactions)) if reactions else None,
        # Медиана честнее среднего: один тикет, забытый на час, сдвигает среднее
        # по всей смене, а медиана показывает типичный случай.
        "median_reaction_seconds": _median(reactions),
        "avg_resolution_seconds": round(sum(resolutions) / len(resolutions)) if resolutions else None,
        "cms": len({r["cm_id"] for r in rows}),
    }


def _median(values: list[int]) -> int | None:
    if not values:
        return None
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return round((ordered[middle - 1] + ordered[middle]) / 2)


def breakdown(rows: list[dict], dimension: str, names: dict | None = None) -> list[dict]:
    """Разбивка по измерению: сколько обращений и какой KPI внутри каждого.

    KPI внутри среза важнее самого количества: «Discord — 40 обращений» ничего
    не говорит, «Discord — 40 обращений и KPI 71%» говорит всё.
    """
    labels = _labels_for(dimension)
    grouped: dict = defaultdict(list)
    for row in rows:
        grouped[row.get(dimension)].append(row)

    out = []
    for key, group in grouped.items():
        label = (names or {}).get(key) if dimension == "cm_id" else labels.get(key)
        out.append({
            "key": key,
            "label": label or (str(key) if key is not None else "—"),
            "count": len(group),
            "kpi_percent": _kpi(group),
        })
    return sorted(out, key=lambda item: -item["count"])


def histogram(rows: list[dict], threshold: int | None = None) -> list[dict]:
    """Распределение времени первой реакции. Среднее врёт, распределение нет.

    `threshold` — настроенный порог первой реакции: по нему подсвечиваются
    столбики, целиком лежащие за границей SLA.
    """
    threshold = DEFAULT_RULES.first_response_seconds if threshold is None else threshold
    edges = HISTOGRAM_EDGES
    buckets = [0] * (len(edges) + 1)
    for row in rows:
        seconds = row["reaction_seconds"]
        if seconds is None:
            continue
        for i, edge in enumerate(edges):
            if seconds <= edge:
                buckets[i] += 1
                break
        else:
            buckets[-1] += 1

    labels, previous = [], 0
    for edge in edges:
        labels.append(f"{_short(previous)}–{_short(edge)}")
        previous = edge
    labels.append(f"> {_short(edges[-1])}")
    return [
        {"label": label, "count": count, "over_sla": _edge_over_sla(i, threshold)}
        for i, (label, count) in enumerate(zip(labels, buckets))
    ]


def _edge_over_sla(index: int, threshold: int) -> bool:
    """Столбик целиком лежит за порогом первой реакции.

    Сравниваем по нижней границе столбика, а не ищем порог среди делений:
    настроенный порог может не совпадать ни с одним из них.
    """
    return index > 0 and HISTOGRAM_EDGES[index - 1] >= threshold


def _short(seconds: int) -> str:
    if seconds < 60:
        return f"{seconds}с"
    minutes = seconds // 60
    return f"{minutes}м"


def heatmap(rows: list[dict], tz_offset: int) -> list[dict]:
    """Нагрузка «час × день недели» в отчётном часовом поясе.

    Показывает не качество людей, а дыры в расписании: если провалы собраны в
    одном углу карты, вопрос к числу слотов, а не к менеджерам.
    """
    tz = timezone(timedelta(hours=tz_offset))
    cells: dict[tuple[int, int], list] = defaultdict(list)
    for row in rows:
        stamp = row.get("first_response_at_utc") or row.get("started_at_utc")
        if not stamp:
            continue
        local = _parse(stamp).astimezone(tz)
        cells[(local.weekday(), local.hour)].append(row)

    return [
        {
            "weekday": weekday,
            "weekday_label": WEEKDAYS[weekday],
            "hour": hour,
            "count": len(group),
            "kpi_percent": _kpi(group),
        }
        for (weekday, hour), group in sorted(cells.items())
    ]


def series(rows: list[dict], tz_offset: int) -> list[dict]:
    """Динамика KPI по дням — линия с порогами регламента."""
    tz = timezone(timedelta(hours=tz_offset))
    days: dict[str, list] = defaultdict(list)
    for row in rows:
        stamp = row.get("first_response_at_utc") or row.get("started_at_utc")
        if not stamp:
            continue
        days[_parse(stamp).astimezone(tz).strftime("%Y-%m-%d")].append(row)

    return [
        {"date": day, "count": len(group), "kpi_percent": _kpi(group)}
        for day, group in sorted(days.items())
    ]


def analyse(
    rows: list[dict], *, dimension: str, tz_offset: int, names: dict | None = None, rules=None
) -> dict:
    rules = rules or DEFAULT_RULES
    return {
        "totals": totals(rows),
        "by_verdict": breakdown(rows, "verdict"),
        "breakdown": breakdown(rows, dimension, names),
        "histogram": histogram(rows, rules.first_response_seconds),
        "heatmap": heatmap(rows, tz_offset),
        "series": series(rows, tz_offset),
        "sla": {
            "first_response_seconds": rules.first_response_seconds,
            "resolution_seconds": rules.resolution_seconds,
        },
    }


def previous_window(since: str, until: str) -> tuple[str, str]:
    """Такой же по длине отрезок непосредственно перед выбранным."""
    start, end = _parse(since), _parse(until)
    span = end - start
    return (start - span).isoformat(), start.isoformat()


def compare(current: dict, previous: dict) -> dict:
    """Изменение ключевых цифр к прошлому периоду — со знаком, а не в процентах
    от процента: «KPI +4,2 п.п.» читается однозначно."""
    out = {}
    for key in ("tickets", "kpi_percent", "avg_reaction_seconds",
                "median_reaction_seconds", "unanswered"):
        now, before = current.get(key), previous.get(key)
        out[key] = {
            "now": now,
            "before": before,
            "delta": round(now - before, 1) if now is not None and before is not None else None,
        }
    return out


def to_csv(rows: list[dict], names: dict) -> str:
    """Срез таблицей — для расчёта зарплаты и разбора споров вне панели."""
    import csv
    import io

    columns = [
        ("ticket_code", "Код"), ("display_name", "Пользователь"), ("cm_id", "Менеджер"),
        ("tournament", "Турнир"), ("source", "Источник"), ("topic", "Тема"),
        ("verdict", "Вердикт"), ("reaction_seconds", "Реакция, с"),
        ("resolution_seconds", "Решение, с"), ("borderline", "Впритык"),
        ("first_response_at_utc", "Первый ответ (UTC)"), ("shift_closed_at_utc", "Смена закрыта (UTC)"),
    ]
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";")
    writer.writerow([title for _, title in columns])
    labels = {
        "verdict": VERDICTS, "source": SOURCE_LABELS,
        "topic": {**TOPICS, "unknown": "Без темы"},
        "tournament": TOURNAMENTS,
    }
    for row in rows:
        line = []
        for key, _ in columns:
            value = row.get(key)
            if key == "cm_id":
                value = names.get(value, value)
            elif key in labels:
                value = labels[key].get(value, value)
            elif key == "borderline":
                value = "да" if value else ""
            line.append("" if value is None else value)
        writer.writerow(line)
    return buffer.getvalue()
