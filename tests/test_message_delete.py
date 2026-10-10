"""Менеджер удаляет свой ответ: сообщение уходит и из чата пользователя."""
from app.models import InboundMessage
from tests.conftest import (
    SUPERUSER, SUPERUSER_PASSWORD, approve_player, login, use_recording_adapter,
)


def _ticket_with_reply(client, cm="cm20"):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    client.post("/api/cms", json={"username": cm, "password": "cm-password-1", "display_name": "CM"})
    service = client.app.state.service
    adapter = use_recording_adapter(client)
    approve_player(client, "700")  # обращение заводится только от зарегистрированного
    service.handle_inbound(InboundMessage(
        platform="telegram", external_user_id="700", display_name="Игрок",
        conversation_ref={"chat_id": 700}, text="вопрос",
    ))
    login(client, cm, "cm-password-1")
    ticket_id = client.get("/api/tickets?scope=unassigned").json()["tickets"][0]["id"]
    client.post(f"/api/tickets/{ticket_id}/reply", json={"text": "ошибочный ответ"})
    messages = client.get(f"/api/tickets/{ticket_id}").json()["messages"]
    mine = [m for m in messages if m["author_type"] == "cm"][-1]
    return ticket_id, mine["id"], service, adapter


def test_cm_deletes_own_reply(client):
    ticket_id, message_id, service, adapter = _ticket_with_reply(client)

    res = client.delete(f"/api/tickets/{ticket_id}/messages/{message_id}")
    assert res.status_code == 200
    assert adapter.deleted, "сообщение не было удалено у пользователя"

    deleted = [m for m in res.json()["messages"] if m["id"] == message_id][0]
    assert deleted["deleted_at_utc"] is not None
    # Текст остаётся в базе: переписка нужна для разбора спорных ситуаций.
    assert service.tickets.get_message(message_id).text


def test_platform_refusal_leaves_the_message_intact(client):
    """Если у пользователя сообщение удалить не вышло — в панели оно тоже
    обязано остаться, иначе менеджер решит, что убрал, а человек его видит."""
    ticket_id, message_id, service, adapter = _ticket_with_reply(client, cm="cm21")

    def refuse(ref, mid):
        raise RuntimeError("message can't be deleted")

    adapter.delete = refuse

    res = client.delete(f"/api/tickets/{ticket_id}/messages/{message_id}")
    assert res.status_code == 400
    assert "48" in res.json()["detail"]
    assert service.tickets.get_message(message_id).deleted_at_utc is None


def test_cannot_delete_someone_elses_reply(client):
    ticket_id, message_id, service, _ = _ticket_with_reply(client, cm="cm22")
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    client.post("/api/cms", json={"username": "cm23", "password": "cm-password-1", "display_name": "Другой"})
    login(client, "cm23", "cm-password-1")

    res = client.delete(f"/api/tickets/{ticket_id}/messages/{message_id}")
    assert res.status_code == 400
    assert service.tickets.get_message(message_id).deleted_at_utc is None


def test_incoming_message_cannot_be_deleted(client):
    """Сообщение игрока — не наше, чтобы его стирать."""
    ticket_id, _mine, service, _ = _ticket_with_reply(client, cm="cm24")
    incoming = [m for m in client.get(f"/api/tickets/{ticket_id}").json()["messages"]
                if m["direction"] == "in"][0]
    assert client.delete(f"/api/tickets/{ticket_id}/messages/{incoming['id']}").status_code == 400
