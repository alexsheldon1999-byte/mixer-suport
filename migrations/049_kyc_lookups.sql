-- Журнал обращений к данным верификации.
--
-- Единственное место в системе, где сотрудник видит паспорт живого человека.
-- Без записи «кто, когда и кого смотрел» такой доступ нечем ни объяснить, ни
-- разобрать по жалобе, поэтому журнал ведётся на каждое обращение, включая
-- неудачные: попытка найти человека — тоже обращение к его данным.
--
-- Внимание для ретеншна: эту таблицу чистить нельзя. Персональных данных в ней
-- нет (только идентификаторы), а смысл журнала — в том, что он длиннее срока
-- жизни всего остального.
CREATE TABLE IF NOT EXISTS kyc_lookups (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id      INTEGER NOT NULL,
    -- match — поиск по нику; identity — открытие карточки; document — просмотр скана
    action       TEXT    NOT NULL,
    nickname     TEXT,
    steam_id64   TEXT,
    applicant_id TEXT,
    image_id     TEXT,
    -- ok | not_found | error: видно, дошёл ли сотрудник до самих данных
    result       TEXT    NOT NULL,
    at_utc       TEXT    NOT NULL
);

-- «Что смотрел этот сотрудник за период» — основной вопрос к журналу.
CREATE INDEX IF NOT EXISTS idx_kyc_lookups_user ON kyc_lookups (user_id, at_utc);
-- И обратный: «кто смотрел этого человека».
CREATE INDEX IF NOT EXISTS idx_kyc_lookups_subject ON kyc_lookups (applicant_id, at_utc);
