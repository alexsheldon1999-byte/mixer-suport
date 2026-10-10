-- The library holds two kinds of documents of the same shape:
--   script     — canned reply a CM sends to a user from the ticket dialog;
--   regulation — internal instruction, read-only reference for the team.
-- Existing rows are canned replies.
CREATE INDEX IF NOT EXISTS idx_scripts_kind_position ON scripts(position, id);

ALTER TABLE scripts ADD COLUMN kind TEXT NOT NULL DEFAULT 'script';
