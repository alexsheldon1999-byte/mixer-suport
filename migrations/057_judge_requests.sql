-- Вопросы КМ судьям, ответы, замечания и точный учёт ожидания судьи.
--
-- Ни одна таблица не ссылается на tickets внешним ключом: политика хранения
-- удаляет старые обращения, а история судейских решений и интервалов
-- ожидания (основа будущего KPI) обязана их пережить. Нужное для показа
-- лежит снимком (код тикета, турнир).
--
-- Только CREATE ... IF NOT EXISTS: миграции перезапускаются при каждом старте.

-- Вопрос судьям. Раунды: уточнение после ответа — новый вопрос со ссылкой на
-- предыдущий (parent_request_id), у каждого своё ожидание.
CREATE TABLE IF NOT EXISTS judge_requests (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_id             INTEGER NOT NULL,
    ticket_code           TEXT,
    tournament            TEXT    NOT NULL,
    cm_id                 INTEGER NOT NULL,
    original_shift_id     INTEGER,
    parent_request_id     INTEGER REFERENCES judge_requests(id),
    round                 INTEGER NOT NULL DEFAULT 1,
    question_text         TEXT    NOT NULL,
    -- open → answered | cancelled
    status                TEXT    NOT NULL DEFAULT 'open',
    created_at_utc        TEXT    NOT NULL,
    answered_at_utc       TEXT,
    cancelled_at_utc      TEXT,
    cancelled_by          INTEGER,
    cancellation_reason   TEXT,
    -- Повторный HTTP-запрос (двойной клик, ретрай сети) с тем же ключом
    -- возвращает уже созданный вопрос, а не второй.
    idempotency_key       TEXT    UNIQUE,
    overdue_notified_at_utc TEXT,
    updated_at_utc        TEXT    NOT NULL
);

-- Одновременно у тикета может быть только один ожидающий вопрос: два КМ или
-- два клика не заведут параллельных пауз. Последовательных — сколько угодно.
CREATE UNIQUE INDEX IF NOT EXISTS ux_judge_requests_open
    ON judge_requests(ticket_id) WHERE status = 'open';
CREATE INDEX IF NOT EXISTS idx_judge_requests_ticket ON judge_requests(ticket_id, id);
CREATE INDEX IF NOT EXISTS idx_judge_requests_status ON judge_requests(status, created_at_utc);

-- Ответ судьи. Один на вопрос: два судьи одновременно не дадут двух решений.
-- Ответ не редактируется — уточнение идёт новым раундом.
CREATE TABLE IF NOT EXISTS judge_answers (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    judge_request_id  INTEGER NOT NULL UNIQUE REFERENCES judge_requests(id),
    judge_id          INTEGER NOT NULL,
    answer_text       TEXT    NOT NULL,
    created_at_utc    TEXT    NOT NULL
);

-- Замечание к конкретному ответу. Из Telegram — по реплаю на сообщение бота
-- с ответом; повторно доставленный update не создаёт второе (уникальность
-- по чату и сообщению).
CREATE TABLE IF NOT EXISTS judge_remarks (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    judge_answer_id      INTEGER NOT NULL REFERENCES judge_answers(id),
    judge_request_id     INTEGER NOT NULL REFERENCES judge_requests(id),
    source               TEXT    NOT NULL,
    telegram_chat_id     TEXT,
    telegram_message_id  TEXT,
    telegram_user_id     TEXT,
    author_display_name  TEXT,
    remark_text          TEXT    NOT NULL,
    -- new → acknowledged
    status               TEXT    NOT NULL DEFAULT 'new',
    created_at_utc       TEXT    NOT NULL,
    acknowledged_at_utc  TEXT,
    acknowledged_by      INTEGER
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_judge_remarks_telegram
    ON judge_remarks(telegram_chat_id, telegram_message_id) WHERE source = 'telegram';
CREATE INDEX IF NOT EXISTS idx_judge_remarks_request ON judge_remarks(judge_request_id, id);

-- Точные интервалы времени по тикету. Сейчас один тип — judge_wait. Это
-- основа будущего KPI; сам KPI их пока не читает.
CREATE TABLE IF NOT EXISTS ticket_time_intervals (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_id           INTEGER NOT NULL,
    interval_type       TEXT    NOT NULL,
    source_type         TEXT    NOT NULL,
    source_id           INTEGER NOT NULL,
    started_at_utc      TEXT    NOT NULL,
    ended_at_utc        TEXT,
    created_by_user_id  INTEGER,
    ended_by_user_id    INTEGER,
    end_reason          TEXT,
    metadata            TEXT
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_ticket_intervals_source
    ON ticket_time_intervals(interval_type, source_type, source_id);
CREATE INDEX IF NOT EXISTS idx_ticket_intervals_ticket ON ticket_time_intervals(ticket_id, started_at_utc);

-- Сообщения бота в служебной группе. Ключ — (chat_id, message_id): номер
-- сообщения в Telegram уникален только внутри чата.
CREATE TABLE IF NOT EXISTS judge_telegram_messages (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id            TEXT    NOT NULL,
    message_id         TEXT    NOT NULL,
    message_thread_id  TEXT,
    tournament         TEXT    NOT NULL,
    judge_request_id   INTEGER NOT NULL,
    judge_answer_id    INTEGER,
    message_type       TEXT    NOT NULL,   -- question | judge_answer
    sent_at_utc        TEXT    NOT NULL,
    UNIQUE (chat_id, message_id)
);

CREATE INDEX IF NOT EXISTS idx_judge_tg_request ON judge_telegram_messages(judge_request_id, message_type);

-- Журнал событий судейского запроса. Только дописывается.
CREATE TABLE IF NOT EXISTS judge_events (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    judge_request_id  INTEGER NOT NULL,
    event             TEXT    NOT NULL,
    actor_user_id     INTEGER,
    details           TEXT,
    at_utc            TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_judge_events_request ON judge_events(judge_request_id, id);

-- Уведомления в панели: строка на получателя. Переживают офлайн —
-- непрочитанное ждёт, пока человек не откроет.
CREATE TABLE IF NOT EXISTS judge_notifications (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id           INTEGER NOT NULL,
    kind              TEXT    NOT NULL,   -- question | answer | remark | clarify | cancelled | overdue
    judge_request_id  INTEGER NOT NULL,
    judge_remark_id   INTEGER,
    ticket_id         INTEGER,
    created_at_utc    TEXT    NOT NULL,
    read_at_utc       TEXT
);

CREATE INDEX IF NOT EXISTS idx_judge_notifications_user ON judge_notifications(user_id, read_at_utc, id);

-- Очередь публикаций в служебную Telegram-группу (как outbox опросов CSAT).
-- UNIQUE(kind, judge_request_id): одно событие — одна публикация.
CREATE TABLE IF NOT EXISTS judge_outbox (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    kind                 TEXT    NOT NULL,   -- question | judge_answer
    judge_request_id     INTEGER NOT NULL,
    judge_answer_id      INTEGER,
    tournament           TEXT    NOT NULL,
    -- pending → sending → sent | unknown | failed
    state                TEXT    NOT NULL DEFAULT 'pending',
    attempts             INTEGER NOT NULL DEFAULT 0,
    attempt_id           TEXT,
    lease_until_utc      TEXT,
    next_attempt_at_utc  TEXT,
    chat_id              TEXT,
    message_id           TEXT,
    last_error           TEXT,
    created_at_utc       TEXT    NOT NULL,
    sent_at_utc          TEXT,
    UNIQUE (kind, judge_request_id)
);

CREATE INDEX IF NOT EXISTS idx_judge_outbox_state ON judge_outbox(state, next_attempt_at_utc);
