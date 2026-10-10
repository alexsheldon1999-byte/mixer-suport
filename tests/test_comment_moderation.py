"""Модерация комментариев под постами: только удаление.

Правку чужого текста убрали: в Telegram боту она недоступна и подменялась
публикацией «исправленного» варианта от имени поддержки.
"""
from datetime import datetime, timezone

from app.models import InboundMessage
from app.services.sources import CHANNEL_COMMENT
from tests.conftest import SUPERUSER, SUPERUSER_PASSWORD, login, use_recording_adapter

CM_PASSWORD = "cm-password-123"


def _make_cm(client, username="anna"):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    res = client.post("/api/cms", json={"username": username, "password": CM_PASSWORD, "display_name": "Анна"})
    client.post("/api/auth/logout")
    return res.json()["id"]


def _comment(client, text="что за ерунда", message_id="777"):
    """Комментарий под постом канала — как его кладёт поллер Telegram."""
    client.app.state.comments.create_pending(InboundMessage(
        platform="telegram",
        external_user_id="42",
        external_username="hater",
        display_name="Hater",
        conversation_ref={"chat_id": -100500, "reply_to_message_id": int(message_id),
                          "message_thread_id": 12},
        text=text,
        external_message_id=message_id,
        sent_at=datetime.now(timezone.utc),
        source=CHANNEL_COMMENT,
        tournament="super_mixer",
    ))
    return client.get("/api/comments").json()["messages"][0]


def test_cm_deletes_a_comment_in_telegram_too(client):
    _make_cm(client)
    adapter = use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD)
    comment = _comment(client)

    res = client.delete(f"/api/comments/{comment['id']}")
    assert res.status_code == 200
    assert res.json()["comment"]["deleted_at_utc"]
    # Главное: сообщение убрано у людей, а не только в панели.
    assert adapter.deleted == [({"chat_id": -100500, "reply_to_message_id": 777,
                                 "message_thread_id": 12}, "777")]


def test_deleted_comment_stays_visible_in_the_panel(client):
    """Строку не сносим: иначе разбор жалобы «куда делось» упирается в пустоту."""
    _make_cm(client)
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD)
    comment = _comment(client)

    client.delete(f"/api/comments/{comment['id']}")
    feed = client.get("/api/comments").json()["messages"]
    assert len(feed) == 1
    assert feed[0]["deleted_at_utc"]


def test_deleting_twice_is_not_an_error(client):
    _make_cm(client)
    adapter = use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD)
    comment = _comment(client)

    assert client.delete(f"/api/comments/{comment['id']}").status_code == 200
    assert client.delete(f"/api/comments/{comment['id']}").status_code == 200
    assert len(adapter.deleted) == 1  # второй раз в Telegram не ходим


def test_moderation_requires_an_open_shift(client):
    """Наблюдатель смотрит, но не модерирует."""
    _make_cm(client)
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD, shift=False)
    comment = _comment(client)

    assert client.delete(f"/api/comments/{comment['id']}").status_code == 403


def test_unknown_comment_is_404(client):
    _make_cm(client)
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD)
    assert client.delete("/api/comments/999").status_code == 404


def test_telegram_refusal_surfaces_instead_of_a_silent_success(client):
    """Сообщение уже удалили до нас — панель не должна врать, что убрала его."""
    _make_cm(client)
    adapter = use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD)
    comment = _comment(client)

    def refuse(conversation_ref, external_message_id):
        raise RuntimeError("message to delete not found")

    adapter.delete = refuse
    res = client.delete(f"/api/comments/{comment['id']}")
    assert res.status_code == 502
    assert "не дал удалить" in res.json()["detail"]
    assert client.get("/api/comments").json()["messages"][0]["deleted_at_utc"] is None


def test_deleted_comment_leaves_the_pending_counter(client):
    """Метка «без тикета» не должна висеть над тем, чего в канале уже нет."""
    _make_cm(client)
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD)
    comment = _comment(client)
    assert client.get("/api/comments").json()["pending"] == 1

    client.delete(f"/api/comments/{comment['id']}")
    assert client.get("/api/comments").json()["pending"] == 0


def test_editing_a_comment_is_gone(client):
    """Правку чужого текста убрали намеренно: в Telegram боту она недоступна,
    и подменялась публикацией «исправленного» варианта от имени поддержки."""
    _make_cm(client)
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD)
    comment = _comment(client)

    res = client.patch(f"/api/comments/{comment['id']}", json={"text": "правка"})
    assert res.status_code == 405, "метод изменения комментария больше не существует"
