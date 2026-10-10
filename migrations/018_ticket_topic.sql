-- Topic of the request, determined by AI on arrival, and the priority derived
-- from it. See docs/AI.md §3–4.
--   topic:    finance | authorization | gameplay | other | unknown
--   priority: 1 (critical) … 4 (low); 4 also means "classifier unavailable"
--
-- Unlike other ADD COLUMN migrations the columns come first here: the index
-- below references `priority` and cannot be created before it exists. On a
-- re-run the ALTER aborts the script, by which point the index already exists.
ALTER TABLE tickets ADD COLUMN topic TEXT NOT NULL DEFAULT 'unknown';
ALTER TABLE tickets ADD COLUMN priority INTEGER NOT NULL DEFAULT 4;

CREATE INDEX IF NOT EXISTS idx_tickets_priority ON tickets(priority, last_activity_at_utc DESC);
