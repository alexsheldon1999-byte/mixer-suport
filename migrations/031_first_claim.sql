-- Первичная реакция: кто и когда взял обращение в работу первым.
--
-- Отдельно от claimed_at_utc: тот перезаписывается при каждом взятии, а нам
-- нужен именно первый — обращение, подхваченное со следующей смены, не должно
-- переписывать заслугу того, кто отреагировал изначально.
ALTER TABLE tickets ADD COLUMN first_claim_at_utc TEXT;
ALTER TABLE tickets ADD COLUMN first_claim_by_cm_id INTEGER;

-- Задним числом: у обращений, которые никогда не переносились, первое взятие
-- совпадает с текущим. Перенесённые оставляем пустыми — там уже не разобрать,
-- кто был первым, и приписывать наугад нельзя.
UPDATE tickets
   SET first_claim_at_utc = claimed_at_utc,
       first_claim_by_cm_id = assigned_cm_id
 WHERE claimed_at_utc IS NOT NULL
   AND assigned_cm_id IS NOT NULL
   AND carried_over_at_utc IS NULL;

-- Журнал SLA по перенесённым обращениям больше не ведётся: подчищаем уже
-- накопленные строки, иначе в статистике останется чужое время ожидания.
DELETE FROM ticket_sla WHERE carried_over = 1;
