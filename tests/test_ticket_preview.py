"""Строка списка показывает, чем разговор кончается сейчас.

Раньше там стояло первое сообщение, и переписка недельной давности выглядела
как новое «добрый день», на которое никто не ответил: менеджеры звали такие
строки фантомными обращениями.
"""
from tests.conftest import (
    SUPERUSER, SUPERUSER_PASSWORD, login, seed_ticket, use_recording_adapter,
)

CM_PASSWORD = "cm-password-123"


def _make_cm(client, username="anna"):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    client.post("/api/cms", json={
        "username": username, "password": CM_PASSWORD, "display_name": "Анна",
    })
    client.post("/api/auth/logout")


def _row(client, ticket_id, scope="all"):
    rows = client.get(f"/api/tickets?scope={scope}").json()["tickets"]
    return next(r for r in rows if r["id"] == ticket_id)


def test_the_row_shows_the_last_reply_not_the_first_question(client):
    _make_cm(client)
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD)

    ticket = seed_ticket(client, text="добрый день")
    assert _row(client, ticket.id)["last_text"] == "добрый день", "пока это и первое, и последнее"

    client.post(f"/api/tickets/{ticket.id}/claim")
    client.post(f"/api/tickets/{ticket.id}/reply", json={"text": "Выплату отправили"})

    row = _row(client, ticket.id)
    assert row["last_text"] == "Выплату отправили"
    assert row["last_direction"] == "out", "по этому панель подписывает реплику «Вы»"
    assert row["first_text"] == "добрый день", "первое сообщение никуда не делось"


def test_a_new_question_takes_the_row_back(client):
    """Игрок написал после ответа — в строке снова его слова."""
    _make_cm(client)
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD)

    ticket = seed_ticket(client, text="добрый день")
    client.post(f"/api/tickets/{ticket.id}/claim")
    client.post(f"/api/tickets/{ticket.id}/reply", json={"text": "Выплату отправили"})
    seed_ticket(client, text="не закрывайте тикет", msg_id="2")  # тот же игрок пишет снова

    row = _row(client, ticket.id)
    assert row["last_text"] == "не закрывайте тикет"
    assert row["last_direction"] == "in"


def test_a_deleted_reply_does_not_stay_in_the_row(client):
    """Показывать в списке то, чего в переписке уже нет, — обещание сообщения,
    которого менеджер там не найдёт."""
    _make_cm(client)
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD)

    ticket = seed_ticket(client, text="добрый день")
    client.post(f"/api/tickets/{ticket.id}/claim")
    client.post(f"/api/tickets/{ticket.id}/reply", json={"text": "секунду"})
    messages = client.get(f"/api/tickets/{ticket.id}").json()["messages"]
    client.delete(f"/api/tickets/{ticket.id}/messages/{messages[-1]['id']}")

    assert _row(client, ticket.id)["last_text"] == "добрый день"


def test_an_attachment_is_named_not_left_blank(client):
    """Сообщение без текста не должно превращать строку в пустую."""
    _make_cm(client)
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD)

    ticket = seed_ticket(client, text="вот скрин")
    client.app.state.service.tickets.add_message(
        ticket.id, direction="in", author_type="user", text=None,
        attachments=[{"type": "photo"}],
    )
    assert _row(client, ticket.id)["last_text"] == "вложение"
