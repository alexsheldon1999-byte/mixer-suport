"""Флуд: обращение убирают из очереди, и оно не попадает в статистику."""
from datetime import datetime, timedelta, timezone

from tests.conftest import SUPERUSER, SUPERUSER_PASSWORD, login, seed_ticket, use_recording_adapter

CM_PASSWORD = "cm-password-123"
NOW = datetime.now(timezone.utc)
WINDOW = ("2000-01-01T00:00:00+00:00", "2100-01-01T00:00:00+00:00")


def _make_cm(client, username="anna", name="Анна"):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    res = client.post(
        "/api/cms", json={"username": username, "password": CM_PASSWORD, "display_name": name}
    )
    client.post("/api/auth/logout")
    return res.json()["id"]


def test_discarded_ticket_leaves_the_queue(client):
    _make_cm(client)
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD)

    ticket = seed_ticket(client)
    assert client.get("/api/tickets?scope=unassigned").json()["tickets"]

    res = client.post(f"/api/tickets/{ticket.id}/discard")
    assert res.status_code == 200
    assert res.json()["ticket"]["status"] == "discarded"

    assert client.get("/api/tickets?scope=unassigned").json()["tickets"] == []
    assert client.get("/api/tickets?scope=all").json()["tickets"] == []


def test_the_player_gets_nothing(client):
    """Отвечать флуду — значит поощрять его. И ошибка менеджера не должна
    оборачиваться сообщением живому человеку."""
    _make_cm(client)
    adapter = use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD)

    ticket = seed_ticket(client)
    sent_before = len(adapter.sent)
    client.post(f"/api/tickets/{ticket.id}/discard")
    assert len(adapter.sent) == sent_before


def test_discarded_ticket_stays_out_of_statistics(client):
    """Главное требование: убранное обращение не считается нигде."""
    cm_id = _make_cm(client)
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD)

    ticket = seed_ticket(client)
    # Успели взять в работу и только потом разглядели флуд.
    client.post(f"/api/tickets/{ticket.id}/claim")
    client.post(f"/api/tickets/{ticket.id}/discard")

    repo = client.app.state.service.tickets
    assert repo.sla_rows(*WINDOW, cm_id) == [], "в журнале SLA флуда быть не должно"
    assert repo.closed_tickets(*WINDOW, cm_id=cm_id) == [], "и в закрытых за смену тоже"
    assert repo.closed_counts(*WINDOW) == {}, "и в счётчике «закрыто» у менеджера"
    assert repo.reaction_rows(*WINDOW, cm_id=cm_id) == []


def test_discarded_ticket_is_absent_from_the_shift_report(client):
    """Сквозная проверка: отчёт по смене не должен знать про флуд."""
    _make_cm(client)
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD, shift=False)

    client.post("/api/shift/open")
    with client.app.state.db.connect() as conn:
        conn.execute("UPDATE cm_shifts SET opened_at_utc = ? WHERE closed_at_utc IS NULL",
                     ((NOW - timedelta(hours=2)).isoformat(),))

    good = seed_ticket(client, user_id="1", msg_id="m1")
    client.post(f"/api/tickets/{good.id}/claim")
    client.post(f"/api/tickets/{good.id}/reply", json={"text": "ответ"})
    client.post(f"/api/tickets/{good.id}/close")

    flood = seed_ticket(client, user_id="2", msg_id="m2")
    client.post(f"/api/tickets/{flood.id}/discard")

    report = client.post("/api/shift/close").json()["shift"]["report"]
    assert report["closed"] == 1
    assert report["claimed"] == 1, "флуд не должен считаться взятым в работу"


def test_discarding_twice_reports_the_conflict(client):
    _make_cm(client)
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD)

    ticket = seed_ticket(client)
    assert client.post(f"/api/tickets/{ticket.id}/discard").status_code == 200
    assert client.post(f"/api/tickets/{ticket.id}/discard").status_code == 409


def test_a_closed_ticket_cannot_be_discarded(client):
    """Закрытое обращение уже посчитано — убирать его задним числом нельзя,
    иначе это способ подправить статистику после смены."""
    _make_cm(client)
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD)

    ticket = seed_ticket(client)
    client.post(f"/api/tickets/{ticket.id}/claim")
    client.post(f"/api/tickets/{ticket.id}/close")

    assert client.post(f"/api/tickets/{ticket.id}/discard").status_code == 409


def test_the_conversation_is_still_visible_in_the_players_history(client):
    """Убранное обращение остаётся в истории игрока: если следом он напишет по
    делу, менеджер увидит, что было до этого."""
    _make_cm(client)
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD)

    flood = seed_ticket(client, user_id="42", msg_id="m1", text="аааааа")
    client.post(f"/api/tickets/{flood.id}/discard")

    fresh = seed_ticket(client, user_id="42", msg_id="m2", text="не приходит выплата")
    history = client.get(f"/api/tickets/{fresh.id}").json()["history"]
    assert [t["id"] for t in history] == [flood.id]


def test_discard_requires_an_open_shift(client):
    _make_cm(client)
    _make_cm(client, "boris", "Борис")
    use_recording_adapter(client)

    login(client, "anna", CM_PASSWORD)
    ticket = seed_ticket(client)
    client.post("/api/auth/logout")

    login(client, "boris", CM_PASSWORD, shift=False)
    assert client.post(f"/api/tickets/{ticket.id}/discard").status_code == 403


def test_an_answered_discard_leaves_no_trace_in_the_shift_report(client):
    """Менеджер может ответить, а потом признать обращение флудом — тогда ни
    время реакции, ни «взято в работу» не должны его помнить. Иначе час
    ожидания у мусорного обращения ложится человеку в худшую реакцию смены."""
    cm_id = _make_cm(client)
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD)

    ticket = seed_ticket(client)
    client.post(f"/api/tickets/{ticket.id}/claim")
    client.post(f"/api/tickets/{ticket.id}/reply", json={"text": "отвечаю"})

    repo = client.app.state.service.tickets
    assert repo.reaction_rows(*WINDOW, cm_id=cm_id), "пока это обычная работа — она в счёт"
    assert repo.claimed_count(*WINDOW, cm_id) == 1

    client.post(f"/api/tickets/{ticket.id}/discard")

    assert repo.reaction_rows(*WINDOW, cm_id=cm_id) == [], "время реакции забыто"
    assert repo.claimed_count(*WINDOW, cm_id) == 0, "и «взято в работу» тоже"
    assert repo.sla_rows(*WINDOW, cm_id) == [], "и KPI"
