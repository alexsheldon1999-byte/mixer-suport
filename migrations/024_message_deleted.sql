-- Удаление своего ответа менеджером. Метка, а не удаление строки: переписка —
-- рабочий документ, и след «здесь было сообщение, его убрали» важнее чистоты.
-- Из чата пользователя сообщение при этом уходит по-настоящему.
ALTER TABLE ticket_messages ADD COLUMN deleted_at_utc TEXT;
ALTER TABLE ticket_messages ADD COLUMN deleted_by_cm_id INTEGER;
