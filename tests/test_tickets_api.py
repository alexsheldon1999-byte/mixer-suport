from tests.conftest import (
    SUPERUSER,
    SUPERUSER_PASSWORD,
    approve_player,
    login,
    seed_ticket,
    use_recording_adapter,
)


def _cm_login(client, username="cm1", password="cm-password-1"):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    client.post("/api/cms", json={"username": username, "password": password, "display_name": "CM"})
    client.post("/api/auth/logout")
    login(client, username, password)


def test_superuser_can_read_tickets(client):
    ticket = seed_ticket(client)
    login(client, SUPERUSER, SUPERUSER_PASSWORD)  # read-only oversight
    assert client.get("/api/tickets").status_code == 200
    assert client.get(f"/api/tickets/{ticket.id}").status_code == 200


def test_superuser_cannot_write_tickets(client):
    ticket = seed_ticket(client)
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    # write actions stay CM-only
    assert client.post(f"/api/tickets/{ticket.id}/claim").status_code == 403
    assert client.post(f"/api/tickets/{ticket.id}/reply", json={"text": "x"}).status_code == 403
    assert client.post(f"/api/tickets/{ticket.id}/close").status_code == 403


def test_history_search_finds_by_content(client):
    ticket = seed_ticket(client, text="проблема с выплатой")
    _cm_login(client)
    client.post(f"/api/tickets/{ticket.id}/close", json={"category": "Финансы"})

    # search is case-insensitive over content (Cyrillic) and filters by category
    hit = client.get("/api/tickets/history?q=ВЫПЛАТ").json()
    assert [t["id"] for t in hit["tickets"]] == [ticket.id]
    assert client.get("/api/tickets/history?category=Финансы").json()["tickets"][0]["id"] == ticket.id
    assert client.get("/api/tickets/history?category=Регистрация").json()["tickets"] == []
    assert client.get("/api/tickets/history?q=ничегонетакого").json()["tickets"] == []


def test_other_category_accepts_detail_and_filters_as_other(client):
    ticket = seed_ticket(client)
    _cm_login(client)

    closed = client.post(f"/api/tickets/{ticket.id}/close", json={"category": "Другое: спорная ситуация"})

    assert closed.status_code == 200
    assert closed.json()["ticket"]["category"] == "Другое: спорная ситуация"
    assert client.get("/api/tickets/history?category=Другое").json()["tickets"][0]["id"] == ticket.id


def test_cm_lists_pool_and_gets_thread(client):
    seed_ticket(client, text="need help")
    _cm_login(client)

    listing = client.get("/api/tickets?scope=unassigned")
    assert listing.status_code == 200
    tickets = listing.json()["tickets"]
    assert len(tickets) == 1
    ticket_id = tickets[0]["id"]

    detail = client.get(f"/api/tickets/{ticket_id}")
    assert detail.status_code == 200
    assert detail.json()["ticket"]["first_text"] == "need help"
    assert len(detail.json()["messages"]) == 1


def test_claim_moves_ticket_to_mine(client):
    ticket = seed_ticket(client)
    _cm_login(client)

    claimed = client.post(f"/api/tickets/{ticket.id}/claim")
    assert claimed.status_code == 200
    assert claimed.json()["ticket"]["status"] == "in_progress"

    mine = client.get("/api/tickets?scope=mine").json()["tickets"]
    assert [t["id"] for t in mine] == [ticket.id]
    assert client.get("/api/tickets?scope=unassigned").json()["tickets"] == []


def test_reply_sends_to_adapter_and_marks_in_progress(client):
    ticket = seed_ticket(client)
    adapter = use_recording_adapter(client)
    _cm_login(client)

    res = client.post(f"/api/tickets/{ticket.id}/reply", json={"text": "on it"})
    assert res.status_code == 200
    body = res.json()["ticket"]
    assert body["status"] == "in_progress"
    assert body["first_response_at_utc"] is not None
    assert adapter.sent == [({"chat_id": 555}, "on it")]


def test_reply_survives_send_timeout_and_is_marked_undelivered(client):
    """Таймаут мессенджера не должен терять ответ.

    Реальный случай: Telegram принял сообщение, но не ответил вовремя — панель
    отдавала 500, ответа в переписке не было, и менеджер отправил его трижды.
    """
    ticket = seed_ticket(client)
    adapter = use_recording_adapter(client)

    def timing_out(conversation_ref, text, attachments=None):
        raise TimeoutError("The read operation timed out")

    adapter.send = timing_out
    _cm_login(client)

    res = client.post(f"/api/tickets/{ticket.id}/reply", json={"text": "имя кошелька?"})
    assert res.status_code == 200

    messages = client.get(f"/api/tickets/{ticket.id}").json()["messages"]
    outbound = [m for m in messages if m["direction"] == "out"]
    assert [m["text"] for m in outbound] == ["имя кошелька?"]
    assert outbound[0]["delivered"] is False
    assert all(m["delivered"] for m in messages if m["direction"] == "in")


def test_close_removes_from_open_lists(client):
    ticket = seed_ticket(client)
    _cm_login(client)

    closed = client.post(f"/api/tickets/{ticket.id}/close")
    assert closed.status_code == 200
    assert closed.json()["ticket"]["status"] == "closed"
    assert client.get("/api/tickets").json()["tickets"] == []


def test_reply_to_missing_ticket_is_404(client):
    _cm_login(client)
    assert client.post("/api/tickets/999/reply", json={"text": "x"}).status_code == 404


def _inbound(user_id, msg_id, tournament="super_mixer", text="hi"):
    from datetime import datetime, timezone

    from app.models import InboundMessage

    return InboundMessage(
        platform="telegram", external_user_id=user_id, display_name="U",
        conversation_ref={"chat_id": 1}, text=text, external_message_id=msg_id,
        sent_at=datetime(2026, 7, 16, 10, 0, tzinfo=timezone.utc), tournament=tournament,
    )


def test_counters_cover_every_tournament(client):
    """The badges and the sound alert poll this: it must report both contours,
    whatever the active tournament of the caller is."""
    service = client.app.state.service
    approve_player(client, "10")  # в очередь идут обращения зарегистрированных
    service.ingest_inbound(_inbound("10", "m-10", "super_mixer"))
    service.ingest_inbound(_inbound("20", "m-20", "mixer_cup"))
    login(client, SUPERUSER, SUPERUSER_PASSWORD)

    body = client.get("/api/tickets/counters?tournament=super_mixer").json()
    assert set(body["latest"]) == {"super_mixer", "mixer_cup"}
    # Untaken tickets are the "new" count of their contour.
    assert body["tournaments"]["super_mixer"]["new"] == 1
    assert body["tournaments"]["mixer_cup"]["new"] == 1

    # A newer ticket bumps only its own contour — that bump is the chime trigger.
    before = body["latest"]
    service.ingest_inbound(_inbound("21", "m-21", "mixer_cup"))
    after = client.get("/api/tickets/counters").json()["latest"]
    assert after["mixer_cup"] > before["mixer_cup"]
    assert after["super_mixer"] == before["super_mixer"]


def test_unread_counts_follow_reading_the_ticket(client):
    """A new message in my ticket counts as an action until I open the ticket."""
    service = client.app.state.service
    use_recording_adapter(client)
    approve_player(client, "30")  # в очередь идут обращения зарегистрированных
    ticket = service.ingest_inbound(_inbound("30", "m-30"))

    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    client.post("/api/cms", json={"username": "cm1", "password": "cm-password-1", "display_name": "CM"})
    client.cookies.clear()
    login(client, "cm1", "cm-password-1")

    # Not mine yet → no unread, and it still counts as a new ticket.
    body = client.get("/api/tickets/counters").json()
    assert body["mine_unread"] == 0
    assert body["tournaments"]["super_mixer"]["new"] == 1

    client.post(f"/api/tickets/{ticket.id}/reply", json={"text": "ответ"})  # claims it
    body = client.get("/api/tickets/counters").json()
    assert body["tournaments"]["super_mixer"]["new"] == 0  # taken → no longer "new"
    assert body["mine_unread"] == 1  # the first message is still unseen
    # Счётчик отдаёт и код тикета: уведомление обязано назвать конкретное обращение.
    assert body["unread_by_ticket"][str(ticket.id)]["unread"] == 1
    assert body["unread_by_ticket"][str(ticket.id)]["ticket_code"] == ticket.ticket_code

    client.get(f"/api/tickets/{ticket.id}")  # opening the dialog reads it
    body = client.get("/api/tickets/counters").json()
    assert body["mine_unread"] == 0
    assert body["tournaments"]["super_mixer"]["actions"] == 0

    service.ingest_inbound(_inbound("30", "m-31", text="ещё вопрос"))
    body = client.get("/api/tickets/counters").json()
    # Счётчик отдаёт и код тикета: уведомление обязано назвать конкретное обращение.
    assert body["unread_by_ticket"][str(ticket.id)]["unread"] == 1
    assert body["unread_by_ticket"][str(ticket.id)]["ticket_code"] == ticket.ticket_code
    assert body["tournaments"]["super_mixer"]["actions"] == 1
