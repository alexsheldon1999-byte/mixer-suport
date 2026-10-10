"""Рассылки: одно сообщение многим игрокам."""
from app.models import InboundMessage
from tests.conftest import SUPERUSER, SUPERUSER_PASSWORD, login, use_recording_adapter

PASSWORD = "manager-password-1"


def _make_manager(client, username="masha", name="Маша"):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    res = client.post("/api/cms", json={
        "username": username, "password": PASSWORD, "display_name": name, "role": "manager",
    })
    client.post("/api/auth/logout")
    return res.json()["id"]


def _player_writes(client, user_id: str, text: str = "привет"):
    """Игрок пишет в сообщения сообщества — только так у нас появляется адрес
    его темы, а значит и возможность написать ему в ответ."""
    return client.app.state.service.handle_inbound(InboundMessage(
        platform="telegram", external_user_id=user_id, display_name=f"Игрок {user_id}",
        external_username=f"player{user_id}",
        conversation_ref={"chat_id": -100500, "direct_messages_topic_id": int(user_id)},
        text=text, source="channel_direct", tournament="super_mixer",
    ))


def _names(*user_ids: str) -> str:
    """Список ников так, как его вставляет маркетинг: через запятую."""
    return ", ".join(f"@player{user_id}" for user_id in user_ids)


def _approve_everyone(client):
    """Одобрить все заявки — рассылка идёт зарегистрированным."""
    with client.app.state.db.connect() as conn:
        conn.execute("UPDATE registered_users SET status = 'approved'")


def _wait_done(client, broadcast_id: int, timeout: float = 10.0):
    """Дождаться конца рассылки.

    Именно ждём, а не прогоняем вручную: отправка идёт фоновым потоком, и
    второй запуск того же списка гонялся бы с ним наперегонки.
    """
    import time

    deadline = time.time() + timeout
    while time.time() < deadline:
        row = client.app.state.broadcasts.get(broadcast_id)
        if row and row["status"] == "done":
            return row
        time.sleep(0.05)
    raise AssertionError("рассылка не завершилась за отведённое время")


def test_preview_counts_recipients_before_sending(client):
    """Рассылку нельзя отозвать, поэтому число получателей человек видит до того,
    как нажмёт «Отправить»."""
    _make_manager(client)
    adapter = use_recording_adapter(client)
    _player_writes(client, "101")
    _player_writes(client, "102")

    login(client, "masha", PASSWORD)
    # Бот уже подтвердил приём вопросов, поэтому считаем от текущего состояния.
    before = len(adapter.sent)
    res = client.post("/api/broadcasts/preview", json={"text": "привет", "usernames": _names("101", "102")})
    assert res.status_code == 200
    assert res.json()["total"] == 2
    assert len(res.json()["sample"]) == 2
    assert len(adapter.sent) == before, "предпросмотр ничего не отправляет"


def test_broadcast_reaches_everyone_and_counts_itself(client):
    _make_manager(client)
    adapter = use_recording_adapter(client)
    for user_id in ("201", "202", "203"):
        _player_writes(client, user_id)

    login(client, "masha", PASSWORD)
    created = client.post("/api/broadcasts", json={"text": "Турнир в субботу", "usernames": _names("201", "202", "203")})
    assert created.status_code == 201
    assert created.json()["total"] == 3

    _wait_done(client, created.json()["id"])

    body = client.get(f"/api/broadcasts/{created.json()['id']}").json()
    assert body["status"] == "done"
    assert body["sent"] == 3 and body["failed"] == 0
    assert [text for _ref, text in adapter.sent].count("Турнир в субботу") == 3


def test_unknown_names_are_reported_not_hidden(client):
    """Список ников почти всегда содержит тех, кто ни разу не писал в сообщения
    сообщества. Их адрес взять неоткуда, и молчать об этом нельзя."""
    _make_manager(client)
    use_recording_adapter(client)
    _player_writes(client, "301")

    login(client, "masha", PASSWORD)
    preview = client.post("/api/broadcasts/preview", json={
        "text": "тест", "usernames": "@player301, @ghost, @nobody",
    }).json()
    assert preview["total"] == 3
    assert preview["found"] == 1
    assert preview["missing"] == ["ghost", "nobody"]


def test_one_refusal_does_not_stop_the_rest(client):
    """Игрок мог заблокировать бота — это не повод не писать остальным."""
    _make_manager(client)
    adapter = use_recording_adapter(client)
    for user_id in ("401", "402", "403"):
        _player_writes(client, user_id)

    original = adapter.send

    def refuse_second(conversation_ref, text, attachments=None):
        # Адрес в сообщениях сообщества — это канал плюс тема внутри него.
        if conversation_ref.get("direct_messages_topic_id") == 402:
            raise RuntimeError("bot was blocked by the user")
        return original(conversation_ref, text)

    adapter.send = refuse_second

    login(client, "masha", PASSWORD)
    created = client.post("/api/broadcasts", json={"text": "новость", "usernames": _names("401", "402", "403")}).json()
    _wait_done(client, created["id"])

    body = client.get(f"/api/broadcasts/{created['id']}").json()
    assert body["sent"] == 2 and body["failed"] == 1
    assert len(body["failures"]) == 1
    assert "blocked" in body["failures"][0]["error"]


def test_the_recipient_list_is_frozen_at_start(client):
    """Пока сообщения уходят, кто-то успевает написать впервые. Без снимка
    отчёт «отправлено N из M» ничего бы не значил."""
    _make_manager(client)
    use_recording_adapter(client)
    _player_writes(client, "501")

    login(client, "masha", PASSWORD)
    created = client.post("/api/broadcasts", json={"text": "раз", "usernames": _names("501")}).json()
    assert created["total"] == 1

    _player_writes(client, "502")  # новый человек уже после запуска
    _wait_done(client, created["id"])

    body = client.get(f"/api/broadcasts/{created['id']}").json()
    assert body["total"] == 1 and body["sent"] == 1


def test_a_list_of_strangers_is_refused(client):
    _make_manager(client)
    use_recording_adapter(client)
    login(client, "masha", PASSWORD)

    res = client.post("/api/broadcasts", json={"text": "кому-нибудь", "usernames": "@никого_нет"})
    assert res.status_code == 409
    assert "не писали в сообщения сообщества" in res.json()["detail"]


def test_support_cannot_broadcast(client):
    """Рассылка — работа маркетинга, а не поддержки."""
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    client.post("/api/cms", json={
        "username": "anna", "password": "cm-password-1", "display_name": "Анна",
    })
    login(client, "anna", "cm-password-1", shift=False)

    assert client.get("/api/broadcasts").status_code == 403
    assert client.post("/api/broadcasts", json={"text": "нет", "usernames": "@x"}).status_code == 403


def test_history_shows_what_was_sent(client):
    _make_manager(client)
    use_recording_adapter(client)
    _player_writes(client, "601")

    login(client, "masha", PASSWORD)
    created = client.post("/api/broadcasts", json={"text": "первая", "usernames": _names("601")}).json()
    _wait_done(client, created["id"])

    history = client.get("/api/broadcasts").json()["broadcasts"]
    assert [b["text"] for b in history] == ["первая"]
    assert history[0]["author_name"] == "Маша"
    assert history[0]["audience_label"] == "По списку ников"


# ------------------------------------------------ рассылка приглашений
def _make_invites(client, count: int):
    login(client, "masha", PASSWORD)
    client.post("/api/invites/bulk", json={"count": count})


def test_every_recipient_gets_their_own_coupon(client):
    """Код одноразовый, поэтому один на всех не годится: каждому свой."""
    _make_manager(client)
    adapter = use_recording_adapter(client)
    for user_id in ("701", "702", "703"):
        _player_writes(client, user_id)
    _make_invites(client, 5)

    created = client.post("/api/broadcasts", json={
        "text": "Ждём тебя на турнире", "usernames": _names("701", "702", "703"), "kind": "invite",
    }).json()
    _wait_done(client, created["id"])

    body = client.get(f"/api/broadcasts/{created['id']}").json()
    assert body["sent"] == 3 and body["failed"] == 0

    codes = {r["invite_code"] for r in client.app.state.broadcasts.recipients(created["id"])}
    assert len(codes) == 3, "коды обязаны быть разными"
    assert all(codes), "у каждого получателя записан свой код"

    # Ушли именно картинки с подписью, а не текст.
    assert len(adapter.media) == 3
    assert adapter.media[0][-1] == "Ждём тебя на турнире"


def test_codes_are_created_when_they_run_out(client):
    """Рассылка, споткнувшаяся из-за кончившихся кодов, оставила бы половину
    людей без приглашения — и повторить её было бы нельзя."""
    _make_manager(client)
    use_recording_adapter(client)
    for user_id in ("801", "802", "803"):
        _player_writes(client, user_id)
    _make_invites(client, 1)  # свободный код всего один

    created = client.post("/api/broadcasts", json={
        "text": "приглашение", "usernames": _names("801", "802", "803"), "kind": "invite",
    }).json()
    _wait_done(client, created["id"])

    body = client.get(f"/api/broadcasts/{created['id']}").json()
    assert body["sent"] == 3, "недостающие коды заводятся на ходу"

    summary = client.get("/api/invites/summary").json()
    assert summary["total"] == 3
    assert summary["handed_out"] == 3, "все разосланные коды помечены выданными"
    assert summary["free"] == 0


def test_preview_warns_how_many_codes_will_be_spent(client):
    """Человек должен понимать, что рассылка тратит коды."""
    _make_manager(client)
    use_recording_adapter(client)
    for user_id in ("901", "902", "903", "904"):
        _player_writes(client, user_id)
    _make_invites(client, 1)

    preview = client.post("/api/broadcasts/preview", json={
        "text": "тест", "usernames": _names("901", "902", "903", "904"), "kind": "invite",
    }).json()
    assert preview["total"] == 4
    assert preview["free_codes"] == 1
    assert preview["codes_to_create"] == 3


def test_the_invited_player_can_register_by_the_code(client):
    """Сквозная проверка: код из купона действительно работает."""
    _make_manager(client)
    use_recording_adapter(client)
    _player_writes(client, "1001")
    _make_invites(client, 2)

    created = client.post("/api/broadcasts", json={
        "text": "залетай", "usernames": _names("1001"), "kind": "invite",
    }).json()
    _wait_done(client, created["id"])

    code = client.app.state.broadcasts.recipients(created["id"])[0]["invite_code"]
    assert _player_writes(client, "1001", code) is None, "код должен зарегистрировать, а не завести тикет"

    invite = [i for i in client.get("/api/invites").json()["invites"] if i["code"] == code][0]
    assert invite["redeemed_at_utc"], "код погас после применения"
