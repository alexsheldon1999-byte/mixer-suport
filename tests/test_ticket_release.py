"""Отказ от обращения: менеджер возвращает взятый тикет в общий пул."""
from tests.conftest import SUPERUSER, SUPERUSER_PASSWORD, login, seed_ticket, use_recording_adapter

CM_PASSWORD = "cm-password-123"


def _make_cm(client, username, name):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    res = client.post(
        "/api/cms", json={"username": username, "password": CM_PASSWORD, "display_name": name}
    )
    client.post("/api/auth/logout")
    return res.json()["id"]


def test_released_ticket_returns_to_the_pool(client):
    cm_id = _make_cm(client, "anna", "Анна")
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD)

    ticket = seed_ticket(client)
    client.post(f"/api/tickets/{ticket.id}/claim")
    assert client.get("/api/tickets?scope=mine").json()["tickets"]

    res = client.post(f"/api/tickets/{ticket.id}/release")
    assert res.status_code == 200
    body = res.json()["ticket"]
    assert body["assigned_cm_id"] is None
    assert body["status"] == "open"
    assert body["released_at_utc"]

    assert client.get("/api/tickets?scope=mine").json()["tickets"] == []
    pool = client.get("/api/tickets?scope=unassigned").json()["tickets"]
    assert [t["id"] for t in pool] == [ticket.id]

    # Первичная реакция остаётся за тем, кто отреагировал первым.
    assert client.app.state.service.tickets.get_by_id(ticket.id).first_claim_by_cm_id == cm_id


def test_the_player_is_not_told_anything(client):
    """Для игрока ничего не изменилось — он просто ждёт ответа. Сообщение
    «ваш вопрос передали другому» только заставило бы его волноваться."""
    _make_cm(client, "anna", "Анна")
    adapter = use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD)

    ticket = seed_ticket(client)
    client.post(f"/api/tickets/{ticket.id}/claim")
    sent_before = len(adapter.sent)

    client.post(f"/api/tickets/{ticket.id}/release")
    assert len(adapter.sent) == sent_before


def test_someone_elses_ticket_cannot_be_taken_away(client):
    """Отказ отдаёт только своё: иначе это способ отобрать чужую работу."""
    _make_cm(client, "anna", "Анна")
    _make_cm(client, "boris", "Борис")
    use_recording_adapter(client)

    login(client, "anna", CM_PASSWORD)
    ticket = seed_ticket(client)
    client.post(f"/api/tickets/{ticket.id}/claim")
    client.post("/api/auth/logout")

    login(client, "boris", CM_PASSWORD)
    assert client.post(f"/api/tickets/{ticket.id}/release").status_code == 409
    assert client.app.state.service.tickets.get_by_id(ticket.id).assigned_cm_id is not None


def test_releasing_twice_reports_the_conflict(client):
    """Повторный отказ — не тихий успех: менеджер должен видеть, что тикет
    уже не за ним, а не думать, что действие сработало."""
    _make_cm(client, "anna", "Анна")
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD)

    ticket = seed_ticket(client)
    client.post(f"/api/tickets/{ticket.id}/claim")
    assert client.post(f"/api/tickets/{ticket.id}/release").status_code == 200
    assert client.post(f"/api/tickets/{ticket.id}/release").status_code == 409


def test_release_does_not_hide_an_abandoned_ticket(client):
    """Главное: «взял и бросил» обязано остаться видно.

    Иначе отказ превращается в способ убрать неудобное обращение из своей
    смены — взял, увидел сложный вопрос, отказался, и в статистике чисто.
    """
    cm_id = _make_cm(client, "anna", "Анна")
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD)

    ticket = seed_ticket(client)
    client.post(f"/api/tickets/{ticket.id}/claim")
    client.post(f"/api/tickets/{ticket.id}/release")

    repo = client.app.state.service.tickets
    rows = repo.sla_rows("2000-01-01T00:00:00+00:00", "2100-01-01T00:00:00+00:00", cm_id)
    assert [r["id"] for r in rows] == [ticket.id]
    assert rows[0]["first_response_at_utc"] is None


def test_a_free_ticket_can_be_taken_by_another_manager(client):
    """Смысл отказа: обращение достаётся тому, кто может им заняться."""
    _make_cm(client, "anna", "Анна")
    boris_id = _make_cm(client, "boris", "Борис")
    use_recording_adapter(client)

    login(client, "anna", CM_PASSWORD)
    ticket = seed_ticket(client)
    client.post(f"/api/tickets/{ticket.id}/claim")
    client.post(f"/api/tickets/{ticket.id}/release")
    client.post("/api/auth/logout")

    login(client, "boris", CM_PASSWORD)
    assert client.post(f"/api/tickets/{ticket.id}/claim").status_code == 200
    after = client.app.state.service.tickets.get_by_id(ticket.id)
    assert after.assigned_cm_id == boris_id
    # Отметка отказа не стирается: пока на обращение не ответили, оно обязано
    # оставаться видно в журнале того, кто его бросил.
    assert after.released_at_utc is not None


def test_release_requires_an_open_shift(client):
    """Наблюдатель без смены не работает с обращениями вовсе.

    Проверяем вторым менеджером: у первого смена уже открыта, а выход из
    панели её не закрывает — смена живёт, пока её не сдали.
    """
    _make_cm(client, "anna", "Анна")
    _make_cm(client, "boris", "Борис")
    use_recording_adapter(client)

    login(client, "anna", CM_PASSWORD)
    ticket = seed_ticket(client)
    client.post(f"/api/tickets/{ticket.id}/claim")
    client.post("/api/auth/logout")

    login(client, "boris", CM_PASSWORD, shift=False)
    assert client.post(f"/api/tickets/{ticket.id}/release").status_code == 403


def test_the_abandoned_record_survives_a_pickup(client):
    """Другой менеджер подхватил обращение — запись «взял и бросил» у первого
    от этого исчезать не должна."""
    anna_id = _make_cm(client, "anna", "Анна")
    _make_cm(client, "boris", "Борис")
    use_recording_adapter(client)

    login(client, "anna", CM_PASSWORD)
    ticket = seed_ticket(client)
    client.post(f"/api/tickets/{ticket.id}/claim")
    client.post(f"/api/tickets/{ticket.id}/release")
    client.post("/api/auth/logout")

    login(client, "boris", CM_PASSWORD)
    client.post(f"/api/tickets/{ticket.id}/claim")

    repo = client.app.state.service.tickets
    window = ("2000-01-01T00:00:00+00:00", "2100-01-01T00:00:00+00:00")
    assert [r["id"] for r in repo.sla_rows(*window, anna_id)] == [ticket.id]
