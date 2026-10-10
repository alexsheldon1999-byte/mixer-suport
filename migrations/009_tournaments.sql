-- Tournament axis: a CM administers two tournaments (Mixer Cup / Super Mixer)
-- from one account. Every ticket, registration and stat row is tagged.
--
-- The first ALTER is the idempotency guard: on a re-run it raises
-- "duplicate column name" (caught by the migration runner), which short-circuits
-- the rest of this script — so the daily_reaction_stats rebuild below runs only
-- once. Existing single-tournament data defaults to 'super_mixer'.
ALTER TABLE tickets          ADD COLUMN tournament TEXT NOT NULL DEFAULT 'super_mixer';
ALTER TABLE registered_users ADD COLUMN tournament TEXT NOT NULL DEFAULT 'super_mixer';

CREATE INDEX IF NOT EXISTS idx_tickets_tournament_user
    ON tickets(tournament, platform, external_user_id, status);

-- daily_reaction_stats is a derived cache (rebuilt from live tickets by the
-- retention rollup), so it can be recreated with the tournament in its key.
DROP TABLE IF EXISTS daily_reaction_stats;
CREATE TABLE daily_reaction_stats (
    cm_id                 INTEGER NOT NULL,
    tournament            TEXT    NOT NULL DEFAULT 'super_mixer',
    day                   TEXT    NOT NULL,
    avg_reaction_seconds  INTEGER,
    count                 INTEGER NOT NULL DEFAULT 0,
    updated_at_utc        TEXT    NOT NULL,
    PRIMARY KEY (cm_id, tournament, day)
);
CREATE INDEX IF NOT EXISTS idx_daily_stats_day ON daily_reaction_stats(day);
