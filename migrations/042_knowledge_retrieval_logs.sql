-- What the RAG layer found and what the model claimed to use. This is the audit
-- trail for debugging bad answers and measuring retrieval quality.
CREATE TABLE IF NOT EXISTS knowledge_retrieval_logs (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    at_utc              TEXT    NOT NULL,
    ticket_id           INTEGER REFERENCES tickets(id) ON DELETE SET NULL,
    message_id          INTEGER REFERENCES ticket_messages(id) ON DELETE SET NULL,
    query               TEXT    NOT NULL,
    mode                TEXT    NOT NULL,
    retrieved_json      TEXT    NOT NULL,
    prompt_chunk_ids_json TEXT  NOT NULL,
    returned_source_ids_json TEXT,
    action              TEXT,
    blocked_reason      TEXT
);

CREATE INDEX IF NOT EXISTS idx_knowledge_retrieval_logs_ticket
    ON knowledge_retrieval_logs(ticket_id, at_utc DESC);
