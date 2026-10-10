"""Личка бота закрыта: регистрация и поддержка живут в сообщениях сообщества."""
from app.models import InboundMessage
from app.services.sources import BOT_DM, CHANNEL_DIRECT
from tests.conftest import (
    SUPERUSER, SUPERUSER_PASSWORD, approve_player, login, use_recording_adapter,
)

CM_PASSWORD = "cm-password-1"


def _write(client, source: str, text: str, user_id: str = "555"):
    ref = {"chat_id": int(user_id)}
    if source == CHANNEL_DIRECT:
        # У сообщений сообщества адрес — это ещё и тема внутри канала.
        ref = {"chat_id": -100123, "direct_messages_topic_id": int(user_id)}
    return client.app.state.service.handle_inbound(InboundMessage(
        platform="telegram", external_user_id=user_id, display_name="Игрок",
        external_username="player", conversation_ref=ref, text=text,
        source=source, tournament="super_mixer",
    ))


def _close_dm(client, text: str = "Напишите нам в сообщения сообщества."):
    """Закрыть личку так же, как это делает настройка на проде."""
    client.app.state.service.closed_dm = lambda tournament: (
        text if tournament == "super_mixer" else None
    )


def test_the_bot_dm_creates_nothing(client):
    _close_dm(client)
    adapter = use_recording_adapter(client)

    assert _write(client, BOT_DM, "здравствуйте, есть вопрос") is None, "тикета быть не должно"

    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    assert client.get("/api/tickets?scope=all").json()["tickets"] == []
    assert [text for _ref, text in adapter.sent] == ["Напишите нам в сообщения сообщества."]


def test_the_promo_code_no_longer_works_in_the_dm(client):
    """Регистрация переехала: в личке код должен остаться просто текстом."""
    _close_dm(client)
    use_recording_adapter(client)
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    client.post("/api/cms", json={
        "username": "masha", "password": "manager-password-1",
        "display_name": "Маша", "role": "manager",
    })
    login(client, "masha", "manager-password-1")
    code = client.post("/api/invites", json={"code": "LETO"}).json()["code"]

    _write(client, BOT_DM, code)

    invite = client.get("/api/invites").json()["invites"][0]
    assert invite["redeemed_at_utc"] is None, "код не должен гаснуть от сообщения в личку"


def test_registration_works_in_the_community_direct(client):
    """Куда регистрация переехала — там она и должна работать."""
    _close_dm(client)
    use_recording_adapter(client)
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    client.post("/api/cms", json={
        "username": "masha", "password": "manager-password-1",
        "display_name": "Маша", "role": "manager",
    })
    login(client, "masha", "manager-password-1")
    code = client.post("/api/invites", json={"code": "LETO"}).json()["code"]

    assert _write(client, CHANNEL_DIRECT, code) is None, "промокод не заводит обращение"

    assert client.get("/api/invites").json()["invites"][0]["redeemed_at_utc"], "код применён"
    client.post("/api/auth/logout")  # у маркетинга один слот устройства

    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    client.post("/api/cms", json={
        "username": "anna", "password": CM_PASSWORD, "display_name": "Анна",
    })
    login(client, "anna", CM_PASSWORD, shift=False)
    pending = client.get("/api/registrations").json()["requests"]
    assert [r["invite_code"] for r in pending] == ["LETO"]


def test_support_moves_to_the_community_direct(client):
    """Обычный вопрос из сообщений сообщества по-прежнему заводит обращение —
    и теперь получает подтверждение приёма, которое раньше было только в личке."""
    _close_dm(client)
    adapter = use_recording_adapter(client)
    approve_player(client, "555")  # подтверждение получают зарегистрированные

    ticket = _write(client, CHANNEL_DIRECT, "не приходит выплата")
    assert ticket is not None
    assert ticket.source == CHANNEL_DIRECT

    assert any("принят в работу" in text for _ref, text in adapter.sent), (
        "человек должен видеть, что вопрос принят"
    )


def test_an_open_dm_still_works(client):
    """Закрытие включается настройкой: где её нет, всё как раньше."""
    use_recording_adapter(client)
    assert _write(client, BOT_DM, "вопрос по выплате") is not None


def test_a_closed_dm_can_stay_silent(client):
    """Пустой текст — это «закрыто и молчим», а не «личка работает»."""
    client.app.state.service.closed_dm = lambda tournament: ""
    adapter = use_recording_adapter(client)
    before = len(adapter.sent)

    assert _write(client, BOT_DM, "эй") is None
    assert len(adapter.sent) == before, "молчим — значит молчим"
