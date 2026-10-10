-- Document-level RAG metadata. Chunks inherit these values during index rebuild.
ALTER TABLE scripts ADD COLUMN tournament TEXT NOT NULL DEFAULT 'all';
ALTER TABLE scripts ADD COLUMN source TEXT NOT NULL DEFAULT 'any';
ALTER TABLE scripts ADD COLUMN topic TEXT NOT NULL DEFAULT 'unknown';
ALTER TABLE scripts ADD COLUMN safety TEXT NOT NULL DEFAULT 'auto'; -- auto | draft | human_only
