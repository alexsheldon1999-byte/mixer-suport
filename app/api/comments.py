from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field

from app.api.deps import get_service, get_users, require_cm_on_shift, require_staff, tournament_filter
from app.api.tickets import ticket_dict
from app.models import TicketMessage, User
from app.services.reactions import REACTIONS, is_valid_reaction
from app.services.tickets import ChannelNotConfiguredError, MessageDeleteError, TicketService
from app.storage.comments import ChannelCommentRepository
from app.storage.users import UserRepository

router = APIRouter(prefix="/api/comments")


def get_comments(request: Request) -> ChannelCommentRepository:
    comments = getattr(request.app.state, "comments", None)
    if comments is None:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="comments disabled")
    return comments


def comment_dict(row: dict) -> dict:
    """A user's comment as a chat message. `status` drives how the panel renders
    it: pending (can become a ticket) / processing / accepted (already taken)."""
    return {
        "kind": "comment",
        "id": row["id"],
        "platform": row["platform"],
        "external_user_id": row["external_user_id"],
        "external_username": row["external_username"],
        "display_name": row["display_name"],
        "text": row["text"],
        "attachments": row["attachments"],
        "tournament": row["tournament"],
        "at": row["sent_at_utc"] or row["received_at_utc"],
        "status": row["status"],
        "ticket_id": row["ticket_id"],
        "ticket_code": row.get("ticket_code"),
        "ticket_status": row.get("ticket_status"),
        "reaction": row.get("reaction"),
        # Модерация: комментарий убран у людей и/или заменён текстом от бота.
        "deleted_at_utc": row.get("deleted_at_utc"),
        # Замену текста мы больше не делаем; поля отдаются ради тех
        # комментариев, что успели заменить, — иначе в истории провал.
        "replaced_text": row.get("replaced_text"),
        "replaced_at_utc": row.get("replaced_at_utc"),
    }


def reply_dict(message: TicketMessage, names: dict[int, str]) -> dict:
    """A CM (or bot) answer that went back into the same comment thread."""
    return {
        "kind": "reply",
        "id": message.id,
        "text": message.text,
        "attachments": message.attachments,
        "at": message.created_at_utc,
        "ticket_id": message.ticket_id,
        "author_type": message.author_type,  # cm | system
        "author": names.get(message.author_cm_id or 0),
    }


@router.get("")
def list_comments(
    tournament: str | None = None,
    user: User = Depends(require_staff),
    users: UserRepository = Depends(get_users),
    comments: ChannelCommentRepository = Depends(get_comments),
    service: TicketService = Depends(get_service),
) -> dict:
    """The comment section as one chronological chat: users' comments plus the
    answers already sent from the panel."""
    scoped = tournament_filter(tournament, user)
    rows = comments.list_feed(tournament=scoped)
    messages = [comment_dict(row) for row in rows]

    ticket_ids = [row["ticket_id"] for row in rows if row["ticket_id"]]
    if ticket_ids:
        names = {cm.id: cm.display_name or cm.username for cm in users.list_by_role("cm")}
        messages += [
            reply_dict(m, names) for m in service.tickets.messages_for_tickets(sorted(set(ticket_ids)))
        ]
        messages.sort(key=lambda m: m["at"] or "")

    # Удалённый комментарий тикетом уже не станет — из счётчика «без тикета»
    # он должен уходить, иначе метка висит над тем, чего в канале нет.
    pending = sum(
        1 for row in rows if row["status"] == "pending" and not row.get("deleted_at_utc")
    )
    return {"messages": messages, "pending": pending}


class ReactionPayload(BaseModel):
    emoji: str | None = Field(default=None, max_length=16)  # None clears the reaction


@router.get("/reactions")
def list_reactions(_user: User = Depends(require_staff)) -> dict:
    return {"reactions": list(REACTIONS)}


@router.post("/{comment_id}/reaction")
def set_comment_reaction(
    comment_id: int,
    payload: ReactionPayload,
    cm: User = Depends(require_cm_on_shift),
    service: TicketService = Depends(get_service),
) -> dict:
    """Put the bot's reaction on the comment — it appears in Telegram itself."""
    if not is_valid_reaction(payload.emoji):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="недопустимая реакция")
    try:
        row = service.set_comment_reaction(comment_id, cm.id, payload.emoji)
    except ChannelNotConfiguredError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc))
    except Exception as exc:  # Telegram rejected it (reaction not allowed in that chat, message gone)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail=f"Telegram отклонил реакцию: {exc}"
        )
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="комментарий не найден")
    return {"comment": comment_dict(row)}


@router.post("/{comment_id}/ticket")
def create_ticket_from_comment(
    comment_id: int,
    cm: User = Depends(require_cm_on_shift),
    service: TicketService = Depends(get_service),
) -> dict:
    ticket = service.accept_comment(comment_id, cm.id)
    if ticket is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="comment not found or already accepted")
    return {"ticket": ticket_dict(ticket)}


@router.delete("/{comment_id}")
def delete_comment(
    comment_id: int,
    cm: User = Depends(require_cm_on_shift),
    service: TicketService = Depends(get_service),
) -> dict:
    """Убрать комментарий пользователя под постом — и в Telegram тоже."""
    try:
        row = service.delete_comment(comment_id, cm.id)
    except ChannelNotConfiguredError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc))
    except MessageDeleteError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc))
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="комментарий не найден")
    return {"comment": comment_dict(row)}
