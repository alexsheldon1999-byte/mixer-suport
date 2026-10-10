"""Сколько сообщений обработал ИИ — по тем же бакетам, что и график КМ:
день → по часам, неделя и месяц → по дням.
"""
from __future__ import annotations

from datetime import datetime

from app.services.analytics import _bucket_keys, _key_for, _parse, _tz, range_bounds


def build_usage_series(rows: list[dict], range_key: str, now: datetime, tz_offset: int) -> dict:
    """rows: записи ai_usage. Возвращает серию по бакетам плюс итоги за период."""
    tz = _tz(tz_offset)
    buckets: dict[str, int] = {key: 0 for key in _bucket_keys(range_key, now, tz_offset)}
    total = tokens_in = tokens_out = 0
    cost = 0.0

    for row in rows:
        key = _key_for(_parse(row["at_utc"]).astimezone(tz), range_key)
        if key not in buckets:
            continue
        buckets[key] += 1
        total += 1
        tokens_in += int(row["tokens_in"] or 0)
        tokens_out += int(row["tokens_out"] or 0)
        cost += float(row["cost_usd"] or 0)

    return {
        "series": [{"bucket": key, "count": count} for key, count in buckets.items()],
        "total": total,
        "tokens_in": tokens_in,
        "tokens_out": tokens_out,
        "cost_usd": round(cost, 6),
    }


def window(range_key: str, now: datetime, tz_offset: int) -> tuple[str, str]:
    return range_bounds(range_key, now, tz_offset)
