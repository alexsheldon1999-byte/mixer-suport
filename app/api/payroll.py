from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field

from app.api.deps import (
    current_user, get_ledger, get_presence, get_service, get_settings_repo, get_users,
    require_superuser,
)
from app.core.config import Settings, get_settings
from app.models import User
from app.api.engagement import get_checks
from app.services.engagement import summarize as summarize_engagement
from app.services.kpi import VERDICTS
from app.services.sla_analytics import analyse, compare, previous_window, to_csv, totals
from app.services.sla_ledger import rebuild, refresh_open, revaluate
from app.services.tickets import TicketService
from app.storage.engagement import EngagementRepository
from app.storage.ticket_sla import DIMENSIONS, TicketSlaRepository
from app.storage.db import utc_now_iso
from app.storage.users import UserRepository
from app.services.payroll import (
    DEFAULTS, SETTING_BELOW_SHARE, SETTING_BONUS, SETTING_BORDERLINE, SETTING_BREACH,
    SETTING_ENGAGEMENT, SETTING_FIRST_RESPONSE, SETTING_RATE, SETTING_RESOLUTION,
    SETTING_THRESHOLD, SETTING_TIERS,
    read_settings, rules_of, summarize,
)
from app.storage.cm_shifts import CmShiftRepository
from app.storage.settings import SettingsRepository

router = APIRouter(prefix="/api/stats")

# Пресеты периода. Календарные границы считаются в отчётном часовом поясе,
# иначе смена, сданная в 02:00 по Москве, попадала бы во вчерашний день.
PERIODS = {"week": 7, "month": 30, "quarter": 90}


class PayoutTier(BaseModel):
    """Ступень шкалы: от какого KPI платится какая доля ставки."""

    percent: float = Field(..., ge=0, le=100)
    share: float = Field(..., ge=0, le=1)


class PayrollSettingsPayload(BaseModel):
    """Частичное изменение: не присланное поле остаётся как было.

    Иначе панель со старой сборкой, не знающая про пороги SLA, молча сбросила
    бы их к значениям регламента при сохранении ставки.
    """

    rate_rub: float | None = Field(None, ge=0, le=1_000_000)
    bonus_rub: float | None = Field(None, ge=0, le=1_000_000)
    high_load_tickets: int | None = Field(None, ge=0, le=1000)
    below_share: float | None = Field(None, ge=0, le=1)
    # Пороги SLA: десять секунд — нижняя разумная граница, сутки — верхняя.
    first_response_seconds: int | None = Field(None, ge=10, le=86_400)
    resolution_seconds: int | None = Field(None, ge=10, le=86_400)
    borderline_seconds: int | None = Field(None, ge=0, le=86_400)
    breach_percent: float | None = Field(None, ge=0, le=100)
    payout_tiers: list[PayoutTier] | None = Field(None, min_length=1, max_length=10)
    engagement_target_seconds: int | None = Field(None, ge=10, le=86_400)


def _bounds(period: str, settings: Settings) -> tuple[str, str]:
    days = PERIODS.get(period)
    if days is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="неизвестный период")
    tz = timezone(timedelta(hours=settings.report_timezone_offset_hours))
    now = datetime.now(tz)
    end = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    start = end - timedelta(days=days)
    return start.astimezone(timezone.utc).isoformat(), end.astimezone(timezone.utc).isoformat()


@router.get("/shifts")
def shifts_stats(
    period: str = "week",
    cm_id: int | None = None,
    _user: User = Depends(require_superuser),
    shifts: CmShiftRepository = Depends(get_presence),
    repo: SettingsRepository = Depends(get_settings_repo),
    settings: Settings = Depends(get_settings),
) -> dict:
    """Развёрнутая статистика по сменам: KPI, выплаты, нарушения SLA.

    Менеджер видит только свои смены — чужие KPI и выплаты его не касаются.
    """
    since, until = _bounds(period, settings)
    rows = shifts.history(cm_id, limit=500, since=since, until=until)
    result = summarize(rows, read_settings(repo))
    result["period"] = {"key": period, "since_utc": since, "until_utc": until}
    return result


@router.patch("/payroll-settings")
def update_payroll_settings(
    payload: PayrollSettingsPayload,
    user: User = Depends(current_user),
    repo: SettingsRepository = Depends(get_settings_repo),
    ledger: TicketSlaRepository = Depends(get_ledger),
    shifts: CmShiftRepository = Depends(get_presence),
    service: TicketService = Depends(get_service),
) -> dict:
    """Ставка смены, пороги SLA и шкала выплаты. Правит только супервайзер:
    это и про деньги, и про оценку работы людей.

    После изменения порогов журнал пересобирается: в нём лежат уже посчитанные
    вердикты, и без пересборки статистика показывала бы старую оценку рядом с
    новыми правилами.
    """
    if user.role != "superuser":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="superuser role required")
    was = read_settings(repo)
    first = payload.first_response_seconds or was["first_response_seconds"]
    borderline = (
        was["borderline_seconds"] if payload.borderline_seconds is None else payload.borderline_seconds
    )
    # Запас «впритык» не может дотягивать до самого порога: иначе пограничным
    # окажется каждое обращение в норме, и подсветка перестанет что-то значить.
    if borderline >= first:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="запас «впритык» должен быть меньше порога первой реакции",
        )
    tiers = (
        None if payload.payout_tiers is None
        else [{"percent": tier.percent, "share": tier.share} for tier in payload.payout_tiers]
    )
    for key, value in (
        (SETTING_RATE, payload.rate_rub),
        (SETTING_BONUS, payload.bonus_rub),
        (SETTING_THRESHOLD, payload.high_load_tickets),
        (SETTING_BELOW_SHARE, payload.below_share),
        (SETTING_FIRST_RESPONSE, payload.first_response_seconds),
        (SETTING_RESOLUTION, payload.resolution_seconds),
        (SETTING_BORDERLINE, payload.borderline_seconds),
        (SETTING_BREACH, payload.breach_percent),
        (SETTING_TIERS, tiers),
        (SETTING_ENGAGEMENT, payload.engagement_target_seconds),
    ):
        if value is not None:
            repo.set(key, value, user.id)

    now = read_settings(repo)
    rebuilt = 0
    if any(was[key] != now[key] for key in
           ("first_response_seconds", "resolution_seconds", "borderline_seconds")):
        # Переоценка, а не пересборка: новый норматив меняет вердикт по уже
        # записанным обращениям. Собирать журнал заново нельзя — обращения,
        # успевшие стать перенесёнными, исчезли бы из закрытых смен.
        rebuilt = revaluate(ledger, rules_of(now))
    return {**now, "rebuilt_rows": rebuilt}


@router.get("/payroll-settings")
def payroll_settings(
    _user: User = Depends(require_superuser),
    repo: SettingsRepository = Depends(get_settings_repo),
) -> dict:
    return {**read_settings(repo), "defaults": DEFAULTS}


def _period_bounds(
    period: str, since: str | None, until: str | None, settings: Settings
) -> tuple[str, str]:
    """Пресет или произвольный диапазон дат (обе границы включительно)."""
    if period == "custom":
        if not since or not until:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="нужны обе даты")
        tz = timezone(timedelta(hours=settings.report_timezone_offset_hours))
        try:
            start = datetime.strptime(since, "%Y-%m-%d").replace(tzinfo=tz)
            end = datetime.strptime(until, "%Y-%m-%d").replace(tzinfo=tz) + timedelta(days=1)
        except ValueError:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="формат даты YYYY-MM-DD")
        if end <= start:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="конец раньше начала")
        return start.astimezone(timezone.utc).isoformat(), end.astimezone(timezone.utc).isoformat()
    return _bounds(period, settings)


def _csv_list(value):
    return [item for item in (value or "").split(",") if item] or None


def _flag(value):
    return None if value in (None, "", "any") else value in ("1", "true", "yes")


def _filters(args: dict) -> dict:
    """Разбор фильтров из строки запроса.

    Менеджеру принудительно оставляем только его строки: чужие KPI его не
    касаются, и подстановка чужого cm_id в адрес не должна помогать.
    """
    cms = [int(v) for v in (_csv_list(args.get("cm_ids")) or [])]
    priorities = [int(v) for v in (_csv_list(args.get("priorities")) or [])]
    return {
        "cm_ids": cms or None,
        "tournaments": _csv_list(args.get("tournaments")),
        "sources": _csv_list(args.get("sources")),
        "topics": _csv_list(args.get("topics")),
        "verdicts": _csv_list(args.get("verdicts")),
        "priorities": priorities or None,
        "ai_handled": _flag(args.get("ai_handled")),
        "borderline": _flag(args.get("borderline")),
    }


def _cm_names(users: UserRepository) -> dict:
    return {cm.id: cm.display_name or cm.username for cm in users.list_by_role("cm")}


def fresh_ledger(
    ledger: TicketSlaRepository = Depends(get_ledger),
    shifts: CmShiftRepository = Depends(get_presence),
    service: TicketService = Depends(get_service),
    repo: SettingsRepository = Depends(get_settings_repo),
) -> TicketSlaRepository:
    """Журнал вместе с идущими сменами.

    Без этого раздел статистики оставался пустым всю смену и наполнялся только
    после её закрытия — со стороны это выглядит как «ничего не считается».
    """
    refresh_open(ledger, service.tickets, shifts, utc_now_iso(), rules_of(read_settings(repo)))
    return ledger


@router.get("/sla")
def sla_stats(
    request: Request,
    period: str = "week",
    since: str | None = None,
    until: str | None = None,
    group: str = "topic",
    _user: User = Depends(require_superuser),
    ledger: TicketSlaRepository = Depends(fresh_ledger),
    users: UserRepository = Depends(get_users),
    settings: Settings = Depends(get_settings),
    repo: SettingsRepository = Depends(get_settings_repo),
) -> dict:
    """Гибкий срез журнала SLA: сводка, разбивки, графики и сравнение с
    предыдущим периодом такой же длины."""
    if group not in DIMENSIONS:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="неизвестное измерение")
    start, end = _period_bounds(period, since, until, settings)
    filters = _filters(dict(request.query_params))
    names = _cm_names(users)

    rows = ledger.query(since=start, until=end, **filters)
    result = analyse(
        rows, dimension=group, tz_offset=settings.report_timezone_offset_hours, names=names,
        rules=rules_of(read_settings(repo)),
    )

    # Прошлый период считается по тем же фильтрам, иначе сравнение бессмысленно.
    prev_since, prev_until = previous_window(start, end)
    previous = totals(ledger.query(since=prev_since, until=prev_until, **filters))
    result["comparison"] = compare(result["totals"], previous)
    result["period"] = {"key": period, "since_utc": start, "until_utc": end}
    result["group"] = group
    return result


@router.get("/sla/tickets")
def sla_tickets(
    request: Request,
    period: str = "week",
    since: str | None = None,
    until: str | None = None,
    limit: int = 300,
    _user: User = Depends(require_superuser),
    ledger: TicketSlaRepository = Depends(fresh_ledger),
    users: UserRepository = Depends(get_users),
    settings: Settings = Depends(get_settings),
) -> dict:
    """Таблица обращений по тем же фильтрам — провал из статистики в тикет."""
    start, end = _period_bounds(period, since, until, settings)
    rows = ledger.query(
        since=start, until=end, limit=min(limit, 1000), **_filters(dict(request.query_params))
    )
    names = _cm_names(users)
    return {
        "tickets": [{**row, "cm_name": names.get(row["cm_id"])} for row in rows],
        "verdicts": VERDICTS,
    }


@router.get("/sla/export")
def sla_export(
    request: Request,
    period: str = "week",
    since: str | None = None,
    until: str | None = None,
    _user: User = Depends(require_superuser),
    ledger: TicketSlaRepository = Depends(fresh_ledger),
    users: UserRepository = Depends(get_users),
    settings: Settings = Depends(get_settings),
) -> Response:
    start, end = _period_bounds(period, since, until, settings)
    rows = ledger.query(
        since=start, until=end, limit=100_000, **_filters(dict(request.query_params))
    )
    # BOM: без него Excel открывает кириллицу кракозябрами.
    body = "﻿" + to_csv(rows, _cm_names(users))
    return Response(
        content=body,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="sla.csv"'},
    )


@router.get("/sla/options")
def sla_options(
    _user: User = Depends(require_superuser),
    ledger: TicketSlaRepository = Depends(fresh_ledger),
    users: UserRepository = Depends(get_users),
) -> dict:
    """Чем наполнять фильтры: только значения, которые в журнале встречались."""
    return {
        "cms": [{"id": cm.id, "name": cm.display_name or cm.username} for cm in users.list_by_role("cm")],
        "tournaments": ledger.known_values("tournament"),
        "sources": ledger.known_values("source"),
        "topics": ledger.known_values("topic"),
        "verdicts": VERDICTS,
    }


@router.get("/engagement")
def engagement_stats(
    request: Request,
    period: str = "week",
    since: str | None = None,
    until: str | None = None,
    _user: User = Depends(require_superuser),
    checks: EngagementRepository = Depends(get_checks),
    users: UserRepository = Depends(get_users),
    settings: Settings = Depends(get_settings),
    repo: SettingsRepository = Depends(get_settings_repo),
) -> dict:
    """Как быстро менеджеры закрывают напоминание. Менеджер видит только себя."""
    start, end = _period_bounds(period, since, until, settings)
    return summarize_engagement(
        checks.rows(start, end, None), _cm_names(users),
        read_settings(repo)["engagement_target_seconds"],
    )


@router.post("/sla/rebuild")
def sla_rebuild(
    user: User = Depends(current_user),
    ledger: TicketSlaRepository = Depends(get_ledger),
    shifts: CmShiftRepository = Depends(get_presence),
    service: TicketService = Depends(get_service),
    repo: SettingsRepository = Depends(get_settings_repo),
) -> dict:
    """Пересобрать журнал по всем закрытым сменам — разовая операция перехода:
    смены, закрытые до его появления, иначе выпадут из статистики."""
    if user.role != "superuser":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="superuser role required")
    return {"rows": rebuild(ledger, service.tickets, shifts, rules_of(read_settings(repo)))}
