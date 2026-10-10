"""Сравнить модели на реальном обращении: кто справляется, а кто нет.

Строит настоящий промпт — с найденными фрагментами, инструкциями и перепиской —
и прогоняет его через несколько моделей подряд. Показывает, что каждая решила:
ответила или сдалась, выбрала ли готовый ответ, сколько это стоило по времени.

Выбор модели ответа до сих пор делался на слух. Это тот же приём, которым уже
выбирали модель эмбеддингов (`check_embeddings.py`): решение по цифрам.

    python scripts/check_answer_quality.py "MIXER24" --tournament mixer_cup --source channel_direct
    python scripts/check_answer_quality.py "MIXER24" --models "~deepseek/deepseek-v4-flash-latest,openai/gpt-oss-120b"
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import get_settings
from app.services.ai.factory import build_embedding_provider
from app.services.ai.knowledge import build_policy
from app.services.ai.prompts import answer_system_prompt, answer_user_prompt
from app.services.ai.provider import OpenAiCompatibleProvider
from app.services.ai.retrieval import retrieval_query, retrieve_knowledge
from app.storage.db import Database
from app.storage.knowledge import KnowledgeRepository
from app.storage.scripts import ScriptRepository


def run(settings, model: str, reasoning: bool, system: str, user: str, context,
        temperature: float = 0.0, repeat: int = 1) -> None:
    provider = OpenAiCompatibleProvider(
        base_url=settings.ai_base_url, api_key=settings.ai_api_key or "", model=model,
        timeout=max(settings.ai_timeout_seconds, 180), proxy=settings.ai_socks_proxy,
        reasoning_enabled=reasoning, temperature=temperature,
    )
    if repeat > 1:
        _stability(provider, model, reasoning, temperature, system, user, context, repeat)
        return
    label = f"{model.lstrip('~').split('/')[-1][:26]} {'reason' if reasoning else 'fast  '}"
    started = time.monotonic()
    try:
        result = provider.complete_json(system, user)
    except Exception as exc:
        print(f"  {label:<36} ОШИБКА за {time.monotonic() - started:5.1f} с: {type(exc).__name__}")
        return
    elapsed = time.monotonic() - started
    data = result.data
    action = str(data.get("action") or "—")
    script_ref = str(data.get("script_id") or "").strip().strip("[]")
    picked = ""
    if script_ref.isdigit() and 1 <= int(script_ref) <= len(context.chunks):
        chunk = context.chunks[int(script_ref) - 1]
        picked = chunk["title"][:32] if chunk["source_kind"] == "script" else f"НЕ СКРИПТ: {chunk['title'][:22]}"
    verdict = "готовый ответ" if picked else ("свой текст" if action == "answer" else "сдалась")
    print(f"  {label:<36} {elapsed:5.1f}с  {verdict:<14} {picked}")
    if action != "answer":
        print(f"       причина: {str(data.get('reason') or '')[:96]}")
    elif not picked:
        print(f"       текст: {str(data.get('reply') or '')[:96]}")


def _stability(provider, model, reasoning, temperature, system, user, context, repeat) -> None:
    """Один и тот же промпт несколько раз: устойчив ли ответ.

    Разброс виден только повтором. Живой случай: на стенде модель выбирала
    готовый ответ, а в проде на том же промпте сдавалась — потому что
    температура не задавалась и модель сэмплировала.
    """
    outcomes: dict[str, int] = {}
    for _ in range(repeat):
        try:
            data = provider.complete_json(system, user).data
        except Exception as exc:
            outcomes[f"ОШИБКА {type(exc).__name__}"] = outcomes.get(f"ОШИБКА {type(exc).__name__}", 0) + 1
            continue
        ref = str(data.get("script_id") or "").strip().strip("[]")
        if ref.isdigit() and 1 <= int(ref) <= len(context.chunks)                 and context.chunks[int(ref) - 1]["source_kind"] == "script":
            key = "готовый ответ: " + context.chunks[int(ref) - 1]["title"][:28]
        elif data.get("action") == "answer":
            key = "свой текст"
        else:
            key = "сдалась"
        outcomes[key] = outcomes.get(key, 0) + 1
    label = f"{model.lstrip('~').split('/')[-1][:22]} t={temperature} {'reason' if reasoning else 'fast'}"
    print(f"  {label:<40} " + " | ".join(f"{v}× {k}" for k, v in sorted(outcomes.items(), key=lambda x: -x[1])))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("text", help="Сообщение игрока.")
    parser.add_argument("--tournament", default="mixer_cup")
    parser.add_argument("--source", default="channel_direct")
    parser.add_argument("--topic", default="unknown")
    parser.add_argument("--models", default="", help="Список моделей через запятую; по умолчанию — из .env плюс типовые.")
    parser.add_argument("--repeat", type=int, default=1, help="Повторов на конфигурацию: показать разброс.")
    parser.add_argument("--temperatures", default="0.0", help="Температуры через запятую.")
    args = parser.parse_args()

    settings = get_settings()
    db = Database(settings.sqlite_path)
    db.initialize()
    scripts = ScriptRepository(db)
    query = retrieval_query([("user", args.text)], args.text)
    context = retrieve_knowledge(
        KnowledgeRepository(db), scripts, query, embedding_provider=build_embedding_provider(settings),
        tournament=args.tournament, source=args.source,
        topic=None if args.topic == "unknown" else args.topic,
    )
    system = answer_system_prompt(build_policy(scripts))
    user = answer_user_prompt([("user", args.text)], f"{args.tournament} / {args.source}", context.text)

    print(f"обращение: {args.text!r}  [{args.tournament}/{args.source}]")
    print(f"фрагментов: {len(context.chunks)}, из них готовых ответов: "
          f"{sum(1 for c in context.chunks if c['source_kind'] == 'script')}")
    for number, chunk in enumerate(context.chunks, 1):
        if chunk["source_kind"] == "script":
            print(f"   [{number}] готовый ответ: {chunk['title'][:52]}")
    print()

    models = [m.strip() for m in args.models.split(",") if m.strip()] or [settings.ai_model]
    temperatures = [float(t) for t in args.temperatures.split(",") if t.strip()]
    for model in models:
        for temperature in temperatures:
            for reasoning in (False,) if args.repeat > 1 else (False, True):
                run(settings, model, reasoning, system, user, context,
                    temperature=temperature, repeat=args.repeat)


if __name__ == "__main__":
    main()
