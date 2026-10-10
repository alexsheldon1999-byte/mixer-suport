-- Резервирование отправки ответа менеджера.
--
-- Ответ уходит в мессенджер долгим HTTP-запросом, а транзакцию SQLite на это
-- время держать нельзя. Поэтому перед отправкой ставится короткая запись
-- «по тикету идёт отправка», и закрытие тикета её видит: пока она активна,
-- закрыть нельзя, а поздно вернувшийся ответ не может открыть закрытый
-- тикет обратно — его итог применяется, только пока запись активна.
--
-- owner — процесс, начавший отправку: при старте web-процесса записи
-- прежних процессов помечаются interrupted (их потоки уже мертвы).
CREATE TABLE IF NOT EXISTS ticket_send_ops (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_id        INTEGER NOT NULL REFERENCES tickets(id) ON DELETE CASCADE,
    cm_id            INTEGER,
    owner            TEXT    NOT NULL,
    -- active | done | failed | expired | interrupted
    state            TEXT    NOT NULL DEFAULT 'active',
    started_at_utc   TEXT    NOT NULL,
    lease_until_utc  TEXT    NOT NULL,
    finished_at_utc  TEXT
);

CREATE INDEX IF NOT EXISTS idx_ticket_send_ops_active ON ticket_send_ops(ticket_id, state);
