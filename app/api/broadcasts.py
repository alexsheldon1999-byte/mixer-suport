from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field

from app.api.deps import require_manager
from app.models import User
from app.services.tournaments import TOURNAMENTS
from app.api.invites import get_invites
from app.storage.broadcasts import AUDIENCES, BroadcastRepository, parse_usernames
from app.storage.invites import InviteRepository

router = APIRouter(prefix="/api/broadcasts")

# Рассылка идёт только в контур, где живут игроки Super Mixer: писать в чужой
# турнир по ошибке — худшее, что может сделать эта кнопка.
DEFAULT_TOURNAMENT = "super_mixer"


class BroadcastPayload(BaseModel):
    """Рассылка по списку ников.

    Ники приходят одной строкой — так их вставляют из таблицы, через запятую
    или с новых строк; разбираем сами.
    """

    text: str = Field(..., min_length=1, max_length=4000)
    usernames: str = Field(..., min_length=1, max_length=20_000)
    tournament: str = DEFAULT_TOURNAMENT
    # «text» — просто сообщение, «invite» — персональный купон каждому.
    kind: str = "text"


def get_broadcasts(request: Request) -> BroadcastRepository:
    return request.app.state.broadcasts


def get_sender(request: Request):
    return request.app.state.broadcast_sender


def _validate(payload: BroadcastPayload) -> list[str]:
    """Проверить запрос и вернуть разобранный список ников."""
    if payload.kind not in ("text", "invite"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="неизвестный вид рассылки")
    if payload.tournament not in TOURNAMENTS:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="неизвестный турнир")
    usernames = parse_usernames(payload.usernames)
    if not usernames:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="список ников пуст")
    return usernames


def broadcast_dict(row: dict) -> dict:
    return {
        "id": row["id"],
        "text": row["text"],
        "audience": row["audience"],
        "audience_label": AUDIENCES.get(row["audience"], row["audience"]),
        "tournament": row["tournament"],
        "status": row["status"],
        "total": row["total"],
        "sent": row["sent"],
        "failed": row["failed"],
        "kind": row.get("kind", "text"),
        "author_name": row.get("author_name"),
        "created_at_utc": row["created_at_utc"],
        "finished_at_utc": row["finished_at_utc"],
    }


@router.post("/preview")
def preview(
    payload: BroadcastPayload,
    user: User = Depends(require_manager),
    repo: BroadcastRepository = Depends(get_broadcasts),
    invites: InviteRepository = Depends(get_invites),
) -> dict:
    """Сколько человек получит сообщение и кто именно — до отправки.

    Рассылку нельзя отозвать, поэтому «сколько получателей» человек обязан
    увидеть раньше, чем нажмёт «Отправить».
    """
    usernames = _validate(payload)
    found, missing = repo.by_usernames(usernames)
    free = invites.summary(user.id)["free"] if payload.kind == "invite" else 0
    return {
        "total": len(usernames),
        "found": len(found),
        # Кому писать некуда — говорим сразу и поимённо: список ников почти
        # всегда содержит тех, кто ни разу не писал в сообщения сообщества.
        "missing": missing,
        "kind": payload.kind,
        # Для приглашений сразу говорим, сколько кодов уйдёт в дело и сколько
        # придётся создать: человек должен понимать, что рассылка их тратит.
        "free_codes": free,
        "codes_to_create": max(0, len(found) - free) if payload.kind == "invite" else 0,
        "sample": [
            {"display_name": r.get("display_name"), "external_username": r.get("external_username")}
            for r in found[:10]
        ],
    }


@router.post("", status_code=status.HTTP_201_CREATED)
def create_broadcast(
    payload: BroadcastPayload,
    user: User = Depends(require_manager),
    repo: BroadcastRepository = Depends(get_broadcasts),
    sender=Depends(get_sender),
) -> dict:
    """Запустить рассылку.

    Список получателей фиксируется прямо сейчас: пока сообщения уходят, кто-то
    успевает зарегистрироваться, и без снимка отчёт «отправлено N из M» ничего
    бы не значил.
    """
    usernames = _validate(payload)
    found, missing = repo.by_usernames(usernames)
    if not found:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Никому из списка написать нельзя: они не писали в сообщения сообщества.",
        )
    broadcast_id = repo.create(
        user.id, payload.text, "usernames", payload.tournament, found, payload.kind, missing
    )
    sender.start(broadcast_id)
    return broadcast_dict(repo.get(broadcast_id))  # type: ignore[arg-type]


@router.get("")
def list_broadcasts(
    _user: User = Depends(require_manager),
    repo: BroadcastRepository = Depends(get_broadcasts),
) -> dict:
    return {"broadcasts": [broadcast_dict(row) for row in repo.history()]}


@router.get("/{broadcast_id}")
def broadcast_details(
    broadcast_id: int,
    _user: User = Depends(require_manager),
    repo: BroadcastRepository = Depends(get_broadcasts),
) -> dict:
    row = repo.get(broadcast_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="рассылка не найдена")
    return {
        **broadcast_dict(row),
        # Отдельно показываем недоставленные: «отправлено 118 из 130» без этого
        # списка — загадка, кому не дошло и стоит ли повторять.
        "failures": repo.recipients(broadcast_id, status="failed", limit=200),
    }
