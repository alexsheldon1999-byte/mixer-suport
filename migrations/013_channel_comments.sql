CREATE TABLE IF NOT EXISTS channel_comments (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    platform             TEXT    NOT NULL,
    external_user_id     TEXT    NOT NULL,
    external_username    TEXT,
    display_name         TEXT,
    conversation_ref     TEXT    NOT NULL,
    text                 TEXT,
    attachments_json     TEXT,
    external_message_id  TEXT,
    dedup_key            TEXT,
    sent_at_utc          TEXT,
    received_at_utc      TEXT    NOT NULL,
    tournament           TEXT    NOT NULL DEFAULT 'super_mixer',
    status               TEXT    NOT NULL DEFAULT 'pending',
    ticket_id            INTEGER REFERENCES tickets(id),
    accepted_by_cm_id    INTEGER,
    accepted_at_utc      TEXT
);

CREATE INDEX IF NOT EXISTS idx_channel_comments_status_tournament
    ON channel_comments(status, tournament, received_at_utc);

CREATE UNIQUE INDEX IF NOT EXISTS uq_channel_comments_dedup
    ON channel_comments(dedup_key) WHERE dedup_key IS NOT NULL;
