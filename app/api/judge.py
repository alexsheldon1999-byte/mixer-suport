"""Вопросы КМ судьям.

Права:
* КМ с открытой сменой — задаёт, уточняет и отменяет вопросы по обращению,
  которое ведёт сам;
* судья — очередь вопросов, узкий контекст обращения (только по вопросу),
  ответ, подтверждение замечаний; ко всем остальным тикетам доступа нет;
* супервайзер — просмотр, отмена, настройки; отвечать за судью не может.

Контекст обращения для судьи собирается своим сериализатором, а не через
GET /api/tickets/{id}: туда судья не допускается. Вложения показываются
только метаданными — файлы судье не положены (см. app/api/media.py).
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field

from app.api.deps import (
    current_user, get_presence, get_service, get_settings_repo, require_staff, require_superuser,
)
from app.models import User
from app.services.judge import (
    ANSWER_MAX, DEFAULTS, OVERDUE_LIMITS, QUESTION_MAX, REASON_MAX, SETTING_ALLOWLIST, SETTING_CHATS,
    SETTING_ENABLED, SETTING_OVERDUE, SETTING_OVERDUE_NOTIFY, SETTING_TELEGRAM, JudgeError, JudgeService,
    compute_breakdown,
)
from app.services.tickets import TicketService
from app.services.tournaments import is_valid_tournament
from app.storage.cm_shifts import CmShiftRepository
from app.storage.db import utc_now_iso
from app.storage.settings import SettingsRepository

router = APIRouter(prefix="/api")

_STATUS = {
    "disabled": status.HTTP_409_CONFLICT,
    "not_found": status.HTTP_404_NOT_FOUND,
    "not_open": status.HTTP_409_CONFLICT,
    "not_owner": status.HTTP_403_FORBIDDEN,
    "no_first_response": status.HTTP_409_CONFLICT,
    "already_open": status.HTTP_409_CONFLICT,
    "bad_parent": status.HTTP_409_CONFLICT,
    "already_answered": status.HTTP_409_CONFLICT,
    "cancelled": status.HTTP_409_CONFLICT,
    "forbidden": status.HTTP_403_FORBIDDEN,
    "too_long": 422,
    "empty": 422,
    "not_mock": status.HTTP_409_CONFLICT,
}


def get_judge(request: Request) -> JudgeService:
    return request.app.state.judge


def _raise(exc: JudgeError) -> HTTPException:
    return HTTPException(status_code=_STATUS.get(exc.code, 400), detail=exc.message)


def require_judge(user: User = Depends(current_user)) -> User:
    if user.role != "judge":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="judge role required")
    return user


def require_judge_view(user: User = Depends(current_user)) -> User:
    """Судья или супервайзер (контроль очереди). Аналитику — нет."""
    if user.role not in ("judge", "superuser"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="judge role required")
    return user


def require_cm_or_super(
    user: User = Depends(current_user),
    shifts: CmShiftRepository = Depends(get_presence),
) -> User:
    if user.role == "superuser":
        return user
    if user.role != "cm":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="cm role required")
    if shifts.current(user.id) is None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Смена не открыта.")
    return user


def require_cm_on_shift_strict(user: User = Depends(require_cm_or_super)) -> User:
    if user.role != "cm":
        # Супервайзер не становится автором вопроса КМ.
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="cm role required")
    return user


class QuestionPayload(BaseModel):
    question: str = Field(..., min_length=1, max_length=QUESTION_MAX)
    # Ключ повтора: двойной клик и ретрай сети с тем же ключом дают тот же вопрос.
    idempotency_key: str | None = Field(None, min_length=8, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")


class AnswerPayload(BaseModel):
    answer: str = Field(..., min_length=1, max_length=ANSWER_MAX)


class ReasonPayload(BaseModel):
    reason: str = Field(..., min_length=3, max_length=REASON_MAX)


class ChatConfig(BaseModel):
    chat_id: str = Field(..., pattern=r"^-?\d{3,20}$")
    thread_id: int | None = Field(None, ge=1)


class JudgeSettingsPayload(BaseModel):
    enabled: bool | None = None
    telegram_enabled: bool | None = None
    chats: dict[str, ChatConfig] | None = None
    remark_allowlist: list[str] | None = Field(None, max_length=200)
    overdue_minutes: int | None = Field(None, ge=OVERDUE_LIMITS[0], le=OVERDUE_LIMITS[1])
    overdue_notify: bool | None = None


class MockUpdatePayload(BaseModel):
    tournament: str
    update: dict


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _waited(row: dict, now: datetime) -> int:
    start = datetime.fromisoformat(row["created_at_utc"])
    end_value = row.get("answered_at_utc") or row.get("cancelled_at_utc")
    end = datetime.fromisoformat(end_value) if end_value else now
    return max(0, round((end - start).total_seconds()))


def _request_view(judge: JudgeService, rows: list[dict]) -> list[dict]:
    extra = judge.repo.details([r["id"] for r in rows])
    now = judge.clock()
    return [{**row, **extra[row["id"]], "waited_seconds": _waited(row, now)} for row in rows]


def _ticket_context(service: TicketService, ticket_id: int) -> dict | None:
    """Узкий контекст обращения для судьи: шапка и переписка без файлов."""
    ticket = service.tickets.get_by_id(ticket_id)
    if ticket is None:
        return None
    messages = [
        {
            "id": m.id, "direction": m.direction, "author_type": m.author_type, "text": m.text,
            "created_at_utc": m.created_at_utc,
            # Только что было вложение и какое — сам файл судье не отдаётся.
            "attachments": [{k: a.get(k) for k in ("type", "file_name", "duration") if a.get(k) is not None}
                            for a in m.attachments],
        }
        for m in service.tickets.get_messages(ticket_id) if not m.deleted_at_utc
    ]
    return {
        "id": ticket.id, "ticket_code": ticket.ticket_code, "tournament": ticket.tournament,
        "platform": ticket.platform, "source": ticket.source, "status": ticket.status,
        "display_name": ticket.display_name, "external_username": ticket.external_username,
        "created_at_utc": ticket.created_at_utc, "closed_at_utc": ticket.closed_at_utc,
        "messages": messages,
    }


# ------------------------------------------------------------------ КМ
@router.post("/tickets/{ticket_id}/judge-requests", status_code=status.HTTP_201_CREATED)
def ask_judges(
    ticket_id: int,
    payload: QuestionPayload,
    cm: User = Depends(require_cm_on_shift_strict),
    judge: JudgeService = Depends(get_judge),
) -> dict:
    try:
        request, created = judge.create(ticket_id, cm.id, payload.question, payload.idempotency_key)
    except JudgeError as exc:
        raise _raise(exc) from exc
    return {"request": _request_view(judge, [request])[0], "created": created}


@router.get("/tickets/{ticket_id}/judge-requests")
def ticket_judge_requests(
    ticket_id: int,
    user: User = Depends(require_staff),
    judge: JudgeService = Depends(get_judge),
) -> dict:
    rows = judge.repo.for_ticket(ticket_id)
    if user.role == "cm":
        # Блок открыт — ответы по этому обращению просмотрены.
        judge.repo.mark_read_for_ticket(ticket_id, user.id, utc_now_iso())
    return {"requests": _request_view(judge, rows), "enabled": judge.config().enabled}


@router.get("/tickets/{ticket_id}/time-breakdown")
def ticket_time_breakdown(
    ticket_id: int,
    _user: User = Depends(require_staff),
    service: TicketService = Depends(get_service),
    judge: JudgeService = Depends(get_judge),
) -> dict:
    """Предварительный расчёт: время жизни, ожидание судей, время без пауз.
    Только чтение — KPI и выплаты не меняются."""
    ticket = service.tickets.get_by_id(ticket_id)
    if ticket is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="ticket not found")
    return judge.time_breakdown({"id": ticket.id, "status": ticket.status,
                                 "created_at_utc": ticket.created_at_utc, "closed_at_utc": ticket.closed_at_utc})


@router.post("/judge-requests/{request_id}/cancel")
def cancel_request(
    request_id: int,
    payload: ReasonPayload,
    user: User = Depends(require_cm_or_super),
    judge: JudgeService = Depends(get_judge),
) -> dict:
    try:
        judge.cancel(request_id, user, payload.reason)
    except JudgeError as exc:
        raise _raise(exc) from exc
    return {"request": _request_view(judge, [judge.repo.get(request_id)])[0]}


@router.post("/judge-requests/{request_id}/clarify", status_code=status.HTTP_201_CREATED)
def clarify_request(
    request_id: int,
    payload: QuestionPayload,
    cm: User = Depends(require_cm_on_shift_strict),
    judge: JudgeService = Depends(get_judge),
) -> dict:
    parent = judge.repo.get(request_id)
    if parent is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="вопрос не найден")
    try:
        request, created = judge.create(parent["ticket_id"], cm.id, payload.question,
                                        payload.idempotency_key, parent_id=request_id)
    except JudgeError as exc:
        raise _raise(exc) from exc
    return {"request": _request_view(judge, [request])[0], "created": created}


# ------------------------------------------------------------ уведомления
@router.get("/judge-requests/notifications")
def notifications(
    unread: bool = True,
    user: User = Depends(current_user),
    judge: JudgeService = Depends(get_judge),
) -> dict:
    if user.role not in ("cm", "judge", "superuser"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="forbidden")
    rows, count = judge.repo.notifications(user.id, unread_only=unread)
    return {"notifications": rows, "unread": count}


@router.post("/judge-requests/notifications/{notification_id}/read")
def read_notification(
    notification_id: int,
    user: User = Depends(current_user),
    judge: JudgeService = Depends(get_judge),
) -> dict:
    if not judge.repo.mark_notification_read(notification_id, user.id, utc_now_iso()):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="уведомление не найдено")
    return {"ok": True}


# ------------------------------------------------------------ настройки
def _settings_view(judge: JudgeService) -> dict:
    return {**judge.config().as_dict(), "transport_mode": judge.mode, "defaults": DEFAULTS,
            "overdue_limits": OVERDUE_LIMITS, "problems": judge.repo.outbox_problems()}


@router.get("/judge-requests/settings")
def judge_settings(_su: User = Depends(require_superuser), judge: JudgeService = Depends(get_judge)) -> dict:
    return _settings_view(judge)


@router.patch("/judge-requests/settings")
def update_judge_settings(
    payload: JudgeSettingsPayload,
    su: User = Depends(require_superuser),
    repo: SettingsRepository = Depends(get_settings_repo),
    judge: JudgeService = Depends(get_judge),
) -> dict:
    if payload.chats is not None:
        unknown = [t for t in payload.chats if not is_valid_tournament(t)]
        if unknown:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"неизвестный турнир: {unknown[0]}")
    allow = None
    if payload.remark_allowlist is not None:
        allow = [x.strip() for x in payload.remark_allowlist if x.strip()]
        if any(not x.lstrip("-").isdigit() for x in allow):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="ID Telegram — только числа")
    for key, value in (
        (SETTING_ENABLED, payload.enabled),
        (SETTING_TELEGRAM, payload.telegram_enabled),
        (SETTING_CHATS, {t: c.model_dump() for t, c in payload.chats.items()} if payload.chats is not None else None),
        (SETTING_ALLOWLIST, allow),
        (SETTING_OVERDUE, payload.overdue_minutes),
        (SETTING_OVERDUE_NOTIFY, payload.overdue_notify),
    ):
        if value is not None:
            repo.set(key, value, su.id)
    return _settings_view(judge)


@router.post("/judge-requests/outbox/{job_id}/retry")
def retry_publication(job_id: int, su: User = Depends(require_superuser),
                      judge: JudgeService = Depends(get_judge)) -> dict:
    # Часы сервиса, а не системные: очередь сравнивает сроки по ним же.
    if not judge.repo.retry_outbox(job_id, actor=su.id, now=judge.clock().isoformat()):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail="Повторить можно только окончательно неудавшуюся публикацию.")
    return {"ok": True}


# ------------------------------------------------------------ mock Telegram
@router.get("/judge-requests/mock/telegram")
def mock_telegram_log(_su: User = Depends(require_superuser), judge: JudgeService = Depends(get_judge)) -> dict:
    """Что «ушло» в служебную группу в режиме mock. В других режимах — 409."""
    if judge.mock is None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Доступно только при JUDGE_TELEGRAM_MODE=mock.")
    return {"sent": judge.mock.sent}


@router.post("/judge-requests/mock/telegram-update")
def mock_telegram_update(payload: MockUpdatePayload, _su: User = Depends(require_superuser),
                         judge: JudgeService = Depends(get_judge)) -> dict:
    """Имитация входящего update из служебной группы (например, реплая на
    ответ судьи). Идёт тем же обработчиком, что и настоящий."""
    try:
        consumed = judge.mock_update(payload.tournament, payload.update)
    except JudgeError as exc:
        raise _raise(exc) from exc
    return {"consumed": consumed}


# ------------------------------------------------------------ судьи
@router.get("/judge-requests")
def judge_queue(
    view: Literal["new", "open", "answered", "remarks", "all"] = "open",
    request_tournament: str | None = None,
    order: Literal["desc", "asc"] = "desc",
    user: User = Depends(require_judge_view),
    judge: JudgeService = Depends(get_judge),
) -> dict:
    """Очередь вопросов. Турнир — отдельным явным параметром: общий
    переключатель контура панели судьи не касается.

    Граница доступа: ограничений судей по турнирам в системе нет (проверка
    игроков у судьи сквозная), поэтому судья видит вопросы всех турниров."""
    if request_tournament and not is_valid_tournament(request_tournament):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="неизвестный турнир")
    rows = judge.repo.queue(user_id=user.id, view=view, tournament=request_tournament or None, order=order)
    return {"requests": _request_view(judge, rows)}


@router.get("/judge-requests/{request_id}")
def judge_request_detail(
    request_id: int,
    user: User = Depends(require_judge_view),
    judge: JudgeService = Depends(get_judge),
    service: TicketService = Depends(get_service),
) -> dict:
    request = judge.repo.get(request_id)
    if request is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="вопрос не найден")
    if user.role == "judge":
        judge.repo.mark_viewed(request_id, user.id, utc_now_iso())
    thread = judge.repo.for_ticket(request["ticket_id"])
    return {
        "request": _request_view(judge, [request])[0],
        # Все раунды по обращению — чтобы судья видел, о чём спрашивали раньше.
        "thread": _request_view(judge, thread),
        "events": judge.repo.events(request_id),
        "publications": judge.repo.outbox_state(request_id),
        # null — обращение удалено по сроку хранения; история вопроса осталась.
        "ticket": _ticket_context(service, request["ticket_id"]),
    }


@router.post("/judge-requests/{request_id}/answer")
def answer_request(
    request_id: int,
    payload: AnswerPayload,
    user: User = Depends(require_judge),
    judge: JudgeService = Depends(get_judge),
) -> dict:
    try:
        answer = judge.answer(request_id, user.id, payload.answer)
    except JudgeError as exc:
        raise _raise(exc) from exc
    return {"answer": answer, "request": _request_view(judge, [judge.repo.get(request_id)])[0]}


@router.post("/judge-remarks/{remark_id}/acknowledge")
def acknowledge_remark(
    remark_id: int,
    user: User = Depends(require_judge),
    judge: JudgeService = Depends(get_judge),
) -> dict:
    """Подтвердить замечание может автор ответа; замещающий — только если его
    назначил супервайзер или автор отключён. Проверка — на сервере, по связи
    замечание → ответ → судья, а не по данным запроса."""
    outcome = judge.repo.acknowledge_remark(remark_id, judge_id=user.id, now=utc_now_iso())
    if outcome == "not_found":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="замечание не найдено")
    if outcome == "forbidden":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="Замечание адресовано автору ответа. Подтвердить его может он "
                                   "или назначенный супервайзером замещающий судья.")
    return {"acknowledged": outcome == "acknowledged"}


class DelegatePayload(BaseModel):
    judge_id: int
    reason: str = Field(..., min_length=3, max_length=REASON_MAX)


@router.post("/judge-remarks/{remark_id}/delegate")
def delegate_remark(
    remark_id: int,
    payload: DelegatePayload,
    su: User = Depends(require_superuser),
    judge: JudgeService = Depends(get_judge),
) -> dict:
    """Назначить замещающего судью для подтверждения замечания (автор в
    отпуске и т. п.). Причина и автор назначения пишутся в журнал."""
    outcome = judge.repo.delegate_remark(remark_id, delegate_id=payload.judge_id, actor=su.id,
                                         reason=payload.reason.strip(), now=utc_now_iso())
    if outcome == "not_found":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="замечание не найдено")
    if outcome == "already":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Замечание уже подтверждено.")
    if outcome == "bad_delegate":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Замещающий — действующий судья.")
    return {"delegated": True}


__all__ = ["router", "compute_breakdown"]
