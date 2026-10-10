"""Ответ первой линии: один вызов модели возвращает и тему, и предложенный текст.

Отдельного запроса на классификацию в режимах draft/auto не нужно — тема
приходит тем же ответом (docs/AI.md §6.4).
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass

from app.services.ai.prompts import answer_system_prompt, answer_user_prompt
from app.services.ai.provider import AiProvider, is_rate_limited, rate_limit_pause
from app.services.richtext import sanitize_telegram_html
from app.services.topics import UNKNOWN, is_valid_topic

logger = logging.getLogger(__name__)

ANSWER = "answer"
ESCALATE = "escalate"

_MAX_REPLY_CHARS = 2000
_MAX_DIALOGUE_MESSAGES = 12  # хвоста переписки достаточно, старое только дорожает
_RETRY_PAUSE_SECONDS = 2.0   # дать общему upstream отдышаться


@dataclass(frozen=True, slots=True)
class Draft:
    action: str
    topic: str
    reply: str
    confidence: float
    reason: str
    tokens_in: int = 0
    tokens_out: int = 0
    source_ids: tuple[str, ...] = ()
    # Номер выбранного «Готового ответа» в промпте. Заполнен — модель не писала
    # текст сама, а указала на утверждённую формулировку.
    script_ref: str = ""

    @property
    def answered(self) -> bool:
        return self.action == ANSWER and bool(self.reply or self.script_ref)


def _escalated(reason: str, topic: str = UNKNOWN, tokens_in: int = 0, tokens_out: int = 0) -> Draft:
    return Draft(ESCALATE, topic, "", 0.0, reason, tokens_in, tokens_out)


def compose_answer(provider: AiProvider, knowledge: str, dialogue: list[tuple[str, str]],
                   source_label: str = "", policy: str = "") -> Draft:
    """Никогда не бросает: любая осечка модели превращается в эскалацию, то есть
    в обычный тикет для менеджера.

    Одна повторная попытка — и на испорченный JSON, и на сбой запроса. Обе
    осечки наблюдались на живых бесплатных моделях: длинный промпт иногда даёт
    мусор вместо структуры, а общий upstream периодически отвечает ошибкой.
    Осознанную эскалацию модели повторять, наоборот, незачем.
    """
    if not dialogue:
        return _escalated("пустая переписка")

    system = answer_system_prompt(policy)
    user = answer_user_prompt(dialogue[-_MAX_DIALOGUE_MESSAGES:], source_label, knowledge)
    data: dict = {}
    result = None
    hit_limit = False
    pause = _RETRY_PAUSE_SECONDS
    for attempt in (1, 2):
        if attempt > 1:
            time.sleep(pause)
        try:
            result = provider.complete_json(system, user)
        except Exception as exc:
            logger.warning("ai answer failed", extra={"_error": str(exc), "_attempt": attempt})
            result = None
            hit_limit = is_rate_limited(exc)
            wait = rate_limit_pause(exc)
            if hit_limit and wait is None:
                break  # суточная квота: повтор её не вылечит
            pause = wait if wait is not None else _RETRY_PAUSE_SECONDS
            continue
        data = result.data
        if data.get("action") in (ANSWER, ESCALATE):
            break
        logger.warning("ai answer unusable", extra={"_attempt": attempt, "_data": str(data)[:120]})
        pause = _RETRY_PAUSE_SECONDS

    if result is None:
        # Разные причины: в панели должно быть видно, кончилась квота или
        # сломалась связь — лечится это по-разному.
        return _escalated("исчерпан лимит запросов к модели" if hit_limit else "модель недоступна")

    topic = data.get("topic")
    topic = topic if is_valid_topic(topic) else UNKNOWN
    action = data.get("action")
    if action not in (ANSWER, ESCALATE):
        return _escalated("модель вернула неизвестное решение", topic, result.tokens_in, result.tokens_out)

    if action == ESCALATE:
        return _escalated(
            str(data.get("reason") or "модель передала человеку"), topic, result.tokens_in, result.tokens_out
        )

    # Текст уходит пользователю и рендерится в панели — прогоняем через тот же
    # санитайзер, что и ответы менеджера.
    script_ref = str(data.get("script_id") or "").strip().strip("[]")
    reply = sanitize_telegram_html(str(data.get("reply") or ""))[:_MAX_REPLY_CHARS].strip()
    if not reply and not script_ref:
        # Пустой ответ без выбранного готового — сказать нечего.
        return _escalated("пустой ответ модели", topic, result.tokens_in, result.tokens_out)

    try:
        confidence = float(data.get("confidence", 0))
    except (TypeError, ValueError):
        confidence = 0.0

    raw_sources = data.get("source_ids") or []
    source_ids = tuple(str(item) for item in raw_sources[:8]) if isinstance(raw_sources, list) else ()

    return Draft(
        ANSWER, topic, reply, max(0.0, min(confidence, 1.0)),
        str(data.get("reason") or ""), result.tokens_in, result.tokens_out, source_ids,
        script_ref,
    )
