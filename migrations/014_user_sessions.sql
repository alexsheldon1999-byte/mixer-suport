-- Login device slots. Every issued session token gets a row here, so the panel
-- can count a CM's live logins, refuse one past the limit and revoke them all.
-- users.max_sessions = how many devices that account may be logged in from
-- (0 = unlimited; the superuser account is set to 0 below).

CREATE TABLE IF NOT EXISTS user_sessions (
    jti              TEXT    PRIMARY KEY,
    user_id          INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at_utc   TEXT    NOT NULL,
    last_seen_at_utc TEXT    NOT NULL,
    expires_at_utc   TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_user_sessions_user ON user_sessions(user_id, expires_at_utc);

-- ADD COLUMN raises on re-run and aborts the rest of the script, so these stay
-- last (see Database.initialize).
ALTER TABLE users ADD COLUMN max_sessions INTEGER NOT NULL DEFAULT 1;
ALTER TABLE users ADD COLUMN password_set_at_utc TEXT;
UPDATE users SET max_sessions = 0 WHERE role = 'superuser';
