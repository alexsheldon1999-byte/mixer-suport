-- Vector RAG metadata and embeddings. The vectors are optional: FTS retrieval
-- keeps working when no embedding provider is configured.
ALTER TABLE knowledge_chunks ADD COLUMN tournament TEXT NOT NULL DEFAULT 'all';
ALTER TABLE knowledge_chunks ADD COLUMN source TEXT NOT NULL DEFAULT 'any';
ALTER TABLE knowledge_chunks ADD COLUMN topic TEXT NOT NULL DEFAULT 'unknown';
ALTER TABLE knowledge_chunks ADD COLUMN safety TEXT NOT NULL DEFAULT 'auto';
ALTER TABLE knowledge_chunks ADD COLUMN content_hash TEXT NOT NULL DEFAULT '';

CREATE INDEX IF NOT EXISTS idx_knowledge_chunks_meta
    ON knowledge_chunks(tournament, source, topic, safety);

CREATE TABLE IF NOT EXISTS knowledge_embeddings (
    chunk_id     TEXT NOT NULL REFERENCES knowledge_chunks(chunk_id) ON DELETE CASCADE,
    provider     TEXT NOT NULL,
    model        TEXT NOT NULL,
    dimension    INTEGER NOT NULL,
    content_hash TEXT NOT NULL,
    embedding    TEXT NOT NULL, -- JSON list[float]; can move to sqlite-vec later
    created_at_utc TEXT NOT NULL,
    PRIMARY KEY (chunk_id, provider, model)
);

CREATE INDEX IF NOT EXISTS idx_knowledge_embeddings_hash
    ON knowledge_embeddings(provider, model, content_hash);
