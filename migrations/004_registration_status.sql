-- Registration becomes a moderated request: pending → approved | rejected.

ALTER TABLE registered_users ADD COLUMN status TEXT NOT NULL DEFAULT 'pending';
ALTER TABLE registered_users ADD COLUMN decided_at_utc TEXT;
ALTER TABLE registered_users ADD COLUMN decided_by_cm_id INTEGER;

CREATE INDEX IF NOT EXISTS idx_registered_status ON registered_users(status);
