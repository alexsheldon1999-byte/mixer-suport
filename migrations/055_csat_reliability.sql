-- Надёжность опросов оценки.
--
-- chat_id: message_id в Telegram уникален только внутри чата. Приглашение
-- оставить комментарий ищется по паре (чат, сообщение) — без чата ответ
-- одного игрока мог найти опрос другого с тем же номером сообщения.
--
-- delivery_attempt_id: поколение попытки отправки (fencing). Обработчик,
-- потерявший аренду, не может записать результат поверх восстановления.
--
-- reconcile_attempts: сколько раз сверяли с Discord опрос с неизвестным
-- исходом отправки.
--
-- ALTER идут первыми: при повторном запуске первый же из них падает на
-- «duplicate column», и остаток файла (уже применённый) не выполняется.
ALTER TABLE csat_surveys ADD COLUMN chat_id TEXT;
ALTER TABLE csat_surveys ADD COLUMN delivery_attempt_id TEXT;
ALTER TABLE csat_surveys ADD COLUMN reconcile_attempts INTEGER NOT NULL DEFAULT 0;

-- Уже существующие опросы Telegram: чат берётся из адреса разговора.
UPDATE csat_surveys
   SET chat_id = CAST(json_extract(conversation_ref, '$.chat_id') AS TEXT)
 WHERE chat_id IS NULL AND platform = 'telegram';

CREATE INDEX IF NOT EXISTS idx_csat_surveys_prompt
    ON csat_surveys(platform, tournament, chat_id, comment_prompt_message_id);
