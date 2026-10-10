"""Жёсткие правила эскалации — до и после модели.

Не полагаемся на суждение модели там, где ошибка стоит денег игрока: часть
решений принимается кодом, и переспорить их модель не может.
"""
from __future__ import annotations

import re

from app.services.topics import AUTHORIZATION, FINANCE

# Явная просьба позвать человека — сильнее любой уверенности модели.
_HUMAN_REQUEST = re.compile(
    r"\b(оператор|человек[ауом]?|менеджер|живой|поддержк[аеу]\s+человек)", re.IGNORECASE
)

# Темы, где ошибка модели стоит денег игрока. Код их не блокирует — решение за
# супервайзером, — но панель предупреждает при выборе.
SENSITIVE_TOPICS = frozenset({FINANCE, AUTHORIZATION})

MAX_AI_REPLIES_PER_TICKET = 3

# Вопрос про СВОЙ баланс, СВОЮ выплату, СВОЮ заявку. Ответа на него нет и не
# может быть ни в одном регламенте: это состояние конкретного человека, а бот
# видит только правила.
#
# Отдельное правило нужно потому, что ретривал такие вопросы не отсеивает и
# отсеивать не должен: «какой у меня баланс» сводится к терму «баланс», а слово
# «баланс» в регламенте есть — совпадение честное. Пустой выдачи не будет,
# значит и эскалация «нечего цитировать» не сработает, и последним барьером
# останется добрая воля модели. Для денег этого мало.
#
# Срабатывает только на паре «личное местоимение + предмет»: «какие бывают
# выплаты» — вопрос про правила, на него отвечать можно.
_FIRST_PERSON = re.compile(r"\b(мо[йяюеёи]\w*|меня|мне|мной|наш\w*|нам|нас)\b", re.IGNORECASE)
_PERSONAL_STATE = re.compile(
    r"(баланс|деньг|выплат|заявк|статус|счёт|счет|перевод|пополнен|начислен|зачисл"
    r"|возврат|транзакц|вывод|приз|отклонил|отказал|не пришл|не пришёл|не дошл)",
    re.IGNORECASE,
)


def wants_human(text: str | None) -> bool:
    return bool(text and _HUMAN_REQUEST.search(text))


def asks_about_own_state(text: str | None) -> bool:
    """Спрашивают про личные данные игрока, а не про правила."""
    if not text:
        return False
    return bool(_FIRST_PERSON.search(text) and _PERSONAL_STATE.search(text))


def must_escalate(
    *,
    text: str | None,
    has_attachments: bool,
    topic: str,
    auto_topics: list[str],
    ai_replies: int,
    confidence: float,
    min_confidence: float,
) -> str | None:
    """Причина эскалации или None, если ИИ может отвечать сам."""
    if has_attachments:
        # Распознавание картинок дороже всего остального и в первой линии не нужно.
        return "во вложении файл — нужен человек"
    if wants_human(text):
        return "пользователь просит оператора"
    if asks_about_own_state(text):
        return "вопрос про личные данные игрока — их у бота нет"
    if topic not in auto_topics:
        # Невыбранные темы всегда уходят человеку — это и есть основной фильтр.
        return f"тема «{topic}» не включена в автоответ"
    if ai_replies >= MAX_AI_REPLIES_PER_TICKET:
        return "ИИ уже отвечал несколько раз без результата"
    if confidence < min_confidence:
        return f"низкая уверенность ({confidence:.2f})"
    return None
