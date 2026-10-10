"""Проверить, что векторный поиск действительно заработает, до его включения.

Отвечает на три вопроса, каждый из которых иначе выясняется уже на проде:

1. Отвечает ли провайдер вообще и какой размерности вектор отдаёт.
2. **Понимает ли модель русский.** Главная проверка: близость должна отражать
   смысл, а не совпадение букв. Если «не пришла выплата» окажется ближе к
   «пауза в матче», чем к «деньги за турнир», — модель для нашего языка не
   годится, и включать её незачем.
3. Во сколько обойдётся построение индекса и месяц запросов.

Запуск:  python scripts/check_embeddings.py
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import get_settings
from app.services.ai.factory import build_embedding_provider
from app.storage.db import Database
from app.storage.knowledge import _cosine

# Пары «запрос → что ему близко / что далеко». Слова подобраны так, чтобы
# лексического пересечения не было вовсе: угадать можно только по смыслу.
PROBES = [
    ("не пришла выплата", "деньги за турнир не поступили", "пауза в матче и дисконнект"),
    ("что будет за читы", "запрещено использовать стороннее ПО", "как пополнить кошелёк"),
    ("как поменять ник", "изменение никнейма в аккаунте", "расписание регулярной части"),
    ("опоздал на игру", "неявка и санкции за задержку", "призовой фонд и бонусы"),
]


def main() -> None:
    settings = get_settings()
    provider = build_embedding_provider(settings)
    if provider is None:
        raise SystemExit(
            "Эмбеддинги не настроены.\n"
            "  AI_EMBEDDINGS_ENABLED=true\n"
            "  AI_EMBEDDING_BASE_URL=https://openrouter.ai/api/v1\n"
            "  AI_EMBEDDING_API_KEY=<ключ OpenRouter>\n"
            "  AI_EMBEDDING_MODEL=baai/bge-m3"
        )

    print(f"провайдер: {provider.provider} · модель: {provider.model}")
    print(f"база: {settings.ai_embedding_base_url or settings.ai_base_url}")
    if provider.query_prefix or provider.passage_prefix:
        print(f"префиксы: запрос={provider.query_prefix!r} документ={provider.passage_prefix!r}")

    started = time.monotonic()
    try:
        vectors = provider.embed(["проверка связи"])
    except Exception as exc:
        raise SystemExit(f"\nЗАПРОС НЕ ПРОШЁЛ: {type(exc).__name__}: {exc}")
    if not vectors:
        raise SystemExit("\nПровайдер вернул пустой ответ.")
    dim = len(vectors[0])
    print(f"размерность: {dim} · первый запрос: {time.monotonic() - started:.2f} с")

    # Обрезку вектора провайдер может молча не поддержать — тогда мы платим за
    # полную размерность, не подозревая об этом. Замер: косинус считается
    # перебором на Python, и 4096 измерений против 1024 — это вчетверо больше и
    # по времени поиска, и по объёму базы.
    if provider.dimensions and dim != provider.dimensions:
        print(f"  ВНИМАНИЕ: просили {provider.dimensions}, модель отдала {dim} — "
              "параметр dimensions не поддержан. Либо смиритесь с размерностью, "
              "либо возьмите модель, у которой она изначально меньше (baai/bge-m3 → 1024).")
    elif provider.dimensions:
        print(f"  обрезка до {provider.dimensions} работает")
    if dim > 1536:
        print(f"  {dim} измерений — много для нашего хранилища (JSON + перебор на Python): "
              "поиск примерно вчетверо дороже, чем на 1024.")
    print()

    print("--- понимает ли модель русский ---")
    failures = 0
    for question, close, far in PROBES:
        q, c, f = provider.embed([
            provider.query_prefix + question,
            provider.passage_prefix + close,
            provider.passage_prefix + far,
        ])
        near, away = _cosine(q, c), _cosine(q, f)
        ok = near > away
        failures += not ok
        print(f"  [{'OK ' if ok else 'МИМО'}] {question!r}")
        print(f"          по смыслу близко: {near:+.3f}  {close}")
        print(f"          должно быть дальше: {away:+.3f}  {far}")

    with Database(settings.sqlite_path).connect() as conn:
        chunks = conn.execute("SELECT COUNT(*) AS n, SUM(length(content)) AS c FROM knowledge_chunks").fetchone()
    tokens = int((chunks["c"] or 0) / 3)  # русский текст: примерно 3 символа на токен
    print(f"\nиндекс: {chunks['n']} чанков ≈ {tokens} токенов")
    print("стоимость: смотреть по прайсу модели; при $0.01/1M это "
          f"${tokens / 1_000_000 * 0.01:.5f} за полную сборку")

    if failures:
        print(f"\nПРОВЕРКА НЕ ПРОЙДЕНА: {failures} из {len(PROBES)} пар перепутаны.")
        print("Модель не различает смысл на русском — включать её не стоит.")
        raise SystemExit(1)
    print("\nВсё в порядке. Дальше: python scripts/embed_knowledge.py --rebuild")
    print("и затем python scripts/seed_rag_eval_cases.py --run — сравнить с fts-режимом.")


if __name__ == "__main__":
    main()
