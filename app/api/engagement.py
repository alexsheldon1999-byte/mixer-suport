from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, status

from app.api.deps import current_user, require_cm
from app.models import User
from app.services.engagement import PROMPT, TARGET_RESPONSE_SECONDS
from app.storage.engagement import EngagementRepository

router = APIRouter(prefix="/api/engagement")


def get_checks(request: Request) -> EngagementRepository:
    return request.app.state.engagement


@router.get("/pending")
def pending_check(
    cm: User = Depends(require_cm),
    checks: EngagementRepository = Depends(get_checks),
) -> dict:
    """Незакрытая проверка вовлечённости — по ней панель показывает окно.

    Отдаём и время вопроса: окно могло открыться позже (панель была закрыта),
    и отсчёт всё равно идёт с момента, когда спросили.
    """
    row = checks.pending(cm.id)
    return {
        "check": {"id": row["id"], "asked_at_utc": row["asked_at_utc"]} if row else None,
        "prompt": PROMPT,
        "target_seconds": TARGET_RESPONSE_SECONDS,
    }


@router.post("/{check_id}/ack")
def ack_check(
    check_id: int,
    cm: User = Depends(require_cm),
    checks: EngagementRepository = Depends(get_checks),
) -> dict:
    row = checks.ack(check_id, cm.id, datetime.now(timezone.utc).isoformat())
    if row is None or row["cm_id"] != cm.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="проверка не найдена")
    return {"check": row}


@router.get("/history")
def own_history(
    user: User = Depends(current_user),
    checks: EngagementRepository = Depends(get_checks),
) -> dict:
    """Свои последние проверки — менеджер видит, как отвечает он сам."""
    rows = checks.rows("0000", "9999", cm_ids=[user.id])
    return {"checks": rows[:30], "target_seconds": TARGET_RESPONSE_SECONDS}
