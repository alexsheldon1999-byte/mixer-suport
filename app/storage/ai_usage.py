from __future__ import annotations

from typing import Any

from app.storage.db import Database, utc_now_iso


class AiUsageRepository:
    """Token log for every AI call — the actual bill, not an estimate.

    Cost is computed at insert time from the configured per-model prices, so a
    later price change does not rewrite history.
    """

    def __init__(self, db: Database, model: str, price_in: float, price_out: float) -> None:
        self.db = db
        self.model = model
        self._price_in = price_in    # $ per 1M input tokens
        self._price_out = price_out  # $ per 1M output tokens

    def record(self, purpose: str, tokens_in: int, tokens_out: int, ticket_id: int | None = None) -> None:
        cost = (tokens_in * self._price_in + tokens_out * self._price_out) / 1_000_000
        with self.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO ai_usage (at_utc, purpose, model, tokens_in, tokens_out, cost_usd, ticket_id)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (utc_now_iso(), purpose, self.model, tokens_in, tokens_out, cost, ticket_id),
            )

    def rows_between(self, since_iso: str, until_iso: str) -> list[dict[str, Any]]:
        """Calls in a window — the panel buckets them into the chart."""
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT at_utc, purpose, tokens_in, tokens_out, cost_usd FROM ai_usage "
                "WHERE at_utc >= ? AND at_utc < ? ORDER BY at_utc",
                (since_iso, until_iso),
            ).fetchall()
            return [dict(row) for row in rows]

    def totals(self, since_iso: str) -> dict[str, Any]:
        with self.db.connect() as conn:
            row = conn.execute(
                """
                SELECT COUNT(*) AS calls, COALESCE(SUM(tokens_in), 0) AS tokens_in,
                       COALESCE(SUM(tokens_out), 0) AS tokens_out,
                       COALESCE(SUM(cost_usd), 0) AS cost_usd
                FROM ai_usage WHERE at_utc >= ?
                """,
                (since_iso,),
            ).fetchone()
            return dict(row)
