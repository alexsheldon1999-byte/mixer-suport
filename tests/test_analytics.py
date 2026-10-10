from datetime import datetime, timedelta, timezone

from app.services.analytics import build_series, range_bounds

TZ = 3  # UTC+3
NOW = datetime(2026, 7, 16, 12, 0, tzinfo=timezone.utc)  # 15:00 local


def _row(created: datetime, reacted: datetime) -> dict:
    return {"created_at_utc": created.isoformat(), "first_response_at_utc": reacted.isoformat()}


def test_day_range_starts_at_local_midnight():
    since, _until = range_bounds("day", NOW, TZ)
    # local midnight 2026-07-16 00:00+03:00 == 2026-07-15 21:00 UTC
    assert since == "2026-07-15T21:00:00+00:00"


def test_day_series_has_24_hourly_buckets():
    stats = build_series([], "day", NOW, TZ)
    assert len(stats["series"]) == 24
    assert stats["series"][0]["bucket"] == "00:00"
    assert stats["avg_reaction_seconds"] is None


def test_reaction_time_bucketed_by_local_hour():
    created = datetime(2026, 7, 16, 7, 0, tzinfo=timezone.utc)   # 10:00 local
    reacted = datetime(2026, 7, 16, 7, 1, tzinfo=timezone.utc)   # 10:01 local, +60s
    stats = build_series([_row(created, reacted)], "day", NOW, TZ)
    hour_10 = next(b for b in stats["series"] if b["bucket"] == "10:00")
    assert hour_10["avg_reaction_seconds"] == 60
    assert hour_10["count"] == 1
    assert stats["avg_reaction_seconds"] == 60
    assert stats["count"] == 1


def test_week_range_has_seven_daily_buckets():
    stats = build_series([], "week", NOW, TZ)
    assert len(stats["series"]) == 7
    assert stats["series"][-1]["bucket"] == "2026-07-16"
    assert stats["series"][0]["bucket"] == "2026-07-10"


def test_rows_outside_range_are_ignored():
    old = datetime(2026, 1, 1, 9, 0, tzinfo=timezone.utc)
    stats = build_series([_row(old, old + timedelta(seconds=30))], "day", NOW, TZ)
    assert stats["count"] == 0


def test_negative_reaction_is_skipped():
    reacted = datetime(2026, 7, 16, 8, 0, tzinfo=timezone.utc)
    created = reacted + timedelta(seconds=10)  # created after reacted (corrupt)
    stats = build_series([_row(created, reacted)], "day", NOW, TZ)
    assert stats["count"] == 0
