-- Журнал SLA: по строке на каждое обращение, оценённое при закрытии смены.
--
-- Зачем отдельная таблица, а не расчёт на лету по тикетам: тикеты вычищаются
-- политикой хранения через полгода, а KPI и выплаты живут вечно. Плюс любой
-- срез статистики становится обычным запросом, а не разбором JSON отчётов.
CREATE TABLE IF NOT EXISTS ticket_sla (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_id             INTEGER NOT NULL,
    shift_id              INTEGER NOT NULL REFERENCES cm_shifts(id) ON DELETE CASCADE,
    cm_id                 INTEGER NOT NULL,
    ticket_code           TEXT,
    display_name          TEXT,
    tournament            TEXT,
    source                TEXT,
    platform              TEXT,
    topic                 TEXT,
    priority              INTEGER,
    ai_handled            INTEGER NOT NULL DEFAULT 0,
    carried_over          INTEGER NOT NULL DEFAULT 0,
    started_at_utc        TEXT,
    first_response_at_utc TEXT,
    resolved_at_utc       TEXT,
    closed_at_utc         TEXT,
    reaction_seconds      INTEGER,
    resolution_seconds    INTEGER,
    -- passed | failed_first | failed_resolution | failed_both | unanswered
    verdict               TEXT NOT NULL,
    -- уложились, но впритык: сегодня 92%, завтра 78% без изменений в работе
    borderline            INTEGER NOT NULL DEFAULT 0,
    -- время закрытия смены: по нему статистика режется на периоды
    shift_closed_at_utc   TEXT NOT NULL
);

-- Пересчёт смены не должен плодить дубли.
CREATE UNIQUE INDEX IF NOT EXISTS idx_ticket_sla_unique ON ticket_sla (shift_id, ticket_id);
CREATE INDEX IF NOT EXISTS idx_ticket_sla_period ON ticket_sla (shift_closed_at_utc);
CREATE INDEX IF NOT EXISTS idx_ticket_sla_cm ON ticket_sla (cm_id, shift_closed_at_utc);
