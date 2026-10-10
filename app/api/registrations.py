from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from app.api.deps import get_service, get_users, require_cm, require_cm_on_shift, tournament_filter
from app.models import User
from app.services.tickets import TicketService
from app.storage.registrations import RegistrationRepository
from app.storage.users import UserRepository

router = APIRouter(prefix="/api/registrations")

STATUSES = ("pending", "approved", "rejected")


def get_registrations(request: Request) -> RegistrationRepository:
    reg = getattr(request.app.state, "registrations", None)
    if reg is None:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="registrations disabled")
    return reg


def _request_dict(r: dict, decided_by: str | None = None) -> dict:
    return {
        "id": r["id"],
        "platform": r["platform"],
        "external_user_id": r["external_user_id"],
        "external_username": r["external_username"],
        "display_name": r["display_name"],
        "created_at_utc": r["registered_at_utc"],
        # По какому промокоду пришёл человек: менеджер поддержки видит это при
        # одобрении, а менеджер инвайтов — в своей статистике.
        "invite_code": r.get("invite_code"),
        # Кто и когда закрыл заявку — нужно только вкладкам обработанных.
        "status": r["status"],
        "decided_at_utc": r.get("decided_at_utc"),
        "decided_by": decided_by,
    }


@router.get("")
def list_pending(
    tournament: str | None = None,
    status_filter: str = Query("pending", alias="status"),
    cm: User = Depends(require_cm),
    reg: RegistrationRepository = Depends(get_registrations),
    users: UserRepository = Depends(get_users),
) -> dict:
    if status_filter not in STATUSES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="unknown status")
    scoped = tournament_filter(tournament, cm)
    rows = reg.list_by_status(status_filter, tournament=scoped)
    if status_filter == "pending":
        # Oldest first — the panel shows one at a time, so it's a FIFO queue.
        # Обработанные, наоборот, приходят свежими вперёд: это журнал решений.
        rows = sorted(rows, key=lambda r: r["registered_at_utc"])
    # ponytail: имя менеджера доспрашиваем по id с кэшом в словаре. Менеджеров
    # единицы, поэтому JOIN ради этого заводить незачем.
    names: dict[int, str | None] = {}
    for r in rows:
        cm_id = r.get("decided_by_cm_id")
        if cm_id and cm_id not in names:
            decider = users.get_by_id(cm_id)
            names[cm_id] = decider.display_name if decider else None
    return {"requests": [_request_dict(r, names.get(r.get("decided_by_cm_id"))) for r in rows]}


@router.post("/{request_id}/approve")
def approve(
    request_id: int,
    cm: User = Depends(require_cm_on_shift),
    reg: RegistrationRepository = Depends(get_registrations),
    service: TicketService = Depends(get_service),
) -> dict:
    return _decide(request_id, "approved", cm, reg, service)


@router.post("/{request_id}/reject")
def reject(
    request_id: int,
    cm: User = Depends(require_cm_on_shift),
    reg: RegistrationRepository = Depends(get_registrations),
) -> dict:
    return _decide(request_id, "rejected", cm, reg)


def _decide(request_id: int, new_status: str, cm: User, reg: RegistrationRepository,
            service: TicketService | None = None) -> dict:
    target = reg.get_by_id(request_id)
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="request not found")
    won = reg.set_status(request_id, new_status, cm.id)
    if won:
        # Пишем только выигравшему гонку: двое менеджеров могут нажать
        # «одобрить» одновременно, и человек получил бы два поздравления.
        notified = None
        if service is not None and new_status == "approved":
            notified = service.announce_registration(reg.get_by_id(request_id) or target)
        return {"ok": True, "id": request_id, "status": new_status,
                "already_decided": False, "notified": notified}
    # Lost the race: another CM already decided. Report the recorded decision so
    # the client can inform the CM instead of overwriting it.
    current = reg.get_by_id(request_id) or {}
    return {
        "ok": True,
        "id": request_id,
        "status": current.get("status"),
        "already_decided": True,
        "decided_by_cm_id": current.get("decided_by_cm_id"),
    }
