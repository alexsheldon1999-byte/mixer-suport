"""Панель с кнопкой «Создать тикет».

Публикует её разовый запуск, а нажатие обрабатывает работающий шлюз — это два
разных процесса. Связывает их `custom_id`: разъедется — кнопка перестанет
отвечать, и по виду сообщения этого будет не понять.
"""
import io
import json

from app.channels.discord import DiscordClient
from app.workers.discord_gateway import BUTTON_ID, BUTTON_LABEL, PANEL_COMPONENTS, PANEL_EMBED


class _FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _client_recording_into(sent: list) -> DiscordClient:
    client = DiscordClient("bot-token")

    def fake_open(req, timeout=None):
        sent.append(req)
        return _FakeResponse(json.dumps({"id": "1234"}).encode())

    client._open = fake_open
    return client


def test_the_panel_is_posted_with_its_button():
    sent: list = []
    message_id = _client_recording_into(sent).create_panel(555, PANEL_EMBED, PANEL_COMPONENTS)

    assert message_id == 1234
    request = sent[0]
    assert request.full_url.endswith("/channels/555/messages")
    assert request.get_method() == "POST"

    body = json.loads(request.data)
    assert body["embeds"] == [PANEL_EMBED]
    button = body["components"][0]["components"][0]
    assert button["label"] == BUTTON_LABEL
    assert button["custom_id"] == BUTTON_ID, "по нему шлюз узнаёт нажатие"


def test_the_button_id_is_shared_with_the_gateway():
    """Одна константа на публикацию и на обработчик — разъехаться нечему."""
    assert PANEL_COMPONENTS[0]["components"][0]["custom_id"] == BUTTON_ID


# --- возвращение в ветку обращения ---------------------------------------

class _FakeThread:
    """Ветка Discord: запоминает, кого в неё добавляли, и умеет отказывать."""

    def __init__(self, fail: bool = False) -> None:
        self.id = 123
        self.added: list[int] = []
        self.fail = fail

    async def add_user(self, user) -> None:
        if self.fail:
            raise RuntimeError("Missing Access")
        self.added.append(user.id)


class _FakeUser:
    id = 777


def test_member_is_returned_to_the_thread():
    """Приватную ветку, в которой не состоишь, не видно вообще.

    Выпасть из неё можно незаметно — нажав «Покинуть ветку». Бот при этом видит
    её всегда, поэтому проверка «ветка существует» о человеке ничего не говорит:
    перед тем как отправить его туда, участие надо вернуть.
    """
    import asyncio

    from app.workers.discord_gateway import ensure_member

    thread, user = _FakeThread(), _FakeUser()
    assert asyncio.run(ensure_member(thread, user)) is True
    assert thread.added == [user.id]


def test_failed_add_does_not_send_into_the_void():
    """Не удалось вернуть в ветку — честный False.

    Иначе человека отправляли бы в невидимый тред: писать он там не может,
    попросить закрыть обращение тоже, а кнопка отказывает, пока менеджер сам не
    закроет тикет. Из такого тупика выхода у игрока нет.
    """
    import asyncio

    from app.workers.discord_gateway import ensure_member

    thread = _FakeThread(fail=True)
    assert asyncio.run(ensure_member(thread, _FakeUser())) is False
    assert thread.added == []
