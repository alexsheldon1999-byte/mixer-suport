from datetime import datetime, timezone
from typing import Any

from app.models.ticket import Ticket


def build_ticket_payload(ticket: Ticket, support_group_chat_id: int) -> dict[str, Any]:
    return {
        "id": ticket.id,
        "ticket_code": ticket.ticket_code,
        "status": ticket.status,
        "source_type": ticket.source_type,
        "user_id": ticket.user_id,
        "username": ticket.username,
        "display_name": ticket.display_name,
        "user_message_text": ticket.user_message_text,
        "created_at_utc": _iso(ticket.created_at_utc),
        "received_at_utc": _iso(ticket.user_message_date_utc or ticket.created_at_utc),
        "support_group_message_id": ticket.support_group_message_id,
        "support_url": build_support_message_url(support_group_chat_id, ticket.support_group_message_id),
    }


def build_support_message_url(chat_id: int, message_id: int | None) -> str | None:
    if not message_id:
        return None
    chat = str(chat_id)
    if chat.startswith("-100"):
        return f"https://t.me/c/{chat[4:]}/{message_id}"
    return None


def _iso(value: Any) -> str:
    if isinstance(value, datetime):
        dt = value
    else:
        try:
            dt = datetime.fromisoformat(str(value))
        except Exception:
            return str(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()
