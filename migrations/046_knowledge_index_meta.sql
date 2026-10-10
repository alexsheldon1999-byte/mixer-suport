-- Формат поискового индекса версионируется: FTS теперь хранит нормализованный
-- (стеммированный) текст, и старые строки надо пересобрать один раз. Миграции
-- прогоняются при каждом старте, поэтому чистку делает код (KnowledgeRepository
-- .ensure_built), а здесь только место для отметки о версии.
CREATE TABLE IF NOT EXISTS knowledge_index_meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- Метрики качества ретривала: recall@k прячет промахи на первой позиции, а
-- именно её читает модель. Храним и top-1, и MRR, и ранг ожидаемого документа.
ALTER TABLE rag_eval_runs ADD COLUMN top1 INTEGER NOT NULL DEFAULT 0;
ALTER TABLE rag_eval_runs ADD COLUMN mrr REAL NOT NULL DEFAULT 0;
ALTER TABLE rag_eval_results ADD COLUMN rank INTEGER;

-- Негативный кейс: на такой вопрос регламент отвечать не должен, и правильный
-- результат — пустая выдача. Без них шум ретривала не измеряется вообще.
ALTER TABLE rag_eval_cases ADD COLUMN kind TEXT NOT NULL DEFAULT 'positive';
