-- Searchable RAG chunks built from the supervisor-managed knowledge library.
-- The source of truth stays in `scripts`; this table is a retrieval index with
-- stable chunk ids, ready for a later embeddings table.
CREATE TABLE IF NOT EXISTS knowledge_chunks (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    chunk_id       TEXT    NOT NULL UNIQUE,
    source_id      INTEGER NOT NULL REFERENCES scripts(id) ON DELETE CASCADE,
    source_kind    TEXT    NOT NULL, -- regulation | script
    chunk_index    INTEGER NOT NULL,
    title          TEXT    NOT NULL,
    content        TEXT    NOT NULL,
    position       INTEGER NOT NULL DEFAULT 0,
    updated_at_utc TEXT
);

CREATE INDEX IF NOT EXISTS idx_knowledge_chunks_source ON knowledge_chunks(source_id, chunk_index);

CREATE VIRTUAL TABLE IF NOT EXISTS knowledge_chunks_fts USING fts5(
    chunk_id UNINDEXED,
    title,
    content,
    source_kind UNINDEXED,
    tokenize = 'unicode61'
);
