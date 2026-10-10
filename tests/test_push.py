"""Web Push: подписка устройства и рассылка на события."""
from app.models import InboundMessage
from app.services.push import PushMessage, PushSender
from tests.conftest import (
    SUPERUSER, SUPERUSER_PASSWORD, approve_player, login, use_recording_adapter,
)

SUB = {
    "endpoint": "https://web.push.apple.com/abc123",
    "keys": {"p256dh": "BPk3key", "auth": "authsecret"},
}


def test_device_subscribes_and_unsubscribes(client):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    client.post("/api/cms", json={"username": "cm30", "password": "cm-password-1", "display_name": "CM"})
    login(client, "cm30", "cm-password-1")

    assert client.post("/api/push/subscribe", json=SUB).status_code == 200
    repo = client.app.state.push_subscriptions
    cm_id = client.get("/api/auth/me").json()["user_id"]
    assert [s["endpoint"] for s in repo.for_user(cm_id)] == [SUB["endpoint"]]

    client.post("/api/push/unsubscribe", json={"endpoint": SUB["endpoint"]})
    assert repo.for_user(cm_id) == []


def test_same_device_reused_by_another_manager(client):
    """За одним компьютером могут работать разные менеджеры. Подписка браузера
    одна и та же, поэтому она должна переходить к тому, кто вошёл сейчас, —
    иначе уведомления продолжат уходить сменщику."""
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    for name in ("cm31", "cm32"):
        client.post("/api/cms", json={"username": name, "password": "cm-password-1", "display_name": name})

    login(client, "cm31", "cm-password-1")
    first = client.get("/api/auth/me").json()["user_id"]
    client.post("/api/push/subscribe", json=SUB)

    login(client, "cm32", "cm-password-1")
    second = client.get("/api/auth/me").json()["user_id"]
    client.post("/api/push/subscribe", json=SUB)

    repo = client.app.state.push_subscriptions
    assert repo.for_user(first) == []
    assert len(repo.for_user(second)) == 1


def test_public_key_tells_the_panel_whether_push_is_configured(client):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    body = client.get("/api/push/key").json()
    # В тестах ключей нет — панель обязана узнать об этом, а не молча не работать.
    assert body == {"key": "", "enabled": False}


class _Collecting(PushSender):
    """Тот же отправитель, но без выхода в сеть: проверяем, кому и что уходит."""

    def __init__(self):
        self.sent: list[PushMessage] = []

    def send(self, message: PushMessage) -> None:  # type: ignore[override]
        self.sent.append(message)


def test_new_ticket_wakes_the_shift_and_reply_only_its_owner(client):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    client.post("/api/cms", json={"username": "cm33", "password": "cm-password-1", "display_name": "CM"})
    service = client.app.state.service
    use_recording_adapter(client)
    pusher = _Collecting()
    service.push = pusher

    approve_player(client, "800")  # обращение заводится только от зарегистрированного
    inbound = InboundMessage(
        platform="telegram", external_user_id="800", display_name="Игрок",
        conversation_ref={"chat_id": 800}, text="первый вопрос",
    )
    # Смену никто не открыл — будить некого. Обращение при этом заводится и
    # видно в пуле, теряться ему не с чего.
    service.handle_inbound(inbound)
    assert pusher.sent == [], "людям вне смены уведомление не уходит"
    assert service.tickets.list_tickets(scope="unassigned"), "тикет всё равно в пуле"

    login(client, "cm33", "cm-password-1")  # вход менеджера открывает смену
    cm_id = client.get("/api/auth/me").json()["user_id"]

    # Тикет свободен — персонально он ничей, но ход всё равно за сменой.
    # Раньше здесь стояла тишина, и дописанное игроком не будило никого: тикет
    # получал ровно один сигнал за всю жизнь — в момент создания.
    service.handle_inbound(inbound)
    assert [m.title for m in pusher.sent] == ["Сообщение в тикете без владельца"]
    assert pusher.sent[-1].cm_ids == [cm_id], "ничейное обращение — забота смены"

    ticket_id = client.get("/api/tickets?scope=unassigned").json()["tickets"][0]["id"]
    client.post(f"/api/tickets/{ticket_id}/claim")

    service.handle_inbound(inbound)
    last = pusher.sent[-1]
    assert last.title == "Новое сообщение"
    assert last.cm_ids == [cm_id], "сообщение в чужом тикете будить остальных не должно"


def test_only_managers_on_shift_are_woken(client):
    """Уведомление уходит тем, кто открыл смену, а не всем учётным записям.

    Раньше будили всех активных менеджеров: сигнал прилетал ночью, в выходной и
    в отпуске. Помочь такой человек всё равно не может, а привычка не смотреть
    на уведомления вырабатывается быстро.
    """
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    for name in ("cm40", "cm41"):
        client.post("/api/cms", json={"username": name, "password": "cm-password-1", "display_name": name})

    # Первый заступил на смену, второй просто вошёл в панель.
    login(client, "cm40", "cm-password-1")
    on_shift = client.get("/api/auth/me").json()["user_id"]
    login(client, "cm41", "cm-password-1", shift=False)
    off_shift = client.get("/api/auth/me").json()["user_id"]

    service = client.app.state.service
    use_recording_adapter(client)
    pusher = _Collecting()
    service.push = pusher

    approve_player(client, "810")
    service.handle_inbound(InboundMessage(
        platform="telegram", external_user_id="810", display_name="Игрок",
        conversation_ref={"chat_id": 810}, text="вопрос",
    ))

    assert [m.title for m in pusher.sent] == ["Новый тикет"]
    assert pusher.sent[0].cm_ids == [on_shift]
    assert off_shift not in pusher.sent[0].cm_ids, "вне смены будить незачем"


def test_the_discord_worker_sends_notifications_too(monkeypatch, tmp_path):
    """Обращения из Discord приходят в отдельный процесс — свою рассылку он
    обязан иметь.

    Пока её не было, тикет из Discord появлялся в панели молча: менеджер узнавал
    о нём, только заглянув в очередь. Из Telegram уведомления при этом шли, и со
    стороны это выглядело как «уведомления пропадают через раз».
    """
    from app.core.config import get_settings

    for key, value in (
        ("DISCORD_BOT_TOKEN", "test-token"),
        ("DISCORD_TICKET_CHANNEL_ID", "123"),
        ("SQLITE_PATH", str(tmp_path / "worker.db")),
        ("MEDIA_DIR", str(tmp_path / "media")),
    ):
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()
    try:
        from app.workers.discord_gateway import _build_service

        service, _settings, _media = _build_service()
        assert service.push is not None, "шлюз обязан рассылать уведомления"
        assert service.users is not None, "без списка менеджеров будить некого"
    finally:
        get_settings.cache_clear()


def test_notification_survives_a_sleeping_device(monkeypatch):
    """Умолчание библиотеки — `ttl=0`, то есть «доставить сейчас или выбросить».

    Телефон с погашенным экраном в энергосбережении терял уведомление навсегда,
    а в лог нам писался успех: push-служба честно приняла и честно выбросила.
    """
    import pywebpush

    calls: list[dict] = []
    monkeypatch.setattr(pywebpush, "webpush", lambda **kwargs: calls.append(kwargs))

    class _Subs:
        def for_users(self, cm_ids):
            return [{"endpoint": "https://push.example/1", "p256dh": "key", "auth": "secret", "cm_id": 1}]

        def mark_ok(self, endpoint):
            pass

    sender = PushSender(_Subs(), "public", "private", "mailto:support@example.com")
    sender._deliver(PushMessage(cm_ids=[1], title="Новый тикет", body="D2508-20", tag="new-ticket-1"))

    assert len(calls) == 1
    assert calls[0]["ttl"] > 0, "иначе спящее устройство теряет уведомление навсегда"
    # Android в doze придерживает обычные сообщения до пробуждения, а норматив
    # реакции измеряется минутами.
    assert calls[0]["headers"]["Urgency"] == "high"
