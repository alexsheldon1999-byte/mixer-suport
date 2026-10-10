-- Runtime settings the superuser changes from the panel (unlike .env, which
-- needs a restart). Values are JSON so a setting can grow without a migration.
CREATE TABLE IF NOT EXISTS app_settings (
    key             TEXT PRIMARY KEY,
    value           TEXT NOT NULL,
    updated_at_utc  TEXT NOT NULL,
    updated_by      INTEGER REFERENCES users(id) ON DELETE SET NULL
);
