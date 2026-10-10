from __future__ import annotations

import base64
import logging
import secrets

from fastapi import APIRouter, Cookie, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field

from app.api.deps import (
    SESSION_COOKIE, current_user, get_presence, get_sessions, get_totp, get_users,
)
from app.core.config import Settings, get_settings
from app.core.security import create_jwt, decode_jwt, verify_password
from app.models import User
from app.services import totp as totp_service
from app.storage.sessions import SessionRepository
from app.storage.cm_shifts import CmShiftRepository
from app.storage.totp import TotpRepository, totp_required_for
from app.storage.users import UserRepository

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/auth")

SESSION_POOL_EXHAUSTED = (
    "Доступный пул устройств исчерпан — выйдите из панели на другом устройстве "
    "или обратитесь к супервайзеру."
)
# 428, а не 401: пароль уже подошёл, не хватает второго фактора. Отдельный код
# избавляет панель от разбора текста ошибки, чтобы понять, что показывать.
TOTP_NEEDED = status.HTTP_428_PRECONDITION_REQUIRED


class LoginPayload(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=1, max_length=256)
    # Шестизначный код из приложения. Нужен только ролям, которым он обязателен.
    code: str | None = Field(default=None, max_length=16)


def _user_info(user: User, observer: bool = False, totp_enrolled: bool = False) -> dict:
    return {
        "user_id": user.id,
        "role": user.role,
        "display_name": user.display_name,
        # Наблюдатель — менеджер, вошедший, когда все слоты смены заняты.
        "observer": observer,
        # Роли нужен второй фактор, но приложение ещё не привязано: панель
        # обязана увести человека на привязку, а данные до неё не показывать.
        "totp_required": totp_required_for(user.role),
        "totp_enrolled": totp_enrolled,
    }


@router.post("/login")
def login(
    payload: LoginPayload,
    response: Response,
    users: UserRepository = Depends(get_users),
    sessions: SessionRepository = Depends(get_sessions),
    shifts: CmShiftRepository = Depends(get_presence),
    totp: TotpRepository = Depends(get_totp),
    settings: Settings = Depends(get_settings),
) -> dict:
    user = users.get_by_username(payload.username)
    if user is None or not user.is_active or not verify_password(payload.password, user.password_hash or ""):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid credentials")

    # Второй фактор — до выдачи сессии. Непривязанного впускаем: привязать
    # приложение можно только войдя, а до подтверждения роль всё равно не
    # получает доступа к данным (см. require_analyst).
    enrolled = totp.get(user.id)
    if totp_required_for(user.role) and enrolled and enrolled["confirmed_at_utc"]:
        counter = totp_service.verify(
            enrolled["secret"], payload.code or "", last_counter=enrolled["last_counter"]
        )
        if counter is None:
            raise HTTPException(
                status_code=TOTP_NEEDED,
                detail="Введите код из приложения-аутентификатора."
                if not payload.code else "Код неверен или уже использован.",
            )
        totp.mark_used(user.id, counter)

    # Device slots: an account holds at most max_sessions live logins (0 = unlimited).
    sessions.purge_expired()
    if user.max_sessions and sessions.active_count(user.id) >= user.max_sessions:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=SESSION_POOL_EXHAUSTED)

    jti = secrets.token_urlsafe(16)
    token = create_jwt(
        {"user_id": user.id, "role": user.role, "jti": jti},
        settings.admin_jwt_secret,
        settings.session_ttl_hours,
    )
    sessions.create(jti, user.id, settings.session_ttl_hours)
    response.set_cookie(
        SESSION_COOKIE, token,
        httponly=True, secure=settings.admin_cookie_secure, samesite="lax",
        max_age=settings.session_ttl_hours * 3600, path="/",
    )

    # Вход в панель смену не открывает: заступление — отдельное осознанное
    # действие, иначе в отчёт попало бы время, когда человек просто смотрел.
    observer = user.role == "cm" and shifts.current(user.id) is None
    return _user_info(user, observer, totp_enrolled=totp.is_confirmed(user.id))


@router.post("/logout")
def logout(
    response: Response,
    session: str | None = Cookie(default=None),
    sessions: SessionRepository = Depends(get_sessions),
    settings: Settings = Depends(get_settings),
) -> dict:
    # Drop the session row too, otherwise the device slot stays taken until the
    # token expires.
    if session:
        try:
            payload = decode_jwt(session, settings.admin_jwt_secret)
        except ValueError:
            payload = {}  # malformed/expired cookie — nothing to free
        if payload:
            # Смену выход не закрывает: менеджер мог просто пересесть за другое
            # устройство. Закрывает её кнопка «Закрыть смену» либо система на
            # границе суток.
            sessions.delete(str(payload.get("jti", "")))
    response.delete_cookie(SESSION_COOKIE, path="/")
    return {"ok": True}


@router.get("/me")
def me(
    user: User = Depends(current_user),
    shifts: CmShiftRepository = Depends(get_presence),
    totp: TotpRepository = Depends(get_totp),
) -> dict:
    return _user_info(
        user,
        observer=user.role == "cm" and shifts.current(user.id) is None,
        totp_enrolled=totp.is_confirmed(user.id),
    )


class TotpConfirmPayload(BaseModel):
    code: str = Field(..., min_length=6, max_length=16)


@router.post("/totp/setup")
def totp_setup(
    user: User = Depends(current_user),
    totp: TotpRepository = Depends(get_totp),
) -> dict:
    """Начать привязку приложения. Секрет показывается один раз — до подтверждения.

    Повторный вызов у уже привязанной учётки запрещён: иначе любой, кто добрался
    до открытой сессии, перепривязал бы второй фактор на себя.
    """
    if totp.is_confirmed(user.id):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Приложение уже привязано. Сброс — через супервайзера.",
        )
    # Повторный вызов обязан вернуть тот же ключ: человек мог уже отсканировать
    # его и перезагрузить страницу. Новый ключ здесь означал бы «коды неверны»
    # при верных кодах — и найти причину было бы очень непросто.
    secret = totp.pending_secret(user.id, totp_service.generate_secret())
    uri = totp_service.provisioning_uri(secret, user.username)
    return {"secret": secret, "uri": uri, "qr": _qr_data_uri(uri)}


@router.post("/totp/confirm")
def totp_confirm(
    payload: TotpConfirmPayload,
    user: User = Depends(current_user),
    totp: TotpRepository = Depends(get_totp),
) -> dict:
    """Подтвердить привязку кодом из приложения. До этого секрет ко входу не допускает."""
    record = totp.get(user.id)
    if record is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Привязка не начата.")
    if record["confirmed_at_utc"]:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Уже привязано.")

    counter = totp_service.verify(record["secret"], payload.code)
    if counter is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Код неверен.")
    totp.confirm(user.id, counter)
    return {"ok": True}


def _qr_data_uri(uri: str) -> str | None:
    """QR картинкой. Не получилось — не беда: панель покажет ключ буквами, и его
    вводят в приложение руками.

    Ловим любую ошибку, а не только отсутствие библиотеки: рисование зависит ещё
    и от Pillow со шрифтами, и уронить из-за картинки саму привязку — значит
    оставить человека вообще без доступа. Ключ важнее QR.
    """
    try:
        import io

        import qrcode

        buffer = io.BytesIO()
        qrcode.make(uri).save(buffer, format="PNG")
        return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode()
    except Exception as exc:
        logger.warning("totp qr not rendered", extra={"_error": str(exc)})
        return None
