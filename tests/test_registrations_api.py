from datetime import datetime, timezone

from app.models import InboundMessage
from tests.conftest import SUPERUSER, SUPERUSER_PASSWORD, login, seed_ticket, use_recording_adapter


def _cm_login(client, username="cm1"):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    client.post("/api/cms", json={"username": username, "password": "cm-password-1", "display_name": "CM"})
    client.post("/api/auth/logout")
    login(client, username, "cm-password-1")


def _request_registration(client, uid="777", name="Гость Тест"):
    use_recording_adapter(client)
    client.app.state.service.handle_inbound(
        InboundMessage(
            platform="telegram", external_user_id=uid, display_name=name,
            conversation_ref={"chat_id": int(uid)}, external_username="guest",
            text="биба", external_message_id=f"{uid}-code",
            sent_at=datetime(2026, 7, 18, 9, 0, tzinfo=timezone.utc),
        )
    )


def test_cm_sees_and_approves_registration(client):
    _request_registration(client)
    _cm_login(client)

    listing = client.get("/api/registrations").json()["requests"]
    assert len(listing) == 1
    req = listing[0]
    assert req["display_name"] == "Гость Тест"
    assert req["external_username"] == "guest"

    res = client.post(f"/api/registrations/{req['id']}/approve")
    assert res.status_code == 200 and res.json()["status"] == "approved"
    assert client.get("/api/registrations").json()["requests"] == []


def test_reject_removes_from_pending(client):
    _request_registration(client)
    _cm_login(client)
    req = client.get("/api/registrations").json()["requests"][0]
    client.post(f"/api/registrations/{req['id']}/reject")
    assert client.get("/api/registrations").json()["requests"] == []


def test_ticket_marked_registered_after_approval(client):
    """Пока заявка не одобрена, обращение живёт вне очереди — во вкладке «Без
    авторизации». После одобрения следующее сообщение заводит обычное
    обращение, и оно помечено как от зарегистрированного."""
    _request_registration(client, uid="42")
    waiting = seed_ticket(client, user_id="42", authorized=False)
    _cm_login(client)

    assert client.get("/api/tickets?scope=all").json()["tickets"] == []
    unauthorized = client.get("/api/tickets?scope=unauthorized").json()["tickets"]
    assert [t["id"] for t in unauthorized] == [waiting.id]
    assert unauthorized[0]["is_registered"] is False

    req = client.get("/api/registrations").json()["requests"][0]
    client.post(f"/api/registrations/{req['id']}/approve")

    ticket = seed_ticket(client, user_id="42", msg_id="2")
    after = client.get("/api/tickets?scope=all").json()["tickets"]
    assert next(t for t in after if t["id"] == ticket.id)["is_registered"] is True


def test_collision_first_reaction_wins(client):
    _request_registration(client, uid="555")
    _cm_login(client, username="cm1")
    req = client.get("/api/registrations").json()["requests"][0]

    first = client.post(f"/api/registrations/{req['id']}/approve").json()
    assert first["already_decided"] is False and first["status"] == "approved"

    # a second CM reacts to the same, already-decided request
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    client.post("/api/cms", json={"username": "cm2", "password": "cm-password-2", "display_name": "CM2"})
    client.post("/api/auth/logout")
    login(client, "cm2", "cm-password-2")

    second = client.post(f"/api/registrations/{req['id']}/reject").json()
    assert second["already_decided"] is True
    assert second["status"] == "approved"  # first decision preserved, not overwritten


def test_mixer_cup_has_no_code_word_registration(client):
    # In Mixer Cup the code word is not a registration trigger — it becomes a ticket.
    use_recording_adapter(client)
    client.app.state.service.handle_inbound(
        InboundMessage(
            platform="telegram", external_user_id="mc-1", display_name="MC Player",
            conversation_ref={"chat_id": 1}, external_username="mcp",
            text="биба", external_message_id="mc-code",
            sent_at=datetime(2026, 7, 18, 9, 0, tzinfo=timezone.utc), tournament="mixer_cup",
        )
    )
    _cm_login(client)
    # no registration request appeared in Mixer Cup
    assert client.get("/api/registrations?tournament=mixer_cup").json()["requests"] == []
    # …but a ticket was created with the code word as its text
    tickets = client.get("/api/tickets?tournament=mixer_cup").json()["tickets"]
    assert any(t["first_text"] == "биба" for t in tickets)


def test_decided_requests_are_listed_by_status(client):
    """Кнопка «Все заявки» показывает не только очередь, но и журнал решений."""
    _request_registration(client, uid="909")
    _cm_login(client)
    req = client.get("/api/registrations").json()["requests"][0]
    client.post(f"/api/registrations/{req['id']}/approve")

    assert client.get("/api/registrations?status=pending").json()["requests"] == []
    approved = client.get("/api/registrations?status=approved").json()["requests"]
    assert [r["id"] for r in approved] == [req["id"]]
    assert approved[0]["status"] == "approved"
    assert approved[0]["decided_by"] == "CM"  # имя менеджера, а не голый id
    assert approved[0]["decided_at_utc"]
    assert client.get("/api/registrations?status=rejected").json()["requests"] == []

    assert client.get("/api/registrations?status=whatever").status_code == 400


def test_registrations_requires_cm(client):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)  # superuser is not a cm
    assert client.get("/api/registrations").status_code == 403
