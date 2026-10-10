from __future__ import annotations

from typing import Any, Protocol

from app.models import InboundMessage, OutboundResult


class ChannelAdapter(Protocol):
    """A messaging platform plugged into the ticket core.

    Inbound and outbound are independent: a poller/gateway feeds `parse_inbound`,
    while replies from the panel call `send`.
    """

    platform: str

    def parse_inbound(self, raw: dict[str, Any]) -> InboundMessage | None: ...

    def send(
        self,
        conversation_ref: dict[str, Any],
        text: str,
        attachments: list[dict[str, Any]] | None = None,
    ) -> OutboundResult: ...

    def send_media(
        self, conversation_ref: dict[str, Any], data: bytes, filename: str, mime: str, caption: str | None = None
    ) -> OutboundResult: ...

    # Optional: remove a message the bot already delivered. Telegram allows this
    # only within 48 hours; the caller must survive a refusal.
    def delete(self, conversation_ref: dict[str, Any], external_message_id: str) -> None: ...

    # Optional: notify the user and (Discord) archive/lock the ticket thread on close.
    def close_conversation(self, conversation_ref: dict[str, Any]) -> None: ...
