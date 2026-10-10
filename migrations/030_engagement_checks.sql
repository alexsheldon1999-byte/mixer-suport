-- Проверка вовлечённости: в случайный момент смены менеджеру показывается
-- напоминание, и засекается, как быстро он его закроет.
--
-- Момент выбирается на сервере, а не в браузере: таймер на странице сбрасывался
-- бы при каждой перезагрузке, а показатель, который легко обнулить обновлением
-- вкладки, ничего не измеряет.
CREATE TABLE IF NOT EXISTS engagement_checks (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    cm_id            INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    shift_id         INTEGER REFERENCES cm_shifts(id) ON DELETE CASCADE,
    asked_at_utc     TEXT    NOT NULL,
    acked_at_utc     TEXT,
    response_seconds INTEGER
);

CREATE INDEX IF NOT EXISTS idx_engagement_cm ON engagement_checks (cm_id, asked_at_utc DESC);
-- Незакрытая проверка у менеджера может быть только одна: копить их незачем,
-- а вторая обнулила бы измерение первой.
CREATE UNIQUE INDEX IF NOT EXISTS idx_engagement_open
    ON engagement_checks (cm_id) WHERE acked_at_utc IS NULL;

-- Когда показать следующее напоминание этой смене.
ALTER TABLE cm_shifts ADD COLUMN next_check_at_utc TEXT;
