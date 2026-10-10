"""Topic classification for incoming tickets.

Чистая функция без побочных эффектов: её зовёт фоновый воркер
(`app/services/ai/worker.py`), который и решает, что делать с результатом.
"""
from __future__ import annotations

import logging
import time

from app.services.ai.prompts import CLASSIFY_SYSTEM, classify_user_prompt
from app.services.ai.provider import AiProvider, is_rate_limited, rate_limit_pause
from app.services.topics import UNKNOWN, is_valid_topic, priority_of

logger = logging.getLogger(__name__)

_MAX_TEXT_CHARS = 2000  # a support message is short; cap what we pay for
_RETRY_PAUSE_SECONDS = 2.0


def classify_topic(provider: AiProvider, text: str) -> tuple[str, int, int]:
    """Return (topic, tokens_in, tokens_out). Never raises — an unusable answer
    or a dead provider yields `unknown`, and the ticket simply keeps the lowest
    priority."""
    if not (text or "").strip():
        return UNKNOWN, 0, 0

    user = classify_user_prompt(text[:_MAX_TEXT_CHARS])
    result = None
    pause = _RETRY_PAUSE_SECONDS
    for attempt in (1, 2):
        if attempt > 1:
            time.sleep(pause)
        try:
            result = provider.complete_json(CLASSIFY_SYSTEM, user)
            break
        except Exception as exc:
            # Общий бесплатный upstream периодически отдаёт ошибку; один повтор
            # заметно дешевле, чем потерянная тема и низший приоритет.
            logger.warning("ai classify failed", extra={"_error": str(exc), "_attempt": attempt})
            wait = rate_limit_pause(exc)
            if is_rate_limited(exc) and wait is None:
                break  # суточная квота — ждать нечего
            pause = wait if wait is not None else _RETRY_PAUSE_SECONDS
    if result is None:
        return UNKNOWN, 0, 0

    topic = result.data.get("topic")
    if not is_valid_topic(topic):
        logger.warning("ai returned unknown topic", extra={"_topic": topic})
        return UNKNOWN, result.tokens_in, result.tokens_out
    return topic, result.tokens_in, result.tokens_out
