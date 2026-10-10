"""Обращения от незарегистрированных игроков Super Mixer.

Их не видно в очереди, они не идут в статистику и в таблицу — но написанное
человеком не пропадает: его показывает отдельный фильтр «Без авторизации».
"""
from app.models import InboundMessage
from tests.conftest import SUPERUSER, SUPERUSER_PASSWORD, login, use_recording_adapter

CM_PASSWORD = "cm-password-1"
WINDOW = ("2000-01-01T00:00:00+00:00", "2100-01-01T00:00:00+00:00")


def _make_cm(client, username="anna"):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    client.post("/api/cms", json={
        "username": username, "password": CM_PASSWORD, "display_name": "Анна",
    })
    client.post("/api/auth/logout")


def _writes(client, user_id: str = "77", text: str = "вопрос по выплате",
            tournament: str = "super_mixer"):
    return client.app.state.service.handle_inbound(InboundMessage(
        platform="telegram", external_user_id=user_id, display_name="Игрок",
        external_username=f"player{user_id}",
        conversation_ref={"chat_id": -100500, "direct_messages_topic_id": int(user_id)},
        text=text, source="channel_direct", tournament=tournament,
    ))


def _register(client, user_id: str = "77"):
    """Провести человека через регистрацию и одобрить заявку."""
    client.app.state.service.registrations.create_request(
        "telegram", user_id, f"player{user_id}", "Игрок", tournament="super_mixer",
    )
    request_id = client.app.state.service.registrations.get("telegram", user_id)["id"]
    client.app.state.service.registrations.set_status(request_id, "approved", cm_id=1)


def test_an_unauthorized_message_stays_out_of_the_queue(client):
    _make_cm(client)
    use_recording_adapter(client)

    ticket = _writes(client)
    assert ticket is not None, "написанное человеком не выбрасываем"
    assert ticket.status == "unauthorized"

    login(client, "anna", CM_PASSWORD, shift=False)
    assert client.get("/api/tickets?scope=all").json()["tickets"] == []
    assert client.get("/api/tickets?scope=unassigned").json()["tickets"] == []

    visible = client.get("/api/tickets?scope=unauthorized").json()["tickets"]
    assert [t["id"] for t in visible] == [ticket.id], "фильтр «Без авторизации» их показывает"


def test_a_registered_player_gets_a_normal_ticket(client):
    _make_cm(client)
    use_recording_adapter(client)
    _register(client)

    ticket = _writes(client)
    assert ticket.status == "open"

    login(client, "anna", CM_PASSWORD, shift=False)
    assert [t["id"] for t in client.get("/api/tickets?scope=all").json()["tickets"]] == [ticket.id]
    assert client.get("/api/tickets?scope=unauthorized").json()["tickets"] == []


def test_the_conversation_stays_in_one_thread(client):
    """Второе сообщение того же человека не должно плодить новые обращения."""
    use_recording_adapter(client)
    first = _writes(client, text="привет")
    second = _writes(client, text="ну что там?")
    assert first.id == second.id


def test_nothing_is_promised_to_an_unauthorized_player(client):
    """Подтверждение «принят в работу» было бы обещанием, которого никто не
    выполнит: обращения нет в очереди."""
    adapter = use_recording_adapter(client)
    _writes(client)
    assert adapter.sent == []


def test_the_shift_is_not_woken_up(client):
    """Будить смену не к чему — обращения нет в очереди."""
    use_recording_adapter(client)
    _writes(client)

    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    counters = client.get("/api/tickets/counters").json()
    assert counters["unread_by_ticket"] == {}
    assert counters["tournaments"]["super_mixer"]["actions"] == 0


def test_it_never_reaches_the_spreadsheet(client):
    """Выгрузка в таблицу — это отчётность, а такие обращения в неё не идут."""
    synced = []
    client.app.state.service.sheets = type("Fake", (), {"sync": lambda self, t: synced.append(t.id)})()
    use_recording_adapter(client)

    unauthorized = _writes(client, user_id="81")
    assert synced == [], "незарегистрированный в таблицу не попадает"

    _register(client, "82")
    authorized = _writes(client, user_id="82")
    assert synced == [authorized.id]
    assert unauthorized.id not in synced


def test_it_counts_in_no_statistics(client):
    """Даже если менеджер ответит на такое обращение, в KPI оно не пойдёт."""
    _make_cm(client)
    use_recording_adapter(client)
    ticket = _writes(client)

    login(client, "anna", CM_PASSWORD)
    cm_id = client.get("/api/auth/me").json()["user_id"]
    client.post(f"/api/tickets/{ticket.id}/claim")
    client.post(f"/api/tickets/{ticket.id}/reply", json={"text": "сначала зарегистрируйтесь"})

    repo = client.app.state.service.tickets
    assert repo.reaction_rows(*WINDOW, cm_id=cm_id) == []
    assert repo.sla_rows(*WINDOW, cm_id) == []


def test_mixer_cup_is_untouched(client):
    """Там, где регистрации нет, делить обращения не по чему."""
    use_recording_adapter(client)
    ticket = _writes(client, user_id="91", tournament="mixer_cup")
    assert ticket.status == "open"
