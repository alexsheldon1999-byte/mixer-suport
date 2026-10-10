-- Рассылки: одно сообщение многим игрокам.
--
-- Храним и саму рассылку, и построчный результат по каждому получателю. Без
-- второго списка «отправлено 118 из 130» превращается в загадку: непонятно,
-- кому не дошло и стоит ли повторять.
CREATE TABLE IF NOT EXISTS broadcasts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    author_id INTEGER NOT NULL REFERENCES users(id),
    text TEXT NOT NULL,
    audience TEXT NOT NULL,
    tournament TEXT NOT NULL,
    -- draft → sending → done | failed. Статус нужен панели: рассылка идёт
    -- фоном, и страница должна показывать ход, а не молчать до конца.
    status TEXT NOT NULL DEFAULT 'draft',
    total INTEGER NOT NULL DEFAULT 0,
    sent INTEGER NOT NULL DEFAULT 0,
    failed INTEGER NOT NULL DEFAULT 0,
    created_at_utc TEXT NOT NULL,
    started_at_utc TEXT,
    finished_at_utc TEXT
);

CREATE TABLE IF NOT EXISTS broadcast_recipients (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    broadcast_id INTEGER NOT NULL REFERENCES broadcasts(id),
    platform TEXT NOT NULL,
    external_user_id TEXT NOT NULL,
    display_name TEXT,
    external_username TEXT,
    conversation_ref TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    error TEXT,
    external_message_id TEXT,
    sent_at_utc TEXT
);

CREATE INDEX IF NOT EXISTS idx_broadcast_recipients ON broadcast_recipients(broadcast_id, status);
