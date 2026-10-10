"""Проверяет провайдера ИИ и измеряет точность классификации тем.

    python scripts/check_ai.py                    # настройки из .env
    python scripts/check_ai.py --gemini --key AIza...
    python scripts/check_ai.py --model qwen/qwen3-8b:free
    python scripts/check_ai.py --base-url https://openrouter.ai/api/v1 --model x --key sk-...

Прогоняет размеченный набор типичных обращений и печатает, где модель ошиблась,
сколько это стоило и сколько стоило бы на вашем объёме. Так модель выбирается по
цифрам, а не по обещаниям вендора.
"""
from __future__ import annotations

import argparse
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # запуск из корня: python scripts/check_ai.py

from app.core.config import get_settings  # noqa: E402
from app.services.ai.classifier import classify_topic
from app.services.ai.provider import OpenAiCompatibleProvider
from app.services.topics import TOPICS

# Размеченный набор: как люди реально пишут в поддержку турнирной платформы.
SAMPLES: list[tuple[str, str]] = [
    ("не приходит выплата уже третий день", "finance"),
    ("пополнил счёт, деньги не зачислились", "finance"),
    ("когда придут призовые за турнир?", "finance"),
    ("промокод не применяется на пополнение", "finance"),
    ("вывел 5000, статус висит в обработке", "finance"),
    ("не могу войти в аккаунт, пишет неверный пароль", "authorization"),
    ("как пройти верификацию? скинул документы вчера", "authorization"),
    ("забыл почту от аккаунта, что делать", "authorization"),
    ("не приходит код подтверждения на телефон", "authorization"),
    ("аккаунт заблокирован, хочу разобраться", "authorization"),
    ("когда начнётся следующий турнир?", "gameplay"),
    ("почему мне не засчитали очки за матч", "gameplay"),
    ("как попасть в финальную сетку", "gameplay"),
    ("правила турнира где посмотреть", "gameplay"),
    ("сайт не открывается с телефона", "other"),
    ("кнопка участвовать не нажимается", "other"),
    ("привет", "other"),
    ("хочу предложить сотрудничество", "other"),
]


class _Probe:
    """Считает отказы отдельно от ошибок классификации: недоступная модель и
    модель, которая ошиблась темой, — совершенно разные выводы."""

    def __init__(self, inner):
        self.inner = inner
        self.failures: list[str] = []

    def complete_json(self, system: str, user: str):
        try:
            return self.inner.complete_json(system, user)
        except Exception as exc:
            self.failures.append(str(exc)[:120])
            raise


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--gemini", action="store_true", help="gemini-3.5-flash-lite через OpenAI-compatible endpoint")
    parser.add_argument("--base-url")
    parser.add_argument("--model")
    parser.add_argument("--key")
    parser.add_argument("--proxy")
    args = parser.parse_args()

    settings = get_settings()
    base_url = args.base_url or ("https://generativelanguage.googleapis.com/v1beta/openai" if args.gemini else settings.ai_base_url)
    model = args.model or ("gemini-3.5-flash-lite" if args.gemini else settings.ai_model)
    key = args.key or settings.ai_api_key
    if not key:
        print("Нет ключа: заполните AI_API_KEY в .env или передайте --key")
        return 1

    proxy = args.proxy if args.proxy is not None else settings.ai_socks_proxy
    provider = _Probe(OpenAiCompatibleProvider(base_url, key, model, timeout=settings.ai_timeout_seconds, proxy=proxy))
    print(f"Провайдер: {base_url}\nМодель:    {model}\nПримеров:  {len(SAMPLES)}\n")

    hits = 0
    tokens_in = tokens_out = 0
    errors: list[tuple[str, str, str]] = []
    by_topic: Counter[str] = Counter()
    started = time.monotonic()

    for text, expected in SAMPLES:
        topic, t_in, t_out = classify_topic(provider, text)
        tokens_in += t_in
        tokens_out += t_out
        if topic == expected:
            hits += 1
            by_topic[expected] += 1
        else:
            errors.append((text, expected, topic))

    elapsed = time.monotonic() - started
    if provider.failures:
        print(f"Модель не ответила {len(provider.failures)} раз(а) из {len(SAMPLES)}.")
        print(f"  Первая ошибка: {provider.failures[0]}")
        if len(provider.failures) == len(SAMPLES):
            print("\nМодель недоступна — это не про её качество. Возьмите другую.")
            return 2
        print()
    accuracy = hits / len(SAMPLES) * 100
    cost = (tokens_in * settings.ai_price_input_per_mtok
            + tokens_out * settings.ai_price_output_per_mtok) / 1_000_000

    print(f"Точность:  {hits}/{len(SAMPLES)} = {accuracy:.0f}%")
    for topic_id, label in TOPICS.items():
        total = sum(1 for _, exp in SAMPLES if exp == topic_id)
        print(f"  {label:<18} {by_topic[topic_id]}/{total}")
    print(f"\nТокены:    {tokens_in} вход / {tokens_out} выход")
    print(f"Стоимость: ${cost:.5f} за прогон  →  ${cost / len(SAMPLES) * 3000:.2f} за 3000 тикетов в месяц")
    print(f"Время:     {elapsed:.1f} с  ({elapsed / len(SAMPLES):.1f} с на обращение)")

    if errors:
        print("\nОшибки:")
        for text, expected, got in errors:
            print(f"  «{text}»\n      ожидалось: {expected}, получено: {got}")

    # 80% — рабочий порог: приоритет это подсказка для очереди, а не приговор.
    print("\n" + ("ГОДИТСЯ" if accuracy >= 80 else "СЛАБОВАТО — попробуйте другую модель"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
