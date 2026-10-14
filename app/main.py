import asyncio
import logging
from contextlib import asynccontextmanager

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api import broadcasts as broadcasts_api
from app.api import demo as demo_api
from app.api import invites as invites_api
from app.api import (
    ai, auth, cms, comments, csat as csat_api, engagement, judge as judge_api, kyc as kyc_api, media, payroll,
    push as push_api, registrations, scripts, shift, stats, tickets,
)
from app.channels.discord import DiscordAdapter, DiscordClient
from app.channels.mock import MockChannelLog, build_mock_adapters
from app.channels.telegram import TelegramAdapter, TelegramClient, TelegramPoller
from app.core.demo import assert_demo_safe
from app.services.tournaments import TOURNAMENTS
from app.core.config import Settings, get_settings
from app.core.logging import configure_logging
from app.core.security import hash_password
from app.services.ai.factory import build_embedding_provider, build_worker
from app.services.kyc import KycService
from app.services.mixer import MixerClient
from app.services.didit import DiditClient
from app.services.kyc_archive import SumsubArchive
from app.services.push import PushSender
from app.services.retention import RetentionService
from app.services.broadcast import BroadcastSender
from app.services.csat import CsatService
from app.services.judge import JudgeService
from app.storage.judge import JudgeRepository
from app.storage.csat import CsatRepository
from app.services.richtext import sanitize_telegram_html
from app.services.shifts import ShiftHandover
from app.services.engagement import EngagementWatcher
from app.services.waiting import WaitingWatcher
from app.services.sheets import build_sheets_service
from app.services.tickets import TicketService
from app.storage.daily_stats import DailyStatsRepository
from app.storage.db import Database
from app.storage.ai_usage import AiUsageRepository
from app.storage.comments import ChannelCommentRepository
from app.storage.media import MediaStore
from app.storage.broadcasts import BroadcastRepository
from app.storage.invites import InviteRepository
from app.storage.knowledge import KnowledgeRepository
from app.storage.didit_sessions import DiditSessionRepository
from app.storage.kyc_lookups import KycLookupRepository
from app.storage.rag_eval import RagEvalRepository
from app.storage.push import PushSubscriptionRepository
from app.storage.registrations import RegistrationRepository
from app.storage.scripts import ScriptRepository
from app.storage.settings import SettingsRepository
from app.storage.cm_shifts import CmShiftRepository
from app.storage.engagement import EngagementRepository
from app.storage.ticket_sla import TicketSlaRepository
from app.storage.suggestions import SuggestionRepository
from app.storage.sessions import SessionRepository
from app.storage.totp import TotpRepository
from app.storage.tickets import TicketRepository
from app.storage.users import UserRepository

logger = logging.getLogger(__name__)


def _seed_superuser(users: UserRepository, settings: Settings) -> None:
    if not settings.superuser_password or users.has_superuser():
        return
    users.create(
        username=settings.superuser_username,
        password_hash=hash_password(settings.superuser_password),
        role="superuser",
        display_name="Superuser",
        max_sessions=0,  # unlimited: nobody could reset a locked-out superuser
    )
    logger.info("superuser seeded", extra={"_username": settings.superuser_username})


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    configure_logging(settings.log_level)

    db = Database(settings.sqlite_path)
    db.initialize()

    users = UserRepository(db)
    _seed_superuser(users, settings)

    registry = RegistrationRepository(db)
    comments = ChannelCommentRepository(db)
    media_store = MediaStore(settings.media_dir)
    daily_stats = DailyStatsRepository(db)
    retention = RetentionService(
        TicketRepository(db), daily_stats, media_store,
        tz_offset=settings.report_timezone_offset_hours,
        media_days=settings.media_retention_days,
        ticket_days=settings.ticket_retention_days,
        stats_days=settings.stats_retention_days,
    )
    # One Telegram bot per tournament → one adapter (telegram:<tournament>) and
    # one poller each. Replies route to the right bot via the ticket's tournament.
    app.state.mock_channels = None
    if settings.support_channel_mode == "mock":
        # Локальный демо-режим: ни одного настоящего бота. Сначала проверка,
        # что окружение безопасно, — иначе приложение не стартует.
        assert_demo_safe(settings)
        mock_log = MockChannelLog()
        app.state.mock_channels = mock_log
        tg_clients: dict = {}
        adapters: dict = build_mock_adapters(TOURNAMENTS, mock_log)
        logger.warning("SUPPORT_CHANNEL_MODE=mock: real Telegram/Discord adapters are disabled")
    else:
        tg_clients = {
            t: TelegramClient(token, settings.telegram_socks_proxy)
            for t, token in settings.telegram_tokens().items()
        }
        adapters = {f"telegram:{t}": TelegramAdapter(c) for t, c in tg_clients.items()}
        # Discord — то же самое: свой бот на контур. Web process sends Discord
        # replies via REST; receiving is the gateway worker.
        for tournament, token in settings.discord_tokens().items():
            adapters[f"discord:{tournament}"] = DiscordAdapter(
                DiscordClient(token, settings.discord_socks_proxy)
            )
    invite_repo = InviteRepository(db)
    broadcast_repo = BroadcastRepository(db)
    push_subscriptions = PushSubscriptionRepository(db)
    push = PushSender(
        push_subscriptions,
        settings.vapid_public_key or "",
        settings.vapid_private_key or "",
        settings.vapid_subject,
    )
    if not push.ready:
        logger.info("web push disabled: no VAPID keys")

    sheets_service = build_sheets_service(db, users, settings)
    tickets_repo = TicketRepository(db)
    # Резервирования отправки, оставшиеся от прежнего процесса: их потоки
    # мертвы, и держать из-за них тикеты незакрываемыми нельзя.
    recovered = tickets_repo.recover_send_ops()
    if recovered:
        logger.warning("interrupted reply reservations released", extra={"_count": recovered})
    # Заводится до сервиса: по нему решается, кого будить уведомлением.
    cm_shifts = CmShiftRepository(db)
    service = TicketService(
        tickets_repo,
        adapters,
        registrations=registry,
        comments=comments,
        access_code=settings.bot_access_code,
        sheets=sheets_service,
        media_store=media_store,
        tz_offset=settings.report_timezone_offset_hours,
        day_start_hour=settings.ticket_day_start_hour,
        night_start_hour=settings.ticket_night_start_hour,
        push=push,
        users=users,
        shifts=cm_shifts,
        direct_autoreply=settings.direct_autoreply_for,
        closed_dm=settings.closed_dm_for,
        invites=invite_repo,
    )

    # Воркер знает про сервис (шлёт ответы), сервис про воркер (ставит задания).
    service.classifier = build_worker(db, tickets_repo, settings, service=service)

    # Оценки поддержки. Выключены по умолчанию (настройка csat_enabled): пока
    # супервайзер их не включит, закрытие работает ровно как раньше.
    settings_repo = SettingsRepository(db)
    csat = CsatService(CsatRepository(db), settings_repo, service._resolve_adapter)
    service.csat = csat
    app.state.csat = csat

    # Вопросы судьям. Выключены флагом в панели; в Telegram что-либо уходит
    # только при JUDGE_TELEGRAM_MODE=live (по умолчанию off).
    judge = JudgeService(
        JudgeRepository(db), settings_repo, mode=settings.judge_telegram_mode,
        resolve_adapter=service._resolve_adapter, push=push, public_url=settings.panel_public_url,
    )
    app.state.judge = judge

    app.state.db = db
    app.state.users = users
    app.state.invites = invite_repo
    app.state.broadcasts = broadcast_repo
    # Рассылке нужны те же адаптеры, что и ответам в тикетах: у турнира может
    # быть свой бот, и писать игрокам надо из него же.
    app.state.broadcast_sender = BroadcastSender(
        broadcast_repo, service._resolve_adapter, sanitize_telegram_html, invite_repo
    )
    app.state.sessions = SessionRepository(db)
    app.state.totp = TotpRepository(db)
    app.state.service = service
    app.state.registrations = registry
    app.state.comments = comments
    app.state.media = media_store
    app.state.daily_stats = daily_stats
    app.state.scripts = ScriptRepository(db)
    app.state.knowledge = KnowledgeRepository(db)
    app.state.knowledge_embedding_provider = build_embedding_provider(settings)
    app.state.rag_eval = RagEvalRepository(db)
    app.state.settings = settings_repo
    app.state.cm_shifts = cm_shifts
    app.state.ticket_sla = TicketSlaRepository(db)
    app.state.engagement = EngagementRepository(db)
    app.state.suggestions = SuggestionRepository(db)
    app.state.push_subscriptions = push_subscriptions
    app.state.ai_usage = AiUsageRepository(
        db, settings.ai_model, settings.ai_price_input_per_mtok, settings.ai_price_output_per_mtok
    )

    # Сверка игрока с верификацией. Журнал заводится всегда — он переживает
    # выключение раздела и должен читаться, даже когда ключи убрали.
    app.state.kyc_lookups = KycLookupRepository(db)
    # След проверок в Didit. Заводится всегда, даже без ключей: приёмник
    # вебхука не должен падать на отсутствующем состоянии, он и так
    # отвечает 503, пока не задан секрет.
    app.state.didit_sessions = DiditSessionRepository(db)
    app.state.kyc = None
    if settings.kyc_ready():
        # Свой клиент на контур: у каждого контура отдельный хост платформы,
        # и это единственный надёжный признак принадлежности игрока.
        mixers = {
            contour: MixerClient(base, key, contour,
                                 roster_ttl_seconds=settings.mixer_roster_ttl_seconds)
            for contour, (base, key) in settings.mixer_endpoints().items()
        }
        app.state.kyc = KycService(
            mixers,
            DiditClient(settings.didit_api_key, settings.didit_workflow_id,
                        settings.didit_base_url, proxy=settings.didit_socks_proxy),
            app.state.didit_sessions,
            SumsubArchive(settings.sumsub_archive_path)
            if settings.sumsub_archive_path else None,
        )
        logger.info("kyc bridge enabled", extra={"_contours": ",".join(sorted(mixers))})
    else:
        logger.info("kyc bridge disabled: no Sumsub/MIXER keys")

    tasks: list[asyncio.Task] = []
    if settings.environment != "test":
        if not settings.telegram_polling_enabled:
            # Опрос забирает обновления эксклюзивно: два процесса на одном токене
            # делят сообщения между собой случайным образом. Поэтому у второй
            # копии (стенд рядом с боевой) опрос выключается, а панель работает.
            logger.warning("telegram polling disabled by config")
        for tournament, client in (tg_clients if settings.telegram_polling_enabled else {}).items():
            poller = TelegramPoller(
                client,
                on_message=service.handle_inbound,
                poll_timeout=settings.telegram_poll_timeout_seconds,
                media_store=media_store,
                tournament=tournament,
                on_callback=csat.handle_telegram_callback,
                # Порядок: служебная группа судей → комментарий к оценке →
                # обычная маршрутизация (её выполняет сам поллер, если никто
                # сообщение не поглотил).
                intercept=lambda t, m: judge.handle_telegram_message(t, m) or csat.handle_telegram_message(t, m),
            )
            tasks.append(asyncio.create_task(poller.run()))
            logger.info("telegram poller scheduled", extra={"_tournament": tournament})
        tasks.append(asyncio.create_task(_retention_loop(retention, settings.retention_interval_seconds)))
        tasks.append(asyncio.create_task(_csat_loop(csat)))
        tasks.append(asyncio.create_task(_judge_loop(judge)))
        if app.state.kyc is not None:
            tasks.append(asyncio.create_task(_didit_sync_loop(app.state.kyc)))
        handover = ShiftHandover(
            tickets_repo, app.state.settings,
            tz_offset=settings.report_timezone_offset_hours,
            day_start=settings.ticket_day_start_hour,
            night_start=settings.ticket_night_start_hour,
        )
        tasks.append(asyncio.create_task(_shift_loop(handover)))
        tasks.append(asyncio.create_task(_waiting_loop(WaitingWatcher(
            tickets_repo, push, users=users, shifts=cm_shifts,
            awaiting_user_minutes=settings.waiting_user_minutes,
            awaiting_cm_minutes=settings.waiting_cm_minutes,
        ))))
        tasks.append(asyncio.create_task(_engagement_loop(EngagementWatcher(
            app.state.cm_shifts, app.state.engagement, push,
            min_minutes=settings.engagement_min_minutes,
            max_minutes=settings.engagement_max_minutes,
        ))))
    try:
        yield
    finally:
        for task in tasks:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass


async def _shift_loop(handover: ShiftHandover) -> None:
    """Пересдача обращений в общий пул на границе смены. Раз в минуту, потому
    что граница — момент, а не интервал; операция идемпотентна и лишний вызов
    ничего не делает.

    Сами смены менеджеров система не закрывает — их сдают руками.
    """
    from datetime import datetime, timezone

    while True:
        try:
            now = datetime.now(timezone.utc)
            await asyncio.to_thread(handover.run, now)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("shift handover failed", extra={"_error": str(exc)}, exc_info=True)
        await asyncio.sleep(60)


async def _waiting_loop(watcher: WaitingWatcher) -> None:
    """Кто кого ждёт по обращениям. Минута — достаточная точность для сроков в
    15 и 60 минут, а значок в панели обновляется вместе с проверкой."""
    from datetime import datetime, timezone

    while True:
        try:
            await asyncio.to_thread(watcher.run, datetime.now(timezone.utc))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("waiting watcher failed", extra={"_error": str(exc)}, exc_info=True)
        await asyncio.sleep(60)


async def _engagement_loop(watcher: EngagementWatcher) -> None:
    """Проверки вовлечённости. Минута — достаточная точность для интервала,
    который сам по себе случаен в пределах часов."""
    from datetime import datetime, timezone

    while True:
        try:
            await asyncio.to_thread(watcher.run, datetime.now(timezone.utc))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("engagement watcher failed", extra={"_error": str(exc)}, exc_info=True)
        await asyncio.sleep(60)


async def _csat_loop(csat: CsatService, interval_seconds: int = 5) -> None:
    """Опросы оценки: отправка, сроки, архив тредов Discord.

    Всё расписание лежит в базе, поэтому после перезапуска цикл просто
    продолжает с того места. Пять секунд — задержка, с которой игрок получит
    опрос после закрытия; запросы на каждом проходе индексные и дешёвые.
    """
    while True:
        try:
            await asyncio.to_thread(csat.run_once)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("csat loop failed", extra={"_error": str(exc)}, exc_info=True)
        await asyncio.sleep(interval_seconds)


async def _judge_loop(judge: JudgeService, interval_seconds: int = 10) -> None:
    """Публикации в служебную группу и напоминания о просроченных вопросах.
    Очередь живёт в базе — перезапуск ничего не теряет."""
    while True:
        try:
            await asyncio.to_thread(judge.run_once)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("judge loop failed", extra={"_error": str(exc)}, exc_info=True)
        await asyncio.sleep(interval_seconds)


async def _retention_loop(retention: RetentionService, interval_seconds: int) -> None:
    from datetime import datetime, timezone

    while True:
        try:
            await asyncio.to_thread(retention.run, datetime.now(timezone.utc))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("retention run failed", extra={"_error": str(exc)}, exc_info=True)
        await asyncio.sleep(max(interval_seconds, 60))


async def _didit_sync_loop(kyc, interval_seconds: int = 6 * 3600) -> None:
    """Сверка с Didit — страховка от потерянных уведомлений.

    Раз в шесть часов, а не раз в сутки: у Didit две попытки доставки, адрес
    панели временный, и сутки слепоты — это сутки, когда аналитик не найдёт
    проверенного человека. Обход идёт по окну дат и на наших объёмах занимает
    секунды.

    Первый запуск сразу: при старте процесса мы как раз могли пропустить всё,
    что происходило, пока он лежал.
    """
    from app.services.didit_sync import reconcile

    while True:
        try:
            await asyncio.to_thread(reconcile, kyc.didit, kyc.sessions)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("didit sync failed", extra={"_error": str(exc)}, exc_info=True)
        await asyncio.sleep(max(interval_seconds, 300))


def create_app() -> FastAPI:
    app = FastAPI(title="Community Support", version="0.2.0", lifespan=lifespan)

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    app.include_router(ai.router)
    app.include_router(auth.router)
    app.include_router(cms.router)
    app.include_router(comments.router)
    app.include_router(csat_api.router)
    app.include_router(judge_api.router)
    app.include_router(demo_api.router)
    app.include_router(tickets.router)
    app.include_router(stats.router)
    app.include_router(shift.router)
    app.include_router(payroll.router)
    app.include_router(engagement.router)
    app.include_router(broadcasts_api.router)
    app.include_router(invites_api.router)
    app.include_router(kyc_api.router)
    app.include_router(registrations.router)
    app.include_router(scripts.router)
    app.include_router(media.router)
    app.include_router(push_api.router)
    _mount_frontend(app)
    return app


def _mount_frontend(app: FastAPI) -> None:
    """Отдавать собранную панель тем же процессом, что и API.

    Так приложение самодостаточно: один порт, один origin, отдельная настройка
    веб-сервера под статику не нужна. Если сборки нет — просто работает API,
    это нормальный режим для разработки, где фронт крутит Vite.
    """
    dist = (Path(__file__).resolve().parent.parent / "frontend" / "dist").resolve()
    index = dist / "index.html"
    if not index.is_file():
        logger.info("frontend build not found, serving api only", extra={"_path": str(dist)})
        return

    if (dist / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

    # Всё, что отдаёт этот маршрут, перепроверяется при каждом заходе.
    #
    # Сюда попадает `index.html` и мелочь с постоянными именами (favicon,
    # манифест). Файлы сборки идут мимо — через монтаж `/assets` выше, и их
    # имена содержат хеш содержимого, так что кэш им не вредит.
    #
    # А `index.html` — единственное место, где написано, какие это имена, и он
    # обязан быть свежим. Без заголовка браузер решал сам и оставлял старую
    # копию: панель выкачена, а человек продолжал видеть прежнюю версию и не
    # понимал, почему новой вкладки нет. Ровно так и случилось с ролью судьи.
    NO_CACHE = {"Cache-Control": "no-cache"}

    # Регистрируется последним: перехват «всего остального» обязан стоять после
    # настоящих маршрутов, иначе он проглотит API.
    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str) -> FileResponse:
        # Роутинг у панели клиентский, поэтому любой её адрес — это index.html.
        # Перечислять страницы здесь нельзя: каждая новая вкладка требовала бы
        # правки бэкенда, а их у нас уже десяток.
        if path.startswith("api/"):
            raise HTTPException(status_code=404)
        candidate = (dist / path).resolve()
        # Проверка на выход за пределы каталога: path приходит из запроса.
        if candidate.is_file() and candidate.is_relative_to(dist):
            return FileResponse(candidate, headers=NO_CACHE)
        return FileResponse(index, headers=NO_CACHE)


app = create_app()
