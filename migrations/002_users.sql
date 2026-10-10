-- Panel accounts: superuser (control) and cm (community manager).

CREATE TABLE IF NOT EXISTS users (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    username       TEXT    NOT NULL UNIQUE,
    password_hash  TEXT    NOT NULL,
    role           TEXT    NOT NULL,          -- 'superuser' | 'cm'
    display_name   TEXT,
    is_active      INTEGER NOT NULL DEFAULT 1,
    created_at_utc TEXT    NOT NULL,
    created_by     INTEGER
);

CREATE INDEX IF NOT EXISTS idx_users_role ON users(role);
