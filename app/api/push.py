"""Подписка браузера на push-уведомления."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from app.api.deps import require_staff
from app.core.config import Settings, get_settings
from app.models import User
from app.storage.push import PushSubscriptionRepository

router = APIRouter(prefix="/api/push")


class SubscriptionKeys(BaseModel):
    p256dh: str = Field(min_length=1)
    auth: str = Field(min_length=1)


class SubscriptionPayload(BaseModel):
    endpoint: str = Field(min_length=1)
    keys: SubscriptionKeys


def get_repo(request: Request) -> PushSubscriptionRepository:
    return request.app.state.push_subscriptions


@router.get("/key")
def public_key(
    _user: User = Depends(require_staff),
    settings: Settings = Depends(get_settings),
) -> dict:
    """Открытый ключ VAPID: браузер подписывается именно на него. Пустой ключ —
    честный ответ «push не настроен», панель тогда не предлагает подписку."""
    return {"key": settings.vapid_public_key or "", "enabled": settings.push_ready()}


@router.post("/subscribe")
def subscribe(
    payload: SubscriptionPayload,
    user: User = Depends(require_staff),
    repo: PushSubscriptionRepository = Depends(get_repo),
) -> dict:
    repo.save(user.id, payload.endpoint, payload.keys.p256dh, payload.keys.auth)
    return {"ok": True}


@router.post("/unsubscribe")
def unsubscribe(
    payload: dict,
    _user: User = Depends(require_staff),
    repo: PushSubscriptionRepository = Depends(get_repo),
) -> dict:
    endpoint = (payload or {}).get("endpoint")
    if endpoint:
        repo.delete(endpoint)
    return {"ok": True}
