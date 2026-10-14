-- Нумерация судейских вопросов и полномочия на подтверждение замечаний.
--
-- question_no      — сквозной номер самостоятельного вопроса внутри тикета
--                    (вопрос №1, №2 …); у уточнения — номер его вопроса;
-- clarification_no — 0 у самого вопроса, 1, 2 … у уточнений к нему.
-- Раньше у каждого самостоятельного вопроса был round = 1, и в тикете
-- появлялось несколько «вопросов №1».
--
-- delegate_* у замечания — явное назначение замещающего судьи супервайзером;
-- acknowledged_as — кем подтвердили: автор ответа, назначенный замещающий
-- или замещающий при отключённом авторе.
--
-- ALTER идут первыми: при повторном запуске первый же падает на «duplicate
-- column», и заполнение ниже (уже выполненное) не повторяется.
ALTER TABLE judge_requests ADD COLUMN question_no INTEGER;
ALTER TABLE judge_requests ADD COLUMN clarification_no INTEGER NOT NULL DEFAULT 0;
ALTER TABLE judge_remarks ADD COLUMN delegate_judge_id INTEGER;
ALTER TABLE judge_remarks ADD COLUMN delegated_by INTEGER;
ALTER TABLE judge_remarks ADD COLUMN delegation_reason TEXT;
ALTER TABLE judge_remarks ADD COLUMN acknowledged_as TEXT;

-- Уже существующие вопросы: самостоятельные нумеруются по порядку создания
-- внутри тикета, уточнения получают номер своего корневого вопроса. Тексты,
-- ответы, отметки времени и интервалы не трогаются.
UPDATE judge_requests
   SET question_no = (
       SELECT COUNT(*) FROM judge_requests r2
        WHERE r2.ticket_id = judge_requests.ticket_id
          AND r2.parent_request_id IS NULL
          AND (r2.created_at_utc < judge_requests.created_at_utc
               OR (r2.created_at_utc = judge_requests.created_at_utc AND r2.id <= judge_requests.id))
   )
 WHERE parent_request_id IS NULL;

WITH RECURSIVE chain(id, root_id, depth) AS (
    SELECT id, id, 0 FROM judge_requests WHERE parent_request_id IS NULL
    UNION ALL
    SELECT r.id, chain.root_id, chain.depth + 1
      FROM judge_requests r JOIN chain ON r.parent_request_id = chain.id
)
UPDATE judge_requests
   SET question_no = (SELECT root.question_no FROM chain JOIN judge_requests root ON root.id = chain.root_id
                       WHERE chain.id = judge_requests.id),
       clarification_no = (SELECT depth FROM chain WHERE chain.id = judge_requests.id)
 WHERE parent_request_id IS NOT NULL;

-- Номер присваивается в транзакции создания; индекс — страховка от гонки.
CREATE UNIQUE INDEX IF NOT EXISTS ux_judge_requests_number
    ON judge_requests(ticket_id, question_no, clarification_no);
