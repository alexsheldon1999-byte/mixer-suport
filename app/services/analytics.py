"""Pure, testable reaction-time analytics over ticket rows.

Reaction time = first_response_at - created_at, bucketed by when the CM reacted,
in a local timezone (report offset). day → hourly buckets; week/month → daily.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Iterable

Range = str  # "day" | "week" | "month"
_SPAN_DAYS = {"week": 7, "month": 30}


def _tz(offset_hours: int) -> timezone:
    return timezone(timedelta(hours=offset_hours))


def _parse(iso: str) -> datetime:
    dt = datetime.fromisoformat(iso)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def average_reaction(rows: Iterable[dict]) -> int | None:
    """Mean reaction seconds over rows with created_at_utc + first_response_at_utc."""
    secs = []
    for row in rows:
        delta = (_parse(row["first_response_at_utc"]) - _parse(row["created_at_utc"])).total_seconds()
        # Страховка от «ответ раньше старта». Раньше сюда попадали отметки
        # эскалации, вставшие после ответа менеджера, и отбрасывались самые
        # быстрые обращения; теперь старт чинится в запросе, и ветка молчит.
        if delta >= 0:
            secs.append(delta)
    return round(sum(secs) / len(secs)) if secs else None


def range_bounds(range_key: Range, now: datetime, tz_offset: int) -> tuple[str, str]:
    """UTC [since, until) ISO strings covering the local day/week/month window."""
    tz = _tz(tz_offset)
    local_now = now.astimezone(tz)
    midnight = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
    if range_key == "day":
        start_local = midnight
    else:
        start_local = midnight - timedelta(days=_SPAN_DAYS[range_key] - 1)
    since = start_local.astimezone(timezone.utc)
    until = now + timedelta(seconds=1)  # inclusive of the current instant
    return since.isoformat(), until.isoformat()


def _bucket_keys(range_key: Range, now: datetime, tz_offset: int) -> list[str]:
    if range_key == "day":
        return [f"{h:02d}:00" for h in range(24)]
    tz = _tz(tz_offset)
    today = now.astimezone(tz).date()
    span = _SPAN_DAYS[range_key]
    return [(today - timedelta(days=span - 1 - i)).isoformat() for i in range(span)]


def _key_for(dt_local: datetime, range_key: Range) -> str:
    return f"{dt_local.hour:02d}:00" if range_key == "day" else dt_local.date().isoformat()


def build_series(rows: Iterable[dict], range_key: Range, now: datetime, tz_offset: int) -> dict:
    """rows: dicts with created_at_utc + first_response_at_utc (ISO). Returns
    {series: [{bucket, avg_reaction_seconds, count}], avg_reaction_seconds, count}."""
    tz = _tz(tz_offset)
    since_iso, until_iso = range_bounds(range_key, now, tz_offset)
    since, until = _parse(since_iso), _parse(until_iso)
    buckets: dict[str, list[float]] = {key: [] for key in _bucket_keys(range_key, now, tz_offset)}
    all_secs: list[float] = []

    for row in rows:
        reacted = _parse(row["first_response_at_utc"])
        if not (since <= reacted < until):
            continue
        key = _key_for(reacted.astimezone(tz), range_key)
        if key not in buckets:
            continue
        secs = (reacted - _parse(row["created_at_utc"])).total_seconds()
        if secs < 0:
            continue
        buckets[key].append(secs)
        all_secs.append(secs)

    series = [
        {
            "bucket": key,
            "avg_reaction_seconds": round(sum(vals) / len(vals)) if vals else None,
            "count": len(vals),
        }
        for key, vals in buckets.items()
    ]
    avg = round(sum(all_secs) / len(all_secs)) if all_secs else None
    return {"series": series, "avg_reaction_seconds": avg, "count": len(all_secs)}
