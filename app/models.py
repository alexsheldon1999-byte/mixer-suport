from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


@dataclass(frozen=True, slots=True)
class InboundMessage:
    """Platform-agnostic incoming message produced by a ChannelAdapter."""

    platform: str
    external_user_id: str
    display_name: str
    conversation_ref: dict[str, Any]
    external_username: str | None = None
    text: str | None = None
    attachments: list[dict[str, Any]] = field(default_factory=list)
    external_message_id: str | None = None
    sent_at: datetime | None = None
    tournament: str = "super_mixer"  # which tournament's bot received this
    source: str = "bot_dm"  # bot_dm | channel_comment | channel_direct | discord

    @property
    def dedup_key(self) -> str | None:
        if self.external_message_id is None:
            return None
        return f"{self.platform}:{self.external_user_id}:{self.external_message_id}"


@dataclass(frozen=True, slots=True)
class OutboundResult:
    external_message_id: str | None = None


@dataclass(slots=True)
class User:
    id: int
    username: str
    role: str
    display_name: str | None
    is_active: bool
    created_at_utc: str
    created_by: int | None = None
    password_hash: str | None = None
    max_sessions: int = 1  # devices this account may be logged in from; 0 = unlimited
    password_set_at_utc: str | None = None

    @classmethod
    def from_row(cls, row: Any) -> "User":
        data = dict(row)
        return cls(
            id=data["id"],
            username=data["username"],
            role=data["role"],
            display_name=data.get("display_name"),
            is_active=bool(data.get("is_active", 1)),
            created_at_utc=data["created_at_utc"],
            created_by=data.get("created_by"),
            password_hash=data.get("password_hash"),
            max_sessions=int(data.get("max_sessions") or 0),
            password_set_at_utc=data.get("password_set_at_utc"),
        )


TICKET_COLUMNS = (
    "id", "platform", "external_user_id", "external_username", "display_name",
    "conversation_ref", "first_text", "status", "assigned_cm_id", "claimed_at_utc",
    "created_at_utc", "first_response_at_utc", "first_response_by_cm_id",
    "closed_at_utc", "closed_by_cm_id", "last_user_msg_at_utc", "last_activity_at_utc",
    "ticket_code", "sheets_row", "category", "tournament", "source",
    "topic", "priority", "ai_state", "ai_replied_at_utc", "escalated_at_utc",
    "carried_over_at_utc", "waiting_for", "waiting_since_utc",
    "first_claim_at_utc", "first_claim_by_cm_id",
    "released_at_utc", "released_by_cm_id",
)


@dataclass(slots=True)
class Ticket:
    id: int
    platform: str
    external_user_id: str
    external_username: str | None
    display_name: str | None
    conversation_ref: dict[str, Any]
    first_text: str | None
    status: str
    assigned_cm_id: int | None
    claimed_at_utc: str | None
    created_at_utc: str
    first_response_at_utc: str | None
    first_response_by_cm_id: int | None
    closed_at_utc: str | None
    closed_by_cm_id: int | None
    last_user_msg_at_utc: str | None
    last_activity_at_utc: str
    ticket_code: str | None = None
    sheets_row: int | None = None
    category: str | None = None
    tournament: str = "super_mixer"
    source: str | None = None
    topic: str = "unknown"  # определяется ИИ при поступлении
    priority: int = 4       # выводится из темы; 1 — критичный
    ai_state: str = "idle"  # idle | handling | answered | escalated
    ai_replied_at_utc: str | None = None
    escalated_at_utc: str | None = None  # от него считается время реакции КМ
    carried_over_at_utc: str | None = None  # вернулся в пул при пересдаче смены
    # Чей сейчас ход и с какого момента: 'user' | 'cm' | None. Проставляет
    # фоновая проверка, когда ожидание перешло свой порог.
    waiting_for: str | None = None
    waiting_since_utc: str | None = None
    # Первичная реакция: кто первым взял обращение в работу. Отдельно от
    # claimed_at_utc, который перезаписывается при подхвате со следующей смены.
    first_claim_at_utc: str | None = None
    first_claim_by_cm_id: int | None = None
    # Отказ: обращение вернули в общий пул. Отметка остаётся и после того, как
    # его подхватил другой, — по ней видно, кто взял и бросил.
    released_at_utc: str | None = None
    released_by_cm_id: int | None = None

    @classmethod
    def from_row(cls, row: Any) -> "Ticket":
        data = dict(row)
        ref = data.get("conversation_ref")
        data["conversation_ref"] = json.loads(ref) if isinstance(ref, str) else (ref or {})
        return cls(**{key: data.get(key) for key in TICKET_COLUMNS})


@dataclass(slots=True)
class TicketMessage:
    id: int
    ticket_id: int
    direction: str
    author_type: str
    author_cm_id: int | None
    text: str | None
    attachments: list[dict[str, Any]]
    external_message_id: str | None
    created_at_utc: str
    deleted_at_utc: str | None = None  # менеджер убрал свой ответ
    deleted_by_cm_id: int | None = None

    @classmethod
    def from_row(cls, row: Any) -> "TicketMessage":
        data = dict(row)
        raw = data.get("attachments_json")
        return cls(
            id=data["id"],
            ticket_id=data["ticket_id"],
            direction=data["direction"],
            author_type=data["author_type"],
            author_cm_id=data.get("author_cm_id"),
            text=data.get("text"),
            attachments=json.loads(raw) if isinstance(raw, str) and raw else [],
            external_message_id=data.get("external_message_id"),
            created_at_utc=data["created_at_utc"],
            deleted_at_utc=data.get("deleted_at_utc"),
            deleted_by_cm_id=data.get("deleted_by_cm_id"),
        )
