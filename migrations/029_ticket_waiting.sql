-- Ожидание ответа: чей сейчас ход по обращению и не затянулся ли он.
--
-- waiting_for   — 'user' (ждём игрока) | 'cm' (ждём менеджера) | NULL (в норме);
--                 по нему панель рисует значок на карточке обращения.
-- waiting_since — с какого момента идёт это ожидание.
--
-- Метки alerted_* хранят время сообщения, о котором уже уведомили. Не флаг:
-- после нового сообщения время меняется, и следующее ожидание снова получит
-- своё уведомление, а повторов по одному и тому же не будет.
ALTER TABLE tickets ADD COLUMN waiting_for TEXT;
ALTER TABLE tickets ADD COLUMN waiting_since_utc TEXT;
ALTER TABLE tickets ADD COLUMN alerted_awaiting_user_for_utc TEXT;
ALTER TABLE tickets ADD COLUMN alerted_awaiting_cm_for_utc TEXT;

CREATE INDEX IF NOT EXISTS idx_tickets_waiting ON tickets (waiting_for) WHERE waiting_for IS NOT NULL;
