from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field

from app.api.deps import (
    get_daily_stats, get_service, get_sessions, get_totp, get_users, require_superuser,
    tournament_filter,
)
from app.api.tickets import ticket_dict
from app.core.config import Settings, get_settings
from app.core.security import generate_password, hash_password
from app.services.analytics import _bucket_keys, build_series, range_bounds
from app.services.tickets import TicketService
from app.models import User
from app.storage.daily_stats import DailyStatsRepository
from app.storage.sessions import SessionRepository
from app.storage.users import DuplicateUsernameError, UserRepository

router = APIRouter(prefix="/api/cms")


class CreateCmPayload(BaseModel):
    username: str = Field(..., min_length=3, max_length=64)
    password: str = Field(..., min_length=8, max_length=256)
    display_name: str = Field(..., min_length=1, max_length=120)
    # Менеджер инвайтов, аналитик данных и судья заводятся здесь же: отдельная
    # страница ради одного переключателя не нужна, а список учёток должен быть один.
    role: Literal["cm", "manager", "analyst", "judge"] = "cm"


class UpdateCmPayload(BaseModel):
    is_active: bool | None = None
    new_password: str | None = Field(default=None, min_length=8, max_length=256)
    # Devices the CM may stay logged in from; 0 = unlimited.
    max_sessions: int | None = Field(default=None, ge=0, le=20)


class ResetPasswordPayload(BaseModel):
    """Optional explicit password; omitted means "generate one"."""

    password: str | None = Field(default=None, min_length=8, max_length=256)


def _cm_info(user: User, active_sessions: int = 0) -> dict:
    return {
        "id": user.id,
        "username": user.username,
        "display_name": user.display_name,
        "is_active": user.is_active,
        "created_at_utc": user.created_at_utc,
        "max_sessions": user.max_sessions,
        "active_sessions": active_sessions,
        "password_set_at_utc": user.password_set_at_utc,
        # Роль нужна панели: у менеджера инвайтов нет ни смен, ни обращений,
        # и колонки про них ему рисовать нечем.
        "role": user.role,
    }


def _avg(values: list[float]) -> int | None:
    return round(sum(values) / len(values)) if values else None


def _reaction_seconds(row: dict) -> float:
    start = datetime.fromisoformat(row["created_at_utc"])
    end = datetime.fromisoformat(row["first_response_at_utc"])
    return (end - start).total_seconds()


@router.get("")
def list_cms(
    request: Request,
    tournament: str | None = None,
    su: User = Depends(require_superuser),
    users: UserRepository = Depends(get_users),
    sessions: SessionRepository = Depends(get_sessions),
    service: TicketService = Depends(get_service),
    settings: Settings = Depends(get_settings),
) -> dict:
    scoped = tournament_filter(tournament, su)
    now = datetime.now(timezone.utc)
    since, until = range_bounds("day", now, settings.report_timezone_offset_hours)

    open_counts = service.tickets.open_assigned_counts(tournament=scoped)
    closed_today = service.tickets.closed_counts(since, until, tournament=scoped)

    reaction_by_cm: dict[int, list[float]] = {}
    for row in service.tickets.reaction_rows(since, until, tournament=scoped):
        reaction_by_cm.setdefault(int(row["cm_id"]), []).append(_reaction_seconds(row))

    live = sessions.active_counts()
    roster = []
    # Менеджеры инвайтов идут тем же списком, но без смен и обращений: их
    # работа — промокоды, а учётку им заводит и закрывает тот же человек.
    # Аналитик данных и судья — там же и по той же причине: смен и обращений
    # у них нет.
    for role in ("manager", "analyst", "judge"):
        for user in users.list_by_role(role):
            roster.append({
                **_cm_info(user, live.get(user.id, 0)),
                "open_count": 0, "closed_today": 0, "avg_reaction_today_seconds": None,
            })
    support = users.list_by_role("cm")
    # Рейтинг — за всю историю и по всем турнирам, одним запросом на весь
    # список. Контур из ?tournament= на него не влияет намеренно.
    ratings = request.app.state.csat.ratings([cm.id for cm in support])
    for cm in support:
        rating = ratings[cm.id]
        roster.append({
            **_cm_info(cm, live.get(cm.id, 0)),
            "open_count": open_counts.get(cm.id, 0),
            "closed_today": closed_today.get(cm.id, 0),
            "avg_reaction_today_seconds": _avg(reaction_by_cm.get(cm.id, [])),
            "rating": {"average_rating": rating["average_rating"], "rating_count": rating["rating_count"]},
        })
    return {"cms": roster}


@router.post("", status_code=status.HTTP_201_CREATED)
def create_cm(
    payload: CreateCmPayload,
    su: User = Depends(require_superuser),
    users: UserRepository = Depends(get_users),
) -> dict:
    # Маркетинг в команде один: вторая такая учётка означала бы, что промокоды
    # разошлись по разным людям и «чей игрок» перестало быть однозначным.
    if payload.role == "manager" and users.list_by_role("manager"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Аккаунт маркетинга уже существует — он в системе один.",
        )
    try:
        user = users.create(
            username=payload.username,
            password_hash=hash_password(payload.password),
            role=payload.role,
            display_name=payload.display_name,
            created_by=su.id,
        )
    except DuplicateUsernameError:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="username already exists")
    return _cm_info(user)


@router.patch("/{cm_id}")
def update_cm(
    cm_id: int,
    payload: UpdateCmPayload,
    _su: User = Depends(require_superuser),
    users: UserRepository = Depends(get_users),
    sessions: SessionRepository = Depends(get_sessions),
) -> dict:
    _require_cm_account(cm_id, users)
    if payload.is_active is not None:
        users.set_active(cm_id, payload.is_active)
        if not payload.is_active:
            sessions.delete_for_user(cm_id)  # disabling an account logs it out now
    if payload.max_sessions is not None:
        users.set_max_sessions(cm_id, payload.max_sessions)
    if payload.new_password is not None:
        users.set_password(cm_id, hash_password(payload.new_password))
        sessions.delete_for_user(cm_id)
    return _cm_info(users.get_by_id(cm_id), sessions.active_count(cm_id))


@router.post("/{cm_id}/password")
def reset_cm_password(
    cm_id: int,
    payload: ResetPasswordPayload | None = None,
    _su: User = Depends(require_superuser),
    users: UserRepository = Depends(get_users),
    sessions: SessionRepository = Depends(get_sessions),
) -> dict:
    """Set a new password and return it **once**, so the superuser can hand it to
    the CM. Passwords are stored as scrypt hashes and can never be read back."""
    _require_cm_account(cm_id, users)
    password = (payload.password if payload else None) or generate_password()
    users.set_password(cm_id, hash_password(password))
    # A password change invalidates the devices logged in with the old one.
    sessions.delete_for_user(cm_id)
    return {"password": password, "cm": _cm_info(users.get_by_id(cm_id), 0)}


@router.delete("/{cm_id}/sessions")
def reset_cm_sessions(
    cm_id: int,
    _su: User = Depends(require_superuser),
    users: UserRepository = Depends(get_users),
    sessions: SessionRepository = Depends(get_sessions),
) -> dict:
    """Free every device slot — used when a CM lost a device or cleared cookies
    and would otherwise wait out the session TTL."""
    _require_cm_account(cm_id, users)
    dropped = sessions.delete_for_user(cm_id)
    return {"dropped": dropped, "cm": _cm_info(users.get_by_id(cm_id), 0)}


def _require_cm_account(cm_id: int, users: UserRepository) -> User:
    """Учётка сотрудника — поддержки, менеджера инвайтов или аналитика данных.

    Все заводит и обслуживает супервайзер в одном списке, поэтому и правятся
    они одинаково: пароль, доступ, число устройств.
    """
    target = users.get_by_id(cm_id)
    if target is None or target.role not in ("cm", "manager", "analyst", "judge"):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="cm not found")
    return target


@router.get("/{cm_id}/tickets")
def cm_closed_tickets(
    cm_id: int,
    range: Literal["day", "week"] = "day",
    tournament: str | None = None,
    su: User = Depends(require_superuser),
    users: UserRepository = Depends(get_users),
    service: TicketService = Depends(get_service),
    settings: Settings = Depends(get_settings),
) -> dict:
    _require_cm_account(cm_id, users)
    scoped = tournament_filter(tournament, su)
    now = datetime.now(timezone.utc)
    since, until = range_bounds(range, now, settings.report_timezone_offset_hours)
    tickets = service.tickets.closed_tickets(since, until, cm_id=cm_id, tournament=scoped)
    approved = service.registrations.approved_keys() if service.registrations else set()
    return {"tickets": [ticket_dict(t, approved) for t in tickets]}


def _aggregate_series(
    daily: DailyStatsRepository, cm_id: int, range_key: str, now: datetime, tz: int,
    tournament: str | None = None,
) -> dict:
    """Week/month series read from the long-lived daily aggregate (raw tickets
    may already be purged). tournament=None combines both."""
    days = _bucket_keys(range_key, now, tz)
    data = daily.series(cm_id, days, tournament=tournament)
    series = []
    total_secs = 0.0
    total_count = 0
    for day in days:
        row = data.get(day)
        avg = row["avg"] if row else None
        count = row["count"] if row else 0
        series.append({"bucket": day, "avg_reaction_seconds": avg, "count": count})
        if avg is not None and count:
            total_secs += avg * count
            total_count += count
    overall = round(total_secs / total_count) if total_count else None
    return {"series": series, "avg_reaction_seconds": overall, "count": total_count}


@router.get("/{cm_id}/stats")
def cm_stats(
    cm_id: int,
    range: Literal["day", "week", "month"] = "day",
    tournament: str | None = None,
    su: User = Depends(require_superuser),
    users: UserRepository = Depends(get_users),
    service: TicketService = Depends(get_service),
    daily: DailyStatsRepository = Depends(get_daily_stats),
    settings: Settings = Depends(get_settings),
) -> dict:
    cm = _require_cm_account(cm_id, users)
    scoped = tournament_filter(tournament, su)
    now = datetime.now(timezone.utc)
    tz = settings.report_timezone_offset_hours

    if range == "day":  # intraday, hourly — live tickets (today is never purged)
        since, until = range_bounds("day", now, tz)
        rows = service.tickets.reaction_rows(since, until, cm_id=cm_id, tournament=scoped)
        stats = build_series(rows, "day", now, tz)
    else:  # week/month — from the durable daily aggregate
        stats = _aggregate_series(daily, cm_id, range, now, tz, tournament=scoped)

    day_since, day_until = range_bounds("day", now, tz)
    closed_today = len(service.tickets.closed_tickets(day_since, day_until, cm_id=cm_id, tournament=scoped))

    return {"cm": _cm_info(cm), "range": range, "closed_today": closed_today, **stats}


@router.post("/{cm_id}/totp/reset")
def reset_totp(
    cm_id: int,
    _su: User = Depends(require_superuser),
    users: UserRepository = Depends(get_users),
    sessions: SessionRepository = Depends(get_sessions),
    totp=Depends(get_totp),
) -> dict:
    """Сбросить привязку приложения-аутентификатора.

    Единственный способ вернуть доступ человеку, потерявшему телефон. Заодно
    завершаются его сессии: иначе живая вкладка осталась бы работать, а смысл
    сброса как раз в том, что мы больше не знаем, у кого сейчас второй фактор.
    """
    target = _require_cm_account(cm_id, users)
    totp.reset(target.id)
    dropped = sessions.delete_for_user(target.id)
    return {"ok": True, "dropped_sessions": dropped}
