-- Модерация комментариев: менеджер может убрать чужой комментарий под постом
-- и опубликовать вместо него исправленный текст.
--
-- Строка комментария не удаляется: в панели должно остаться видно, что здесь
-- было сообщение и кто его убрал, иначе разбор жалоб «а куда делось» упирается
-- в пустоту. У пользователей в Telegram сообщения при этом уже нет.
ALTER TABLE channel_comments ADD COLUMN deleted_at_utc TEXT;
ALTER TABLE channel_comments ADD COLUMN deleted_by_cm_id INTEGER;

-- Telegram не позволяет боту править чужие сообщения, поэтому «редактирование»
-- физически устроено как удаление плюс публикация исправленного текста от бота.
-- Здесь храним, что именно опубликовали взамен.
ALTER TABLE channel_comments ADD COLUMN replaced_text TEXT;
ALTER TABLE channel_comments ADD COLUMN replaced_at_utc TEXT;
ALTER TABLE channel_comments ADD COLUMN replaced_by_cm_id INTEGER;
ALTER TABLE channel_comments ADD COLUMN replacement_message_id TEXT;
