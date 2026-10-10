-- Category chosen by the CM when closing a ticket (optional). Feeds the Google
-- Sheet and lets the team see what players write about (registration, payouts, …).
ALTER TABLE tickets ADD COLUMN category TEXT;
