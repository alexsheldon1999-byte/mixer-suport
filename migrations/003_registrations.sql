-- Users who passed the access-code gate and may open support tickets.

CREATE TABLE IF NOT EXISTS registered_users (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    platform           TEXT    NOT NULL,
    external_user_id   TEXT    NOT NULL,
    external_username  TEXT,
    display_name       TEXT,
    registered_at_utc  TEXT    NOT NULL,
    UNIQUE (platform, external_user_id)
);
