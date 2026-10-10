-- Quality fields for the RAG audit trail. Existing rows stay readable; new
-- rows record enough decision metadata for evaluation and admin inspection.
ALTER TABLE knowledge_retrieval_logs ADD COLUMN tournament TEXT;
ALTER TABLE knowledge_retrieval_logs ADD COLUMN source TEXT;
ALTER TABLE knowledge_retrieval_logs ADD COLUMN ticket_topic TEXT;
ALTER TABLE knowledge_retrieval_logs ADD COLUMN draft_topic TEXT;
ALTER TABLE knowledge_retrieval_logs ADD COLUMN confidence REAL;
ALTER TABLE knowledge_retrieval_logs ADD COLUMN reason TEXT;
ALTER TABLE knowledge_retrieval_logs ADD COLUMN final_outcome TEXT;
ALTER TABLE knowledge_retrieval_logs ADD COLUMN retrieval_count INTEGER NOT NULL DEFAULT 0;
ALTER TABLE knowledge_retrieval_logs ADD COLUMN top_score REAL;
ALTER TABLE knowledge_retrieval_logs ADD COLUMN top_fts_score REAL;
ALTER TABLE knowledge_retrieval_logs ADD COLUMN top_vector_score REAL;
ALTER TABLE knowledge_retrieval_logs ADD COLUMN model TEXT;

CREATE INDEX IF NOT EXISTS idx_knowledge_retrieval_logs_quality
    ON knowledge_retrieval_logs(at_utc DESC, final_outcome, tournament, ticket_topic);
