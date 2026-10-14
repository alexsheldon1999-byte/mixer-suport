"""Только для локального демо-режима: журнал поддельных каналов поддержки.

В обычном режиме (SUPPORT_CHANNEL_MODE=live) эндпоинт отвечает 404 — его как
будто нет. Создавать пользователей и тикеты он не умеет: для этого есть
локальный скрипт scripts/demo_seed.py.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, status

from app.api.deps import require_superuser
from app.models import User

router = APIRouter(prefix="/api/demo")


@router.get("/support-log")
def support_log(request: Request, _su: User = Depends(require_superuser)) -> dict:
    """Что панель «отправила» игрокам в демо-режиме — вместо настоящих ботов."""
    log = getattr(request.app.state, "mock_channels", None)
    if log is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="not found")
    return {"entries": list(reversed(log.entries))}
