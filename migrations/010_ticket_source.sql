-- Where within a platform the ticket came from: bot_dm | channel_comment |
-- channel_direct | discord. Existing telegram tickets were bot DMs; discord
-- tickets are backfilled from their platform.
ALTER TABLE tickets ADD COLUMN source TEXT;
UPDATE tickets SET source = 'discord'  WHERE source IS NULL AND platform = 'discord';
UPDATE tickets SET source = 'bot_dm'   WHERE source IS NULL AND platform = 'telegram';
