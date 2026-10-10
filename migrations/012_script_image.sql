-- A script may carry one image, placed at a position in the text (marked by
-- U+FFFC in content). Sent as text-before → photo → text-after, which looks
-- like an inline image in Telegram.
ALTER TABLE scripts ADD COLUMN image_media_id TEXT;
