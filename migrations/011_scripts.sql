-- Canned messages ("scripts") the CM can insert into a ticket or copy.
-- content is Telegram-safe HTML (see app/services/richtext.py).
CREATE TABLE IF NOT EXISTS scripts (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    title           TEXT    NOT NULL,
    content         TEXT    NOT NULL,
    position        INTEGER NOT NULL DEFAULT 0,
    created_at_utc  TEXT    NOT NULL,
    updated_at_utc  TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_scripts_position ON scripts(position, id);
