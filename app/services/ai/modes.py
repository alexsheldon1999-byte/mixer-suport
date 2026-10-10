"""Как именно ИИ участвует в работе поддержки — режим переключает супервайзер
из панели, без перезапуска.

Лестница режимов, от безопасного к самостоятельному:

    off      — ИИ не вызывается вообще;
    classify — только определяет тему и приоритет (игроки его не видят);
    draft    — плюс пишет черновик ответа, отправляет человек;
    auto     — плюс отвечает сам, но только по выбранным темам.

`IMPLEMENTED` — единственный источник правды о том, какие режимы уже работают;
интерфейс читает его же и помечает остальные как «в разработке».
"""
from __future__ import annotations

OFF = "off"
CLASSIFY = "classify"
DRAFT = "draft"
AUTO = "auto"

MODES: dict[str, str] = {
    OFF: "Выключен",
    CLASSIFY: "Только темы и приоритет",
    DRAFT: "Черновик ответа для менеджера",
    AUTO: "Автоответ по выбранным темам",
}

# Что действительно работает сегодня.
IMPLEMENTED: frozenset[str] = frozenset({OFF, CLASSIFY, DRAFT, AUTO})

SETTING_MODE = "ai_mode"
SETTING_AUTO_TOPICS = "ai_auto_topics"

DEFAULT_MODE = CLASSIFY
# Деньги и доступ к аккаунту — не то, что стоит отдавать боту по умолчанию.
DEFAULT_AUTO_TOPICS: list[str] = []


def is_valid_mode(mode: str | None) -> bool:
    return mode in MODES


def classification_enabled(mode: str) -> bool:
    """Тема определяется в любом режиме, кроме выключенного."""
    return mode != OFF
