-- Пересдача смены: в 8:00 и 20:00 незакрытые тикеты возвращаются в общий пул.
-- Отметка, а не новый статус: статус участвует в фильтрах, счётчиках и выгрузке,
-- и добавление в него пятого значения задело бы всё это разом.
ALTER TABLE tickets ADD COLUMN carried_over_at_utc TEXT;

-- Пул отбирается по assigned_cm_id IS NULL — с отметкой ходит вместе с ним.
CREATE INDEX IF NOT EXISTS idx_tickets_carried_over
    ON tickets (carried_over_at_utc)
    WHERE carried_over_at_utc IS NOT NULL;
