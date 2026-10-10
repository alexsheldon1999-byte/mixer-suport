-- RAG quality checks: stable questions that must retrieve the expected source.
CREATE TABLE IF NOT EXISTS rag_eval_cases (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    question TEXT NOT NULL,
    expected_title TEXT NOT NULL,
    expected_safety TEXT NOT NULL DEFAULT 'auto',
    tournament TEXT NOT NULL DEFAULT 'all',
    source TEXT NOT NULL DEFAULT 'any',
    topic TEXT NOT NULL DEFAULT 'unknown',
    active INTEGER NOT NULL DEFAULT 1,
    note TEXT NOT NULL DEFAULT '',
    created_at_utc TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_rag_eval_cases_question_scope
    ON rag_eval_cases(question, tournament, source, topic);

CREATE INDEX IF NOT EXISTS idx_rag_eval_cases_active
    ON rag_eval_cases(active, tournament, source, topic);

CREATE TABLE IF NOT EXISTS rag_eval_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at_utc TEXT NOT NULL,
    mode TEXT NOT NULL,
    total INTEGER NOT NULL,
    passed INTEGER NOT NULL,
    failed INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS rag_eval_results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL REFERENCES rag_eval_runs(id) ON DELETE CASCADE,
    case_id INTEGER NOT NULL REFERENCES rag_eval_cases(id) ON DELETE CASCADE,
    passed INTEGER NOT NULL,
    expected_title TEXT NOT NULL,
    expected_safety TEXT NOT NULL,
    top_title TEXT,
    top_safety TEXT,
    retrieved_json TEXT NOT NULL,
    reason TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_rag_eval_results_run
    ON rag_eval_results(run_id, passed);
