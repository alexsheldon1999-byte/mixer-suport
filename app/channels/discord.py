from __future__ import annotations

import http.client
import json
import logging
import secrets
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from app.models import InboundMessage, OutboundResult
from app.services.tournaments import DEFAULT_TOURNAMENT

logger = logging.getLogger(__name__)

_API = "https://discord.com/api/v10"
# Сколько ждать одной попытки соединения через прокси. Меньше общего таймаута
# запроса: иначе первая же неудача съест весь бюджет и на повтор не останется.
_CONNECT_TIMEOUT = 8
# Автоархив тредов обращений — неделя (максимум Discord). Опрос оценки
# короче, и Discord не должен закрыть тред раньше нашего расписания.
THREAD_AUTO_ARCHIVE = 10080


def socks_opener(proxy: str):
    """Замена `urlopen`, ходящая через локальный SOCKS5. Пусто — обычный urlopen.

    Нужна там, где провайдер режет Discord по имени в TLS-приветствии: прокси
    подаёт это приветствие так, что фильтр его не опознаёт (см. docs/DISCORD.md).

    Свой обработчик, а не глобальная подмена socket из PySocks: через тот же
    процесс ходит Telegram и Google Sheets, и заворачивать их в тот же прокси
    нельзя — они не заблокированы, а лишний посредник только добавит отказов.
    """
    if not proxy:
        return urllib.request.urlopen

    import socks  # PySocks; нужен только там, где включён обход

    parts = urllib.parse.urlsplit(proxy)
    host, port = parts.hostname or "127.0.0.1", parts.port or 1080

    class _Connection(http.client.HTTPSConnection):
        def connect(self) -> None:
            """Соединение через прокси, с повтором.

            Обход блокировки срабатывает не всегда: замер на боевой машине дал
            19 успешных попыток из 20. Повторяем именно установку соединения —
            ни одного байта запроса при этом ещё не ушло, поэтому дубля
            сообщения в переписке возникнуть не может. Ответ менеджера,
            сорвавшийся уже после отправки, не повторяется никогда.
            """
            attempts = 3
            deadline = min(self.timeout or _CONNECT_TIMEOUT, _CONNECT_TIMEOUT)
            last: Exception | None = None
            for _ in range(attempts):
                sock = socks.socksocket()
                sock.set_proxy(socks.SOCKS5, host, port, rdns=True)
                sock.settimeout(deadline)
                try:
                    sock.connect((self.host, self.port))
                    # server_hostname обязателен: имя проверяется по сертификату,
                    # и именно оно уходит в приветствие, которое разбирает прокси.
                    wrapped = self._context.wrap_socket(sock, server_hostname=self.host)
                except (OSError, socks.ProxyError) as exc:
                    last = exc
                    sock.close()
                    continue
                wrapped.settimeout(self.timeout)
                self.sock = wrapped
                return
            logger.warning("discord connect failed", extra={"_attempts": attempts, "_error": str(last)})
            raise last if last is not None else OSError("не удалось соединиться с Discord")

    class _Handler(urllib.request.HTTPSHandler):
        def https_open(self, req):
            return self.do_open(_Connection, req)

    return urllib.request.build_opener(_Handler()).open


class DiscordClient:
    """Thin Discord REST wrapper (urllib) for sending replies into ticket threads.

    Receiving happens in the gateway worker; the web process only sends, so it
    never needs a gateway connection.
    """

    def __init__(self, bot_token: str, socks_proxy: str = "") -> None:
        self._open = socks_opener(socks_proxy)
        self._headers = {
            "Authorization": f"Bot {bot_token}",
            "Content-Type": "application/json",
            "User-Agent": "community-support (internal, 1.0)",
        }

    def create_message(self, channel_id: int, content: str) -> OutboundResult:
        req = urllib.request.Request(
            f"{_API}/channels/{channel_id}/messages",
            data=json.dumps({"content": content}).encode(),
            headers=self._headers,
            method="POST",
        )
        with self._open(req, timeout=10) as resp:
            body = json.loads(resp.read())
        return OutboundResult(external_message_id=str(body.get("id")) if body.get("id") else None)

    def create_panel(self, channel_id: int, embed: dict, components: list) -> int | None:
        """Опубликовать сообщение с кнопкой — панель поддержки в канале.

        Своим запросом, а не через discord.py: одноразовый вход его клиентом на
        боевой машине не проходит вовсе (0 успешных из 5 при 8 из 10 у этого
        пути). Причина в соединителе — здесь то же соединение с повтором, каким
        уходят ответы менеджеров. Кнопку обслуживает работающий шлюз: он держит
        постоянный обработчик с тем же `custom_id`, и кем опубликовано
        сообщение, для него неважно.
        """
        req = urllib.request.Request(
            f"{_API}/channels/{channel_id}/messages",
            data=json.dumps({"embeds": [embed], "components": components}).encode(),
            headers=self._headers,
            method="POST",
        )
        with self._open(req, timeout=15) as resp:
            body = json.loads(resp.read())
        return int(body["id"]) if body.get("id") else None

    def close_thread(self, thread_id: int, notice: str) -> None:
        try:
            self.create_message(thread_id, notice)
        except Exception:  # notice is best-effort; still archive below
            pass
        req = urllib.request.Request(
            f"{_API}/channels/{thread_id}",
            data=json.dumps({"archived": True, "locked": True}).encode(),
            headers=self._headers,
            method="PATCH",
        )
        with self._open(req, timeout=10):
            pass

    def create_message_with_components(self, channel_id: int, content: str,
                                       components: list) -> OutboundResult:
        req = urllib.request.Request(
            f"{_API}/channels/{channel_id}/messages",
            data=json.dumps({"content": content, "components": components}).encode(),
            headers=self._headers,
            method="POST",
        )
        with self._open(req, timeout=15) as resp:
            body = json.loads(resp.read())
        return OutboundResult(external_message_id=str(body.get("id")) if body.get("id") else None)

    def _patch_channel(self, thread_id: int, payload: dict) -> None:
        req = urllib.request.Request(
            f"{_API}/channels/{thread_id}",
            data=json.dumps(payload).encode(),
            headers=self._headers,
            method="PATCH",
        )
        with self._open(req, timeout=10):
            pass

    def _get(self, path: str):
        req = urllib.request.Request(f"{_API}{path}", headers=self._headers, method="GET")
        with self._open(req, timeout=15) as resp:
            return json.loads(resp.read())

    def prepare_thread(self, thread_id: int) -> None:
        """Подготовить тред к карточке оценки.

        Долгое обращение могло пережить встроенный автоархив: тогда тред
        возвращаем из архива, иначе игрок карточку не увидит. Заодно ставим
        автоархив на неделю, чтобы Discord не закрыл тред посреди опроса —
        срок опроса считает наш сервер, а не Discord.

        Тред удалён — ThreadGone. Не вышло вернуть из архива (нет прав) —
        исключение наверх: отправлять опрос в недоступный тред нельзя."""
        from app.services.csat import ThreadGone

        try:
            channel = self._get(f"/channels/{thread_id}")
        except urllib.error.HTTPError as exc:
            if exc.code == 404 or _discord_error_code(exc) == 10003:
                raise ThreadGone(str(exc)) from exc
            raise
        meta = channel.get("thread_metadata") or {}
        if meta.get("archived"):
            self._patch_channel(thread_id, {"archived": False, "auto_archive_duration": THREAD_AUTO_ARCHIVE})
        elif int(meta.get("auto_archive_duration") or 0) < THREAD_AUTO_ARCHIVE:
            try:
                self._patch_channel(thread_id, {"auto_archive_duration": THREAD_AUTO_ARCHIVE})
            except urllib.error.HTTPError as exc:
                # Не критично: опрос короче суточного автоархива, а сам тред открыт.
                logger.info("thread auto-archive not extended", extra={"_thread": thread_id, "_error": str(exc)})

    def find_survey_message(self, thread_id: int, token: str) -> tuple[str, str] | None:
        """Карточка опроса в треде: (id, время) или None, если её точно нет.

        Ищем по custom_id кнопок среди последних сообщений треда — после
        закрытия обращения их там единицы. Ошибка чтения — исключение наверх:
        «не смогли проверить» не равно «карточки нет»."""
        from app.services.csat import ThreadGone

        prefix = f"csat:{token}:"
        try:
            messages = self._get(f"/channels/{thread_id}/messages?limit=100")
        except urllib.error.HTTPError as exc:
            if exc.code == 404 or _discord_error_code(exc) == 10003:
                raise ThreadGone(str(exc)) from exc
            raise
        for message in messages:
            for row in message.get("components") or []:
                for component in row.get("components") or []:
                    if str(component.get("custom_id") or "").startswith(prefix):
                        return str(message["id"]), str(message.get("timestamp") or "")
        return None

    def archive_thread(self, thread_id: int) -> None:
        """Архивировать и заблокировать тред. Идемпотентно.

        * Тред удалён или бота в нём нет (404 / Unknown Channel) — ThreadGone:
          архивировать нечего, повторять бессмысленно.
        * Тред уже архивирован встроенным автоархивом (код 50083) — менять
          блокировку у архивного треда Discord не даёт, поэтому сначала
          возвращаем его из архива с блокировкой и архивируем снова.
        """
        from app.services.csat import ThreadGone

        try:
            self._patch_channel(thread_id, {"archived": True, "locked": True})
            return
        except urllib.error.HTTPError as exc:
            code = _discord_error_code(exc)
            if exc.code == 404 or code == 10003:
                raise ThreadGone(str(exc)) from exc
            if code != 50083:
                raise
        self._patch_channel(thread_id, {"archived": False, "locked": True})
        self._patch_channel(thread_id, {"archived": True, "locked": True})

    def delete_message(self, channel_id: int, message_id: int) -> None:
        """Удалить сообщение бота в ветке. В отличие от Telegram, срока нет."""
        req = urllib.request.Request(
            f"{_API}/channels/{channel_id}/messages/{message_id}",
            headers=self._headers,
            method="DELETE",
        )
        with self._open(req, timeout=10):
            pass

    def create_message_with_file(
        self, channel_id: int, data: bytes, filename: str, mime: str, content: str | None = None
    ) -> OutboundResult:
        boundary = "----csboundary" + secrets.token_hex(16)
        payload = {"content": content or "", "attachments": [{"id": 0, "filename": filename}]}
        body = (
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"payload_json\"\r\n"
            f"Content-Type: application/json\r\n\r\n{json.dumps(payload)}\r\n"
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"files[0]\"; "
            f"filename=\"{filename}\"\r\nContent-Type: {mime}\r\n\r\n"
        ).encode() + data + f"\r\n--{boundary}--\r\n".encode()
        headers = {k: v for k, v in self._headers.items() if k != "Content-Type"}
        headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
        req = urllib.request.Request(
            f"{_API}/channels/{channel_id}/messages", data=body, headers=headers, method="POST"
        )
        with self._open(req, timeout=60) as resp:
            result = json.loads(resp.read())
        return OutboundResult(external_message_id=str(result.get("id")) if result.get("id") else None)


def _discord_error_code(exc: urllib.error.HTTPError) -> int | None:
    """Код ошибки Discord из тела ответа (JSON {"code": ...})."""
    try:
        return int(json.loads(exc.read() or b"{}").get("code"))
    except (ValueError, TypeError, AttributeError, OSError):
        return None


def parse_message(raw: dict[str, Any], tournament: str = DEFAULT_TOURNAMENT) -> InboundMessage | None:
    """Normalise a Discord message dict (built by the worker) into InboundMessage.

    Контур задаётся настройкой: у каждого турнира свой сервер Discord, а бот
    один. Без него все обращения падали бы в контур по умолчанию — не тот
    цвет, не те счётчики, и менеджер с фильтром другого турнира их не увидит.

    Expected fields: message_id, channel_id, author_id, author_username,
    author_display_name, content, is_bot, attachments (list of names or dicts).
    """
    if raw.get("is_bot"):
        return None
    author_id = raw.get("author_id")
    channel_id = raw.get("channel_id")
    if author_id is None or channel_id is None:
        return None

    text = raw.get("content") or None
    attachments = [
        dict(att) if isinstance(att, dict) else {"type": att}
        for att in raw.get("attachments", [])
    ]
    if not text and not attachments:
        return None

    return InboundMessage(
        platform="discord",
        external_user_id=str(author_id),
        external_username=raw.get("author_username"),
        display_name=raw.get("author_display_name") or raw.get("author_username") or str(author_id),
        conversation_ref={"channel_id": channel_id},
        text=text,
        attachments=attachments,
        external_message_id=str(raw.get("message_id")) if raw.get("message_id") else None,
        source="discord",
        tournament=tournament,
    )


class DiscordAdapter:
    platform = "discord"

    def __init__(self, client: DiscordClient) -> None:
        self.client = client

    def parse_inbound(self, raw: dict[str, Any]) -> InboundMessage | None:
        return parse_message(raw)

    def send(
        self,
        conversation_ref: dict[str, Any],
        text: str,
        attachments: list[dict[str, Any]] | None = None,
    ) -> OutboundResult:
        return self.client.create_message(int(conversation_ref["channel_id"]), text)

    def send_media(
        self, conversation_ref: dict[str, Any], data: bytes, filename: str, mime: str, caption: str | None = None
    ) -> OutboundResult:
        return self.client.create_message_with_file(
            int(conversation_ref["channel_id"]), data, filename, mime, caption
        )

    def delete(self, conversation_ref: dict[str, Any], external_message_id: str) -> None:
        self.client.delete_message(int(conversation_ref["channel_id"]), int(external_message_id))

    def close_conversation(self, conversation_ref: dict[str, Any]) -> None:
        self.client.close_thread(int(conversation_ref["channel_id"]), "🔒 Обращение закрыто оператором.")

    # ------------------------------------------------------------ оценки
    def send_survey(self, conversation_ref: dict[str, Any], text: str, token: str) -> OutboundResult:
        """Карточка оценки в тот же тред — не в личку. Кнопки обслуживает шлюз
        по префиксу custom_id, поэтому они живут и после его перезапуска."""
        from app.services.csat import vote_id

        thread_id = int(conversation_ref["channel_id"])
        # До отправки: тред мог уйти в автоархив за время долгого обращения.
        # Эти запросы ничего не публикуют, их сбой безопасно повторить.
        self.client.prepare_thread(thread_id)
        components = [{
            "type": 1,
            "components": [
                {"type": 2, "style": 2, "label": f"{score} ★", "custom_id": vote_id(token, score)}
                for score in range(1, 6)
            ],
        }]
        return self.client.create_message_with_components(thread_id, text, components)

    def find_survey_message(self, conversation_ref: dict[str, Any], token: str) -> tuple[str, str] | None:
        return self.client.find_survey_message(int(conversation_ref["channel_id"]), token)

    def archive_thread(self, conversation_ref: dict[str, Any]) -> None:
        self.client.archive_thread(int(conversation_ref["channel_id"]))
