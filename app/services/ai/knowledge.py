"""База знаний для ответов — собирается из раздела «Регламент».

Источник тот же, что ведёт супервайзер: инструкции (`kind='regulation'`) и
скрипты (`kind='script'`) из таблицы `scripts`. Отдельной системы управления
контентом не нужно.

**Сборка детерминированная.** Текст уходит в кэшируемый префикс промпта, и любое
изменение байтов обнуляет кэш провайдера. Поэтому: сортировка по (position, id),
никаких дат, счётчиков и случайных значений.
"""
from __future__ import annotations

from app.services.richtext import html_to_plain

_MAX_CHARS = 60_000  # предохранитель: регламент не должен раздуть промпт бесконтрольно


POLICY = "policy"
_MAX_POLICY_CHARS = 6_000  # инструкции идут в КАЖДЫЙ вызов — их длина это ежемесячный счёт


def build_policy(scripts_repo) -> str:
    """Инструкции для бота: что можно отвечать, чего нельзя, куда направлять.

    Это не факты, а правила поведения, и лежать им в поисковом индексе вредно
    вдвойне. Во-первых, они конкурируют с регламентом за место в выдаче: на
    вопрос «где мои деньги» находилось «Что можно отвечать автоматически» —
    документ, из которого нельзя составить ответ игроку. Во-вторых, инструкция,
    попавшая в промпт только когда её нашёл поиск, действует через раз.

    Поэтому они уходят в системный промпт целиком. Он остаётся кэшируемым: текст
    меняется только когда супервайзер правит инструкцию, а не от вопроса
    к вопросу.
    """
    rows = scripts_repo.list(POLICY)
    if not rows:
        return ""
    parts = ["# Правила ответа (важнее найденных фрагментов)"]
    parts.extend(_render(row) for row in rows)
    return "\n\n".join(parts)[:_MAX_POLICY_CHARS]


def build_knowledge(scripts_repo) -> str:
    """Регламент + скрипты одним текстом. Пусто, если контента ещё нет."""
    parts: list[str] = []

    regulations = scripts_repo.list("regulation")
    if regulations:
        parts.append("# Регламент поддержки")
        parts.extend(_render(row) for row in regulations)

    scripts = scripts_repo.list("script")
    if scripts:
        parts.append("# Готовые ответы")
        parts.append(
            "Ниже — утверждённые формулировки. Если вопрос совпадает по смыслу, "
            "отвечай близко к тексту готового ответа."
        )
        parts.extend(_render(row) for row in scripts)

    return "\n\n".join(parts)[:_MAX_CHARS]


def _render(row: dict) -> str:
    body = html_to_plain(row["content"]).strip()
    return f"## {row['title']}\n{body}"
