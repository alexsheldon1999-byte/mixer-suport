"""Ticket categories a CM may pick when closing a ticket.

Single source of truth for the backend. The frontend mirrors this list in
`frontend/src/lib/categories.ts` — keep the two in sync (the list is served at
`GET /api/categories` too, so a client can fetch it instead of hardcoding).
"""
from __future__ import annotations

TICKET_CATEGORIES: tuple[str, ...] = (
    "Регистрация",
    "Финансы",
    "Жалоба",
    "Игровые вопросы",
    "Технические проблемы",
    "Другое",
)

_CATEGORY_SET = frozenset(TICKET_CATEGORIES)


def is_valid_category(category: str | None) -> bool:
    """A ticket may be closed without a category (optional), but if one is given
    it must be from the known set."""
    return (
        category is None
        or category in _CATEGORY_SET
        or (category.startswith("Другое: ") and bool(category.removeprefix("Другое: ").strip()))
    )
