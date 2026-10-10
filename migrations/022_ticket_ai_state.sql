-- Как обстоят дела с ИИ по конкретному тикету.
--   ai_state: idle | handling | answered | escalated
--   escalated_at_utc: момент передачи человеку. Время реакции КМ считается
--   отсюда, а не от создания тикета (docs/AI.md §5).
ALTER TABLE tickets ADD COLUMN ai_state TEXT NOT NULL DEFAULT 'idle';
ALTER TABLE tickets ADD COLUMN ai_replied_at_utc TEXT;
ALTER TABLE tickets ADD COLUMN escalated_at_utc TEXT;

CREATE INDEX IF NOT EXISTS idx_tickets_ai_state ON tickets(ai_state);
