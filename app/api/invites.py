from __future__ import annotations

import re
import secrets

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field

from app.api.deps import require_manager, require_superuser
from app.models import User
from app.storage.invites import DuplicateInviteError, InviteRepository
from app.storage.users import UserRepository

router = APIRouter(prefix="/api/invites")

# Промокод человек вводит с телефона и диктует голосом. Поэтому только буквы,
# цифры, дефис и подчёркивание: пробел или эмодзи в коде — гарантированные
# «у меня не работает».
CODE_PATTERN = re.compile(r"^[A-Za-zА-Яа-я0-9_-]{3,32}$")
_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # без похожих друг на друга 0/O, 1/I


class CreateInvitePayload(BaseModel):
    code: str | None = Field(None, max_length=32)
    manager_id: int | None = None  # супервайзер может завести код на менеджера
    note: str | None = Field(None, max_length=200)


class ActivePayload(BaseModel):
    is_active: bool


class BulkPayload(BaseModel):
    """Пачка кодов сразу: маркетинг раздаёт их поштучно, а заводит десятками."""

    count: int = Field(..., ge=1, le=200)
    note: str | None = Field(None, max_length=200)


def get_invites(request: Request) -> InviteRepository:
    return request.app.state.invites


def get_users(request: Request) -> UserRepository:
    return request.app.state.users


def invite_dict(row: dict) -> dict:
    return {
        "id": row["id"],
        "code": row["code"],
        "note": row.get("note"),
        "is_active": bool(row["is_active"]),
        "created_at_utc": row["created_at_utc"],
        "manager_id": row["manager_id"],
        "manager_name": row.get("manager_name") or row.get("manager_username"),
        "used": row.get("used", 0),
        "approved": row.get("approved", 0),
        # Одноразовый: сработал — и погас. Кто именно им воспользовался,
        # показываем рядом, иначе «использован» ничего не объясняет.
        "redeemed_at_utc": row.get("redeemed_at_utc"),
        "handed_out_at_utc": row.get("handed_out_at_utc"),
        "guest_name": row.get("guest_name") or row.get("guest_username"),
        "guest_status": row.get("guest_status"),
    }


@router.get("")
def list_invites(
    status: str | None = None,
    user: User = Depends(require_manager),
    invites: InviteRepository = Depends(get_invites),
) -> dict:
    """Менеджер видит свои промокоды, супервайзер — все.

    `status` — «free», «handed_out», «redeemed» или «disabled». Незнакомое
    значение просто игнорируем: фильтр — не то место, где стоит ронять экран.
    """
    scope = None if user.role == "superuser" else user.id
    return {"invites": [invite_dict(row) for row in invites.list_with_usage(scope, status)]}


@router.get("/export.txt")
def export_codes(
    status: str | None = None,
    user: User = Depends(require_manager),
    invites: InviteRepository = Depends(get_invites),
) -> Response:
    """Все коды простым списком — по одному в строке.

    Отдаём с сервера, а не собираем в панели: список на экране показывает
    последние три сотни, и выгрузка из него молча теряла бы остальные.
    """
    scope = None if user.role == "superuser" else user.id
    codes = invites.codes(scope, status)
    name = f"promocodes-{status or 'all'}.txt"
    return Response(
        content=chr(10).join(codes) + (chr(10) if codes else ""),
        media_type="text/plain; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


@router.post("", status_code=status.HTTP_201_CREATED)
def create_invite(
    payload: CreateInvitePayload,
    user: User = Depends(require_manager),
    invites: InviteRepository = Depends(get_invites),
    users: UserRepository = Depends(get_users),
) -> dict:
    """Завести промокод. Без кода — сгенерируем сами.

    Чужой промокод менеджер завести не может: `manager_id` слушаем только у
    супервайзера, иначе код записался бы на другого человека.
    """
    owner_id = user.id
    if payload.manager_id is not None and payload.manager_id != user.id:
        if user.role != "superuser":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="промокод можно завести только на себя",
            )
        owner = users.get_by_id(payload.manager_id)
        if owner is None or owner.role not in ("manager", "superuser"):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="менеджер не найден")
        owner_id = owner.id

    code = (payload.code or "").strip() or "".join(secrets.choice(_ALPHABET) for _ in range(8))
    if not CODE_PATTERN.match(code):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Промокод: 3–32 знака, буквы, цифры, дефис или подчёркивание.",
        )
    try:
        invite = invites.create(code, owner_id, payload.note, created_by=user.id)
    except DuplicateInviteError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Такой промокод уже занят."
        )
    return invite_dict(invite)


@router.get("/summary")
def invites_summary(
    user: User = Depends(require_manager),
    invites: InviteRepository = Depends(get_invites),
) -> dict:
    """Сколько кодов свободно, выдано, применено и сколько заявок ждут решения."""
    scope = None if user.role == "superuser" else user.id
    return invites.summary(scope)


@router.post("/bulk", status_code=status.HTTP_201_CREATED)
def create_invites_bulk(
    payload: BulkPayload,
    user: User = Depends(require_manager),
    invites: InviteRepository = Depends(get_invites),
) -> dict:
    """Завести пачку кодов. Коды придумываются сами — вручную их столько не набрать.

    Совпадение с уже существующим кодом просто пропускаем и берём следующий:
    останавливать всю пачку из-за одного случайного совпадения незачем.
    """
    created = []
    attempts = 0
    while len(created) < payload.count and attempts < payload.count * 5:
        attempts += 1
        code = "".join(secrets.choice(_ALPHABET) for _ in range(8))
        try:
            created.append(invite_dict(invites.create(code, user.id, payload.note, user.id)))
        except DuplicateInviteError:
            continue
    return {"invites": created, "created": len(created)}


@router.post("/next")
def take_next_invite(
    user: User = Depends(require_manager),
    invites: InviteRepository = Depends(get_invites),
) -> dict:
    """Взять следующий невыданный код — чтобы отправить его человеку.

    Код помечается выданным сразу: иначе два нажатия подряд отдали бы один и
    тот же, и одно приглашение ушло бы двоим.
    """
    invite = invites.take_next(user.id)
    if invite is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Свободных кодов не осталось — создайте новую пачку.",
        )
    return invite_dict(invite)


def _own_or_super(invite: dict | None, user: User) -> dict:
    if invite is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="промокод не найден")
    if user.role != "superuser" and invite["manager_id"] != user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="это чужой промокод")
    return invite


@router.patch("/{invite_id}")
def set_invite_active(
    invite_id: int,
    payload: ActivePayload,
    user: User = Depends(require_manager),
    invites: InviteRepository = Depends(get_invites),
) -> dict:
    """Включить или выключить промокод.

    Выключенный перестаёт регистрировать, но остаётся в списке вместе со своей
    статистикой: удалять историю ради «чистоты» — значит терять, кто кого привёл.
    """
    _own_or_super(invites.get(invite_id), user)
    return invite_dict(invites.set_active(invite_id, payload.is_active))  # type: ignore[arg-type]


@router.get("/{invite_id}/registrations")
def invite_registrations(
    invite_id: int,
    user: User = Depends(require_manager),
    invites: InviteRepository = Depends(get_invites),
) -> dict:
    """Кто пришёл по промокоду."""
    _own_or_super(invites.get(invite_id), user)
    return {"registrations": invites.registrations(invite_id)}


@router.get("/{invite_id}/coupon.png")
def invite_coupon(
    invite_id: int,
    user: User = Depends(require_manager),
    invites: InviteRepository = Depends(get_invites),
) -> Response:
    """Купон-приглашение картинкой: его менеджер и отправляет игроку.

    Рисуем по запросу, а не при создании: промокод берётся из базы прямо
    сейчас, и картинка не может разойтись с тем, что на самом деле работает.
    """
    invite = _own_or_super(invites.get(invite_id), user)
    from app.services.coupon import render

    return Response(
        content=render(invite["code"]),
        media_type="image/png",
        headers={"Cache-Control": "no-store"},
    )


@router.get("/managers/list")
def list_managers(
    _su: User = Depends(require_superuser),
    users: UserRepository = Depends(get_users),
) -> dict:
    """Учётки менеджеров — супервайзеру, чтобы завести промокод на человека."""
    return {
        "managers": [
            {"id": u.id, "name": u.display_name or u.username, "is_active": u.is_active}
            for u in users.list_by_role("manager")
        ]
    }
