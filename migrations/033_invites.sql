-- Инвайты: промокоды, по которым игрок регистрируется в турнире.
--
-- Раньше кодовое слово было одно на всех и лежало в настройках. Теперь их
-- много, каждый закреплён за менеджером — по коду видно, кто привёл игрока.
--
-- COLLATE NOCASE: человек напишет боту как ему удобно («LETO», «leto»), и это
-- обязан быть один и тот же промокод. По той же причине он и уникален без
-- учёта регистра.
CREATE TABLE IF NOT EXISTS invites (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL UNIQUE COLLATE NOCASE,
    manager_id INTEGER NOT NULL REFERENCES users(id),
    note TEXT,
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at_utc TEXT NOT NULL,
    created_by INTEGER REFERENCES users(id)
);

CREATE INDEX IF NOT EXISTS idx_invites_manager ON invites(manager_id);

-- По какому промокоду пришла заявка. Код храним ещё и строкой: инвайт могут
-- удалить, а знать, чем человек регистрировался, нужно и после этого.
ALTER TABLE registered_users ADD COLUMN invite_id INTEGER;
ALTER TABLE registered_users ADD COLUMN invite_code TEXT;
