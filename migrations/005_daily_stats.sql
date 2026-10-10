-- Long-lived daily aggregate of CM reaction time (survives ticket deletion).
-- One row per CM per local day; kept ~30 days for the monthly chart.

CREATE TABLE IF NOT EXISTS daily_reaction_stats (
    cm_id                 INTEGER NOT NULL,
    day                   TEXT    NOT NULL,   -- local date YYYY-MM-DD
    avg_reaction_seconds  INTEGER,
    count                 INTEGER NOT NULL DEFAULT 0,
    updated_at_utc        TEXT    NOT NULL,
    PRIMARY KEY (cm_id, day)
);

CREATE INDEX IF NOT EXISTS idx_daily_stats_day ON daily_reaction_stats(day);
