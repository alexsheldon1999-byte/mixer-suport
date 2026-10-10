from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field

from app.api.deps import require_staff, require_superuser
from app.core.config import Settings, get_settings
from app.models import User
from app.services.ai import modes
from app.services.ai.rules import SENSITIVE_TOPICS
from app.services.ai.stats import build_usage_series, window
from app.services.topics import TOPICS, is_valid_topic
from app.storage.ai_usage import AiUsageRepository
from app.storage.settings import SettingsRepository

router = APIRouter(prefix="/api/ai")


class ModePayload(BaseModel):
    mode: str
    auto_topics: list[str] = Field(default_factory=list)


def get_usage(request: Request) -> AiUsageRepository:
    return request.app.state.ai_usage


def get_settings_repo(request: Request) -> SettingsRepository:
    return request.app.state.settings


def _state(repo: SettingsRepository, settings: Settings) -> dict:
    mode = repo.get(modes.SETTING_MODE, modes.DEFAULT_MODE)
    return {
        "mode": mode if modes.is_valid_mode(mode) else modes.DEFAULT_MODE,
        "auto_topics": repo.get(modes.SETTING_AUTO_TOPICS, modes.DEFAULT_AUTO_TOPICS),
        "modes": [
            {"id": key, "label": label, "implemented": key in modes.IMPLEMENTED}
            for key, label in modes.MODES.items()
        ],
        "topics": [{"id": key, "label": label} for key, label in TOPICS.items()],
        # Без ключа в окружении любой режим бессилен — панель должна это показать.
        "provider_ready": settings.ai_ready(),
        # Темы, где ошибка модели стоит денег игрока — панель предупреждает.
        "sensitive_topics": sorted(SENSITIVE_TOPICS),
        "model": settings.ai_model,
    }


@router.get("/topics-enabled")
def topics_enabled(
    _staff: User = Depends(require_staff),
    repo: SettingsRepository = Depends(get_settings_repo),
) -> dict:
    """Определяет ли ИИ тему обращения — по этому признаку панель менеджера
    показывает фильтр очереди по темам.

    Отдельная ручка, а не /settings: настройки ИИ целиком видит только
    супервайзер, а знать про фильтр нужно каждому менеджеру.
    """
    mode = repo.get(modes.SETTING_MODE, modes.DEFAULT_MODE)
    if not modes.is_valid_mode(mode):
        mode = modes.DEFAULT_MODE
    return {"enabled": mode != modes.OFF}


@router.get("/settings")
def read_settings(
    _su: User = Depends(require_superuser),
    repo: SettingsRepository = Depends(get_settings_repo),
    settings: Settings = Depends(get_settings),
) -> dict:
    return _state(repo, settings)


@router.patch("/settings")
def update_settings(
    payload: ModePayload,
    su: User = Depends(require_superuser),
    repo: SettingsRepository = Depends(get_settings_repo),
    settings: Settings = Depends(get_settings),
) -> dict:
    if not modes.is_valid_mode(payload.mode):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="неизвестный режим")
    unknown = [t for t in payload.auto_topics if not is_valid_topic(t)]
    if unknown:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"неизвестная тема: {unknown[0]}")
    repo.set(modes.SETTING_MODE, payload.mode, su.id)
    repo.set(modes.SETTING_AUTO_TOPICS, payload.auto_topics, su.id)
    return _state(repo, settings)


@router.get("/stats")
def ai_stats(
    request: Request,
    range: Literal["day", "week", "month"] = "day",
    _su: User = Depends(require_superuser),
    usage: AiUsageRepository = Depends(get_usage),
    settings: Settings = Depends(get_settings),
) -> dict:
    """Сколько сообщений обработал ИИ — числом и по бакетам для графика."""
    now = datetime.now(timezone.utc)
    tz = settings.report_timezone_offset_hours
    since, until = window(range, now, tz)
    result = build_usage_series(usage.rows_between(since, until), range, now, tz)
    suggestions = getattr(request.app.state, "suggestions", None)
    # Доля черновиков, отправленных без правок, — измеримая точность модели.
    accuracy = suggestions.accuracy(since) if suggestions else {}
    return {"range": range, **result, "drafts": accuracy}
