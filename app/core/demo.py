"""Проверка безопасности локального демо-режима (SUPPORT_CHANNEL_MODE=mock).

Одного переключателя мало: рядом с ним в окружении могут лежать боевые
токены и ключи. Демо запускается, только если окружение заведомо локальное
и ни одна внешняя интеграция не может сработать. Иначе — понятная ошибка
при старте, а не тихая отправка куда-то настоящего сообщения.
"""
from __future__ import annotations

from pathlib import Path

SAFE_DB_MARKERS = ("demo", "local", "test", "mock")


def demo_problems(settings) -> list[str]:
    """Что мешает безопасно включить демо. Пустой список — можно."""
    problems: list[str] = []
    if settings.environment.lower() not in ("local", "test"):
        problems.append(f"ENVIRONMENT={settings.environment!r}: демо только при ENVIRONMENT=local")
    db = Path(settings.sqlite_path)
    if db.resolve() == Path("data/app.db").resolve() or not any(m in db.name.lower() for m in SAFE_DB_MARKERS):
        problems.append(
            f"SQLITE_PATH={settings.sqlite_path}: нужна отдельная база с demo/local/test/mock в имени файла"
        )
    if settings.telegram_polling_enabled:
        problems.append("TELEGRAM_POLLING_ENABLED должен быть false")
    if settings.judge_telegram_mode == "live":
        problems.append("JUDGE_TELEGRAM_MODE=live недопустим в демо (нужен mock или off)")
    if settings.ai_enabled or settings.ai_embeddings_enabled:
        problems.append("AI_ENABLED и AI_EMBEDDINGS_ENABLED должны быть false")
    if settings.google_sheets_enabled:
        problems.append("GOOGLE_SHEETS_ENABLED должен быть false")
    if settings.didit_api_key or settings.mixer_api_key or settings.super_mixer_api_key \
            or settings.sumsub_app_token or settings.sumsub_secret_key:
        problems.append("ключи Didit/MIXER/Sumsub должны быть пустыми")
    if settings.vapid_public_key or settings.vapid_private_key:
        problems.append("VAPID-ключи Web Push должны быть пустыми")
    return problems


def assert_demo_safe(settings) -> None:
    problems = demo_problems(settings)
    if problems:
        raise RuntimeError(
            "SUPPORT_CHANNEL_MODE=mock: окружение небезопасно для демо-режима:\n  - "
            + "\n  - ".join(problems)
            + "\nСм. docs/JUDGE_REQUESTS.md, раздел «Локальный стенд»."
        )
