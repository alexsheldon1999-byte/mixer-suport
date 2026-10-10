from __future__ import annotations

import asyncio
import json
import logging
import secrets
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from app.channels.discord import socks_opener
from app.models import InboundMessage, OutboundResult
from app.services.sources import BOT_DM, CHANNEL_COMMENT, CHANNEL_DIRECT
from app.storage.media import MediaStore

logger = logging.getLogger(__name__)

# Service messages carry these keys instead of user content — never a ticket.
_SERVICE_KEYS = (
    "new_chat_members", "left_chat_member", "new_chat_title", "new_chat_photo",
    "delete_chat_photo", "group_chat_created", "supergroup_chat_created",
    "channel_chat_created", "pinned_message", "message_auto_delete_timer_changed",
    "forum_topic_created", "forum_topic_closed", "forum_topic_reopened",
)

# Downloadable media types (single-file objects). Photo is handled separately
# (it is a list of sizes). Order: animation before document (GIFs carry both).
_FILE_TYPES = ("video", "animation", "voice", "video_note", "audio", "document", "sticker")
_MEDIA_META = ("mime_type", "file_name", "duration", "width", "height", "file_size")
_MAX_MEDIA_BYTES = 20 * 1024 * 1024  # Telegram Bot API getFile limit


def _encode_multipart(
    fields: dict[str, str], file_field: str, filename: str, data: bytes, mime: str
) -> tuple[bytes, str]:
    boundary = "----csboundary" + secrets.token_hex(16)
    parts: list[bytes] = []
    for key, value in fields.items():
        parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{key}\"\r\n\r\n{value}\r\n".encode())
    head = (
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"{file_field}\"; "
        f"filename=\"{filename}\"\r\nContent-Type: {mime}\r\n\r\n"
    ).encode()
    body = b"".join(parts) + head + data + f"\r\n--{boundary}--\r\n".encode()
    return body, f"multipart/form-data; boundary={boundary}"


def _extract_attachments(message: dict[str, Any]) -> list[dict[str, Any]]:
    atts: list[dict[str, Any]] = []
    photo = message.get("photo")
    if isinstance(photo, list) and photo:
        largest = photo[-1]  # highest resolution size
        atts.append({
            "type": "photo",
            "file_id": largest.get("file_id"),
            "file_unique_id": largest.get("file_unique_id"),
            "width": largest.get("width"),
            "height": largest.get("height"),
            "file_size": largest.get("file_size"),
        })
    for name in _FILE_TYPES:
        value = message.get(name)
        if not isinstance(value, dict):
            continue
        if name == "document" and "animation" in message:
            continue  # a GIF exposes both animation and document — keep animation
        att = {"type": name, "file_id": value.get("file_id"), "file_unique_id": value.get("file_unique_id")}
        for key in _MEDIA_META:
            if value.get(key) is not None:
                att[key] = value[key]
        atts.append(att)
    return atts


class TelegramClient:
    """Thin Bot API wrapper over urllib. Used for both polling and sending."""

    def __init__(self, bot_token: str, socks_proxy: str = "") -> None:
        self._token = bot_token
        self._base = f"https://api.telegram.org/bot{bot_token}"
        self._open = socks_opener(socks_proxy)

    def get_file_path(self, file_id: str) -> str | None:
        result = self._call("getFile", {"file_id": file_id}, timeout=15)
        return (result.get("result") or {}).get("file_path") if result.get("ok") else None

    def download_file(self, file_path: str) -> bytes:
        url = f"https://api.telegram.org/file/bot{self._token}/{file_path}"
        with self._open(url, timeout=60) as resp:
            return resp.read()

    def _call(self, method: str, payload: dict[str, Any], timeout: float) -> dict[str, Any]:
        data = json.dumps(payload, ensure_ascii=False).encode()
        req = urllib.request.Request(
            f"{self._base}/{method}",
            data=data,
            headers={"Content-Type": "application/json; charset=utf-8"},
        )
        with self._open(req, timeout=timeout) as resp:
            return json.loads(resp.read())

    def delete_webhook(self) -> dict[str, Any]:
        # Polling and webhook are mutually exclusive — drop any stale webhook.
        return self._call("deleteWebhook", {"drop_pending_updates": False}, timeout=10)

    def get_updates(self, offset: int | None, timeout: int) -> list[dict[str, Any]]:
        # callback_query — нажатия кнопок оценки под сообщением бота.
        payload: dict[str, Any] = {"timeout": timeout, "allowed_updates": ["message", "callback_query"]}
        if offset is not None:
            payload["offset"] = offset
        result = self._call("getUpdates", payload, timeout=timeout + 10)
        return result.get("result", []) if result.get("ok") else []

    def send_message(
        self, chat_id: int, text: str,
        message_thread_id: int | None = None, reply_to_message_id: int | None = None,
        direct_messages_topic_id: int | None = None,
        reply_markup: dict[str, Any] | None = None,
    ) -> OutboundResult:
        payload: dict[str, Any] = {"chat_id": chat_id, "text": text, "parse_mode": "HTML"}
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        if message_thread_id is not None:
            payload["message_thread_id"] = message_thread_id
        if direct_messages_topic_id is not None:
            payload["direct_messages_topic_id"] = direct_messages_topic_id
        if reply_to_message_id is not None:
            payload["reply_parameters"] = {"message_id": reply_to_message_id, "allow_sending_without_reply": True}
        # Запас по времени намеренно большой: Telegram принимает сообщение
        # мгновенно, но ответ по нашему каналу иногда идёт секунд двадцать. При
        # коротком таймауте сообщение у пользователя уже есть, а мы считаем
        # отправку неудачной — и менеджер шлёт дубли.
        result = self._call("sendMessage", payload, timeout=30)
        msg_id = (result.get("result") or {}).get("message_id")
        return OutboundResult(external_message_id=str(msg_id) if msg_id else None)

    def edit_message_text(
        self, chat_id: int, message_id: int, text: str, reply_markup: dict[str, Any] | None = None,
    ) -> None:
        """Заменить текст сообщения бота; без reply_markup кнопки исчезают."""
        payload: dict[str, Any] = {"chat_id": chat_id, "message_id": message_id, "text": text}
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        self._call("editMessageText", payload, timeout=15)

    def answer_callback_query(self, callback_query_id: str, text: str | None = None) -> None:
        """Снять «часики» с нажатой кнопки. Telegram ждёт этого ответа, иначе
        у человека бесконечная загрузка."""
        payload: dict[str, Any] = {"callback_query_id": callback_query_id}
        if text:
            payload["text"] = text[:200]
        self._call("answerCallbackQuery", payload, timeout=10)

    def set_message_reaction(self, chat_id: int, message_id: int, emoji: str | None) -> None:
        """Put (or clear, with emoji=None) the bot's reaction on a message.
        A bot may hold at most one reaction per message."""
        reaction = [{"type": "emoji", "emoji": emoji}] if emoji else []
        self._call(
            "setMessageReaction",
            {"chat_id": chat_id, "message_id": message_id, "reaction": reaction},
            timeout=10,
        )

    def delete_message(self, chat_id: int, message_id: int) -> None:
        """Убрать сообщение бота из чата пользователя.

        Telegram разрешает это только в течение 48 часов после отправки — по
        истечении срока вернётся ошибка, и менеджер должен об этом узнать."""
        self._call("deleteMessage", {"chat_id": chat_id, "message_id": message_id}, timeout=10)

    def send_media(
        self, chat_id: int, data: bytes, filename: str, mime: str, caption: str | None = None,
        message_thread_id: int | None = None, reply_to_message_id: int | None = None,
        direct_messages_topic_id: int | None = None,
    ) -> OutboundResult:
        if mime.startswith("image/") and mime != "image/gif":
            method, field = "sendPhoto", "photo"
        elif mime.startswith("video/"):
            method, field = "sendVideo", "video"
        elif mime.startswith("audio/"):
            method, field = "sendAudio", "audio"
        else:
            method, field = "sendDocument", "document"

        fields = {"chat_id": str(chat_id)}
        if message_thread_id is not None:
            fields["message_thread_id"] = str(message_thread_id)
        if direct_messages_topic_id is not None:
            fields["direct_messages_topic_id"] = str(direct_messages_topic_id)
        if reply_to_message_id is not None:
            fields["reply_parameters"] = json.dumps({"message_id": reply_to_message_id, "allow_sending_without_reply": True})
        if caption:
            fields["caption"] = caption
            fields["parse_mode"] = "HTML"
        body, content_type = _encode_multipart(fields, field, filename, data, mime)
        req = urllib.request.Request(
            f"{self._base}/{method}", data=body, headers={"Content-Type": content_type}
        )
        with self._open(req, timeout=60) as resp:
            result = json.loads(resp.read())
        msg_id = (result.get("result") or {}).get("message_id")
        return OutboundResult(external_message_id=str(msg_id) if msg_id else None)


def _classify(message: dict[str, Any]) -> tuple[str, dict[str, Any]] | None:
    """Return (source, conversation_ref) for a real user message, or None to skip.

    Sources (verified against live updates):
      - channel_direct : message carries a `direct_messages_topic` — reply into
        that user's topic (message_thread_id = topic_id);
      - bot_dm         : private chat with the bot;
      - channel_comment: a comment in the linked discussion group — reply as a
        reply in the same thread.
    """
    chat = message.get("chat") or {}
    chat_id = chat.get("id")
    if chat_id is None:
        return None

    direct = message.get("direct_messages_topic")
    if isinstance(direct, dict) and direct.get("topic_id") is not None:
        # Channel Direct Messages use their own thread param (verified live):
        # sending needs direct_messages_topic_id, not message_thread_id.
        return CHANNEL_DIRECT, {"chat_id": chat_id, "direct_messages_topic_id": direct["topic_id"]}

    if chat.get("type") == "private":
        return BOT_DM, {"chat_id": chat_id}

    if chat.get("type") in ("group", "supergroup"):
        # The channel's own auto-forwarded post / anonymous admin posts are not
        # user comments.
        if message.get("is_automatic_forward") or message.get("sender_chat"):
            return None
        ref: dict[str, Any] = {"chat_id": chat_id, "reply_to_message_id": message["message_id"]}
        if message.get("message_thread_id") is not None:
            ref["message_thread_id"] = message["message_thread_id"]
        return CHANNEL_COMMENT, ref

    return None


def parse_update(update: dict[str, Any], tournament: str = "super_mixer") -> InboundMessage | None:
    """Normalise an inbound Telegram update into an InboundMessage, tagging its
    source (bot DM, channel comment, or channel Direct Messages). Edits, bots and
    service messages are ignored."""
    if "edited_message" in update:
        return None
    message = update.get("message")
    if not isinstance(message, dict):
        return None
    if any(key in message for key in _SERVICE_KEYS):
        return None

    user = message.get("from")
    if not isinstance(user, dict) or user.get("is_bot"):
        return None

    classified = _classify(message)
    if classified is None:
        return None
    source, conversation_ref = classified

    text = message.get("text") or message.get("caption")
    attachments = _extract_attachments(message)
    if not text and not attachments:
        return None

    sent_at = None
    if message.get("date"):
        sent_at = datetime.fromtimestamp(int(message["date"]), tz=timezone.utc)

    first = user.get("first_name") or ""
    last = user.get("last_name") or ""
    display_name = (f"{first} {last}".strip()) or user.get("username") or str(user["id"])

    return InboundMessage(
        platform="telegram",
        external_user_id=str(user["id"]),
        external_username=user.get("username"),
        display_name=display_name,
        conversation_ref=conversation_ref,
        text=text,
        attachments=attachments,
        external_message_id=str(message["message_id"]),
        sent_at=sent_at,
        tournament=tournament,
        source=source,
    )


class TelegramAdapter:
    platform = "telegram"

    def __init__(self, client: TelegramClient) -> None:
        self.client = client

    def parse_inbound(self, raw: dict[str, Any]) -> InboundMessage | None:
        return parse_update(raw)

    @staticmethod
    def _thread(ref: dict[str, Any]) -> dict[str, int | None]:
        """Reply-target extras from the conversation ref (channel comment thread
        or channel Direct Messages topic)."""
        return {
            "message_thread_id": ref.get("message_thread_id"),
            "reply_to_message_id": ref.get("reply_to_message_id"),
            "direct_messages_topic_id": ref.get("direct_messages_topic_id"),
        }

    def send(
        self,
        conversation_ref: dict[str, Any],
        text: str,
        attachments: list[dict[str, Any]] | None = None,
    ) -> OutboundResult:
        return self.client.send_message(int(conversation_ref["chat_id"]), text, **self._thread(conversation_ref))

    def send_media(
        self, conversation_ref: dict[str, Any], data: bytes, filename: str, mime: str, caption: str | None = None
    ) -> OutboundResult:
        return self.client.send_media(
            int(conversation_ref["chat_id"]), data, filename, mime, caption, **self._thread(conversation_ref)
        )

    def delete(self, conversation_ref: dict[str, Any], external_message_id: str) -> None:
        self.client.delete_message(int(conversation_ref["chat_id"]), int(external_message_id))

    def set_reaction(self, conversation_ref: dict[str, Any], emoji: str | None) -> None:
        """React to the message the ref points at — for a channel comment that is
        the comment itself (`reply_to_message_id`)."""
        message_id = conversation_ref.get("reply_to_message_id")
        if message_id is None:
            raise ValueError("нечего реагировать: в ссылке нет id сообщения")
        self.client.set_message_reaction(int(conversation_ref["chat_id"]), int(message_id), emoji)

    def close_conversation(self, conversation_ref: dict[str, Any]) -> None:
        self.client.send_message(
            int(conversation_ref["chat_id"]),
            "🔒 Обращение закрыто. Спасибо, что обратились!",
            **self._thread(conversation_ref),
        )

    # ------------------------------------------------------------ оценки
    def send_survey(self, conversation_ref: dict[str, Any], text: str, token: str) -> OutboundResult:
        from app.services.csat import vote_id

        keyboard = {"inline_keyboard": [[
            {"text": f"{score} ⭐", "callback_data": vote_id(token, score)} for score in range(1, 6)
        ]]}
        return self.client.send_message(
            int(conversation_ref["chat_id"]), text, reply_markup=keyboard, **self._thread(conversation_ref)
        )

    def edit_survey(self, conversation_ref: dict[str, Any], message_id: str, text: str,
                    skip_token: str | None) -> None:
        from app.services.csat import SKIP_LABEL, skip_id

        markup = (
            {"inline_keyboard": [[{"text": SKIP_LABEL, "callback_data": skip_id(skip_token)}]]}
            if skip_token else {"inline_keyboard": []}
        )
        self.client.edit_message_text(int(conversation_ref["chat_id"]), int(message_id), text, markup)

    def send_comment_prompt(self, conversation_ref: dict[str, Any], text: str,
                            force_reply: bool) -> OutboundResult:
        """Приглашение оставить комментарий. ForceReply сам открывает ответ на
        это сообщение — там, где Telegram его поддерживает (личка и группа
        обсуждений). В директе канала его нет: там человек отвечает сам."""
        markup = {"force_reply": True, "selective": True,
                  "input_field_placeholder": "Что не понравилось?"} if force_reply else None
        return self.client.send_message(
            int(conversation_ref["chat_id"]), text, reply_markup=markup, **self._thread(conversation_ref)
        )

    def answer_callback(self, callback_query_id: str, text: str | None = None) -> None:
        self.client.answer_callback_query(callback_query_id, text)


class TelegramPoller:
    """Long-polling loop. Exactly one instance per bot token.

    Telegram acks an update once we request the next offset, so an update is
    reprocessed only if the process dies mid-batch; inbound dedup (dedup_key)
    absorbs that.
    """

    def __init__(
        self,
        client: TelegramClient,
        on_message: Callable[[InboundMessage], None],
        poll_timeout: int = 50,
        media_store: MediaStore | None = None,
        tournament: str = "super_mixer",
        on_callback: Callable[[str, dict[str, Any]], bool] | None = None,
        intercept: Callable[[str, dict[str, Any]], bool] | None = None,
    ) -> None:
        self.client = client
        self.on_message = on_message
        self.poll_timeout = poll_timeout
        self.media_store = media_store
        self.tournament = tournament
        # Нажатия кнопок (оценки) и перехват сообщений до заведения тикета
        # (ответ на приглашение оставить комментарий). Оба получают турнир
        # бота: опрос одного бота не обрабатывается другим.
        self.on_callback = on_callback
        self.intercept = intercept
        self._offset: int | None = None

    async def run(self) -> None:
        try:
            await asyncio.to_thread(self.client.delete_webhook)
        except Exception as exc:  # bad token / network — don't kill the task silently
            logger.error("poller could not start", extra={"_tournament": self.tournament, "_error": str(exc)})
        logger.info("telegram poller started", extra={"_tournament": self.tournament})
        fails = 0
        while True:
            try:
                updates = await asyncio.to_thread(
                    self.client.get_updates, self._offset, self.poll_timeout
                )
                fails = 0
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                fails += 1
                # Back off harder on a persistently failing bot (e.g. 401) to avoid log spam.
                logger.warning("getUpdates failed", extra={"_tournament": self.tournament, "_error": str(exc)})
                await asyncio.sleep(min(3 * fails, 60))
                continue
            for update in updates:
                self._offset = int(update["update_id"]) + 1
                await asyncio.to_thread(self._handle, update)

    def _handle(self, update: dict[str, Any]) -> None:
        try:
            callback = update.get("callback_query")
            if isinstance(callback, dict):
                handled = self.on_callback(self.tournament, callback) if self.on_callback else False
                if not handled and callback.get("id"):
                    # Чужая кнопка — всё равно снимаем «часики».
                    self.client.answer_callback_query(str(callback["id"]))
                return
            raw = update.get("message")
            if self.intercept is not None and isinstance(raw, dict) and self.intercept(self.tournament, raw):
                return
            message = parse_update(update, self.tournament)
            if message is not None:
                if self.media_store is not None and message.attachments:
                    self._download_media(message.attachments)
                self.on_message(message)
        except Exception as exc:
            logger.error("failed to process update", extra={"_error": str(exc)}, exc_info=True)

    def _download_media(self, attachments: list[dict[str, Any]]) -> None:
        """Fetch each attachment's bytes to the media store; sets media_id on success."""
        assert self.media_store is not None
        for att in attachments:
            file_id = att.get("file_id")
            unique_id = att.get("file_unique_id")
            if not file_id or not unique_id:
                continue
            size = att.get("file_size")
            if isinstance(size, int) and size > _MAX_MEDIA_BYTES:
                att["too_large"] = True
                continue
            # Канал до api.telegram.org с этой ВМ подтормаживает, и разовый
            # таймаут оставлял вложение недоступным навсегда. Повтор дешевле
            # ручного «пришлите ещё раз»: скачивание идемпотентно.
            for attempt in (1, 2):
                try:
                    file_path = self.client.get_file_path(file_id)
                    if not file_path:
                        break
                    data = self.client.download_file(file_path)
                    self.media_store.save(unique_id, Path(file_path).suffix, data)
                    att["media_id"] = unique_id
                    break
                except Exception as exc:
                    logger.warning(
                        "media download failed",
                        extra={"_type": att.get("type"), "_attempt": attempt, "_error": str(exc)},
                    )
