from __future__ import annotations

from datetime import datetime, timezone

from fastapi import Cookie, Depends, HTTPException, Request, status

from app.core.config import Settings, get_settings
from app.core.security import decode_jwt
from app.models import User
from app.services.shifts import shift_start
from app.services.tickets import TicketService
from app.services.tournaments import normalize_scope
from app.storage.sessions import SessionRepository
from app.storage.settings import SettingsRepository
from app.storage.cm_shifts import CmShiftRepository
from app.storage.totp import TotpRepository, totp_required_for
from app.storage.ticket_sla import TicketSlaRepository
from app.storage.users import UserRepository

SESSION_COOKIE = "session"


def get_users(request: Request) -> UserRepository:
    return request.app.state.users


def get_service(request: Request) -> TicketService:
    return request.app.state.service


def get_daily_stats(request: Request):
    return request.app.state.daily_stats


def get_sessions(request: Request) -> SessionRepository:
    return request.app.state.sessions


def get_presence(request: Request) -> CmShiftRepository:
    return request.app.state.cm_shifts


def get_ledger(request: Request) -> TicketSlaRepository:
    return request.app.state.ticket_sla


def get_settings_repo(request: Request) -> SettingsRepository:
    return request.app.state.settings


def get_totp(request: Request) -> TotpRepository:
    return request.app.state.totp


def current_shift_start(settings: Settings) -> str:
    """Метка текущей смены — общий ключ для слотов и статистики."""
    return shift_start(
        datetime.now(timezone.utc),
        settings.report_timezone_offset_hours,
        settings.ticket_day_start_hour,
        settings.ticket_night_start_hour,
    ).isoformat()


def current_user(
    session: str | None = Cookie(default=None),
    users: UserRepository = Depends(get_users),
    sessions: SessionRepository = Depends(get_sessions),
    settings: Settings = Depends(get_settings),
) -> User:
    if not session:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="not authenticated")
    try:
        payload = decode_jwt(session, settings.admin_jwt_secret)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc))
    # The token alone is not enough: its session row must still be alive, so a
    # revoked device (superuser reset, logout, password change) loses access at
    # once instead of staying valid until the JWT expires.
    if not sessions.touch(str(payload.get("jti", ""))):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="сеанс завершён")
    user = users.get_by_id(int(payload.get("user_id", 0)))
    if user is None or not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="account unavailable")
    return user


def require_cm(user: User = Depends(current_user)) -> User:
    if user.role != "cm":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="cm role required")
    return user


OBSERVER_DENIED = (
    "Смена не открыта. Нажмите «Открыть смену», чтобы начать работать "
    "с обращениями."
)


def require_cm_on_shift(
    user: User = Depends(require_cm),
    shifts: CmShiftRepository = Depends(get_presence),
) -> User:
    """Менеджер с открытой сменой. Не заступил — смотрит, но не отвечает:
    иначе смена ничего не значит, а в отчёт попадала бы работа мимо неё."""
    if shifts.current(user.id) is None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=OBSERVER_DENIED)
    return user


def require_staff(user: User = Depends(current_user)) -> User:
    """Поддержка или супервайзер: чтение обращений, истории, комментариев.

    Менеджер инвайтов сюда не входит намеренно. «Любой, кто вошёл» было
    достаточно, пока ролей было две; с появлением маркетинга это открывало ему
    переписку с игроками, которая к его работе отношения не имеет.
    """
    if user.role not in ("cm", "superuser"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="cm role required")
    return user


def tournament_filter(value: str | None, user: User) -> tuple[str, ...] | None:
    """Parse the ?tournament= query param into a repository filter: the set of
    tournament ids to show, or None = every campaign combined. The param carries
    both levels of the axis — a tournament id narrows to one, a campaign id
    ('pari') selects everything under that brand. Only a superuser may ask for
    'all'."""
    try:
        # Аналитику «оба» доступно наравне с супервайзером: контур для него —
        # способ посмотреть, а не граница доступа. Его работа сквозная.
        return normalize_scope(value, allow_all=user.role in ("superuser", "analyst"))
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


def require_manager(user: User = Depends(current_user)) -> User:
    """Менеджер инвайтов или супервайзер.

    Супервайзер входит сюда же: он и заводит эти учётки, и должен видеть всю
    картину по промокодам, не заводя себе отдельную.
    """
    if user.role not in ("manager", "superuser"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="manager role required")
    return user


def require_analyst(
    user: User = Depends(current_user),
    totp: TotpRepository = Depends(get_totp),
) -> User:
    """Аналитик данных или супервайзер.

    Роль намеренно узкая: она открывает паспортные данные игроков и больше
    ничего. Ни КМ, ни менеджер инвайтов сюда не входят — для их работы эти
    данные не нужны, а доступ к ним нечем оправдать. Супервайзер входит, потому
    что он же эти учётки заводит и читает журнал обращений; его собственные
    просмотры пишутся в журнал наравне с остальными.
    """
    if user.role not in ("analyst", "superuser"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="analyst role required")
    # Второй фактор проверяется и здесь, а не только на входе. Учётку могли
    # завести до включения требования, и тогда живая сессия открывала бы
    # паспорта в обход него.
    if totp_required_for(user.role) and not totp.is_confirmed(user.id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Привяжите приложение-аутентификатор, чтобы открыть раздел.",
        )
    return user


def require_verification_lookup(user: User = Depends(current_user)) -> User:
    """Кто может спросить «этот человек верифицирован?» — и только это.

    Судья на турнире сверяет состав перед матчем: у него на руках ник, кошелёк
    или Steam ID, и нужен ответ да/нет. Паспорт для этого не нужен, поэтому
    второй фактор здесь не требуется в отличие от [require_analyst] — судей
    много, они меняются от турнира к турниру, и требование привязать
    аутентификатор превратилось бы в отказ от проверки вообще.

    Аналитик и супервайзер входят сюда же: то, что видит судья, — подмножество
    их доступа, и запрещать им узкий ответ было бы бессмысленно.
    """
    if user.role not in ("judge", "analyst", "superuser"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="judge role required")
    return user


def require_superuser(user: User = Depends(current_user)) -> User:
    if user.role != "superuser":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="superuser role required")
    return user
