"""Одобрили заявку — человек об этом узнаёт.

Раньше решение оставалось внутри панели: игрок отправлял промокод, получал
«заявка отправлена» и больше не слышал ничего.
"""
from app.models import InboundMessage
from app.services.tickets import REGISTRATION_WELCOME_TEXT
from tests.conftest import SUPERUSER, SUPERUSER_PASSWORD, login, use_recording_adapter

CM_PASSWORD = "cm-password-1"
REF = {"chat_id": -100500, "direct_messages_topic_id": 777}


def _make_cm(client, username="anna"):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    client.post("/api/cms", json={
        "username": username, "password": CM_PASSWORD, "display_name": "Анна",
    })
    client.post("/api/auth/logout")


def _sends_code(client, code: str, user_id: str = "777"):
    return client.app.state.service.handle_inbound(InboundMessage(
        platform="telegram", external_user_id=user_id, display_name="Игрок",
        external_username="player", conversation_ref=dict(REF, direct_messages_topic_id=int(user_id)),
        text=code, source="channel_direct", tournament="super_mixer",
    ))


def _make_invite(client, code="LETO"):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    client.post("/api/cms", json={
        "username": "masha", "password": "manager-password-1",
        "display_name": "Маша", "role": "manager",
    })
    login(client, "masha", "manager-password-1")
    created = client.post("/api/invites", json={"code": code}).json()["code"]
    client.post("/api/auth/logout")  # у маркетинга один слот устройства
    return created


def _approve_first(client):
    request = client.get("/api/registrations").json()["requests"][0]
    return client.post(f"/api/registrations/{request['id']}/approve").json()


def test_the_player_hears_that_the_registration_went_through(client):
    _make_cm(client)
    adapter = use_recording_adapter(client)
    code = _make_invite(client)
    _sends_code(client, code)

    login(client, "anna", CM_PASSWORD)
    assert _approve_first(client)["notified"] is True

    ref, text = adapter.sent[-1]
    assert text == REGISTRATION_WELCOME_TEXT
    assert ref == dict(REF, direct_messages_topic_id=777), "пишем туда, откуда пришёл промокод"


def test_a_rejection_says_nothing(client):
    """Отказ — разговор менеджера с человеком, а не автоматическая рассылка."""
    _make_cm(client)
    adapter = use_recording_adapter(client)
    code = _make_invite(client)
    _sends_code(client, code)

    login(client, "anna", CM_PASSWORD)
    request = client.get("/api/registrations").json()["requests"][0]
    client.post(f"/api/registrations/{request['id']}/reject")

    assert all(text != REGISTRATION_WELCOME_TEXT for _ref, text in adapter.sent)


def test_only_the_first_decision_writes(client):
    """Двое менеджеров нажимают «одобрить» — поздравление уходит один раз."""
    _make_cm(client)
    _make_cm(client, "boris")
    adapter = use_recording_adapter(client)
    code = _make_invite(client)
    _sends_code(client, code)

    login(client, "anna", CM_PASSWORD)
    request = client.get("/api/registrations").json()["requests"][0]
    first = client.post(f"/api/registrations/{request['id']}/approve").json()
    second = client.post(f"/api/registrations/{request['id']}/approve").json()

    assert first["notified"] is True
    assert second["already_decided"] is True and second.get("notified") is None
    assert sum(1 for _ref, text in adapter.sent if text == REGISTRATION_WELCOME_TEXT) == 1


def test_approval_survives_a_silent_messenger(client):
    """Мессенджер молчит — заявка всё равно одобрена: иначе менеджер решит, что
    не сработало, и нажмёт ещё раз."""
    _make_cm(client)
    use_recording_adapter(client)
    code = _make_invite(client)
    _sends_code(client, code)

    def explode(*_args, **_kwargs):
        raise RuntimeError("телеграм недоступен")

    client.app.state.service.adapters["telegram"].send = explode

    login(client, "anna", CM_PASSWORD)
    decision = _approve_first(client)
    assert decision["status"] == "approved"
    assert decision["notified"] is False

    registrations = client.app.state.service.registrations
    assert registrations.get("telegram", "777")["status"] == "approved"


def test_an_old_request_without_an_address_is_skipped(client):
    """У заявок, заведённых до появления адреса, писать некуда — одобрение от
    этого падать не должно."""
    _make_cm(client)
    adapter = use_recording_adapter(client)
    registrations = client.app.state.service.registrations
    registrations.create_request("telegram", "901", "old", "Старый", tournament="super_mixer")

    login(client, "anna", CM_PASSWORD)
    assert _approve_first(client)["notified"] is False
    assert all(text != REGISTRATION_WELCOME_TEXT for _ref, text in adapter.sent)
