-- Reaction a CM put on a channel comment (mirrored into Telegram via
-- setMessageReaction). NULL means no reaction; a bot may hold at most one.
ALTER TABLE channel_comments ADD COLUMN reaction TEXT;
ALTER TABLE channel_comments ADD COLUMN reacted_by_cm_id INTEGER;
