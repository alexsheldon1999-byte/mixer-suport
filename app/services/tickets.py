from __future__ import annotations

import json
import logging
import mimetypes
import secrets
import time
from datetime import datetime, timezone
from pathlib import Path

from app.channels.base import ChannelAdapter
from app.models import InboundMessage, OutboundResult, Ticket
from app.services.codes import build_ticket_code
from app.services.richtext import SCRIPT_IMAGE_MARKER, sanitize_telegram_html
from app.services.sources import BOT_DM, CHANNEL_COMMENT, CHANNEL_DIRECT
from app.services.push import PushMessage
from app.services.shifts import shift_bounds
from app.services.tournaments import registration_enabled, tournament_label
from app.storage.comments import ChannelCommentRepository
from app.storage.registrations import RegistrationRepository
from app.storage.tickets import DISCARDED, OPEN_STATUSES, UNAUTHORIZED, CloseRefused, TicketRepository

__all__ = ["CloseRefused", "TicketClosedError", "ChannelNotConfiguredError", "TicketService"]


class ChannelNotConfiguredError(RuntimeError):
    """Raised when replying to a ticket whose platform adapter is missing."""


class TicketClosedError(RuntimeError):
    """Ответ в закрытое обращение. Разговор окончен — у игрока уже опрос."""


def _attachment_type(mime: str) -> str:
    if mime.startswith("image/"):
        return "animation" if mime == "image/gif" else "photo"
    if mime.startswith("video/"):
        return "video"
    if mime.startswith("audio/"):
        return "audio"
    return "document"

logger = logging.getLogger(__name__)

REGISTRATION_SENT_TEXT = "📝 Заявка на регистрацию отправлена — оператор её рассмотрит. Вопрос можно задать в любой момент."
REGISTRATION_PENDING_TEXT = "⏳ Ваша заявка на регистрацию уже на рассмотрении."
REGISTRATION_APPROVED_TEXT = "✅ Вы уже зарегистрированы."
REGISTRATION_WELCOME_TEXT = (
    "Выдали вам доступ к функционалу платформы!\n\n"
    "Теперь вам нужно перезайти в свой аккаунт и у вас появятся окошки "
    "для полной верификации.\n"
    "Напишите нам как заполните все поля."
)
AUTO_ACK_TEXT = "✅ Ваш вопрос принят в работу — сотрудник поддержки ответит вам в ближайшее время."
COMMENT_ACCEPTED_TEXT = "✅ Ваш запрос принят в обработку — сотрудник поддержки ответит вам в ближайшее время."


class MessageDeleteError(Exception):
    """Платформа отказалась удалять сообщение — менеджер должен это увидеть."""


class TicketService:
    """Platform-agnostic ticket core: registration requests, ingest, claim, reply, close."""

    def __init__(
        self,
        tickets: TicketRepository,
        adapters: dict[str, ChannelAdapter],
        registrations: RegistrationRepository | None = None,
        comments: ChannelCommentRepository | None = None,
        access_code: str = "биба",
        sheets=None,
        media_store=None,
        classifier=None,
        tz_offset: int = 3,
        day_start_hour: int = 8,
        night_start_hour: int = 20,
        push=None,   # None → push не рассылается, всё остальное работает как прежде
        users=None,  # нужен, чтобы разбудить всю смену на новом тикете
        shifts=None,  # журнал смен: будим только тех, кто на линии
        direct_autoreply=None,  # tournament → текст автоответа вместо тикета
        invites=None,  # промокоды: по ним игрок регистрируется в турнире
        closed_dm=None,  # tournament → ответ для закрытой лички бота (None — открыта)
        csat=None,  # оценки поддержки: None — закрытие работает как прежде
    ) -> None:
        self.csat = csat
        self.tickets = tickets
        self.adapters = adapters
        self.registrations = registrations
        self.comments = comments
        self.access_code = access_code
        self.sheets = sheets
        self.media_store = media_store
        self.classifier = classifier  # None → темы не определяются, всё работает как раньше
        self.tz_offset = tz_offset
        self.day_start_hour = day_start_hour
        self.night_start_hour = night_start_hour
        self.push = push
        self.users = users
        self.shifts = shifts
        # Временная мера: контур ещё не обслуживается людьми, и вместо тикета
        # человек получает готовый ответ. Снимается настройкой, без правки кода.
        self.direct_autoreply = direct_autoreply or (lambda tournament: None)
        # Промокоды заменили единое кодовое слово: по коду видно, кто привёл
        # игрока. Пусто — работает только слово из настроек, как раньше.
        self.invites = invites
        # Личка бота закрыта: регистрация и поддержка живут в сообщениях
        # сообщества, а в личке человек получает подсказку, куда идти.
        self.closed_dm = closed_dm or (lambda tournament: None)

    def handle_inbound(self, message: InboundMessage) -> Ticket | None:
        """Entry point for the poller/gateway. The access code creates a
        registration request; every other message opens/updates a ticket
        (support is available to everyone, registered or not)."""
        if message.source == BOT_DM:
            reply = self.closed_dm(message.tournament)
            # Именно `is not None`: пустая строка означает «закрыто и молчим».
            if reply is not None:
                if reply:
                    self._send_canned(message, reply)
                logger.info(
                    "bot dm closed",
                    extra={"_tournament": message.tournament, "_user": message.external_user_id},
                )
                return None

        if message.source == CHANNEL_DIRECT:
            text = self.direct_autoreply(message.tournament)
            if text:
                self._send_canned(message, text)
                logger.info(
                    "channel direct auto-answered",
                    extra={"_tournament": message.tournament, "_user": message.external_user_id},
                )
                return None

        if message.source == CHANNEL_COMMENT:
            if self.comments is not None:
                self.comments.create_pending(message)
            logger.info("channel comment queued", extra={"_user": message.external_user_id})
            return None

        if self.registrations is not None and registration_enabled(message.tournament):
            text = (message.text or "").strip()
            invite = self.invites.find_active(text) if self.invites is not None else None
            # Кодовое слово из настроек остаётся запасным входом, пока оно
            # задано: снимать его нужно осознанно, а не мимоходом вместе с
            # переходом на промокоды.
            legacy = bool(self.access_code) and text.casefold() == self.access_code.casefold()
            if not invite and not legacy:
                return self._handle_ticket_message(message)

            # Инвайт гасим ДО создания заявки: два игрока могут прислать один
            # пересланный купон почти одновременно, и выиграть должен один.
            if invite and not self.invites.redeem(invite["id"]):
                return self._handle_ticket_message(message)

            result = self.registrations.create_request(
                message.platform, message.external_user_id,
                message.external_username, message.display_name,
                tournament=message.tournament,
                invite=invite,
                conversation_ref=message.conversation_ref,
            )
            if invite:
                # Заявка уже есть — привязываем к ней погашенный купон, чтобы
                # было видно, кого именно он привёл.
                created = self.registrations.get(message.platform, message.external_user_id)
                if created:
                    self.invites.attach_registration(invite["id"], created["id"])

            reply = {
                "created": REGISTRATION_SENT_TEXT,
                "pending": REGISTRATION_PENDING_TEXT,
                "approved": REGISTRATION_APPROVED_TEXT,
            }.get(result, REGISTRATION_SENT_TEXT)
            logger.info(
                "registration request",
                extra={
                    "_user": message.external_user_id, "_result": result,
                    "_invite": invite["code"] if invite else None,
                },
            )
            self._send(message, reply)
            return None

        return self._handle_ticket_message(message)

    def announce_registration(self, record: dict) -> bool:
        """Сообщить человеку, что его заявку одобрили.

        Адрес берём из самой заявки: он пришёл вместе с промокодом. У заявок,
        заведённых до появления этого поля, его нет — таким не пишем, но и не
        падаем: одобрение важнее уведомления и не должно от него зависеть.
        """
        ref = record.get("conversation_ref")
        if not ref:
            logger.info("registration welcome skipped: no address",
                        extra={"_user": record.get("external_user_id")})
            return False
        if isinstance(ref, str):
            ref = json.loads(ref)
        adapter = self._resolve_adapter(record["platform"], record.get("tournament") or "")
        if adapter is None:
            logger.warning("registration welcome skipped: no adapter",
                           extra={"_platform": record["platform"]})
            return False
        try:
            adapter.send(ref, REGISTRATION_WELCOME_TEXT)
        except Exception as exc:
            # Заявку уже одобрили — откатывать её из-за молчащего мессенджера
            # нельзя. Менеджер увидит человека зарегистрированным, а промах
            # доставки останется в журнале.
            logger.warning("registration welcome failed",
                           extra={"_user": record.get("external_user_id"), "_error": str(exc)})
            return False
        logger.info("registration welcome sent", extra={"_user": record.get("external_user_id")})
        return True

    def _send_canned(self, message: InboundMessage, text: str) -> None:
        """Заготовленная фраза с повтором.

        Связь с Telegram временами отваливается на секунды. Для такой фразы
        повтор лучше молчания: худшее, что может случиться, — человек увидит её
        дважды. Обычные ответы менеджеров так не повторяем: там дубль портит
        переписку.
        """
        for _ in range(3):
            if self._send(message, text) is not None:
                return
            time.sleep(2)

    def _handle_ticket_message(self, message: InboundMessage) -> Ticket | None:
        """Обычное сообщение: заводим или продолжаем обращение."""
        is_new = self.tickets.get_open_for_user(
            message.platform, message.external_user_id, message.tournament, message.source
        ) is None
        ticket = self.ingest_inbound(message)
        # Auto-acknowledge only private bot DMs of a tournament that has them
        # (Super Mixer). Channel comments / Direct Messages / Discord get no bot
        # reply — the CM answers there manually.
        if (
            is_new and ticket is not None and ticket.status != UNAUTHORIZED
            and message.source in (BOT_DM, CHANNEL_DIRECT)
            and registration_enabled(message.tournament)
        ):
            # В режиме автоответа подтверждение шлёт воркер — либо вместе с
            # эскалацией, либо не шлёт вовсе, если ИИ ответил сам. Иначе
            # пользователь получил бы два сообщения подряд.
            if not (self.classifier is not None and self.classifier.handles_reply()):
                self._send_auto_ack(ticket, message)
        return ticket

    def _send_auto_ack(self, ticket: Ticket, message: InboundMessage) -> None:
        result = self._send(message, AUTO_ACK_TEXT)
        self.tickets.add_message(
            ticket.id, direction="out", author_type="system", text=AUTO_ACK_TEXT,
            external_message_id=result.external_message_id if result else None,
        )

    def send_auto_ack(self, ticket_id: int) -> None:
        """Подтверждение приёма по id тикета — вызывается воркером ИИ при эскалации."""
        ticket = self.tickets.get_by_id(ticket_id)
        if ticket is None:
            return
        adapter = self._resolve_adapter(ticket.platform, ticket.tournament)
        if adapter is None:
            return
        try:
            result = adapter.send(ticket.conversation_ref, AUTO_ACK_TEXT)
        except Exception as exc:
            logger.warning("auto ack failed", extra={"_ticket_id": ticket_id, "_error": str(exc)})
            return
        self.tickets.add_message(
            ticket_id, direction="out", author_type="system", text=AUTO_ACK_TEXT,
            external_message_id=result.external_message_id if result else None,
        )

    def send_as_ai(self, ticket: Ticket, text: str):
        """Ответ от имени ИИ. Не трогает first_response — это метрика живого КМ."""
        adapter = self._resolve_adapter(ticket.platform, ticket.tournament)
        if adapter is None:
            return None
        try:
            result = adapter.send(ticket.conversation_ref, text)
        except Exception as exc:
            logger.warning("ai reply send failed", extra={"_ticket_id": ticket.id, "_error": str(exc)})
            return None
        self.tickets.add_message(
            ticket.id, direction="out", author_type="ai", text=text,
            external_message_id=result.external_message_id if result else None,
        )
        return result

    def accept_comment(self, comment_id: int, cm_id: int) -> Ticket | None:
        if self.comments is None:
            return None
        row = self.comments.claim(comment_id, cm_id)
        if row is None:
            return None
        message = InboundMessage(
            platform=row["platform"],
            external_user_id=row["external_user_id"],
            external_username=row["external_username"],
            display_name=row["display_name"],
            conversation_ref=row["conversation_ref"],
            text=row["text"],
            attachments=row["attachments"],
            external_message_id=row["external_message_id"],
            sent_at=datetime.fromisoformat(row["sent_at_utc"]) if row["sent_at_utc"] else None,
            tournament=row["tournament"],
            source=CHANNEL_COMMENT,
        )
        ticket = self.ingest_inbound(message)
        result = self._send(message, COMMENT_ACCEPTED_TEXT)
        self.tickets.add_message(
            ticket.id, direction="out", author_type="system", text=COMMENT_ACCEPTED_TEXT,
            external_message_id=result.external_message_id if result else None,
        )
        self.comments.mark_accepted(comment_id, ticket.id)
        return ticket

    def set_comment_reaction(self, comment_id: int, cm_id: int, emoji: str | None) -> dict | None:
        """Put the bot's reaction on a channel comment and remember it locally.
        The reaction lands in Telegram itself, so the author sees it."""
        if self.comments is None:
            return None
        row = self.comments.get(comment_id)
        if row is None:
            return None
        adapter = self._resolve_adapter(row["platform"], row["tournament"])
        react = getattr(adapter, "set_reaction", None)
        if react is None:
            raise ChannelNotConfiguredError(
                f"канал «{row['platform']}» не умеет реакции или не настроен в этом процессе"
            )
        react(row["conversation_ref"], emoji)
        return self.comments.set_reaction(comment_id, emoji, cm_id)

    def delete_comment(self, comment_id: int, cm_id: int) -> dict | None:
        """Убрать комментарий пользователя под постом.

        Удаляем у людей и только потом помечаем у себя: обратный порядок дал бы
        «удалено» в панели при живом сообщении в канале — худший исход.
        """
        if self.comments is None:
            return None
        row = self.comments.get(comment_id)
        if row is None:
            return None
        if row.get("deleted_at_utc"):
            return row  # уже убран, повтор не ошибка

        self._delete_in_channel(row)
        logger.info("comment deleted", extra={"_comment_id": comment_id, "_cm_id": cm_id})
        return self.comments.mark_deleted(comment_id, cm_id)

    def _delete_in_channel(self, row: dict) -> None:
        adapter = self._resolve_adapter(row["platform"], row["tournament"])
        deleter = getattr(adapter, "delete", None) if adapter else None
        if deleter is None:
            raise ChannelNotConfiguredError(
                f"канал «{row['platform']}» не умеет удаление или не настроен в этом процессе"
            )
        message_id = row.get("external_message_id") or row["conversation_ref"].get("reply_to_message_id")
        if not message_id:
            raise MessageDeleteError("у комментария нет идентификатора сообщения")
        try:
            deleter(row["conversation_ref"], message_id)
        except Exception as exc:
            # Права у бота есть (он админ группы), поэтому чаще всего это
            # сообщение, удалённое до нас, или слишком старое.
            logger.warning("comment delete failed", extra={"_error": str(exc)})
            raise MessageDeleteError(f"Telegram не дал удалить комментарий: {exc}") from exc

    def _resolve_adapter(self, platform: str, tournament: str) -> ChannelAdapter | None:
        """A tournament may have its own bot (e.g. telegram:mixer_cup); otherwise
        fall back to the platform-wide adapter (telegram)."""
        return self.adapters.get(f"{platform}:{tournament}") or self.adapters.get(platform)

    def _schedule_ai(self, ticket: Ticket, text: str | None, *, has_attachments: bool, reason: str) -> None:
        if self.classifier is None:
            logger.info("ai schedule skipped", extra={"_ticket_id": ticket.id, "_reason": "no_classifier"})
            return
        logger.info("ai schedule requested", extra={"_ticket_id": ticket.id, "_reason": reason})
        # Queued, not awaited: intake must not wait for the model.
        if self.classifier.schedule(ticket.id, text, has_attachments=has_attachments):
            self.tickets.set_ai_state(ticket.id, "handling")

    def _send(self, message: InboundMessage, text: str):
        adapter = self._resolve_adapter(message.platform, message.tournament)
        if adapter is None:
            return None
        try:
            return adapter.send(message.conversation_ref, text)
        except Exception as exc:
            logger.warning("bot reply failed", extra={"_error": str(exc)}, exc_info=True)
            return None

    def _is_authorized(self, message: InboundMessage) -> bool:
        """Прошёл ли человек регистрацию в турнире.

        Там, где регистрации нет (Mixer Cup), авторизованы все: делить их не по
        чему, и вводить такое деление задним числом было бы сюрпризом.

        Регистрация живёт в Telegram — промокод человек присылает боту. У
        аккаунта Discord такой записи нет и быть не может, поэтому там правило
        не применяется: иначе весь контур Discord оказался бы вне очереди.
        """
        if message.platform != "telegram":
            return True
        if not registration_enabled(message.tournament) or self.registrations is None:
            return True
        record = self.registrations.get(message.platform, message.external_user_id)
        return bool(record and record["status"] == "approved")

    def ingest_inbound(self, message: InboundMessage) -> Ticket:
        # Обращения незарегистрированных живут отдельно: их не видно в очереди,
        # они не идут в статистику и в таблицу. Смотреть их можно фильтром
        # «Без авторизации» — молча выбрасывать написанное человеком нельзя.
        authorized = self._is_authorized(message)
        statuses = OPEN_STATUSES if authorized else (UNAUTHORIZED,)

        # Scoped by source too: a comment and a channel DM from the same person
        # are different conversations and must not land in one ticket.
        existing = self.tickets.get_open_for_user(
            message.platform, message.external_user_id, message.tournament, message.source,
            statuses=statuses,
        )
        if existing is not None:
            if existing.conversation_ref != message.conversation_ref:
                # Same source, different thread (e.g. a comment under another
                # post) — answer where the user wrote last.
                self.tickets.update_conversation_ref(existing.id, message.conversation_ref)
            self.tickets.add_message(
                existing.id,
                direction="in",
                author_type="user",
                text=message.text,
                attachments=message.attachments,
                external_message_id=message.external_message_id,
                dedup_key=message.dedup_key,
            )
            self.tickets.touch_user_message(existing.id)
            logger.info("message appended", extra={"_ticket_id": existing.id})
            updated = self.tickets.get_by_id(existing.id) or existing
            if authorized:
                # Обращения без авторизации не будят смену: их нет в очереди,
                # и звать к ним некого.
                self._push_new_message(updated)
            # Уточняющие сообщения тоже идут к ИИ — иначе он отвечает только на
            # первое и замолкает. Решение «браться или нет» за воркером: он знает
            # режим и не станет перебивать менеджера, который уже взял тикет.
            if self.classifier is not None and self.classifier.wants_followup(updated):
                self._schedule_ai(updated, message.text, has_attachments=bool(message.attachments), reason="followup")
            return updated

        created = message.sent_at or datetime.now(timezone.utc)
        ticket = self.tickets.create(
            platform=message.platform,
            external_user_id=message.external_user_id,
            external_username=message.external_username,
            display_name=message.display_name,
            conversation_ref=message.conversation_ref,
            first_text=message.text,
            created_at_utc=created.isoformat(),
            ticket_code=self._next_code(created, message.tournament),
            tournament=message.tournament,
            source=message.source,
            status="open" if authorized else UNAUTHORIZED,
        )
        self.tickets.add_message(
            ticket.id,
            direction="in",
            author_type="user",
            text=message.text,
            attachments=message.attachments,
            external_message_id=message.external_message_id,
            dedup_key=message.dedup_key,
        )
        logger.info(
            "ticket created",
            extra={
                "_ticket_id": ticket.id, "_platform": message.platform,
                "_authorized": authorized,
            },
        )
        if not authorized:
            # Ни уведомления, ни выгрузки в таблицу, ни разбора ИИ: обращения
            # без авторизации ждут, пока человек зарегистрируется.
            return ticket

        self._push_new_ticket(ticket)
        self._sheets_sync(ticket)
        self._schedule_ai(ticket, message.text, has_attachments=bool(message.attachments), reason="created")
        return ticket

    def _next_code(self, created: datetime, tournament: str) -> str:
        # Нумерация — по смене, а не по суткам: буква D/N в коде меняется на
        # границе 8:00 и 20:00, и номер обязан сбрасываться вместе с ней. Иначе
        # ночная смена продолжает дневную: D…-10, потом N…-11.
        #
        # Считаем по обоим контурам сразу. Раньше счёт шёл внутри турнира, и
        # код переставал быть именем: в одну смену рождались два разных
        # обращения с кодом D2108-03. В отчёте они вставали двумя строками, и
        # менеджер видел одно и то же обращение, наказанное дважды.
        since, until = shift_bounds(created, self.tz_offset, self.day_start_hour, self.night_start_hour)
        seq = self.tickets.count_created_between(since, until) + 1
        return build_ticket_code(created, seq, self.tz_offset, self.day_start_hour, self.night_start_hour)

    def _on_shift_ids(self) -> list[int]:
        """Кого будить — тех, кто открыл смену.

        Раньше рассылка уходила всем активным учётным записям, и уведомление
        приходило людям, которые сегодня не работают: ночью, в выходной, в
        отпуске. Толку от такого сигнала нет, а привычка не смотреть на
        уведомления вырабатывается быстро.

        `open_shifts` сам отбрасывает отключённые учётки, поэтому фильтровать
        повторно нечего.

        Журнал смен не подключён (`shifts=None`) — остаётся прежнее поведение:
        это путь для тестов и для сборок, где смен нет вовсе.
        """
        if self.shifts is not None:
            return [row["cm_id"] for row in self.shifts.open_shifts()]
        if self.users is None:
            return []
        return [u.id for u in self.users.list_by_role("cm") if u.is_active]

    def _push_new_ticket(self, ticket: Ticket) -> None:
        """Новый тикет ждёт любого менеджера, поэтому будим всю смену."""
        if self.push is None:
            return
        cm_ids = self._on_shift_ids()
        if not cm_ids:
            # Смену никто не открыл. Обращение не потеряется: оно видно в пуле,
            # а через порог ожидания о нём напомнит сторож — уже тем, кто к тому
            # времени заступит.
            logger.info("push skipped, nobody on shift", extra={"_ticket_id": ticket.id})
            return
        self.push.send(PushMessage(
            cm_ids=cm_ids,
            title="Новый тикет",
            body=f"{ticket.ticket_code or ''} · {tournament_label(ticket.tournament)}".strip(" ·"),
            tag=f"new-ticket-{ticket.id}",
            url="/tickets",
        ))

    def _push_new_message(self, ticket: Ticket) -> None:
        """Кого будить на ответ игрока — зависит от того, кому тикет принадлежит.

        Есть владелец — это его работа, остальным сигнал только мешает.
        Владельца нет — зовём всю смену, независимо от того, вели диалог раньше
        или нет.

        Раньше нетронутый тикет из пула здесь пропускался: считалось, что он и
        так виден как новый. На деле он получал ровно один сигнал — в момент
        создания, — и дальше молчал: игрок дописывал, а смена об этом не знала.
        Обращение D2508-20 так провисело 21 минуту при нормативе в три.
        """
        if self.push is None:
            return
        if ticket.assigned_cm_id is not None:
            # Владельцу — всегда, даже если смену он уже закрыл: обращение
            # закреплено за ним, и разговор продолжать ему.
            cm_ids = [ticket.assigned_cm_id]
            title = "Новое сообщение"
        else:
            cm_ids = self._on_shift_ids()
            title = "Сообщение в тикете без владельца"
        if not cm_ids:
            logger.info("push skipped, nobody on shift", extra={"_ticket_id": ticket.id})
            return
        self.push.send(PushMessage(
            cm_ids=cm_ids,
            title=title,
            body=f"{ticket.ticket_code or ''} · {tournament_label(ticket.tournament)}".strip(" ·"),
            tag=f"unread-{ticket.id}",
            url="/tickets",
        ))

    def _sheets_sync(self, ticket: Ticket | None) -> None:
        """Выгрузка в таблицу. Обращения без авторизации туда не идут.

        Проверка стоит здесь, а не у каждого вызова: закрытие и ответ тоже
        синхронизируют строку, и забыть её в одном из мест было бы легко.
        """
        if self.sheets is not None and ticket is not None and ticket.status != UNAUTHORIZED:
            self.sheets.sync(ticket)

    def claim(self, ticket_id: int, cm_id: int) -> Ticket | None:
        self.tickets.claim(ticket_id, cm_id)
        ticket = self.tickets.get_by_id(ticket_id)
        if ticket is not None and self.classifier is not None and self.classifier.wants_claim_backfill(ticket):
            self._schedule_ai(ticket, ticket.first_text, has_attachments=False, reason="claim_backfill")
        return ticket

    def discard(self, ticket_id: int, cm_id: int) -> Ticket | None:
        """Признать обращение флудом: оно уходит из очереди и из статистики.

        Игроку ничего не пишем и ничего не удаляем у него: во-первых, отвечать
        флуду — значит поощрять его, во-вторых, ошибка менеджера не должна
        оборачиваться сообщением живому человеку.

        Переписка остаётся в базе и видна в истории обращений этого игрока —
        если следом он напишет по делу, менеджер увидит, что было до этого.
        """
        if not self.tickets.discard(ticket_id, cm_id):
            return None
        logger.info("ticket discarded as flood", extra={"_ticket_id": ticket_id, "_cm_id": cm_id})
        return self.tickets.get_by_id(ticket_id)

    def release(self, ticket_id: int, cm_id: int) -> Ticket | None:
        """Отказаться от обращения — вернуть его в общий пул.

        Игроку ничего не отправляем: для него ничего не изменилось, он ждёт
        ответа. Сообщать «ваш вопрос передали другому» значит признаваться в
        своей кухне и заставлять человека волноваться.
        """
        if not self.tickets.release(ticket_id, cm_id):
            return None
        logger.info("ticket released", extra={"_ticket_id": ticket_id, "_cm_id": cm_id})
        return self.tickets.get_by_id(ticket_id)

    def delete_own_message(self, ticket_id: int, message_id: int, cm_id: int) -> None:
        """Убрать ответ менеджера из чата пользователя и пометить его в переписке.

        Порядок важен: сначала удаляем у пользователя, и только при успехе
        ставим метку. Иначе в панели было бы «удалено», а человек продолжал бы
        видеть сообщение — худший из возможных исходов.
        """
        message = self.tickets.get_message(message_id)
        ticket = self.tickets.get_by_id(ticket_id)
        if message is None or ticket is None or message.ticket_id != ticket_id:
            raise MessageDeleteError("сообщение не найдено")
        if message.direction != "out" or message.author_type not in ("cm", "ai"):
            raise MessageDeleteError("удалять можно только ответы поддержки")
        if message.author_type == "cm" and message.author_cm_id != cm_id:
            raise MessageDeleteError("удалить можно только своё сообщение")
        if message.deleted_at_utc:
            return  # уже удалено — повтор не ошибка

        if message.external_message_id:
            adapter = self._adapter_for(ticket)
            deleter = getattr(adapter, "delete", None)
            if deleter is None:
                raise MessageDeleteError("этот канал не поддерживает удаление")
            try:
                deleter(ticket.conversation_ref, message.external_message_id)
            except Exception as exc:
                # У Telegram это чаще всего истёкшие 48 часов.
                logger.warning("message delete failed", extra={"_message_id": message_id, "_error": str(exc)})
                raise MessageDeleteError(
                    "не удалось удалить сообщение у пользователя — возможно, прошло больше 48 часов"
                ) from exc

        self.tickets.mark_message_deleted(message_id, cm_id)
        logger.info("message deleted", extra={"_ticket_id": ticket_id, "_message_id": message_id})

    def _send_guarded(self, send, context: dict) -> OutboundResult:
        """Отправить ответ, пережив обрыв ответа мессенджера.

        Таймаут чтения означает «запрос ушёл, подтверждения нет»: у пользователя
        сообщение почти наверняка есть. Раньше это была ошибка 500 — ответ не
        попадал в переписку, менеджер не видел его в панели и отправлял снова
        (в проде так ушло три копии подряд). Теперь сообщение сохраняется без
        external_message_id, и панель показывает его как неподтверждённое.

        Обрыв соединения (URLError) сюда не попадает намеренно: там запрос до
        Telegram не дошёл, и показывать несуществующий ответ было бы враньём.
        """
        try:
            return send()
        except TimeoutError:
            logger.warning("send timed out, storing unconfirmed", extra=context)
            return OutboundResult(external_message_id=None)

    @staticmethod
    def _ensure_open(ticket: Ticket) -> None:
        """Закрытое и убранное — не для ответов. Раньше ответ в закрытый тикет
        молча переводил его обратно «в работу», а у игрока в это время уже
        висел опрос об оценке."""
        if ticket.status in ("closed", DISCARDED):
            raise TicketClosedError("обращение закрыто — ответить в него нельзя")

    def _begin_send(self, ticket_id: int, cm_id: int, op: int | None) -> int:
        """Резервирование отправки (см. TicketRepository.begin_send). Скрипт
        передаёт своё — одно на все его сообщения, чтобы закрытие не вклинилось
        между ними."""
        if op is not None:
            return op
        reserved = self.tickets.begin_send(ticket_id, cm_id)
        if reserved is None:
            raise TicketClosedError("обращение закрыто — ответить в него нельзя")
        return reserved

    def _deliver(self, ticket_id: int, cm_id: int, op: int | None, send, *, text, attachments=None,
                 before_finish=None) -> Ticket | None:
        """Протокол ответа: резерв → отправка без транзакции → одна транзакция
        с сообщением, взятием, первой реакцией и статусом.

        Пока резерв активен, тикет не закрыть. Если резерв погасили (процесс
        перезапускали, срок вышел), итог отправки статус уже не тронет — так
        закрытое обращение не может вернуться в работу."""
        own = op is None
        op = self._begin_send(ticket_id, cm_id, op)
        ticket = self.tickets.get_by_id(ticket_id)
        try:
            adapter = self._adapter_for(ticket)
            result = self._send_guarded(
                lambda: send(adapter, ticket),
                {"_ticket_id": ticket.id, "_platform": ticket.platform},
            )
        except Exception:
            if own:
                self.tickets.end_send(op, "failed")
            raise
        if before_finish is not None:
            attachments = before_finish()
        applied = self.tickets.finish_send(
            op, ticket_id, cm_id, text=text, attachments=attachments,
            external_message_id=result.external_message_id, release=own,
        )
        if not applied:
            logger.warning("reply landed after its reservation ended",
                           extra={"_ticket_id": ticket_id, "_op": op})
        ticket = self.tickets.get_by_id(ticket_id)
        self._sheets_sync(ticket)
        return ticket

    def reply(self, ticket_id: int, cm_id: int, text: str, *, _op: int | None = None) -> Ticket | None:
        ticket = self.tickets.get_by_id(ticket_id)
        if ticket is None:
            return None
        self._ensure_open(ticket)

        # The composer sends rich HTML — normalise to Telegram-safe HTML so the
        # send never 400s and the stored/rendered text is XSS-free.
        text = sanitize_telegram_html(text)
        return self._deliver(
            ticket_id, cm_id, _op,
            lambda adapter, t: adapter.send(t.conversation_ref, text), text=text,
        )

    def reply_media(
        self, ticket_id: int, cm_id: int, content: bytes, filename: str, mime: str,
        caption: str | None = None, *, _op: int | None = None,
    ) -> Ticket | None:
        ticket = self.tickets.get_by_id(ticket_id)
        if ticket is None:
            return None
        self._ensure_open(ticket)

        caption = sanitize_telegram_html(caption) or None

        def stored() -> list[dict]:
            media_id = secrets.token_urlsafe(12)
            ext = Path(filename).suffix or (mimetypes.guess_extension(mime) or "")
            if self.media_store is not None:
                self.media_store.save(media_id, ext, content)
            return [{"type": _attachment_type(mime), "media_id": media_id,
                     "file_name": filename, "mime_type": mime}]

        return self._deliver(
            ticket_id, cm_id, _op,
            lambda adapter, t: adapter.send_media(t.conversation_ref, content, filename, mime, caption),
            text=caption, before_finish=stored,
        )

    def reply_script(
        self, ticket_id: int, cm_id: int, content: str, image: tuple[bytes, str, str] | None = None
    ) -> Ticket | None:
        """Send a script as consecutive messages: text-before → photo → text-after.
        In Telegram these stack together and look like an inline image.

        Весь скрипт идёт под одним резервом: закрытие не может вклиниться между
        его частями и оставить игроку половину ответа после «закрыто»."""
        ticket = self.tickets.get_by_id(ticket_id)
        if ticket is None:
            return None
        self._ensure_open(ticket)
        op = self._begin_send(ticket_id, cm_id, None)
        marker = SCRIPT_IMAGE_MARKER
        try:
            if image and marker in content:
                before, after = content.split(marker, 1)
                after = after.replace(marker, "")
                if before.strip():
                    self.reply(ticket_id, cm_id, before, _op=op)
                self.reply_media(ticket_id, cm_id, image[0], image[1], image[2], _op=op)
                if after.strip():
                    self.reply(ticket_id, cm_id, after, _op=op)
            else:
                text = content.replace(marker, "").strip()
                if text:
                    self.reply(ticket_id, cm_id, text, _op=op)
                if image:
                    self.reply_media(ticket_id, cm_id, image[0], image[1], image[2], _op=op)
        except Exception:
            self.tickets.end_send(op, "failed")
            raise
        self.tickets.end_send(op)
        return self.tickets.get_by_id(ticket_id)

    def discord_thread_closed(self, tournament: str, thread_id) -> bool:
        """Тред Discord закрытого обращения: новые сообщения в нём — не тикет.

        Новые обращения в Discord всегда получают свой тред (кнопка «Создать
        тикет»), поэтому сообщение в треде закрытого — не новый разговор.
        Проверяем и опросы оценки: они переживают удаление старых тикетов."""
        if self.tickets.discord_thread_closed(tournament, str(thread_id)):
            return True
        csat = self.csat
        return csat is not None and csat.repo.any_thread_survey("discord", tournament, str(thread_id)) \
            and self.tickets.discord_thread_has_no_open(tournament, str(thread_id))

    def _adapter_for(self, ticket: Ticket) -> ChannelAdapter:
        adapter = self._resolve_adapter(ticket.platform, ticket.tournament)
        if adapter is None:
            raise ChannelNotConfiguredError(
                f"канал «{ticket.platform}» ({ticket.tournament}) не настроен в этом процессе — проверьте токен в окружении"
            )
        return adapter

    def close(self, ticket_id: int, cm_id: int, category: str | None = None) -> Ticket | None:
        """Закрыть обращение (см. TicketRepository.close — проверки там).

        Повторное закрытие ничего не меняет и никому ничего не шлёт. Опрос
        оценки, если функция включена, пишется в базу той же транзакцией, а
        отправляет его фоновый цикл: сетевой вызов внутри закрытия задержал бы
        ответ панели и мог бы откатить уже сделанное.
        """
        hook = self.csat.close_hook() if self.csat is not None else None
        changed = self.tickets.close(ticket_id, cm_id, category, on_closed=hook)
        ticket = self.tickets.get_by_id(ticket_id)
        if not changed:
            return ticket
        self._sheets_sync(ticket)
        if hook is None or hook.survey_id is None:
            # Без опроса — прежнее поведение: уведомить и (Discord) закрыть тред.
            # С опросом закрывающее сообщение — сама карточка оценки, а тред
            # остаётся открытым до ответа или конца срока.
            self._close_conversation(ticket)
        else:
            logger.info("csat survey queued", extra={"_ticket_id": ticket_id, "_survey": hook.survey_id})
        return ticket

    def _close_conversation(self, ticket: Ticket | None) -> None:
        if ticket is None:
            return
        adapter = self._resolve_adapter(ticket.platform, ticket.tournament)
        closer = getattr(adapter, "close_conversation", None)
        if closer is None:
            return
        try:
            closer(ticket.conversation_ref)
        except Exception as exc:
            logger.warning("close notification failed", extra={"_ticket_id": ticket.id, "_error": str(exc)})
