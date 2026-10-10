-- Token log for every AI call. Cost is stored per row, computed from the prices
-- configured at the time of the call, so history survives a price change.
CREATE TABLE IF NOT EXISTS ai_usage (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    at_utc      TEXT    NOT NULL,
    purpose     TEXT    NOT NULL,          -- classify | draft | first_line
    model       TEXT    NOT NULL,
    tokens_in   INTEGER NOT NULL DEFAULT 0,
    tokens_out  INTEGER NOT NULL DEFAULT 0,
    cost_usd    REAL    NOT NULL DEFAULT 0,
    ticket_id   INTEGER REFERENCES tickets(id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_ai_usage_at ON ai_usage(at_utc);
