-- Подписки на push. Одна строка = одно устройство менеджера: телефон, рабочий
-- компьютер, домашний ноутбук — уведомление уходит на все сразу.
CREATE TABLE IF NOT EXISTS push_subscriptions (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    cm_id          INTEGER NOT NULL,
    endpoint       TEXT NOT NULL UNIQUE,   -- адрес push-службы браузера, он же ключ устройства
    p256dh         TEXT NOT NULL,          -- открытый ключ устройства для шифрования
    auth           TEXT NOT NULL,          -- секрет устройства для шифрования
    created_at_utc TEXT NOT NULL,
    last_ok_at_utc TEXT
);

CREATE INDEX IF NOT EXISTS idx_push_cm ON push_subscriptions (cm_id);
