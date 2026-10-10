"""Разбор обращения: что ИИ увидит и почему ответит именно так.

Показывает весь путь одним прогоном — какой запрос ушёл в поиск, что нашлось и
с какими оценками, что попало бы в промпт и какие правила сработали. Нужен для
разбора живых кейсов: иначе то же самое собирается из четырёх команд вручную.

    python scripts/debug_answer.py "MIXER24" --tournament mixer_cup --source bot_dm
    python scripts/debug_answer.py "как принять участие" --matrix

`--matrix` прогоняет вопрос по всем контурам и каналам сразу — именно так
находятся ошибки разметки, когда документ верный, но невидим из нужного канала.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import get_settings
from app.services.ai.factory import build_embedding_provider
from app.services.ai.retrieval import retrieval_query, retrieve_knowledge
from app.services.ai.rules import must_escalate, wants_human
from app.services.ai.worker import AUTO_SAFETY
from app.storage.db import Database
from app.storage.knowledge import KnowledgeRepository
from app.storage.scripts import ScriptRepository

TOURNAMENTS = ("mixer_cup", "super_mixer")
SOURCES = ("bot_dm", "channel_direct", "channel_comment", "discord")


def probe(knowledge, scripts, provider, text, tournament, source, topic, mode):
    query = retrieval_query([("user", text)], text)
    ctx = retrieve_knowledge(
        knowledge, scripts, query, embedding_provider=provider,
        tournament=tournament, source=source, topic=None if topic == "unknown" else topic,
        safety=AUTO_SAFETY if mode == "auto" else None,
    )
    return query, ctx


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("text", help="Текст обращения игрока.")
    parser.add_argument("--tournament", choices=TOURNAMENTS, default="mixer_cup")
    parser.add_argument("--source", choices=SOURCES, default="bot_dm")
    parser.add_argument("--topic", default="unknown")
    parser.add_argument("--mode", choices=("auto", "draft"), default="auto",
                        help="auto — модель видит только safety=auto; draft — всё.")
    parser.add_argument("--matrix", action="store_true", help="Прогнать по всем контурам и каналам.")
    args = parser.parse_args()

    settings = get_settings()
    db = Database(settings.sqlite_path)
    db.initialize()
    knowledge, scripts = KnowledgeRepository(db), ScriptRepository(db)
    provider = build_embedding_provider(settings)

    print(f"обращение: {args.text!r}")
    print(f"режим: {args.mode} · поиск: {'hybrid' if provider else 'fts (без векторов)'}")

    query, _ = probe(knowledge, scripts, provider, args.text, args.tournament, args.source, args.topic, args.mode)
    if query != args.text:
        print(f"запрос в поиск: {query!r}  ← переписан")
    else:
        print(f"запрос в поиск: {query!r}")

    # Правила кода сильнее модели: если они срабатывают, ответа не будет вообще.
    blocked = must_escalate(
        text=args.text, has_attachments=False, topic=args.topic or "unknown",
        auto_topics=["finance", "authorization", "gameplay", "other"],
        ai_replies=0, confidence=1.0, min_confidence=settings.ai_min_confidence,
    )
    print(f"жёсткие правила: {blocked or 'не срабатывают'}"
          + ("  (просит оператора)" if wants_human(args.text) else ""))

    if args.matrix:
        print("\n--- что находится в каждом контуре и канале ---")
        print(f"{'контур':<12} {'канал':<16} {'найдено':>8}  первый документ")
        for tournament in TOURNAMENTS:
            for source in SOURCES:
                _, ctx = probe(knowledge, scripts, provider, args.text, tournament, source, args.topic, args.mode)
                first = ctx.chunks[0]["title"][:44] if ctx.chunks else "— ПУСТО —"
                print(f"{tournament:<12} {source:<16} {len(ctx.chunks):>8}  {first}")
        return

    _, ctx = probe(knowledge, scripts, provider, args.text, args.tournament, args.source, args.topic, args.mode)
    print(f"\n--- выдача [{args.tournament}/{args.source}] ---")
    if not ctx.chunks:
        print("  — ПУСТО —")
        print("  В режиме auto модель не вызывается вовсе: цитировать нечего, обращение уходит человеку.")
        return
    for number, chunk in enumerate(ctx.chunks, start=1):
        kind = "регламент" if chunk["source_kind"] == "regulation" else "готовый ответ"
        print(f"  [{number}] {chunk['score']:.4f} vec={chunk.get('vector_score', 0):.3f} "
              f"({kind}, {chunk['safety']}) {chunk['title'][:50]}")
    print(f"\nв промпт уйдёт {len(ctx.text)} символов; модель обязана сослаться на номера фрагментов.")


if __name__ == "__main__":
    main()
