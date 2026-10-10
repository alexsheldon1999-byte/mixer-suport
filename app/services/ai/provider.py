"""Provider layer for the AI features.

Same idea as `app/channels/base.py`: the rest of the code talks to a protocol and
does not know which model answers. One implementation covers every provider that
speaks the OpenAI chat-completions format — OpenAI, DeepSeek, and the proxies in
between — so switching is a matter of three values in `.env`.

No new dependency: `httpx` is already required by the project.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any, Protocol

import httpx

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class AiResult:
    """Parsed JSON answer plus what the call cost."""

    data: dict[str, Any]
    tokens_in: int = 0
    tokens_out: int = 0


class AiProvider(Protocol):
    def complete_json(self, system: str, user: str) -> AiResult: ...


MAX_RATE_LIMIT_WAIT = 40.0  # дольше ждать нельзя: на том конце живой человек


def is_rate_limited(exc: Exception) -> bool:
    """True для HTTP 429 — исчерпанного лимита запросов."""
    response = getattr(exc, "response", None)
    return getattr(response, "status_code", None) == 429


def rate_limit_pause(exc: Exception) -> float | None:
    """Сколько ждать перед повтором после 429; None — повторять бессмысленно.

    Лимиты бывают двух видов, и решение для них противоположное. Минутный
    (у Groq это 8 000 токенов в минуту, а один наш запрос — около 3 000)
    отпускает через десятки секунд: подождать дешевле, чем зря дёрнуть
    менеджера. Суточная квота за это время не восстановится — сдаёмся сразу,
    иначе повтор ещё и спишет из неё лишний запрос.

    Различаем по `retry-after`: короткая пауза — ждём, длинная или заголовка
    нет — не ждём.
    """
    response = getattr(exc, "response", None)
    if getattr(response, "status_code", None) != 429:
        return None
    try:
        wait = float(response.headers.get("retry-after", ""))
    except (ValueError, TypeError, AttributeError):
        return None
    # Секунда сверху: счётчик у провайдера освобождается не мгновенно.
    return wait + 1.0 if 0 < wait <= MAX_RATE_LIMIT_WAIT else None


class OpenAiCompatibleProvider:
    """Chat-completions client for any OpenAI-compatible endpoint.

    Asks for `response_format=json_object` rather than a strict json_schema:
    the plain form is supported everywhere, while json_schema is not, and our
    schemas are small enough that prompt + server-side validation is enough.

    Prompt caching needs no flag here — both OpenAI and DeepSeek cache repeated
    prefixes automatically, which is why the system prompt must stay byte-stable
    between calls (see docs/AI.md §6.2).
    """

    def __init__(
        self, base_url: str, api_key: str, model: str, timeout: float = 15.0, proxy: str = "",
        reasoning_enabled: bool = True, temperature: float = 0.0,
    ) -> None:
        self._url = base_url.rstrip("/") + "/chat/completions"
        self._key = api_key
        self._model = model
        self._timeout = timeout
        self._proxy = proxy.replace("socks5h://", "socks5://") if proxy else None
        self._reasoning_enabled = reasoning_enabled
        self._temperature = temperature

    def complete_json(self, system: str, user: str) -> AiResult:
        payload: dict[str, Any] = {
            "model": self._model,
            "response_format": {"type": "json_object"},
            # Без явной температуры модель сэмплирует со значением провайдера
            # (обычно 1.0), и на один и тот же промпт отвечает по-разному: то
            # выбирает готовый ответ, то сдаётся. Наша задача — выбрать фрагмент
            # и оформить JSON, разнообразие тут только вредит.
            "temperature": self._temperature,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        if not self._reasoning_enabled:
            # Рассуждающие модели тратят сотни токенов «на подумать» перед
            # ответом, и это чистое время ожидания. Замер на проде: deepseek-v4-flash
            # выдал 740 reasoning-токенов и 15.8 с на промпт в 2000 токенов, а на
            # рабочем промпте упирался в таймаут и уходил на повтор — отсюда
            # черновики по две-три минуты.
            #
            # Задача «найди ответ во фрагментах и оформи JSON» рассуждения не
            # требует: искать уже нашли, остаётся выбрать и переписать.
            payload["reasoning"] = {"enabled": False}
        with httpx.Client(proxy=self._proxy, timeout=self._timeout) as client:
            response = client.post(
                self._url,
                json=payload,
                headers={"Authorization": f"Bearer {self._key}", "User-Agent": "SuperMixerAI/1.0"},
            )
        response.raise_for_status()
        body = response.json()

        text = (body["choices"][0]["message"]["content"] or "").strip()
        usage = body.get("usage") or {}
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            # A model that ignored the format contract is a bad answer, not a
            # crash — the caller falls back to its default.
            logger.warning("ai returned non-json", extra={"_text": text[:200]})
            data = {}
        if not isinstance(data, dict):
            data = {}
        return AiResult(
            data=data,
            tokens_in=int(usage.get("prompt_tokens") or 0),
            tokens_out=int(usage.get("completion_tokens") or 0),
        )
