"""Emoji reactions a CM can put on a channel comment.

Telegram accepts only emoji from its own fixed set, and a bot may hold at most
one reaction per message (`setMessageReaction`). These are the exact code points
from the Bot API list — do not "fix" them by adding a variation selector, the
API matches the string literally.

Mirrored on the frontend in `frontend/src/lib/reactions.ts` — keep in sync.
"""
from __future__ import annotations

REACTIONS: tuple[str, ...] = ("👍", "❤", "🔥", "👏", "🤔", "😢", "🎉", "👀")

_REACTION_SET = frozenset(REACTIONS)


def is_valid_reaction(emoji: str | None) -> bool:
    """None clears the reaction; anything else must be from the known set."""
    return emoji is None or emoji in _REACTION_SET
