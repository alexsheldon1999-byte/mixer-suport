-- Оценки поддержки (CSAT) и персональный рейтинг КМ.
--
-- Три таблицы и ни одной ссылки на tickets: политика хранения удаляет старые
-- обращения, а оценка и рейтинг обязаны их пережить. Всё, что нужно для
-- отчёта, лежит снимком прямо в опросе.
--
-- Только CREATE ... IF NOT EXISTS: миграции перезапускаются при каждом старте.

-- Опрос — один на эпизод закрытия обращения. Жизненный цикл разложен на
-- независимые оси (доставка, голос, комментарий, тред Discord): оценка может
-- быть уже получена, а тред ещё не архивирован, и одним статусом это не
-- выразить без противоречивых переходов.
CREATE TABLE IF NOT EXISTS csat_surveys (
    id                     INTEGER PRIMARY KEY AUTOINCREMENT,
    -- Короткий непредсказуемый идентификатор для кнопок: он уходит в
    -- callback_data / custom_id и не позволяет угадать чужой опрос.
    token                  TEXT    NOT NULL UNIQUE,
    -- Эпизод закрытия: повторное закрытие не может завести вторую анкету.
    episode_key            TEXT    NOT NULL UNIQUE,
    ticket_id              INTEGER NOT NULL,
    ticket_code            TEXT,
    platform               TEXT    NOT NULL,
    tournament             TEXT    NOT NULL,
    source                 TEXT,
    external_user_id       TEXT    NOT NULL,
    cm_id                  INTEGER NOT NULL,
    shift_id               INTEGER,
    closed_at_utc          TEXT    NOT NULL,
    created_at_utc         TEXT    NOT NULL,
    -- Куда отправлять: адрес разговора (JSON) и, для Discord, сам тред —
    -- по нему узнаётся «обращение в этом треде уже закрыто».
    conversation_ref       TEXT    NOT NULL,
    thread_id              TEXT,

    -- Доставка: pending → sending → sent | unknown | failed; cancelled —
    -- функцию выключили до отправки.
    delivery_state         TEXT    NOT NULL DEFAULT 'pending',
    delivery_attempts      INTEGER NOT NULL DEFAULT 0,
    delivery_lease_until   TEXT,
    next_attempt_at_utc    TEXT,
    sent_at_utc            TEXT,
    message_id             TEXT,
    last_error             TEXT,

    -- Голос: awaiting → voted | expired | cancelled.
    vote_state             TEXT    NOT NULL DEFAULT 'awaiting',
    expires_at_utc         TEXT,

    -- Комментарий после 1–4: none | awaiting → received | skipped | expired.
    comment_state          TEXT    NOT NULL DEFAULT 'none',
    comment_due_at_utc     TEXT,
    comment_prompt_message_id TEXT,

    -- Тред Discord: none (не Discord) | open → archive_due → archived | gone | failed.
    thread_state           TEXT    NOT NULL DEFAULT 'none',
    archive_due_at_utc     TEXT,
    archive_attempts       INTEGER NOT NULL DEFAULT 0,
    archive_lease_until    TEXT,
    archived_at_utc        TEXT
);

CREATE INDEX IF NOT EXISTS idx_csat_surveys_delivery ON csat_surveys(delivery_state, next_attempt_at_utc);
CREATE INDEX IF NOT EXISTS idx_csat_surveys_vote     ON csat_surveys(vote_state, expires_at_utc);
CREATE INDEX IF NOT EXISTS idx_csat_surveys_comment  ON csat_surveys(comment_state, comment_due_at_utc);
CREATE INDEX IF NOT EXISTS idx_csat_surveys_thread   ON csat_surveys(thread_state, archive_due_at_utc);
CREATE INDEX IF NOT EXISTS idx_csat_surveys_thread_id ON csat_surveys(platform, tournament, thread_id);
CREATE INDEX IF NOT EXISTS idx_csat_surveys_ticket   ON csat_surveys(ticket_id);

-- Ответ. UNIQUE(survey_id): на опрос ровно одна оценка за всё время —
-- изменить её повторным нажатием нельзя, а исключение из рейтинга — флаг,
-- а не удаление. Оценка исходная, целая, 1–5.
CREATE TABLE IF NOT EXISTS csat_responses (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    survey_id          INTEGER NOT NULL UNIQUE REFERENCES csat_surveys(id),
    cm_id              INTEGER NOT NULL,
    score              INTEGER NOT NULL CHECK (score BETWEEN 1 AND 5),
    voter_external_id  TEXT    NOT NULL,
    received_at_utc    TEXT    NOT NULL,
    -- id нажатия (callback_query / interaction): повторная доставка того же
    -- события не создаёт второй записи.
    event_id           TEXT    UNIQUE,
    comment            TEXT,
    comment_at_utc     TEXT,
    is_valid           INTEGER NOT NULL DEFAULT 1,
    excluded_reason    TEXT,
    excluded_by        INTEGER,
    excluded_at_utc    TEXT
);

CREATE INDEX IF NOT EXISTS idx_csat_responses_cm ON csat_responses(cm_id, is_valid);
CREATE INDEX IF NOT EXISTS idx_csat_responses_received ON csat_responses(cm_id, received_at_utc);

-- Журнал событий: что происходило с опросом и кто вмешивался. Только
-- дописывается.
CREATE TABLE IF NOT EXISTS csat_events (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    survey_id       INTEGER NOT NULL,
    response_id     INTEGER,
    event           TEXT    NOT NULL,
    actor_user_id   INTEGER,
    details         TEXT,
    at_utc          TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_csat_events_survey ON csat_events(survey_id, id);
CREATE INDEX IF NOT EXISTS idx_csat_events_response ON csat_events(response_id, id);
