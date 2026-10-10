-- Черновик ответа, предложенный ИИ. `outcome` заполняется по клику КМ и служит
-- измеримой точностью модели: доля accepted без правок (docs/AI.md, фаза 2).
CREATE TABLE IF NOT EXISTS ai_suggestions (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_id        INTEGER NOT NULL REFERENCES tickets(id) ON DELETE CASCADE,
    message_id       INTEGER REFERENCES ticket_messages(id) ON DELETE SET NULL,
    action           TEXT    NOT NULL,          -- answer | escalate
    reply            TEXT,
    confidence       REAL    NOT NULL DEFAULT 0,
    reason           TEXT,
    model            TEXT    NOT NULL,
    created_at_utc   TEXT    NOT NULL,
    outcome          TEXT,                      -- accepted | edited | rejected
    decided_by_cm_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    decided_at_utc   TEXT
);

CREATE INDEX IF NOT EXISTS idx_ai_suggestions_ticket ON ai_suggestions(ticket_id, id DESC);
