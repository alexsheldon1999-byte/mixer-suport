"""Сколько времени модель тратит на черновик и куда это время уходит.

Разбор живого случая: черновики появлялись через две-три минуты. Оказалось, что
модель ответа — рассуждающая, и на каждый вызов тратила сотни токенов «на
подумать». При таймауте в 60 секунд вызов не укладывался, шёл повтор, и время
складывалось.

Скрипт делает один вызов на промпте реального размера и показывает разбивку
токенов: сколько ушло на рассуждение, а сколько на сам ответ. Сравнить режимы:

    python scripts/check_answer_speed.py            # как настроено в .env
    python scripts/check_answer_speed.py --compare  # с рассуждением и без
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import get_settings
from app.services.ai.prompts import answer_system_prompt, answer_user_prompt
from app.services.ai.provider import OpenAiCompatibleProvider
from app.services.ai.retrieval import retrieve_knowledge
from app.storage.db import Database
from app.storage.knowledge import KnowledgeRepository
from app.storage.scripts import ScriptRepository

QUESTION = "MIXER24 промокод код приглашения регистрация бесплатный вход"


def measure(settings, reasoning: bool, system: str, user: str) -> None:
    provider = OpenAiCompatibleProvider(
        base_url=settings.ai_base_url, api_key=settings.ai_api_key or "",
        model=settings.ai_model, timeout=max(settings.ai_timeout_seconds, 180),
        proxy=settings.ai_socks_proxy, reasoning_enabled=reasoning,
    )
    label = "с рассуждением" if reasoning else "без рассуждения"
    started = time.monotonic()
    try:
        result = provider.complete_json(system, user)
    except Exception as exc:
        print(f"  {label:<16} упал за {time.monotonic() - started:.1f} с: {type(exc).__name__}")
        return
    elapsed = time.monotonic() - started
    action = result.data.get("action", "—")
    verdict = "уложились" if elapsed <= settings.ai_timeout_seconds else "НЕ УЛОЖИЛИСЬ в таймаут"
    print(f"  {label:<16} {elapsed:6.1f} с  вход={result.tokens_in} выход={result.tokens_out} "
          f"action={action}  ({verdict})")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--compare", action="store_true", help="Замерить оба режима подряд.")
    args = parser.parse_args()

    settings = get_settings()
    if not settings.ai_ready():
        raise SystemExit("ИИ выключен или не задан ключ (AI_ENABLED / AI_API_KEY).")

    db = Database(settings.sqlite_path)
    db.initialize()
    from app.services.ai.factory import build_embedding_provider
    from app.services.ai.knowledge import build_policy

    scripts = ScriptRepository(db)
    context = retrieve_knowledge(
        KnowledgeRepository(db), scripts, QUESTION,
        embedding_provider=build_embedding_provider(settings),
        tournament="mixer_cup", source="channel_direct", topic="authorization",
    )
    system = answer_system_prompt(build_policy(scripts))
    user = answer_user_prompt([("user", "MIXER24")], "Mixer Cup / Сообщения канала", context.text)

    print(f"модель: {settings.ai_model}")
    print(f"таймаут: {settings.ai_timeout_seconds:.0f} с · прокси: {settings.ai_socks_proxy or 'нет'}")
    print(f"промпт: system {len(system)} симв. + user {len(user)} симв., фрагментов {len(context.chunks)}\n")

    if args.compare:
        for reasoning in (True, False):
            measure(settings, reasoning, system, user)
    else:
        measure(settings, settings.ai_reasoning_enabled, system, user)


if __name__ == "__main__":
    main()
