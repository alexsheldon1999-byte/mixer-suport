-- Черновик может быть не сочинённым текстом, а выбранным готовым ответом.
-- Тогда пользователю уходит скрипт целиком — с исходными формулировками и
-- картинкой, — а не пересказ модели.
ALTER TABLE ai_suggestions ADD COLUMN script_id INTEGER REFERENCES scripts(id) ON DELETE SET NULL;
