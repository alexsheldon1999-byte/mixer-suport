"""Кому засчитывается время: обращение, перешедшее на следующую смену.

Фиксируем только первичную реакцию (первое взятие в работу) и первый ответ
того менеджера, кто сделал это первым. После переноса на следующую смену время
не фиксируется никому: отсчёт идёт от сообщения игрока, которому уже не один
час, и подхвативший человек получил бы чужую просрочку.
"""
from datetime import datetime, timezone

from tests.conftest import SUPERUSER, SUPERUSER_PASSWORD, login, seed_ticket, use_recording_adapter


def _make_cm(client, username, name):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    cm = client.post(
        "/api/cms", json={"username": username, "password": "cm-password-1", "display_name": name}
    ).json()
    client.post("/api/auth/logout")
    return cm


def _hand_over(client):
    """Смена кончилась: обращения возвращаются в общий пул с отметкой переноса."""
    client.app.state.service.tickets.hand_over_shift(datetime.now(timezone.utc).isoformat())


def _rows(client, cm_id):
    repo = client.app.state.service.tickets
    since, until = "2000-01-01T00:00:00+00:00", "2100-01-01T00:00:00+00:00"
    return repo.reaction_rows(since, until, cm_id=cm_id), repo.sla_rows(since, until, cm_id)


def test_first_claim_belongs_to_the_cm_who_reacted_first(client):
    first = _make_cm(client, "cm_first", "Первый")
    second = _make_cm(client, "cm_second", "Второй")

    login(client, "cm_first", "cm-password-1")
    ticket = seed_ticket(client)
    client.post(f"/api/tickets/{ticket.id}/claim")
    client.post("/api/auth/logout")

    repo = client.app.state.service.tickets
    claimed_at = repo.get_by_id(ticket.id).first_claim_at_utc
    assert repo.get_by_id(ticket.id).first_claim_by_cm_id == first["id"]

    _hand_over(client)
    login(client, "cm_second", "cm-password-1")
    client.post(f"/api/tickets/{ticket.id}/claim")

    after = repo.get_by_id(ticket.id)
    assert after.assigned_cm_id == second["id"], "работать с обращением продолжает второй"
    assert after.first_claim_by_cm_id == first["id"], "но первичная реакция — заслуга первого"
    assert after.first_claim_at_utc == claimed_at
    assert after.carried_over_at_utc is not None, "отметка переноса больше не стирается"


def test_carried_over_ticket_records_nothing_for_the_next_cm(client):
    """Главный случай: первый взял и не ответил, обращение ушло в пул, второй
    подхватил и ответил. Второму не должно достаться ни времени реакции, ни
    строки в журнале SLA — иначе он получает часы чужого ожидания."""
    _make_cm(client, "cm_a", "Первый")
    second = _make_cm(client, "cm_b", "Второй")

    login(client, "cm_a", "cm-password-1")
    ticket = seed_ticket(client)
    client.post(f"/api/tickets/{ticket.id}/claim")
    client.post("/api/auth/logout")

    _hand_over(client)

    login(client, "cm_b", "cm-password-1")
    use_recording_adapter(client)
    client.post(f"/api/tickets/{ticket.id}/claim")
    assert client.post(f"/api/tickets/{ticket.id}/reply", json={"text": "разбираюсь"}).status_code == 200

    repo = client.app.state.service.tickets
    after = repo.get_by_id(ticket.id)
    assert after.first_response_at_utc is None, "время первого ответа у перенесённого не пишется"
    assert after.first_claim_by_cm_id != second["id"]

    reaction, sla = _rows(client, second["id"])
    assert reaction == [], "в статистике времени перенесённого быть не должно"
    assert sla == [], "и в журнале SLA тоже"


def test_normal_ticket_still_counts_as_before(client):
    """Обращение без переноса считается ровно как раньше — иначе исправление
    заодно выключило бы всю статистику."""
    cm = _make_cm(client, "cm_solo", "Один")

    login(client, "cm_solo", "cm-password-1")
    ticket = seed_ticket(client)
    use_recording_adapter(client)
    client.post(f"/api/tickets/{ticket.id}/claim")
    client.post(f"/api/tickets/{ticket.id}/reply", json={"text": "привет"})

    after = client.app.state.service.tickets.get_by_id(ticket.id)
    assert after.first_response_by_cm_id == cm["id"]
    assert after.first_claim_by_cm_id == cm["id"]

    reaction, sla = _rows(client, cm["id"])
    assert [r["cm_id"] for r in reaction] == [cm["id"]]
    assert [r["id"] for r in sla] == [ticket.id]


def test_claimed_but_abandoned_ticket_is_still_visible_before_the_handover(client):
    """«Взял и бросил» на своей смене из журнала не исчезает: без ответа строка
    остаётся видимой, и это сознательно не то же самое, что перенос."""
    cm = _make_cm(client, "cm_lazy", "Забывчивый")

    login(client, "cm_lazy", "cm-password-1")
    ticket = seed_ticket(client)
    client.post(f"/api/tickets/{ticket.id}/claim")

    _reaction, sla = _rows(client, cm["id"])
    assert [r["id"] for r in sla] == [ticket.id]
    assert sla[0]["first_response_at_utc"] is None
