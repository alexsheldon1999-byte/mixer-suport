import logging
import hmac
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import RedirectResponse, Response
from pydantic import BaseModel, Field

from app.api.admin_auth import ADMIN_SESSION_COOKIE, create_jwt, require_admin, require_broadcast, require_support
from app.api.dependencies import get_ticket_service
from app.api.tickets_ui import build_support_message_url, build_ticket_payload
from app.core.config import Settings, get_settings
from app.services.ticket import TicketCloseBusyError, TicketService

router = APIRouter(prefix="/admin")
logger = logging.getLogger(__name__)

_OVERDUE_SECONDS = 86400


class LoginPayload(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=1, max_length=256)


# --- HTML pages ---

@router.get("/", response_class=RedirectResponse)
def admin_root() -> str:
    return "/login"


@router.get("/login", response_class=RedirectResponse)
def admin_login_page() -> str:
    return "/login"


@router.get("/tickets", response_class=RedirectResponse)
def admin_tickets_page() -> str:
    return "/tickets"


@router.get("/broadcast", response_class=RedirectResponse)
def admin_broadcast_page() -> str:
    return "/broadcast"


# --- Auth ---

@router.post("/token")
def admin_token(
    payload: LoginPayload,
    response: Response,
    settings: Settings = Depends(get_settings),
) -> dict[str, str]:
    if payload.username == "support" and hmac.compare_digest(payload.password, settings.admin_support_password):
        role = "support"
    elif payload.username == "broadcast" and hmac.compare_digest(payload.password, settings.admin_broadcast_password):
        role = "broadcast"
    else:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid credentials")
    token = create_jwt(role, settings.admin_jwt_secret)
    response.set_cookie(
        ADMIN_SESSION_COOKIE,
        token,
        httponly=True,
        secure=settings.environment.lower() not in {"local", "test"},
        samesite="lax",
        max_age=8 * 3600,
        path="/",
    )
    return {"role": role}


@router.post("/logout")
def admin_logout(response: Response) -> dict[str, bool]:
    response.delete_cookie(ADMIN_SESSION_COOKIE, path="/")
    return {"ok": True}


@router.get("/me")
def admin_me(_auth: dict = Depends(require_admin)) -> dict[str, str]:
    return {"role": _auth["role"]}


# --- Ticket API (support role) ---

@router.get("/api/tickets")
def api_get_tickets(
    ticket_svc: TicketService = Depends(get_ticket_service),
    _auth: dict = Depends(require_support),
) -> dict[str, Any]:
    tickets = ticket_svc.tickets.get_open_panel_tickets(limit=300)
    now = datetime.now(timezone.utc)
    result = []
    for ticket in tickets:
        payload = build_ticket_payload(ticket, ticket_svc.support_group_chat_id)
        payload["is_overdue"] = _check_overdue(ticket.created_at_utc, now, _OVERDUE_SECONDS)
        result.append(payload)
    return {"ok": True, "tickets": result}


@router.post("/api/tickets/close-overdue")
def api_close_overdue(
    ticket_svc: TicketService = Depends(get_ticket_service),
    _auth: dict = Depends(require_support),
) -> dict[str, Any]:
    try:
        closed_ids = ticket_svc.close_all_overdue(_OVERDUE_SECONDS)
    except TicketCloseBusyError:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="close operation already running")
    return {"ok": True, "closed_count": len(closed_ids), "closed_ids": closed_ids}


@router.post("/api/tickets/{ticket_id}/close")
def api_close_ticket(
    ticket_id: int,
    ticket_svc: TicketService = Depends(get_ticket_service),
    _auth: dict = Depends(require_support),
) -> dict[str, Any]:
    try:
        ticket = ticket_svc.close_from_panel(ticket_id)
    except TicketCloseBusyError:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="another close is running")
    if ticket is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="ticket not found")
    return {"ok": True, "ticket": build_ticket_payload(ticket, ticket_svc.support_group_chat_id)}


@router.get("/api/tickets/{ticket_id}/messages")
def api_ticket_messages(
    ticket_id: int,
    ticket_svc: TicketService = Depends(get_ticket_service),
    _auth: dict = Depends(require_support),
) -> dict[str, Any]:
    ticket = ticket_svc.tickets.get_by_id(ticket_id)
    if ticket is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="ticket not found")

    ticket_payload = build_ticket_payload(ticket, ticket_svc.support_group_chat_id)
    chat_id = ticket_svc.support_group_chat_id

    events: list[dict] = []

    # 1. Original user message
    events.append({
        "time": _iso(ticket.user_message_date_utc or ticket.created_at_utc),
        "type": "created",
        "text": ticket.user_message_text or None,
        "url": None,
    })

    # 2. ticket_messages rows
    messages = ticket_svc.tickets.get_ticket_messages(ticket_id)
    for msg in messages:
        msg_id = msg.get("support_group_message_id")
        url = build_support_message_url(chat_id, msg_id) if msg_id else None
        events.append({
            "time": _iso(msg.get("created_at_utc")),
            "type": msg.get("msg_type", "unknown"),
            "text": None,
            "url": url,
        })

    # 3. State-change events from ticket timestamps
    if ticket.reacted_at_utc:
        events.append({"time": _iso(ticket.reacted_at_utc), "type": "reacted", "text": None, "url": None})
    if ticket.answered_at_utc:
        events.append({"time": _iso(ticket.answered_at_utc), "type": "answered", "text": None, "url": None})
    if ticket.closed_at_utc:
        events.append({"time": _iso(ticket.closed_at_utc), "type": "closed", "text": None, "url": None})

    events.sort(key=lambda e: e["time"] or "")

    return {"ok": True, "ticket": ticket_payload, "events": events}


# --- Broadcast API (broadcast role) ---

@router.post("/api/broadcast/by-usernames")
def api_broadcast_by_usernames(
    payload: _BroadcastPayload,
    settings: Settings = Depends(get_settings),
    _auth: dict = Depends(require_broadcast),
) -> dict[str, Any]:
    from app.api.dependencies import get_ticket_repository
    from app.services.broadcast import DirectBroadcastService
    from app.services.broadcast_lookup import GoogleSheetsDirectRecipientLookup, recipients_from_found
    from app.telegram.sender import TelegramSender

    if not settings.direct_broadcast_enabled:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="broadcast disabled")

    tickets = get_ticket_repository()
    lookup = GoogleSheetsDirectRecipientLookup(settings).lookup(
        payload.usernames, direct_chat_id=payload.direct_chat_id
    )
    recipients = recipients_from_found(lookup["found"])
    result = DirectBroadcastService(TelegramSender(settings.telegram_bot_token), tickets=tickets).send(
        payload.text, recipients, dry_run=payload.dry_run, delay_seconds=payload.delay_seconds
    )
    return {"ok": True, "lookup": lookup, **result}


class _BroadcastPayload(BaseModel):
    text: str
    usernames: list[str]
    direct_chat_id: int | None = None
    dry_run: bool = True
    delay_seconds: float = 1.0


# --- helpers ---

def _check_overdue(created_at_utc: Any, now: datetime, threshold_seconds: int) -> bool:
    try:
        if isinstance(created_at_utc, datetime):
            dt = created_at_utc
        else:
            dt = datetime.fromisoformat(str(created_at_utc))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return (now - dt).total_seconds() > threshold_seconds
    except Exception:
        return False


def _iso(value: Any) -> str:
    if value is None:
        return ""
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
