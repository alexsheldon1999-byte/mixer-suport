"""Оценки поддержки: личный рейтинг, отзывы, модерация, настройки.

Рейтинг — за всю историю и по всем турнирам. Параметр `tournament`, который
панель подставляет в каждый GET, здесь намеренно не читается: переключение
контура не должно менять персональный рейтинг. Для фильтра истории отзывов —
отдельный, явно названный `review_tournament`.
"""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field

from app.api.deps import get_settings_repo, get_users, require_cm, require_superuser
from app.models import User
from app.services.csat import (
    DEFAULTS, LIMITS, SETTING_COMMENT, SETTING_COMMENT_MAX, SETTING_COMMENTS_ENABLED,
    SETTING_DISCORD_VOTE, SETTING_ENABLED, SETTING_TELEGRAM_VOTE, CsatService, read_config,
)
from app.services.tournaments import is_valid_tournament
from app.storage.db import utc_now_iso
from app.storage.settings import SettingsRepository
from app.storage.users import UserRepository

router = APIRouter(prefix="/api/csat")


def get_csat(request: Request) -> CsatService:
    return request.app.state.csat


def _limit(key: str) -> dict:
    low, high = LIMITS[key]
    return {"ge": low, "le": high}


class CsatSettingsPayload(BaseModel):
    """Частичное изменение: не присланное поле остаётся как было."""

    enabled: bool | None = None
    discord_vote_minutes: int | None = Field(None, **_limit(SETTING_DISCORD_VOTE))
    telegram_vote_minutes: int | None = Field(None, **_limit(SETTING_TELEGRAM_VOTE))
    comment_minutes: int | None = Field(None, **_limit(SETTING_COMMENT))
    comments_enabled: bool | None = None
    comment_max_length: int | None = Field(None, **_limit(SETTING_COMMENT_MAX))


class ModerationPayload(BaseModel):
    # Причина обязательна: исключение меняет рейтинг человека, и потом
    # обязано читаться, почему.
    reason: str = Field(..., min_length=3, max_length=500)


def _settings_view(repo: SettingsRepository, csat: CsatService) -> dict:
    return {
        **read_config(repo).as_dict(),
        "defaults": {
            "enabled": DEFAULTS[SETTING_ENABLED],
            "discord_vote_minutes": DEFAULTS[SETTING_DISCORD_VOTE],
            "telegram_vote_minutes": DEFAULTS[SETTING_TELEGRAM_VOTE],
            "comment_minutes": DEFAULTS[SETTING_COMMENT],
            "comments_enabled": DEFAULTS[SETTING_COMMENTS_ENABLED],
            "comment_max_length": DEFAULTS[SETTING_COMMENT_MAX],
        },
        "limits": {
            "discord_vote_minutes": LIMITS[SETTING_DISCORD_VOTE],
            "telegram_vote_minutes": LIMITS[SETTING_TELEGRAM_VOTE],
            "comment_minutes": LIMITS[SETTING_COMMENT],
            "comment_max_length": LIMITS[SETTING_COMMENT_MAX],
        },
        "queue": csat.repo.state_counts(),
    }


def _support_cm(users: UserRepository, cm_id: int) -> User:
    user = users.get_by_id(cm_id)
    if user is None or user.role != "cm":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="менеджер не найден")
    return user


@router.get("/me")
def my_rating(cm: User = Depends(require_cm), csat: CsatService = Depends(get_csat)) -> dict:
    """Своя агрегированная оценка — и только она. Отзывы менеджеру не отдаются."""
    return csat.rating(cm.id)


@router.get("/cms/{cm_id}")
def cm_rating(
    cm_id: int,
    _su: User = Depends(require_superuser),
    users: UserRepository = Depends(get_users),
    csat: CsatService = Depends(get_csat),
) -> dict:
    _support_cm(users, cm_id)
    return csat.rating(cm_id)


@router.get("/cms/{cm_id}/reviews")
def cm_reviews(
    cm_id: int,
    page: int = Query(1, ge=1, le=10_000),
    page_size: int = Query(20, ge=1, le=100),
    score: int | None = Query(None, ge=1, le=5),
    review_tournament: str | None = Query(None, max_length=64),
    order: Literal["desc", "asc"] = "desc",
    _su: User = Depends(require_superuser),
    users: UserRepository = Depends(get_users),
    csat: CsatService = Depends(get_csat),
) -> dict:
    _support_cm(users, cm_id)
    if review_tournament and not is_valid_tournament(review_tournament):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="неизвестный турнир")
    rows, total = csat.repo.reviews(
        cm_id, score=score, tournament=review_tournament or None, order=order,
        limit=page_size, offset=(page - 1) * page_size,
    )
    return {
        "reviews": [{**row, "is_valid": bool(row["is_valid"]), "ticket_exists": bool(row["ticket_exists"])}
                    for row in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


@router.post("/responses/{response_id}/exclude")
def exclude_response(
    response_id: int,
    payload: ModerationPayload,
    su: User = Depends(require_superuser),
    csat: CsatService = Depends(get_csat),
) -> dict:
    """Исключить оценку из рейтинга. Звёзды остаются как есть; уже закрытые
    смены и выплаты не пересчитываются — рейтинг в них не входит."""
    return _moderate(csat, response_id, valid=False, reason=payload.reason, actor=su.id)


@router.post("/responses/{response_id}/restore")
def restore_response(
    response_id: int,
    payload: ModerationPayload,
    su: User = Depends(require_superuser),
    csat: CsatService = Depends(get_csat),
) -> dict:
    return _moderate(csat, response_id, valid=True, reason=payload.reason, actor=su.id)


def _moderate(csat: CsatService, response_id: int, *, valid: bool, reason: str, actor: int) -> dict:
    response = csat.repo.get_response(response_id)
    if response is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="оценка не найдена")
    if not csat.repo.set_validity(response_id, valid=valid, reason=reason.strip(), actor=actor,
                                  now=utc_now_iso()):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Оценка уже действительна." if valid else "Оценка уже исключена.",
        )
    return {"response": csat.repo.get_response(response_id), "rating": csat.rating(int(response["cm_id"]))}


@router.get("/responses/{response_id}/events")
def response_events(
    response_id: int,
    _su: User = Depends(require_superuser),
    csat: CsatService = Depends(get_csat),
) -> dict:
    if csat.repo.get_response(response_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="оценка не найдена")
    return {"events": csat.repo.events_for_response(response_id)}


@router.get("/settings")
def csat_settings(
    _su: User = Depends(require_superuser),
    repo: SettingsRepository = Depends(get_settings_repo),
    csat: CsatService = Depends(get_csat),
) -> dict:
    return _settings_view(repo, csat)


@router.patch("/settings")
def update_csat_settings(
    payload: CsatSettingsPayload,
    su: User = Depends(require_superuser),
    repo: SettingsRepository = Depends(get_settings_repo),
    csat: CsatService = Depends(get_csat),
) -> dict:
    was_enabled = read_config(repo).enabled
    for key, value in (
        (SETTING_ENABLED, payload.enabled),
        (SETTING_DISCORD_VOTE, payload.discord_vote_minutes),
        (SETTING_TELEGRAM_VOTE, payload.telegram_vote_minutes),
        (SETTING_COMMENT, payload.comment_minutes),
        (SETTING_COMMENTS_ENABLED, payload.comments_enabled),
        (SETTING_COMMENT_MAX, payload.comment_max_length),
    ):
        if value is not None:
            repo.set(key, value, su.id)
    if was_enabled and payload.enabled is False:
        # Неотправленные опросы отменяются сразу; отправленные доживают срок.
        csat.on_disabled()
    return _settings_view(repo, csat)


@router.get("/problems")
def csat_problems(
    _su: User = Depends(require_superuser),
    csat: CsatService = Depends(get_csat),
) -> dict:
    """Опросы, которые не дошли, дошли без подтверждения или чей тред не
    удалось закрыть — для разбора без поиска по логам."""
    return {"surveys": csat.repo.problems()}


@router.post("/surveys/{survey_id}/retry")
def retry_survey(
    survey_id: int,
    su: User = Depends(require_superuser),
    csat: CsatService = Depends(get_csat),
) -> dict:
    """Повторить неудавшуюся отправку — того же опроса, с тем же токеном."""
    if not csat.repo.retry_delivery(survey_id, actor=su.id, now=utc_now_iso()):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail="Повторить можно только неудавшуюся отправку без оценки.")
    return {"survey": csat.repo.get(survey_id)}


@router.post("/surveys/{survey_id}/retry-archive")
def retry_archive(
    survey_id: int,
    su: User = Depends(require_superuser),
    csat: CsatService = Depends(get_csat),
) -> dict:
    """Снова поставить архивирование треда Discord после исчерпания попыток.

    Идемпотентно: если задание уже в очереди, второе не появится. Опрос,
    оценка и KPI не меняются."""
    outcome = csat.repo.retry_archive(survey_id, actor=su.id, now=utc_now_iso())
    if outcome == "not_found":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="опрос не найден")
    if outcome == "not_allowed":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail="Повторить можно только неудавшееся архивирование треда Discord.")
    return {"survey": csat.repo.get(survey_id), "queued": outcome == "queued"}
