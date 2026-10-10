"""Перенести инструкции для бота из регламента в раздел «Инструкции ИИ».

Зачем. Документы вида «Что можно отвечать автоматически» — это правила
поведения бота, а не факты турнира. Лежа в поисковом индексе, они и занимали
место в выдаче, и действовали через раз: инструкция доходила до модели, только
если её случайно нашёл поиск. С `kind='policy'` они уходят в системный промпт
целиком и на каждый вызов (docs/AI.md §6.6).

Замер на живой базе, вопросы про личные данные игрока (режим автоответа):

    «когда придёт моя выплата»     3 фрагмента → 0
    «почему мою заявку отклонили»  4 фрагмента → 2
    «какой у меня баланс»          2 фрагмента → 1

Ноль — это правильный ответ: цитировать нечего, значит обращение уходит
человеку, а модель не вызывается вовсе.

По умолчанию только показывает, что изменится. Перенос — с `--apply`.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import get_settings
from app.services.ai.factory import build_embedding_provider
from app.storage.db import Database
from app.storage.knowledge import KnowledgeRepository
from app.storage.scripts import ScriptRepository

# Заголовки — как есть в базе. Список намеренно явный: угадывать «инструкция это
# или факт» по содержимому нельзя, решение за супервайзером.
POLICY_TITLES = (
    "Что можно отвечать автоматически",
    "Границы: чего делать нельзя",
    "Каналы поддержки и куда направлять игрока",
    "Устаревшая внутренняя инструкция (не для ответов игрокам)",
)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="store_true", help="Выполнить перенос (без флага — только показать).")
    args = parser.parse_args()

    settings = get_settings()
    db = Database(settings.sqlite_path)
    db.initialize()

    with db.connect() as conn:
        rows = conn.execute(
            "SELECT id, title, kind FROM scripts WHERE title IN ({})".format(
                ",".join("?" * len(POLICY_TITLES))
            ),
            POLICY_TITLES,
        ).fetchall()

    found = {row["title"]: dict(row) for row in rows}
    for title in POLICY_TITLES:
        row = found.get(title)
        if row is None:
            print(f"  — нет в базе: {title}")
        elif row["kind"] == "policy":
            print(f"  = уже инструкция: {title}")
        else:
            print(f"  → {row['kind']} -> policy: {title}")

    movable = [row for row in found.values() if row["kind"] != "policy"]
    if not movable:
        print("\nПереносить нечего.")
        return
    if not args.apply:
        print(f"\nЭто показ. Перенести {len(movable)} документ(а/ов): --apply")
        return

    with db.connect() as conn:
        conn.execute(
            "UPDATE scripts SET kind = 'policy' WHERE id IN ({})".format(
                ",".join("?" * len(movable))
            ),
            [row["id"] for row in movable],
        )
    # Индекс держит чанки перенесённых документов — пересобрать обязательно.
    chunks = KnowledgeRepository(db).rebuild_from_scripts(
        ScriptRepository(db), build_embedding_provider(settings)
    )
    print(f"\nПеренесено: {len(movable)}. Индекс пересобран: {chunks} чанков.")


if __name__ == "__main__":
    main()
