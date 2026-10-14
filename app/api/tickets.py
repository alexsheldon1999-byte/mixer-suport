from __future__ import annotations

import mimetypes
from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile, status
from pydantic import BaseModel, Field

from app.api.deps import get_service, require_cm_on_shift, require_staff, tournament_filter
from app.core.config import Settings, get_settings
from app.models import Ticket, TicketMessage, User
from app.services.categories import TICKET_CATEGORIES, is_valid_category
from app.services.tournaments import TOURNAMENTS, registration_enabled
from app.services.tickets import (
    ChannelNotConfiguredError, CloseRefused, MessageDeleteError, TicketClosedError, TicketService,
)

router = APIRouter(prefix="/api/tickets")

_CLOSE_REFUSED = {
    "not_found": (status.HTTP_404_NOT_FOUND, "ticket not found"),
    "not_closable": (status.HTTP_409_CONFLICT, "Обращение убрано как флуд — закрыть его нельзя."),
    "not_owner": (status.HTTP_403_FORBIDDEN, "Обращение закреплено за другим менеджером."),
    "sending": (status.HTTP_409_CONFLICT,
                "Сообщение ещё отправляется — закройте обращение через несколько секунд."),
    "judge_pending": (status.HTTP_409_CONFLICT,
                      "По обращению ждём ответа судей. Если вопрос уже не нужен — отмените его "
                      "с причиной в блоке «Вопросы судьям», затем закройте обращение."),
}


def _closed_conflict(exc: TicketClosedError) -> HTTPException:
    return HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Обращение закрыто — ответить в него нельзя.")

_MAX_UPLOAD_BYTES = 20 * 1024 * 1024  # Telegram Bot API upload limit
_HISTORY_PAGE = 50


class ReplyPayload(BaseModel):
    text: str = Field(..., min_length=1, max_length=8000)  # rich HTML from the composer


class ClosePayload(BaseModel):
    category: str | None = None


class ReplyScriptPayload(BaseModel):
    script_id: int


def ticket_dict(ticket: Ticket, approved: set[str] | None = None) -> dict:
    key = f"{ticket.platform}:{ticket.external_user_id}"
    # Метка «зарегистрирован / гость» осмысленна только там, где регистрация
    # есть: в Telegram у Super Mixer. В Mixer Cup её нет вовсе, а в Discord
    # человек и не может пройти — промокод присылают боту в Telegram. Метка
    # там врала бы, объявляя гостями всех подряд, поэтому её просто нет (null).
    registered = None
    if ticket.platform == "telegram" and registration_enabled(ticket.tournament):
        registered = bool(approved and key in approved)
    return {
        "id": ticket.id,
        "ticket_code": ticket.ticket_code,
        "platform": ticket.platform,
        "external_username": ticket.external_username,
        "display_name": ticket.display_name,
        "first_text": ticket.first_text,
        "status": ticket.status,
        "category": ticket.category,
        "tournament": ticket.tournament,
        "source": ticket.source,
        "topic": ticket.topic,
        "priority": ticket.priority,
        "ai_state": ticket.ai_state,
        "carried_over_at_utc": ticket.carried_over_at_utc,
        # Затянувшееся ожидание: панель рисует по нему значок на карточке.
        "waiting_for": ticket.waiting_for,
        "waiting_since_utc": ticket.waiting_since_utc,
        # Первичная реакция — взятие в работу тем, кто сделал это первым.
        "first_claim_at_utc": ticket.first_claim_at_utc,
        "released_at_utc": ticket.released_at_utc,
        "assigned_cm_id": ticket.assigned_cm_id,
        "is_registered": registered,
        "created_at_utc": ticket.created_at_utc,
        "first_response_at_utc": ticket.first_response_at_utc,
        "closed_at_utc": ticket.closed_at_utc,
        "last_user_msg_at_utc": ticket.last_user_msg_at_utc,
        "last_activity_at_utc": ticket.last_activity_at_utc,
    }


def _preview(message: dict | None) -> dict:
    """Чем разговор кончается сейчас — строка списка показывает именно это.

    Раньше показывалось первое сообщение, и переписка недельной давности
    выглядела как новое «добрый день» без ответа.
    """
    if message is None:
        return {"last_text": None, "last_direction": None}
    text = (message.get("text") or "").strip()
    if not text and message.get("attachments_json"):
        text = "вложение"
    return {"last_text": text or None, "last_direction": message.get("direction")}


def history_dict(ticket: Ticket) -> dict:
    """Compact view of a past ticket for the 'previous contacts' panel."""
    return {
        "id": ticket.id,
        "ticket_code": ticket.ticket_code,
        "status": ticket.status,
        "category": ticket.category,
        "first_text": ticket.first_text,
        "created_at_utc": ticket.created_at_utc,
        "closed_at_utc": ticket.closed_at_utc,
    }


def history_row_dict(ticket: Ticket) -> dict:
    """Row in the History archive (closed tickets)."""
    return {
        "id": ticket.id,
        "ticket_code": ticket.ticket_code,
        "platform": ticket.platform,
        "tournament": ticket.tournament,
        "source": ticket.source,
        "category": ticket.category,
        "display_name": ticket.display_name,
        "external_username": ticket.external_username,
        "first_text": ticket.first_text,
        "created_at_utc": ticket.created_at_utc,
        "closed_at_utc": ticket.closed_at_utc,
        "first_response_at_utc": ticket.first_response_at_utc,
    }


def _local_day_range(date_from: str | None, date_to: str | None, tz_offset: int) -> tuple[str | None, str | None]:
    """Convert local YYYY-MM-DD bounds to a UTC [since, until) window."""
    tz = timezone(timedelta(hours=tz_offset))
    since = until = None
    try:
        if date_from:
            d = datetime.strptime(date_from, "%Y-%m-%d").replace(tzinfo=tz)
            since = d.astimezone(timezone.utc).isoformat()
        if date_to:
            d = datetime.strptime(date_to, "%Y-%m-%d").replace(tzinfo=tz) + timedelta(days=1)
            until = d.astimezone(timezone.utc).isoformat()
    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="неверный формат даты (YYYY-MM-DD)")
    return since, until


def _approved_keys(service: TicketService) -> set[str]:
    return service.registrations.approved_keys() if service.registrations else set()


def message_dict(message: TicketMessage) -> dict:
    return {
        "id": message.id,
        "direction": message.direction,
        "author_type": message.author_type,
        "author_cm_id": message.author_cm_id,
        "text": message.text,
        "attachments": message.attachments,
        "created_at_utc": message.created_at_utc,
        "deleted_at_utc": message.deleted_at_utc,
        # Ответ без id в мессенджере — отправка не подтвердилась (таймаут).
        # Показываем это в переписке, чтобы менеджер не слал дубли вслепую.
        "delivered": message.direction != "out" or message.external_message_id is not None,
    }


@router.get("/categories")
def list_categories(_user: User = Depends(require_staff)) -> dict:
    return {"categories": list(TICKET_CATEGORIES)}


@router.get("/counters")
def ticket_counters(
    user: User = Depends(require_staff),
    service: TicketService = Depends(get_service),
) -> dict:
    """Everything the panel's badges and the sound alert need, in one poll:

    - `latest` — newest ticket id per tournament (a bump = chime);
    - `tournaments` — per contour: new tickets, unseen messages, обращения, где
      ход за менеджером (`awaiting`), и их сумма (`actions`) для тублера;
    - `mine_unread` — how many of my tickets have unseen messages ("Мои" filter);
    - `unread_by_ticket` — the per-ticket badge in the list.

    Deliberately *not* scoped to the active tournament: the toggle shows both
    contours at once, and each contour has its own chime.
    """
    new_by_tournament = service.tickets.new_counts_by_tournament()
    unread_by_tournament: dict[str, int] = {}
    # То же непрочитанное, но только по своим обращениям и с разбивкой по
    # контуру: вкладка «Мои» показывает один турнир, и общий счётчик над ней
    # загорался от сообщения в соседнем — значок горит, а список пуст.
    mine_by_tournament: dict[str, int] = {}
    unread_by_ticket: dict[str, int] = {}
    unread_rows = service.tickets.unread_rows(user.id)
    for row in unread_rows:
        unread_by_tournament[row["tournament"]] = unread_by_tournament.get(row["tournament"], 0) + row["unread"]
        if row["assigned_cm_id"] == user.id:
            mine_by_tournament[row["tournament"]] = mine_by_tournament.get(row["tournament"], 0) + row["unread"]
        # Код нужен уведомлению: «новое сообщение» без указания тикета
        # заставляет менеджера искать, где именно.
        unread_by_ticket[str(row["ticket_id"])] = {
            "unread": row["unread"],
            "ticket_code": row["ticket_code"],
            "tournament": row["tournament"],
            # Панель по-разному называет своё обращение и подхваченное из пула.
            "carried_over": bool(row["carried_over"]),
        }

    # Обращение, которое посмотрели, но не ответили, из непрочитанных выпадает —
    # и раньше выпадало из значков совсем, хотя часики «Ждёт ответа» на карточке
    # горели. Считаем такие отдельно, но не поверх непрочитанного: значок
    # показывает число дел, а не число причин.
    awaiting_by_tournament: dict[str, int] = {}
    for row in service.tickets.awaiting_cm_rows(user.id):
        if str(row["ticket_id"]) in unread_by_ticket:
            continue
        awaiting_by_tournament[row["tournament"]] = awaiting_by_tournament.get(row["tournament"], 0) + 1

    tournaments = {
        tournament: {
            "new": new_by_tournament.get(tournament, 0),
            "unread": unread_by_tournament.get(tournament, 0),
            "awaiting": awaiting_by_tournament.get(tournament, 0),
            "mine_unread": mine_by_tournament.get(tournament, 0),
            "actions": (
                new_by_tournament.get(tournament, 0)
                + unread_by_tournament.get(tournament, 0)
                + awaiting_by_tournament.get(tournament, 0)
            ),
        }
        for tournament in {*TOURNAMENTS, *new_by_tournament, *unread_by_tournament, *awaiting_by_tournament}
    }
    return {
        "latest": service.tickets.latest_ids_by_tournament(),
        "tournaments": tournaments,
        # Сумма по обоим контурам. Значки берут разбивку из `tournaments`, а это
        # остаётся ответом на вопрос «сколько всего ждёт меня» — он нужен там,
        # где турнир не выбран.
        "mine_unread": sum(r["unread"] for r in unread_rows if r["assigned_cm_id"] == user.id),
        "unread_by_ticket": unread_by_ticket,
    }


@router.get("/history")
def ticket_history(
    q: str | None = Query(default=None, max_length=200),
    category: str | None = None,
    platform: Literal["telegram", "discord"] | None = None,
    tournament: str | None = None,
    date_from: str | None = None,   # local YYYY-MM-DD
    date_to: str | None = None,
    offset: int = Query(default=0, ge=0),
    user: User = Depends(require_staff),
    service: TicketService = Depends(get_service),
    settings: Settings = Depends(get_settings),
) -> dict:
    """Searchable archive of closed tickets (last ~6 months). Both roles."""
    if category and not is_valid_category(category):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="неизвестная категория")
    scoped = tournament_filter(tournament, user)
    since_iso, until_iso = _local_day_range(date_from, date_to, settings.report_timezone_offset_hours)
    query = (q or "").strip() or None
    rows = service.tickets.search_closed(
        query=query, category=category, platform=platform, tournament=scoped,
        since_iso=since_iso, until_iso=until_iso,
        limit=_HISTORY_PAGE + 1, offset=offset,  # +1 to detect another page
    )
    has_more = len(rows) > _HISTORY_PAGE
    return {
        "tickets": [history_row_dict(t) for t in rows[:_HISTORY_PAGE]],
        "has_more": has_more,
        "categories": list(TICKET_CATEGORIES),
    }


@router.get("")
def list_tickets(
    scope: Literal["all", "mine", "unassigned", "unauthorized"] = "all",
    tournament: str | None = None,
    q: str | None = Query(default=None, max_length=200),
    user: User = Depends(require_staff),
    service: TicketService = Depends(get_service),
) -> dict:
    """Открытые обращения. `q` ищет по коду, нику и тексту переписки — менеджер
    чаще помнит фразу из разговора, чем номер заявки.

    `scope=unauthorized` — обращения от незарегистрированных: их нет в очереди
    и в статистике, но написанное человеком должно быть видно.
    """
    scoped = tournament_filter(tournament, user)
    tickets = service.tickets.list_tickets(scope=scope, cm_id=user.id, tournament=scoped, query=q)
    approved = _approved_keys(service)
    last = service.tickets.last_messages([t.id for t in tickets])
    rows = []
    for ticket in tickets:
        row = ticket_dict(ticket, approved)
        row.update(_preview(last.get(ticket.id)))
        rows.append(row)
    return {"tickets": rows}


@router.get("/{ticket_id}")
def get_ticket(
    ticket_id: int,
    request: Request,
    user: User = Depends(require_staff),
    service: TicketService = Depends(get_service),
) -> dict:
    ticket = service.tickets.get_by_id(ticket_id)
    if ticket is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="ticket not found")
    messages = service.tickets.get_messages(ticket_id)
    if user.role == "cm":
        # Opening the conversation is what marks it read; the dialog re-polls this
        # endpoint every few seconds, so it stays read while the CM looks at it.
        service.tickets.mark_read(user.id, ticket_id)
    history = service.tickets.user_history(
        ticket.platform, ticket.external_user_id, ticket.id, tournament=ticket.tournament
    )
    suggestions = getattr(request.app.state, "suggestions", None)
    draft = suggestions.pending_for_ticket(ticket_id) if suggestions else None
    return {
        "ticket": ticket_dict(ticket, _approved_keys(service)),
        "messages": [message_dict(m) for m in messages],
        "history": [history_dict(t) for t in history],
        # Предложение ИИ, по которому менеджер ещё не решил (фаза 2).
        # Предложение ИИ, по которому менеджер ещё не решил (фаза 2).
        # script_title заполнен — это утверждённый готовый ответ, и уйдёт он
        # целиком, вместе с картинкой, а не тем текстом, что виден в карточке.
        "suggestion": {
            "id": draft["id"], "action": draft["action"], "reply": draft["reply"],
            "confidence": draft["confidence"], "reason": draft["reason"],
            "script_title": _suggested_script_title(request, draft),
        } if draft else None,
    }


@router.post("/{ticket_id}/claim")
def claim_ticket(
    ticket_id: int,
    cm: User = Depends(require_cm_on_shift),
    service: TicketService = Depends(get_service),
) -> dict:
    ticket = service.claim(ticket_id, cm.id)
    if ticket is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="ticket not found")
    return {"ticket": ticket_dict(ticket)}


@router.post("/{ticket_id}/discard")
def discard_ticket(
    ticket_id: int,
    cm: User = Depends(require_cm_on_shift),
    service: TicketService = Depends(get_service),
) -> dict:
    """Признать обращение флудом: убрать из очереди и из статистики.

    Уже закрытое или убранное — 409: менеджер должен видеть, что действие не
    сработало, а не думать, что убрал обращение.
    """
    ticket = service.discard(ticket_id, cm.id)
    if ticket is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Обращение уже закрыто или убрано — обновите список.",
        )
    return {"ticket": ticket_dict(ticket)}


@router.post("/{ticket_id}/release")
def release_ticket(
    ticket_id: int,
    cm: User = Depends(require_cm_on_shift),
    service: TicketService = Depends(get_service),
) -> dict:
    """Отказаться от обращения — вернуть его в общий пул.

    Отдать можно только своё: чужой тикет так не отберёшь. Отказ от уже
    отданного — 409, а не тихий успех: менеджер должен видеть, что тикет уже
    не за ним, а не думать, что действие сработало.
    """
    ticket = service.release(ticket_id, cm.id)
    if ticket is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Обращение уже не за вами — обновите список.",
        )
    return {"ticket": ticket_dict(ticket)}


@router.post("/{ticket_id}/reply")
def reply_ticket(
    ticket_id: int,
    payload: ReplyPayload,
    cm: User = Depends(require_cm_on_shift),
    service: TicketService = Depends(get_service),
) -> dict:
    try:
        ticket = service.reply(ticket_id, cm.id, payload.text)
    except ChannelNotConfiguredError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc))
    except TicketClosedError as exc:
        raise _closed_conflict(exc) from exc
    if ticket is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="ticket not found")
    return {"ticket": ticket_dict(ticket)}


@router.post("/{ticket_id}/reply-media")
async def reply_media(
    ticket_id: int,
    file: UploadFile = File(...),
    caption: str = Form(""),
    cm: User = Depends(require_cm_on_shift),
    service: TicketService = Depends(get_service),
) -> dict:
    content = await file.read()
    if not content:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="empty file")
    if len(content) > _MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail="file too large (max 20MB)")
    try:
        ticket = service.reply_media(
            ticket_id, cm.id, content,
            file.filename or "file", file.content_type or "application/octet-stream",
            caption.strip() or None,
        )
    except ChannelNotConfiguredError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc))
    except TicketClosedError as exc:
        raise _closed_conflict(exc) from exc
    if ticket is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="ticket not found")
    return {"ticket": ticket_dict(ticket, _approved_keys(service))}


@router.post("/{ticket_id}/reply-script")
def reply_script(
    ticket_id: int,
    payload: ReplyScriptPayload,
    request: Request,
    cm: User = Depends(require_cm_on_shift),
    service: TicketService = Depends(get_service),
) -> dict:
    """Send a whole script (text + optional inline image) to the ticket as a
    consecutive-message sequence."""
    script = request.app.state.scripts.get(payload.script_id)
    if script is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="скрипт не найден")
    if script["kind"] != "script":
        # A regulation is an internal instruction — never send one to a user.
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="регламент нельзя отправить пользователю")
    image = None
    if script["image_media_id"]:
        path = request.app.state.media.find(script["image_media_id"])
        if path is not None:
            mime = mimetypes.guess_type(path.name)[0] or "image/png"
            image = (path.read_bytes(), path.name, mime)
    try:
        ticket = service.reply_script(ticket_id, cm.id, script["content"], image)
    except ChannelNotConfiguredError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc))
    except TicketClosedError as exc:
        raise _closed_conflict(exc) from exc
    if ticket is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="ticket not found")
    return {"ticket": ticket_dict(ticket)}


@router.delete("/{ticket_id}/messages/{message_id}")
def delete_message(
    ticket_id: int,
    message_id: int,
    user: User = Depends(require_cm_on_shift),
    service: TicketService = Depends(get_service),
) -> dict:
    """Убрать свой ответ из переписки с пользователем.

    Только менеджер и только своё: супервайзер в диалог не вмешивается, а чужой
    ответ — это чужая работа и чужая статистика.
    """
    try:
        service.delete_own_message(ticket_id, message_id, user.id)
    except MessageDeleteError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    ticket = service.tickets.get_by_id(ticket_id)
    return {"messages": [message_dict(m) for m in service.tickets.get_messages(ticket_id)],
            "ticket": ticket_dict(ticket, _approved_keys(service)) if ticket else None}


@router.post("/{ticket_id}/close")
def close_ticket(
    ticket_id: int,
    payload: ClosePayload | None = None,
    cm: User = Depends(require_cm_on_shift),
    service: TicketService = Depends(get_service),
) -> dict:
    category = payload.category if payload else None
    if not is_valid_category(category):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="неизвестная категория")
    try:
        ticket = service.close(ticket_id, cm.id, category)
    except CloseRefused as exc:
        code, detail = _CLOSE_REFUSED[exc.reason]
        raise HTTPException(status_code=code, detail=detail) from exc
    if ticket is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="ticket not found")
    return {"ticket": ticket_dict(ticket)}


class SuggestionOutcomePayload(BaseModel):
    outcome: Literal["accepted", "edited", "rejected"]


def _suggested_script_title(request: Request, draft: dict) -> str | None:
    """Заголовок выбранного скрипта — чтобы менеджер видел, что уйдёт готовый
    ответ, а не сочинение модели."""
    script_id = draft.get("script_id")
    if not script_id:
        return None
    script = request.app.state.scripts.get(int(script_id))
    return script["title"] if script and script["kind"] == "script" else None


def _suggested_script(request: Request, draft: dict):
    """(текст, картинка) выбранного моделью скрипта — или None, если его нет."""
    script_id = draft.get("script_id")
    if not script_id:
        return None
    script = request.app.state.scripts.get(int(script_id))
    if script is None or script["kind"] != "script":
        return None
    image = None
    if script["image_media_id"]:
        path = request.app.state.media.find(script["image_media_id"])
        if path is not None:
            mime = mimetypes.guess_type(path.name)[0] or "image/png"
            image = (path.read_bytes(), path.name, mime)
    return script["content"], image


@router.post("/{ticket_id}/suggestion/{suggestion_id}")
def decide_suggestion(
    ticket_id: int,
    suggestion_id: int,
    payload: SuggestionOutcomePayload,
    request: Request,
    cm: User = Depends(require_cm_on_shift),
    service: TicketService = Depends(get_service),
) -> dict:
    """Вердикт менеджера по черновику ИИ. `accepted` дополнительно отправляет его
    пользователю — доля accepted и есть измеримая точность модели."""
    suggestions = getattr(request.app.state, "suggestions", None)
    if suggestions is None:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="черновики выключены")
    draft = suggestions.get(suggestion_id)
    if draft is None or draft["ticket_id"] != ticket_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="черновик не найден")
    if draft["action"] != "answer" and payload.outcome in ("accepted", "edited"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="ИИ не предложил текст ответа")

    ticket = None
    if payload.outcome == "accepted":
        try:
            # Модель выбрала утверждённую формулировку — отправляем скрипт
            # целиком, вместе с картинкой. Пересказ текстом потерял бы и то,
            # и другое: картинку пересказать нельзя в принципе.
            script = _suggested_script(request, draft)
            if script is not None:
                content, image = script
                ticket = service.reply_script(ticket_id, cm.id, content, image)
            else:
                ticket = service.reply(ticket_id, cm.id, draft["reply"])
        except ChannelNotConfiguredError as exc:
            raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc))
        except TicketClosedError as exc:
            raise _closed_conflict(exc) from exc
        if ticket is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="ticket not found")

    suggestions.decide(suggestion_id, payload.outcome, cm.id)
    return {"ticket": ticket_dict(ticket) if ticket else None, "outcome": payload.outcome}
