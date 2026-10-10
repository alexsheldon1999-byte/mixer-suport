-- Инвайт одноразовый: сработал у одного игрока — и погас.
--
-- Гасим не удалением и не флагом is_active: тот включает и выключает человек
-- руками, и смешивать его с «код уже использован» нельзя — иначе непонятно,
-- почему код не работает и можно ли его вернуть.
ALTER TABLE invites ADD COLUMN redeemed_at_utc TEXT;
ALTER TABLE invites ADD COLUMN redeemed_by_registration_id INTEGER;
