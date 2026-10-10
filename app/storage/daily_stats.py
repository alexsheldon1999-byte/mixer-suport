from __future__ import annotations

from app.storage.db import Database, utc_now_iso, scope_sql


class DailyStatsRepository:
    """Per-CM per-local-day reaction-time aggregate; outlives the raw tickets."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def upsert(
        self, cm_id: int, tournament: str, day: str, avg_reaction_seconds: int | None, count: int
    ) -> None:
        with self.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO daily_reaction_stats (cm_id, tournament, day, avg_reaction_seconds, count, updated_at_utc)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(cm_id, tournament, day) DO UPDATE SET
                    avg_reaction_seconds = excluded.avg_reaction_seconds,
                    count = excluded.count,
                    updated_at_utc = excluded.updated_at_utc
                """,
                (cm_id, tournament, day, avg_reaction_seconds, count, utc_now_iso()),
            )

    def series(self, cm_id: int, days: list[str], tournament: str | None = None) -> dict[str, dict]:
        """Per-day {avg, count}. tournament=None combines both tournaments per day
        (count-weighted average)."""
        if not days:
            return {}
        placeholders = ",".join("?" * len(days))
        where = ["cm_id = ?", f"day IN ({placeholders})"]
        params: list = [cm_id, *days]
        if tournament:
            clause, args = scope_sql("tournament", tournament)
            where.append(clause)
            params.extend(args)
        with self.db.connect() as conn:
            rows = conn.execute(
                f"SELECT day, avg_reaction_seconds, count FROM daily_reaction_stats "
                f"WHERE {' AND '.join(where)}",
                params,
            ).fetchall()
        # Combine per day (multiple tournament rows when tournament is None).
        agg: dict[str, dict] = {}
        for r in rows:
            d = agg.setdefault(r["day"], {"secs": 0.0, "count": 0})
            if r["avg_reaction_seconds"] is not None and r["count"]:
                d["secs"] += r["avg_reaction_seconds"] * r["count"]
                d["count"] += r["count"]
        return {
            day: {"avg": round(v["secs"] / v["count"]) if v["count"] else None, "count": v["count"]}
            for day, v in agg.items()
        }

    def purge_before(self, day_cutoff: str) -> int:
        with self.db.connect() as conn:
            cur = conn.execute("DELETE FROM daily_reaction_stats WHERE day < ?", (day_cutoff,))
            return cur.rowcount
