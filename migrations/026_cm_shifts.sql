-- Смена менеджера: открывается и закрывается вручную.
--
-- Отчёт сохраняется прямо здесь, а не считается заново при просмотре: тикеты
-- вычищаются политикой хранения, а отчёт по смене должен остаться навсегда.
CREATE TABLE IF NOT EXISTS cm_shifts (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    cm_id          INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    opened_at_utc  TEXT    NOT NULL,
    closed_at_utc  TEXT,
    -- 1, если смену закрыла система на границе 08:00/20:00: человек ушёл,
    -- не нажав кнопку, и слот нельзя держать занятым до бесконечности.
    auto_closed    INTEGER NOT NULL DEFAULT 0,
    report_json    TEXT
);

-- Открытая смена у менеджера может быть только одна.
CREATE UNIQUE INDEX IF NOT EXISTS idx_cm_shifts_open
    ON cm_shifts (cm_id) WHERE closed_at_utc IS NULL;

CREATE INDEX IF NOT EXISTS idx_cm_shifts_cm ON cm_shifts (cm_id, opened_at_utc DESC);
