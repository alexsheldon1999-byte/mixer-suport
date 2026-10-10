-- Fresh schema for the community-support platform (SQLite).
-- Times are ISO-8601 UTC TEXT; JSON columns are TEXT; booleans are INTEGER 0/1.

CREATE TABLE IF NOT EXISTS tickets (
    id                       INTEGER PRIMARY KEY AUTOINCREMENT,
    platform                 TEXT    NOT NULL,               -- 'telegram' | 'discord'
    external_user_id         TEXT    NOT NULL,
    external_username        TEXT,
    display_name             TEXT,
    conversation_ref         TEXT    NOT NULL,               -- JSON: where to send the reply
    first_text               TEXT,
    status                   TEXT    NOT NULL DEFAULT 'open',-- open | in_progress | answered | closed
    assigned_cm_id           INTEGER,
    claimed_at_utc           TEXT,
    created_at_utc           TEXT    NOT NULL,
    first_response_at_utc    TEXT,
    first_response_by_cm_id  INTEGER,
    closed_at_utc            TEXT,
    closed_by_cm_id          INTEGER,
    last_user_msg_at_utc     TEXT,
    last_activity_at_utc     TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_tickets_status    ON tickets(status);
CREATE INDEX IF NOT EXISTS idx_tickets_open_user ON tickets(platform, external_user_id, status);
CREATE INDEX IF NOT EXISTS idx_tickets_assigned  ON tickets(assigned_cm_id);
CREATE INDEX IF NOT EXISTS idx_tickets_activity  ON tickets(last_activity_at_utc);

CREATE TABLE IF NOT EXISTS ticket_messages (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_id            INTEGER NOT NULL REFERENCES tickets(id) ON DELETE CASCADE,
    direction            TEXT    NOT NULL,   -- 'in' | 'out'
    author_type          TEXT    NOT NULL,   -- 'user' | 'cm' | 'system'
    author_cm_id         INTEGER,
    text                 TEXT,
    attachments_json     TEXT,
    external_message_id  TEXT,
    dedup_key            TEXT,               -- set for inbound to make ingest idempotent
    created_at_utc       TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_ticket_messages_ticket ON ticket_messages(ticket_id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_ticket_messages_dedup
    ON ticket_messages(dedup_key) WHERE dedup_key IS NOT NULL;
