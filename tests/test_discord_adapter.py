from app.channels.discord import DiscordAdapter, parse_message
from app.models import InboundMessage, OutboundResult
from app.services.tickets import TicketService
from app.storage.db import Database
from app.storage.tickets import TicketRepository


def _raw(**over):
    raw = {
        "message_id": 900,
        "channel_id": 555,
        "author_id": 77,
        "author_username": "annd",
        "author_display_name": "Ann D",
        "content": "hi from discord",
        "is_bot": False,
        "attachments": [],
    }
    raw.update(over)
    return raw


def test_parses_discord_message():
    msg = parse_message(_raw())
    assert msg is not None
    assert msg.platform == "discord"
    assert msg.external_user_id == "77"
    assert msg.display_name == "Ann D"
    assert msg.conversation_ref == {"channel_id": 555}
    assert msg.text == "hi from discord"
    assert msg.dedup_key == "discord:77:900"


def test_ignores_bot_author():
    assert parse_message(_raw(is_bot=True)) is None


def test_ignores_empty_message():
    assert parse_message(_raw(content="", attachments=[])) is None


def test_accepts_attachment_only():
    msg = parse_message(_raw(content="", attachments=["image"]))
    assert msg is not None
    assert msg.attachments == [{"type": "image"}]


def test_preserves_downloaded_attachment_metadata():
    msg = parse_message(_raw(content="", attachments=[{
        "type": "photo",
        "media_id": "mid123",
        "file_name": "screen.png",
        "mime_type": "image/png",
    }]))
    assert msg is not None
    assert msg.attachments == [{
        "type": "photo",
        "media_id": "mid123",
        "file_name": "screen.png",
        "mime_type": "image/png",
    }]


def test_media_download_retries_after_a_network_blip(tmp_path, monkeypatch):
    """Ссылка Discord живёт около суток — второго шанса скачать файл не будет.

    Разовый таймаут раньше оставлял вложение навсегда недоступным в панели.
    """
    import contextlib
    import urllib.request

    from app.storage.media import MediaStore
    from app.workers import discord_gateway

    calls = []

    @contextlib.contextmanager
    def flaky(request, timeout=None):
        calls.append(request)
        if len(calls) == 1:
            raise TimeoutError("The read operation timed out")
        yield type("Resp", (), {"read": staticmethod(lambda: b"png-bytes")})()

    monkeypatch.setattr(urllib.request, "urlopen", flaky)
    store = MediaStore(tmp_path)
    att = {"type": "photo", "url": "https://cdn.discordapp.com/a/b/screen.png", "mime_type": "image/png"}

    discord_gateway._download_attachments([att], store)

    assert len(calls) == 2
    # Без своего User-Agent CDN за Cloudflare отвечает 403 (error code 1010).
    assert calls[0].get_header("User-agent")
    assert att.get("media_id")
    assert store.find(att["media_id"]).read_bytes() == b"png-bytes"


class FakeDiscordClient:
    def __init__(self):
        self.sent = []
        self.closed = []

    def create_message(self, channel_id, content):
        self.sent.append((channel_id, content))
        return OutboundResult(external_message_id="dm-1")

    def close_thread(self, thread_id, notice):
        self.closed.append((thread_id, notice))


def test_adapter_send_posts_to_channel():
    client = FakeDiscordClient()
    adapter = DiscordAdapter(client)  # type: ignore[arg-type]
    result = adapter.send({"channel_id": 555}, "reply")
    assert client.sent == [(555, "reply")]
    assert result.external_message_id == "dm-1"


def test_discord_ticket_lifecycle(tmp_path):
    db = Database(tmp_path / "app.db")
    db.initialize()
    client = FakeDiscordClient()
    service = TicketService(TicketRepository(db), {"discord": DiscordAdapter(client)})  # type: ignore[arg-type]

    inbound = InboundMessage(
        platform="discord",
        external_user_id="77",
        display_name="Ann D",
        conversation_ref={"channel_id": 555},
        text="need help",
        external_message_id="900",
    )
    ticket = service.ingest_inbound(inbound)
    assert ticket.platform == "discord"

    updated = service.reply(ticket.id, cm_id=3, text="on it")
    assert client.sent == [(555, "on it")]
    assert updated.status == "in_progress"
    assert updated.first_response_by_cm_id == 3

    service.close(ticket.id, cm_id=3)
    assert client.closed == [(555, "🔒 Обращение закрыто оператором.")]  # thread archived on close


def test_discord_tickets_land_in_the_configured_tournament():
    """Бот Discord один, а серверов у турниров два. Без явной настройки все
    обращения падали бы в контур по умолчанию: не тот цвет, не те счётчики,
    и менеджер с фильтром другого турнира их бы не увидел."""
    from app.channels.discord import parse_message

    raw = {"message_id": 5, "channel_id": 7, "author_id": 42,
           "author_username": "player", "author_display_name": "Player",
           "content": "не приходит выплата", "is_bot": False, "attachments": []}

    assert parse_message(raw).tournament == "super_mixer"          # значение по умолчанию
    assert parse_message(raw, "mixer_cup").tournament == "mixer_cup"


def test_unknown_tournament_in_config_is_rejected(monkeypatch):
    """Опечатка в настройке должна ронять запуск, а не тихо уводить Discord
    в несуществующий контур."""
    import pytest

    from app.core.config import Settings

    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "1234567890:token")
    monkeypatch.setenv("DISCORD_TOURNAMENT", "mixercup")  # правильное имя — mixer_cup
    with pytest.raises(ValueError, match="discord_tournament"):
        Settings(_env_file=None)


def test_incoming_discord_message_reaches_the_service_with_its_tournament():
    """Регресс на NameError: контур брался из переменной, которой в обработчике
    сообщений не существовало. Ошибка жила только в рантайме — при живом
    сообщении в ветке, — поэтому проверяем именно вызов обработчика."""
    import asyncio
    import types

    from app.workers.discord_gateway import _build_bot

    seen = []

    class Service:
        def handle_inbound(self, inbound):
            seen.append(inbound)
            return None

    bot, _view = _build_bot(Service(), ticket_channel_id=777, tournament="mixer_cup")

    author = types.SimpleNamespace(id=42, name="player", display_name="Player", bot=False)
    channel = types.SimpleNamespace(id=555, parent_id=777, name="ветка")
    message = types.SimpleNamespace(id=1, channel=channel, author=author,
                                    content="не приходит выплата", attachments=[])

    asyncio.run(bot.on_message(message))

    assert len(seen) == 1, "сообщение не дошло до сервиса"
    assert seen[0].tournament == "mixer_cup"
    assert seen[0].platform == "discord"
    assert seen[0].source == "discord"


def test_messages_outside_the_ticket_channel_are_ignored():
    """Бот сидит в общем канале — реагировать он должен только на свои ветки."""
    import asyncio
    import types

    from app.workers.discord_gateway import _build_bot

    seen = []

    class Service:
        def handle_inbound(self, inbound):
            seen.append(inbound)

    bot, _ = _build_bot(Service(), ticket_channel_id=777, tournament="mixer_cup")
    author = types.SimpleNamespace(id=42, name="p", display_name="P", bot=False)
    message = types.SimpleNamespace(
        id=1, channel=types.SimpleNamespace(id=556, parent_id=999, name="чужая"),
        author=author, content="привет", attachments=[])

    asyncio.run(bot.on_message(message))
    assert seen == []
