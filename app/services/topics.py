"""Topic of a request — the axis the AI classifies on arrival, and the source of
a ticket's priority.

Deliberately separate from `categories.py`: a category is what the CM records at
closing time (a fact, 7 values), a topic is a guess made from the first message
to rank the queue (4 values). See docs/AI.md §3.

Mirrored on the frontend in `frontend/src/lib/topics.ts` — keep in sync.
"""
from __future__ import annotations

FINANCE = "finance"
AUTHORIZATION = "authorization"
GAMEPLAY = "gameplay"
OTHER = "other"
UNKNOWN = "unknown"  # classifier unavailable or its answer was unusable

# id → label. Order defines how the panel lists them.
TOPICS: dict[str, str] = {
    FINANCE: "Финансы",
    AUTHORIZATION: "Авторизация",
    GAMEPLAY: "Игровые вопросы",
    OTHER: "Другое",
}

# What each topic covers — this text goes into the prompt, so it is the actual
# specification the model works from, not a comment for humans.
TOPIC_HINTS: dict[str, str] = {
    FINANCE: "пополнение, вывод средств, выплаты, бонусы, промокоды, любые вопросы про деньги",
    AUTHORIZATION: (
        "вход в аккаунт, создание аккаунта, восстановление доступа, верификация личности, "
        "а также ЛЮБОЙ вопрос про регистрацию — включая регистрацию на турнир"
    ),
    GAMEPLAY: (
        "правила турнира, расписание, результаты, начисление очков — "
        "когда речь не про доступ, регистрацию и не про деньги"
    ),
    OTHER: "всё остальное, включая технические сбои сайта и приложения",
}

# Priority derived from the topic; 1 is the most urgent. Change the order here —
# it is the single place that defines it.
TOPIC_PRIORITY: dict[str, int] = {
    FINANCE: 1,        # деньги игрока
    AUTHORIZATION: 2,  # не может войти — не может играть
    GAMEPLAY: 3,
    OTHER: 4,
    UNKNOWN: 4,        # не смогли определить — не выпячиваем
}

LOWEST_PRIORITY = 4


def is_valid_topic(topic: str | None) -> bool:
    return topic in TOPICS


def priority_of(topic: str | None) -> int:
    return TOPIC_PRIORITY.get(topic or UNKNOWN, LOWEST_PRIORITY)


def topic_label(topic: str | None) -> str:
    return TOPICS.get(topic or "", "")
