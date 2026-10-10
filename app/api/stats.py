from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends

from app.api.deps import (
    get_presence, get_service, require_cm, require_superuser, tournament_filter,
)
from app.core.config import Settings, get_settings
from app.services.analytics import average_reaction
from app.services.shifts import shift_bounds
from app.services.tickets import TicketService
from app.models import User
from app.storage.cm_shifts import CmShiftRepository

router = APIRouter(prefix="/api")


def _overview_bounds(settings: Settings) -> tuple[str, str]:
    now = datetime.now(timezone.utc)
    return shift_bounds(
        now,
        settings.report_timezone_offset_hours,
        settings.ticket_day_start_hour,
        settings.ticket_night_start_hour,
    )


@router.get("/overview/stats")
def overview_stats(
    tournament: str | None = None,
    su: User = Depends(require_superuser),
    service: TicketService = Depends(get_service),
    settings: Settings = Depends(get_settings),
) -> dict:
    scoped = tournament_filter(tournament, su)
    since, until = _overview_bounds(settings)
    summary = service.tickets.open_summary(tournament=scoped)
    closed_today = sum(service.tickets.closed_counts(since, until, tournament=scoped).values())
    avg_reaction_today = average_reaction(service.tickets.reaction_rows(since, until, tournament=scoped))
    return {
        "open": summary["open"],
        "unassigned": summary["unassigned"],
        "assigned": summary["assigned"],
        "closed_today": closed_today,
        "avg_reaction_today_seconds": avg_reaction_today,
    }


@router.get("/me/stats")
def my_stats(
    tournament: str | None = None,
    cm: User = Depends(require_cm),
    service: TicketService = Depends(get_service),
    shifts: CmShiftRepository = Depends(get_presence),
) -> dict:
    """Показатели менеджера — за его открытую смену.

    Не за сутки: сутки склеивали работу двух составов, и заступивший в 20:00
    видел в своём «закрыто» чужие дневные тикеты. Смена не открыта — считать
    нечего, панель так и показывает.
    """
    scoped = tournament_filter(tournament, cm)
    current = shifts.current(cm.id)
    open_count = service.tickets.open_assigned_counts(tournament=scoped).get(cm.id, 0)
    if current is None:
        return {
            "shift_open": False,
            "shift_started_at_utc": None,
            "open_count": open_count,
            "closed_shift": 0,
            "avg_reaction_shift_seconds": None,
        }

    since = current["opened_at_utc"]
    until = datetime.now(timezone.utc).isoformat()
    return {
        "shift_open": True,
        "shift_started_at_utc": since,
        "open_count": open_count,
        "closed_shift": service.tickets.closed_counts(since, until, tournament=scoped).get(cm.id, 0),
        "avg_reaction_shift_seconds": average_reaction(
            service.tickets.reaction_rows(since, until, cm_id=cm.id, tournament=scoped)
        ),
    }
