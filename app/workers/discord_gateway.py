"""Discord gateway worker: receives ticket-thread messages and ingests them.

Runs as a SEPARATE process from the web app, sharing the same SQLite file.
Sending replies is done by the web process via REST (DiscordClient), so this
worker only listens.

    python -m app.workers.discord_gateway              # run the gateway
    python -m app.workers.discord_gateway post-panel   # post the "create ticket" panel once

Requires the privileged Message Content intent enabled for the bot.
"""
from __future__ import annotations

import asyncio
import logging
import sys

import mimetypes
import secrets
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

from app.channels.discord import (
    THREAD_AUTO_ARCHIVE, DiscordAdapter, DiscordClient, parse_message, socks_opener,
)
from app.core.config import get_settings
from app.core.logging import configure_logging
from app.services.ai.factory import build_worker
from app.services.csat import (
    COMMENT_LABEL, DEFAULTS, SETTING_COMMENT_MAX, SKIP_LABEL, CsatService, comment_id, modal_id,
    parse_custom_id, skip_id,
)
from app.services.sheets import build_sheets_service
from app.storage.csat import CsatRepository
from app.storage.settings import SettingsRepository
from app.services.tickets import TicketService
from app.storage.db import Database
from app.services.push import PushSender
from app.storage.media import MediaStore
from app.storage.push import PushSubscriptionRepository
from app.storage.cm_shifts import CmShiftRepository
from app.storage.registrations import RegistrationRepository
from app.services.tournaments import DEFAULT_TOURNAMENT
from app.storage.tickets import TicketRepository
from app.storage.users import UserRepository

logger = logging.getLogger(__name__)

_MAX_MEDIA_BYTES = 20 * 1024 * 1024
_USER_AGENT = "DiscordBot (https://mixer-cup.gg, 1.0)"

# Панель с кнопкой. Опубликовать её и обработать нажатие — разные процессы,
# поэтому подпись и `custom_id` живут здесь: разъедутся — кнопка перестанет
# отвечать, а по виду это будет незаметно.
BUTTON_ID = "create_ticket"
BUTTON_LABEL = "Создать тикет"
CLOSED_THREAD_NOTICE = (
    "Это обращение уже закрыто. С новым вопросом нажмите «Создать тикет» в канале поддержки."
)


async def ensure_member(thread, user) -> bool:
    """Вернуть человека в ветку обращения. False — не вышло.

    Приватную ветку, в которой не состоишь, не видно вообще: ни в списке, ни по
    ссылке. Выпасть из неё можно незаметно — нажав «Покинуть ветку», чтобы убрать
    её из списка, или по сбою при добавлении. Бот при этом видит ветку всегда, и
    проверка «существует ли она» ничего о человеке не говорит.

    Добавляем, не спрашивая: для того, кто уже состоит, это пустая операция, а
    отдельный запрос за списком участников стоил бы лишнего обращения к Discord.
    """
    try:
        await thread.add_user(user)
        return True
    except Exception as exc:  # HTTPException и обрывы сети
        logger.warning(
            "thread add_user failed",
            extra={"_thread": getattr(thread, "id", None), "_user": getattr(user, "id", None),
                   "_error": str(exc)},
        )
        return False
PANEL_EMBED = {
    "title": "🎫 Поддержка сообщества",
    "description": (
        "Нужна помощь? Нажмите кнопку ниже — откроется приватное обращение, "
        "видимое только вам и команде поддержки.\n\n"
        "Оператор ответит в ближайшее время."
    ),
    "color": 0x5865F2,
}
PANEL_COMPONENTS = [{
    "type": 1,  # строка компонентов
    "components": [{"type": 2, "style": 1, "label": BUTTON_LABEL, "custom_id": BUTTON_ID}],
}]


def _build_service() -> tuple[TicketService, object, MediaStore]:
    settings = get_settings()
    configure_logging(settings.log_level)
    if not settings.discord_bot_token or not settings.discord_ticket_channel_id:
        raise RuntimeError("DISCORD_BOT_TOKEN and DISCORD_TICKET_CHANNEL_ID are required")
    db = Database(settings.sqlite_path)
    db.initialize()
    media_store = MediaStore(settings.media_dir)
    tickets_repo = TicketRepository(db)
    # Уведомления шлёт и этот процесс: обращения из Discord приходят только
    # сюда, и без своей рассылки они появлялись в панели молча — менеджер
    # узнавал о них, лишь заглянув в очередь.
    push = PushSender(
        PushSubscriptionRepository(db),
        settings.vapid_public_key or "",
        settings.vapid_private_key or "",
        settings.vapid_subject,
    )
    if not push.ready:
        logger.info("web push disabled: no VAPID keys")
    service = TicketService(
        tickets_repo,
        # Ключ с контуром, а не общий «discord»: шлюз одного сервера не должен
        # уметь писать в чужой — там он не состоит, и попытка обязана падать
        # заметно, а не уходить не тем ботом.
        adapters={f"discord:{settings.discord_tournament}": DiscordAdapter(
            DiscordClient(settings.discord_bot_token, settings.discord_socks_proxy)
        )},
        registrations=RegistrationRepository(db),
        push=push,
        users=UserRepository(db),
        # Обращения из Discord будят ту же смену, что и телеграмные:
        # рассылка обязана знать, кто сейчас на линии.
        shifts=CmShiftRepository(db),
        access_code=settings.bot_access_code,
        sheets=build_sheets_service(db, UserRepository(db), settings),
        media_store=media_store,
        tz_offset=settings.report_timezone_offset_hours,
        day_start_hour=settings.ticket_day_start_hour,
        night_start_hour=settings.ticket_night_start_hour,
    )
    service.classifier = build_worker(db, tickets_repo, settings, service=service)
    # Оценки: нажатия кнопок приходят только сюда, в шлюз своего сервера.
    # Пишет он в ту же базу, а архивирует тред тем же ботом.
    service.csat = CsatService(CsatRepository(db), SettingsRepository(db), service._resolve_adapter)
    return service, settings, media_store


def _download_attachments(attachments: list[dict], media_store: MediaStore, open_url=None) -> None:
    """Discord attachments are public CDN URLs — fetch and store them locally.

    `open_url` — тот же открыватель, что и у остальных запросов к Discord: CDN
    живёт на таком же заблокированном имени, и без обхода не скачается ничего.
    """
    open_url = open_url or urllib.request.urlopen
    for att in attachments:
        url = att.get("url")
        if not url:
            continue
        size = att.get("file_size")
        if isinstance(size, int) and size > _MAX_MEDIA_BYTES:
            att["too_large"] = True
            continue
        # Ссылка CDN живёт около суток — если не забрать файл сейчас, второго
        # шанса не будет. Поэтому разовый сетевой сбой отрабатываем повтором.
        # Перед CDN стоит Cloudflare, и клиента с User-Agent по умолчанию
        # (Python-urllib) он отбивает кодом 1010. Без заголовка не скачивается
        # ни одно вложение — панель показывает «недоступно» на каждом.
        request = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
        for attempt in (1, 2):
            try:
                with open_url(request, timeout=60) as resp:
                    data = resp.read()
                ext = Path(urlparse(url).path).suffix or mimetypes.guess_extension(att.get("mime_type") or "") or ""
                media_id = secrets.token_urlsafe(12)
                media_store.save(media_id, ext, data)
                att["media_id"] = media_id
                break
            except Exception as exc:
                logger.warning("discord media download failed", extra={"_attempt": attempt, "_error": str(exc)})


def _attachment_type(mime: str) -> str:
    if mime.startswith("image/"):
        return "animation" if mime == "image/gif" else "photo"
    if mime.startswith("video/"):
        return "video"
    if mime.startswith("audio/"):
        return "audio"
    return "document"


def _raw_from_message(message) -> dict:  # noqa: ANN001 - discord.Message
    attachments = [
        {
            "type": _attachment_type(a.content_type or ""),
            "url": a.url,
            "file_name": a.filename,
            "mime_type": a.content_type,
            "file_size": a.size,
        }
        for a in message.attachments
    ]
    return {
        "message_id": message.id,
        "channel_id": message.channel.id,
        "author_id": message.author.id,
        "author_username": message.author.name,
        "author_display_name": message.author.display_name,
        "content": message.content,
        "is_bot": message.author.bot,
        "attachments": attachments,
    }


def _modal_text(data) -> str:
    """Текст из окна комментария. Ищем поле по custom_id на любой глубине:
    обёртка компонентов окна менялась между версиями API (строка / подпись)."""
    if isinstance(data, dict):
        if data.get("custom_id") == "comment" and "value" in data:
            return str(data.get("value") or "")
        values = data.values()
    elif isinstance(data, list):
        values = data
    else:
        return ""
    for value in values:
        found = _modal_text(value)
        if found:
            return found
    return ""


async def handle_csat_interaction(csat, interaction, tournament: str) -> bool:
    """Нажатие под опросом или отправка окна комментария. True — событие наше.

    Обработчик стоит на событии `interaction`, а не на временной View в памяти:
    кнопки опроса, отправленного вчера, обязаны работать и после перезапуска.
    Свой ли это опрос, решает CsatService по токену и автору события — данным
    из custom_id о человеке не доверяем.

    Discord ждёт подтверждения 3 секунды, а SQLite под нагрузкой может
    держать блокировку дольше. Поэтому сначала подтверждаем (defer), потом
    пишем в базу, потом правим карточку. Исключение — кнопка комментария:
    окно (modal) открывается только первым ответом на событие, отложить его
    нельзя, поэтому оно открывается сразу, а все проверки — при отправке окна.
    """
    import discord

    data = getattr(interaction, "data", None) or {}
    custom_id = data.get("custom_id")
    parsed = parse_custom_id(custom_id) if csat is not None and isinstance(custom_id, str) else None
    if parsed is None:
        return False
    kind, token, _score = parsed

    if kind == "comment":
        try:
            limit = await asyncio.wait_for(asyncio.to_thread(csat.comment_limit), timeout=1.0)
        except Exception:
            limit = DEFAULTS[SETTING_COMMENT_MAX]  # сервер всё равно проверит длину
        modal = discord.ui.Modal(title="Комментарий к оценке", custom_id=modal_id(token))
        modal.add_item(discord.ui.TextInput(
            label="Что не понравилось в обслуживании?", custom_id="comment",
            style=discord.TextStyle.paragraph, required=True, max_length=limit,
        ))
        await interaction.response.send_modal(modal)
        return True

    # Подтверждение без видимого ответа: дальше правим исходную карточку.
    await interaction.response.defer()
    text = _modal_text(data.get("components")) if kind == "modal" else None
    reply = await asyncio.to_thread(
        csat.discord_action, tournament, custom_id, str(interaction.user.id),
        str(interaction.channel_id), str(interaction.id), text,
    )
    if reply is None:
        return True

    if reply.kind == "notice":
        await interaction.followup.send(reply.text, ephemeral=True)
        return True

    view = None
    if reply.kind == "ask_comment":
        view = discord.ui.View(timeout=None)
        view.add_item(discord.ui.Button(label=COMMENT_LABEL, style=discord.ButtonStyle.primary,
                                        custom_id=comment_id(reply.token)))
        view.add_item(discord.ui.Button(label=SKIP_LABEL, style=discord.ButtonStyle.secondary,
                                        custom_id=skip_id(reply.token)))
    try:
        await interaction.edit_original_response(content=reply.text, view=view)
    except Exception as exc:
        # Оценка уже сохранена — сбой правки карточки её не отменяет.
        logger.info("csat card edit failed", extra={"_error": str(exc), "_survey": reply.survey_id})
        try:
            await interaction.followup.send(reply.text, ephemeral=True)
        except Exception:
            pass

    if reply.kind == "final" and reply.survey_id is not None:
        # Сначала человек видит подтверждение, потом тред закрывается. Не
        # выйдет — задание лежит в базе, и фоновый цикл web-процесса повторит.
        await asyncio.to_thread(csat.archive_now, reply.survey_id)
    return True


def _build_bot(service: TicketService, ticket_channel_id: int, media_store: MediaStore | None = None,
               tournament: str = DEFAULT_TOURNAMENT, socks_proxy: str = ""):
    import discord  # lazy: only the worker process needs discord.py

    intents = discord.Intents.default()
    intents.message_content = True
    open_url = socks_opener(socks_proxy)

    # Соединение с Discord — и websocket, и REST — идёт через тот же локальный
    # прокси: провайдер режет имя в TLS-приветствии, и напрямую шлюз просто не
    # поднимается (см. docs/DISCORD.md).
    connector = None
    if socks_proxy:
        from aiohttp_socks import ProxyConnector

        # socks5h — привычная запись «имя разрешает прокси», но aiohttp_socks
        # такой схемы не знает и просит это же отдельным флагом.
        connector = ProxyConnector.from_url(
            socks_proxy.replace("socks5h://", "socks5://"), rdns=True
        )

    class CreateTicketView(discord.ui.View):
        def __init__(self) -> None:
            super().__init__(timeout=None)

        @discord.ui.button(label=BUTTON_LABEL, style=discord.ButtonStyle.primary, custom_id=BUTTON_ID)
        async def create(self, interaction: "discord.Interaction", _button: "discord.ui.Button") -> None:
            # Ack within Discord's 3s interaction window before doing slow work.
            await interaction.response.defer(ephemeral=True)

            # One open ticket per user: point them at the existing thread instead
            # of opening a second one (its messages would land on the old ticket).
            # Обязательно в пределах своего турнира: серверов два, и человек,
            # состоящий в обоих, иначе получил бы ссылку на чужой тред.
            existing_ticket = await asyncio.to_thread(
                service.tickets.get_open_for_user, "discord", str(interaction.user.id),
                tournament,
            )
            if existing_ticket:
                thread_id = (existing_ticket.conversation_ref or {}).get("channel_id")
                existing_thread = None
                if thread_id:
                    try:
                        existing_thread = await interaction.client.fetch_channel(int(thread_id))
                    except discord.HTTPException:
                        existing_thread = None  # thread gone → let them open a new one
                # Отправлять в ветку, которой человек не видит, — тупик: писать
                # он не может, попросить закрыть обращение тоже, а кнопка будет
                # отказывать, пока менеджер сам не закроет тикет. Возвращаем в
                # ветку; не вышло — пусть заводит новую, это лучше тупика.
                if existing_thread is not None and not await ensure_member(
                    existing_thread, interaction.user
                ):
                    existing_thread = None
                if existing_thread is not None:
                    await interaction.followup.send(
                        f"У вас уже есть открытое обращение: {existing_thread.mention}\n"
                        "Продолжайте переписку там — оператор ответит в том же треде.",
                        ephemeral=True,
                    )
                    return

            name = f"Тикет · {interaction.user.display_name}"[:100]
            try:
                thread = await interaction.channel.create_thread(
                    name=name, type=discord.ChannelType.private_thread, invitable=False,
                    # Неделя: долгое обращение не должно уйти в архив
                    # раньше, чем менеджер его закроет и пришлёт опрос.
                    auto_archive_duration=THREAD_AUTO_ARCHIVE,
                )
            except discord.HTTPException:  # no private-thread permission → public
                thread = await interaction.channel.create_thread(
                    name=name, type=discord.ChannelType.public_thread,
                    auto_archive_duration=THREAD_AUTO_ARCHIVE,
                )
            if not await ensure_member(thread, interaction.user):
                # Ветку, в которую не удалось добавить автора, оставлять нельзя:
                # он её не увидит, а бот бодро отрапортует «тикет создан». Молчать
                # об этом тем более нельзя — человек будет ждать ответа в пустоту.
                try:
                    await thread.delete()
                except Exception:
                    logger.warning("orphan thread left behind", extra={"_thread": thread.id})
                await interaction.followup.send(
                    "Не получилось открыть обращение — попробуйте ещё раз через минуту. "
                    "Если не выйдет, напишите нам в Telegram.",
                    ephemeral=True,
                )
                return
            welcome = discord.Embed(
                title="Обращение создано",
                description=(
                    f"{interaction.user.mention}, опишите ваш вопрос — оператор поддержки ответит здесь.\n"
                    "Можно прикреплять скриншоты и файлы."
                ),
                color=0x5865F2,
            )
            await thread.send(embed=welcome)
            await interaction.followup.send(f"Тикет создан: {thread.mention}", ephemeral=True)

    csat = getattr(service, "csat", None)
    thread_closed = getattr(service, "discord_thread_closed", None)
    notified_threads: set[int] = set()

    class TicketBot(discord.Client):
        async def setup_hook(self) -> None:
            self.add_view(CreateTicketView())

        async def on_ready(self) -> None:
            logger.info("discord gateway ready", extra={"_user": str(self.user)})

        async def on_interaction(self, interaction: "discord.Interaction") -> None:
            try:
                await handle_csat_interaction(csat, interaction, tournament)
            except Exception as exc:
                logger.warning("csat interaction failed", extra={"_error": str(exc)}, exc_info=True)

        async def on_message(self, message: "discord.Message") -> None:
            if message.author.bot:
                return
            parent_id = getattr(message.channel, "parent_id", None)
            if parent_id != ticket_channel_id:
                return
            # Обращение в этом треде уже закрыто — идёт опрос, тред в архиве
            # или его вручную вернули. Сообщение игрока здесь не новый тикет,
            # не повод будить ИИ и не комментарий к оценке (комментарий — только
            # через окно опроса). Новое обращение — кнопкой «Создать тикет».
            if thread_closed is not None and await asyncio.to_thread(
                thread_closed, tournament, message.channel.id
            ):
                logger.info("message in closed thread ignored", extra={"_thread": message.channel.id})
                if message.channel.id not in notified_threads:
                    # Один раз на тред за жизнь процесса: подсказать, а не спамить.
                    notified_threads.add(message.channel.id)
                    try:
                        await message.channel.send(CLOSED_THREAD_NOTICE)
                    except Exception as exc:
                        logger.info("closed thread notice failed", extra={"_error": str(exc)})
                return
            inbound = parse_message(_raw_from_message(message), tournament)
            if inbound is None:
                return
            if inbound.attachments and media_store is not None:
                await asyncio.to_thread(_download_attachments, inbound.attachments, media_store, open_url)
            ticket = await asyncio.to_thread(service.handle_inbound, inbound)
            # Name the thread after the ticket code once it exists (helper.gg style).
            if ticket and ticket.ticket_code and message.channel.name != ticket.ticket_code:
                try:
                    await message.channel.edit(name=ticket.ticket_code)
                except discord.HTTPException as exc:
                    logger.warning("thread rename failed", extra={"_error": str(exc)})

    return TicketBot(intents=intents, connector=connector), CreateTicketView


def main() -> None:
    if get_settings().support_channel_mode == "mock":
        # В демо-режиме каналы поддельные: шлюз подключился бы к настоящему
        # Discord с боевым токеном. Отказываемся явно.
        raise RuntimeError("SUPPORT_CHANNEL_MODE=mock: Discord Gateway в демо-режиме не запускается")
    service, settings, media_store = _build_service()
    if len(sys.argv) > 1 and sys.argv[1] == "post-panel":
        # Разовая публикация идёт обычным запросом, без клиента discord.py:
        # его одноразовый вход через прокси на боевой машине не проходит вовсе.
        message_id = DiscordClient(
            settings.discord_bot_token, settings.discord_socks_proxy
        ).create_panel(settings.discord_ticket_channel_id, PANEL_EMBED, PANEL_COMPONENTS)
        logger.info("panel posted", extra={"_message_id": message_id})
        return

    async def _run() -> None:
        # Бот создаётся уже внутри цикла событий: соединитель прокси требует
        # запущенного цикла и вне него падает на старте.
        bot, _view = _build_bot(service, settings.discord_ticket_channel_id, media_store,
                                tournament=settings.discord_tournament,
                                socks_proxy=settings.discord_socks_proxy)
        await bot.start(settings.discord_bot_token)

    asyncio.run(_run())


if __name__ == "__main__":
    main()
