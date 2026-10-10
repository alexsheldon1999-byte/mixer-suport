from datetime import datetime, timezone

from app.models import InboundMessage
from app.services.sources import CHANNEL_COMMENT
from tests.conftest import SUPERUSER, SUPERUSER_PASSWORD, login, use_recording_adapter


def _cm_login(client):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    client.post("/api/cms", json={"username": "cm1", "password": "cm-password-1", "display_name": "CM"})
    client.post("/api/auth/logout")
    login(client, "cm1", "cm-password-1")


def _comment(text="коммент"):
    return InboundMessage(
        platform="telegram",
        external_user_id="42",
        display_name="Ann",
        conversation_ref={"chat_id": -1001, "reply_to_message_id": 77},
        external_username="ann",
        text=text,
        external_message_id="77",
        sent_at=datetime(2026, 7, 16, 10, 0, tzinfo=timezone.utc),
        source=CHANNEL_COMMENT,
        tournament="super_mixer",
    )


def test_channel_comment_waits_for_manual_ticket_creation(client):
    service = client.app.state.service
    assert service.handle_inbound(_comment()) is None
    assert service.tickets.list_tickets() == []

    _cm_login(client)
    feed = client.get("/api/comments").json()
    assert feed["pending"] == 1
    assert [m["text"] for m in feed["messages"]] == ["коммент"]
    assert feed["messages"][0]["status"] == "pending"

    adapter = use_recording_adapter(client)
    res = client.post(f"/api/comments/{feed['messages'][0]['id']}/ticket")
    assert res.status_code == 200
    ticket = res.json()["ticket"]
    assert ticket["first_text"] == "коммент"
    assert ticket["source"] == CHANNEL_COMMENT

    assert adapter.sent == [
        (
            {"chat_id": -1001, "reply_to_message_id": 77},
            "✅ Ваш запрос принят в обработку — сотрудник поддержки ответит вам в ближайшее время.",
        )
    ]
    assert client.get("/api/comments").json()["pending"] == 0


def test_feed_keeps_accepted_comments_and_shows_cm_answers(client):
    """The section is a chat: an accepted comment stays visible, marked with its
    ticket, and the answers sent from the panel are interleaved."""
    service = client.app.state.service
    service.handle_inbound(_comment("первый"))
    _cm_login(client)
    use_recording_adapter(client)

    comment_id = client.get("/api/comments").json()["messages"][0]["id"]
    ticket = client.post(f"/api/comments/{comment_id}/ticket").json()["ticket"]
    client.post(f"/api/tickets/{ticket['id']}/reply", json={"text": "ответ КМ"})

    feed = client.get("/api/comments").json()
    assert feed["pending"] == 0
    kinds = [(m["kind"], m["text"]) for m in feed["messages"]]
    assert kinds == [
        ("comment", "первый"),
        ("reply", "✅ Ваш запрос принят в обработку — сотрудник поддержки ответит вам в ближайшее время."),
        ("reply", "ответ КМ"),
    ]

    comment = feed["messages"][0]
    assert comment["status"] == "accepted"
    assert comment["ticket_id"] == ticket["id"]
    assert comment["ticket_code"] == ticket["ticket_code"]

    answer = feed["messages"][-1]
    assert answer["author_type"] == "cm"
    assert answer["author"] == "CM"
    assert answer["ticket_id"] == ticket["id"]


def test_reaction_goes_to_telegram_and_is_remembered(client):
    """The CM's reaction lands on the comment message itself, so its author sees
    it in Telegram; the panel remembers which one was set."""
    service = client.app.state.service
    service.handle_inbound(_comment("нужна помощь"))
    _cm_login(client)
    adapter = use_recording_adapter(client)

    comment_id = client.get("/api/comments").json()["messages"][0]["id"]
    res = client.post(f"/api/comments/{comment_id}/reaction", json={"emoji": "👍"})
    assert res.status_code == 200
    assert res.json()["comment"]["reaction"] == "👍"
    assert adapter.reactions == [(77, "👍")]  # 77 = the comment's own message id

    # The feed carries it, so the panel shows the reaction after a refresh.
    assert client.get("/api/comments").json()["messages"][0]["reaction"] == "👍"

    # Sending null clears it — a bot may hold only one reaction per message.
    client.post(f"/api/comments/{comment_id}/reaction", json={"emoji": None})
    assert adapter.reactions[-1] == (77, None)
    assert client.get("/api/comments").json()["messages"][0]["reaction"] is None


def test_unknown_emoji_never_reaches_telegram(client):
    service = client.app.state.service
    service.handle_inbound(_comment("привет"))
    _cm_login(client)
    adapter = use_recording_adapter(client)

    comment_id = client.get("/api/comments").json()["messages"][0]["id"]
    res = client.post(f"/api/comments/{comment_id}/reaction", json={"emoji": "🦄"})
    assert res.status_code == 400
    assert adapter.reactions == []
