-- Speed up the History tab: browsing/ordering closed tickets and filtering by
-- category. Content search still scans messages (acceptable for an admin tool;
-- upgrade path is an FTS5 virtual table if the archive grows large).
CREATE INDEX IF NOT EXISTS idx_tickets_closed   ON tickets(status, closed_at_utc);
CREATE INDEX IF NOT EXISTS idx_tickets_category ON tickets(category);
