from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from app.api.deps import (
    current_user, get_ledger, get_presence, get_service, get_settings_repo, require_cm,
    require_superuser,
)
from app.core.config import Settings, get_settings
from app.models import User
from app.services.engagement import next_check_at
from app.services.payroll import read_settings, rules_of
from app.services.shift_report import build_full_report
from app.services.sla_ledger import write_shift
from app.services.shifts import DEFAULT_SLOTS, SETTING_SLOTS
from app.services.tickets import TicketService
from app.storage.cm_shifts import CmShiftRepository
from app.storage.ticket_sla import TicketSlaRepository
from app.storage.settings import SettingsRepository

router = APIRouter(prefix="/api/shift")

NO_SLOTS = (
    "Все места на смене заняты. Дождитесь, пока кто-то закроет смену, "
    "или попросите супервайзера увеличить число слотов."
)


class SlotsPayload(BaseModel):
    # 0 — без ограничения: смена без слотов, работать может кто угодно.
    total: int = Field(..., ge=0, le=50)


def slot_total(repo: SettingsRepository) -> int:
    value = repo.get(SETTING_SLOTS, DEFAULT_SLOTS)
    return value if isinstance(value, int) and value >= 0 else DEFAULT_SLOTS


def slots_state(shifts: CmShiftRepository, repo: SettingsRepository) -> dict:
    total = slot_total(repo)
    taken = len(shifts.open_shifts())
    return {
        "total": total,
        "taken": taken,
        # Без ограничения место есть всегда; иначе — сколько осталось.
        "free": max(total - taken, 0) if total else None,
    }


def _member(shift: dict) -> dict:
    return {
        "cm_id": shift["cm_id"],
        "display_name": shift.get("display_name"),
        "username": shift.get("username"),
        "opened_at_utc": shift["opened_at_utc"],
    }


@router.get("/slots")
def read_slots(
    shifts: CmShiftRepository = Depends(get_presence),
    repo: SettingsRepository = Depends(get_settings_repo),
) -> dict:
    """Свободные места — нужны форме входа, то есть до авторизации. Отдаём
    только числа, без имён: посторонним знать состав смены незачем."""
    return slots_state(shifts, repo)


@router.patch("/slots")
def update_slots(
    payload: SlotsPayload,
    su: User = Depends(require_superuser),
    shifts: CmShiftRepository = Depends(get_presence),
    repo: SettingsRepository = Depends(get_settings_repo),
) -> dict:
    """Уменьшение лимита не закрывает ничьих смен: снять человека с линии
    посреди разговора с игроком — не то, что должна делать настройка."""
    repo.set(SETTING_SLOTS, payload.total, su.id)
    return slots_state(shifts, repo)


@router.get("/roster")
def read_roster(
    user: User = Depends(current_user),
    shifts: CmShiftRepository = Depends(get_presence),
    repo: SettingsRepository = Depends(get_settings_repo),
    service: TicketService = Depends(get_service),
) -> dict:
    """Кто сейчас на смене — значки в углу панели у всех ролей."""
    open_shifts = shifts.open_shifts()
    mine = next((s for s in open_shifts if s["cm_id"] == user.id), None)
    return {
        "slots": slots_state(shifts, repo),
        "on_shift": [_member(s) for s in open_shifts],
        # Супервайзер смену не открывает и наблюдателем не считается.
        "my_shift": {"id": mine["id"], "opened_at_utc": mine["opened_at_utc"]} if mine else None,
        "observer": user.role == "cm" and mine is None,
        # Сколько обращений уйдёт смещику, если закрыть смену прямо сейчас.
        # Считается по всем контурам, как и хвосты в отчёте: иначе диалог
        # подтверждения обещал бы одно число, а отчёт показывал другое.
        "my_open_tickets": len(service.tickets.list_tickets(scope="mine", cm_id=user.id)),
    }


@router.post("/open")
def open_shift(
    cm: User = Depends(require_cm),
    shifts: CmShiftRepository = Depends(get_presence),
    repo: SettingsRepository = Depends(get_settings_repo),
    settings: Settings = Depends(get_settings),
) -> dict:
    """Заступить на смену. Слот занимает именно это действие, а не вход в
    панель: посмотреть очередь можно и не заступая."""
    if shifts.current(cm.id) is None:
        state = slots_state(shifts, repo)
        if state["free"] is not None and state["free"] <= 0:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=NO_SLOTS)
    shift = shifts.open(cm.id)
    if shift and not shift.get("next_check_at_utc"):
        # Первое напоминание — не раньше чем через час после заступления.
        shifts.set_next_check(shift["id"], next_check_at(
            datetime.now(timezone.utc), None,
            timedelta(minutes=settings.engagement_min_minutes),
            timedelta(minutes=settings.engagement_max_minutes),
        ))
    return {"shift": shift, "slots": slots_state(shifts, repo)}


@router.post("/close")
def close_shift(
    cm: User = Depends(require_cm),
    shifts: CmShiftRepository = Depends(get_presence),
    repo: SettingsRepository = Depends(get_settings_repo),
    service: TicketService = Depends(get_service),
    ledger: TicketSlaRepository = Depends(get_ledger),
) -> dict:
    """Сдать смену и получить отчёт.

    Незакрытые обращения остаются за менеджером — их не разбрасывает по пулу:
    он мог закрыть смену, чтобы тут же открыть новую. Пересдача в общий пул
    происходит на границе 08:00/20:00, как и раньше.
    """
    current = shifts.current(cm.id)
    if current is None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="смена не открыта")
    # Пороги SLA задаёт супервайзер: KPI в отчёте и деньги за смену считаются
    # ровно по ним, а не по зашитым в код значениям регламента.
    rules = rules_of(read_settings(repo))
    report = build_full_report(
        service.tickets, cm.id, current["opened_at_utc"], datetime.now(timezone.utc).isoformat(),
        rules,
    )
    closed = shifts.close(current["id"], report)
    # Журнал SLA пишется из тех же данных, что и KPI в отчёте: таблица
    # обращений и цифра, за которую заплачены деньги, обязаны сходиться.
    if closed:
        write_shift(ledger, service.tickets, closed, closed["opened_at_utc"],
                    closed["closed_at_utc"], rules)
    return {"shift": closed, "slots": slots_state(shifts, repo)}


@router.get("/history")
def shift_history(
    cm_id: int | None = None,
    user: User = Depends(current_user),
    shifts: CmShiftRepository = Depends(get_presence),
) -> dict:
    """Закрытые смены с отчётами. Менеджер видит только свои."""
    scope = cm_id if user.role == "superuser" else user.id
    return {"shifts": shifts.history(scope)}
