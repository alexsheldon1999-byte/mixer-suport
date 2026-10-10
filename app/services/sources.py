"""Ticket source: where within a platform the message came from.

Verified against real Telegram updates:
  - bot_dm         private chat with the bot
  - channel_comment  a comment under a channel post (linked discussion group)
  - channel_direct   the channel's "Messages" / Direct Messages feature
                     (message carries a `direct_messages_topic`)
  - discord        a Discord ticket thread

Mirrored on the frontend in `frontend/src/lib/sources.ts`.
"""
from __future__ import annotations

BOT_DM = "bot_dm"
CHANNEL_COMMENT = "channel_comment"
CHANNEL_DIRECT = "channel_direct"
DISCORD = "discord"

SOURCE_LABELS: dict[str, str] = {
    BOT_DM: "Личка бота",
    CHANNEL_COMMENT: "Комментарии канала",
    CHANNEL_DIRECT: "Сообщения канала",
    DISCORD: "Discord",
}


def source_label(source: str | None) -> str:
    return SOURCE_LABELS.get(source or "", source or "")
