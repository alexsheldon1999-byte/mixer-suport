-- What each CM has already seen in a ticket. Opening the conversation stores the
-- newest message id, so "unread" = inbound messages above that mark. Rows die
-- with their ticket or account through the cascades.
CREATE TABLE IF NOT EXISTS ticket_reads (
    cm_id                INTEGER NOT NULL REFERENCES users(id)   ON DELETE CASCADE,
    ticket_id            INTEGER NOT NULL REFERENCES tickets(id) ON DELETE CASCADE,
    last_read_message_id INTEGER NOT NULL DEFAULT 0,
    updated_at_utc       TEXT    NOT NULL,
    PRIMARY KEY (cm_id, ticket_id)
);
