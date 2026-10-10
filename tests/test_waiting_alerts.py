"""Напоминания о затянувшемся ожидании по обращению."""
from datetime import datetime, timedelta, timezone

from app.services.waiting import AWAITING_CM_AFTER, AWAITING_USER_AFTER, WaitingWatcher, waiting_state
from tests.conftest import SUPERUSER, SUPERUSER_PASSWORD, login, seed_ticket, use_recording_adapter

CM_PASSWORD = "cm-password-123"
NOW = datetime(2026, 8, 18, 12, 0, tzinfo=timezone.utc)


def _at(minutes_ago: float) -> str:
    return (NOW - timedelta(minutes=minutes_ago)).isoformat()


class FakePush:
    def __init__(self):
        self.sent = []

    def send(self, message):
        self.sent.append(message)


def _make_cm(client, username="anna"):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    res = client.post("/api/cms", json={"username": username, "password": CM_PASSWORD, "display_name": "Анна"})
    client.post("/api/auth/logout")
    return res.json()["id"]


def _ticket_with(client, *, user_minutes_ago=None, cm_minutes_ago=None):
    """Обращение с последними сообщениями в нужный момент времени."""
    ticket = seed_ticket(client)
    client.post(f"/api/tickets/{ticket.id}/claim")
    if cm_minutes_ago is not None:
        client.post(f"/api/tickets/{ticket.id}/reply", json={"text": "отвечаю"})

    with client.app.state.db.connect() as conn:
        if user_minutes_ago is not None:
            conn.execute(
                "UPDATE ticket_messages SET created_at_utc = ? WHERE ticket_id = ? AND direction = 'in'",
                (_at(user_minutes_ago), ticket.id),
            )
        if cm_minutes_ago is not None:
            conn.execute(
                "UPDATE ticket_messages SET created_at_utc = ? WHERE ticket_id = ? AND direction = 'out'",
                (_at(cm_minutes_ago), ticket.id),
            )
    return ticket


def _watch(client, push=None):
    watcher = WaitingWatcher(client.app.state.service.tickets, push)
    return watcher.run(NOW)


# --- чистая функция состояния -------------------------------------------

def test_last_word_decides_whose_turn_it_is():
    row = {"last_in": _at(120), "last_out": _at(90)}
    assert waiting_state(row, NOW)[0] == "user"     # последним говорил менеджер
    row = {"last_in": _at(90), "last_out": _at(120)}
    assert waiting_state(row, NOW)[0] == "cm"       # последним говорил игрок


def test_waiting_inside_the_deadline_is_not_marked():
    """До порога ожидание нормальное — значка быть не должно."""
    assert waiting_state({"last_in": None, "last_out": _at(59)}, NOW) == (None, None)
    assert waiting_state({"last_in": _at(14), "last_out": None}, NOW) == (None, None)


def test_thresholds_fire_exactly_at_the_deadline():
    hour = AWAITING_USER_AFTER.total_seconds() / 60
    quarter = AWAITING_CM_AFTER.total_seconds() / 60
    assert waiting_state({"last_in": None, "last_out": _at(hour)}, NOW)[0] == "user"
    assert waiting_state({"last_in": _at(quarter), "last_out": None}, NOW)[0] == "cm"


def test_ticket_without_messages_waits_for_nobody():
    assert waiting_state({"last_in": None, "last_out": None}, NOW) == (None, None)


# --- фоновая проверка ----------------------------------------------------

def test_alert_when_the_player_goes_quiet_for_an_hour(client):
    _make_cm(client)
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD)
    ticket = _ticket_with(client, user_minutes_ago=90, cm_minutes_ago=61)

    push = FakePush()
    assert _watch(client, push) == 1
    assert len(push.sent) == 1
    assert "ожидаем ответа в течение часа" in push.sent[0].body
    assert push.sent[0].url == f"/tickets?ticket={ticket.id}"

    body = client.get(f"/api/tickets/{ticket.id}").json()["ticket"]
    assert body["waiting_for"] == "user"


def test_alert_when_the_manager_goes_quiet_for_fifteen_minutes(client):
    _make_cm(client)
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD)
    ticket = _ticket_with(client, user_minutes_ago=16, cm_minutes_ago=40)

    push = FakePush()
    assert _watch(client, push) == 1
    assert "ожидает вашего ответа" in push.sent[0].body

    body = client.get(f"/api/tickets/{ticket.id}").json()["ticket"]
    assert body["waiting_for"] == "cm"


def test_alert_fires_once_per_wait(client):
    """Напоминание про переход границы, а не про то, что ожидание длится."""
    _make_cm(client)
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD)
    _ticket_with(client, user_minutes_ago=90, cm_minutes_ago=61)

    push = FakePush()
    assert _watch(client, push) == 1
    assert _watch(client, push) == 0
    assert _watch(client, push) == 0
    assert len(push.sent) == 1


def test_new_message_starts_a_new_wait(client):
    """Ответил игрок, менеджер снова замолчал — это новое ожидание."""
    _make_cm(client)
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD)
    ticket = _ticket_with(client, user_minutes_ago=90, cm_minutes_ago=61)

    push = FakePush()
    _watch(client, push)

    # Игрок ответил 20 минут назад — ход снова за менеджером.
    with client.app.state.db.connect() as conn:
        conn.execute(
            "INSERT INTO ticket_messages (ticket_id, direction, author_type, text, created_at_utc)"
            " VALUES (?, 'in', 'user', 'ну что там?', ?)",
            (ticket.id, _at(20)),
        )
    assert _watch(client, push) == 1
    assert len(push.sent) == 2
    assert "ожидает вашего ответа" in push.sent[1].body


def test_answering_clears_the_mark(client):
    _make_cm(client)
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD)
    ticket = _ticket_with(client, user_minutes_ago=30, cm_minutes_ago=None)

    _watch(client, FakePush())
    assert client.get(f"/api/tickets/{ticket.id}").json()["ticket"]["waiting_for"] == "cm"

    # Менеджер ответил минуту назад — ожидание сброшено, значок снят.
    # Время проставляем явно: иначе результат зависел бы от того, в котором
    # часу запущен набор.
    client.post(f"/api/tickets/{ticket.id}/reply", json={"text": "отвечаю"})
    with client.app.state.db.connect() as conn:
        conn.execute(
            "UPDATE ticket_messages SET created_at_utc = ? WHERE ticket_id = ? AND direction = 'out'",
            (_at(1), ticket.id),
        )
    _watch(client, FakePush())
    assert client.get(f"/api/tickets/{ticket.id}").json()["ticket"]["waiting_for"] is None


def test_system_message_is_not_an_answer(client):
    """Автоматическое «принято в работу» игроку не отвечает."""
    _make_cm(client)
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD)
    ticket = _ticket_with(client, user_minutes_ago=30)
    with client.app.state.db.connect() as conn:
        conn.execute(
            "INSERT INTO ticket_messages (ticket_id, direction, author_type, text, created_at_utc)"
            " VALUES (?, 'out', 'system', 'принято в работу', ?)",
            (ticket.id, _at(25)),
        )

    push = FakePush()
    _watch(client, push)
    assert client.get(f"/api/tickets/{ticket.id}").json()["ticket"]["waiting_for"] == "cm"


def test_deleted_answer_does_not_count(client):
    """Стёртый ответ игрок не видел — ход всё ещё за менеджером."""
    _make_cm(client)
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD)
    ticket = _ticket_with(client, user_minutes_ago=30, cm_minutes_ago=25)
    with client.app.state.db.connect() as conn:
        conn.execute(
            "UPDATE ticket_messages SET deleted_at_utc = ? WHERE ticket_id = ? AND direction = 'out'",
            (_at(20), ticket.id),
        )

    _watch(client, FakePush())
    assert client.get(f"/api/tickets/{ticket.id}").json()["ticket"]["waiting_for"] == "cm"


def test_closed_ticket_is_left_alone(client):
    """Закрытое обращение не ждёт никого.

    Ничейное, наоборот, ждёт смену — раньше оно тоже проверялось здесь и
    считалось «не нашей заботой»; чем это кончилось, написано в
    `test_unclaimed_ticket_reminds_the_whole_shift`.
    """
    _make_cm(client)
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD)
    taken = _ticket_with(client, user_minutes_ago=90, cm_minutes_ago=61)
    client.post(f"/api/tickets/{taken.id}/close")

    push = FakePush()
    assert _watch(client, push) == 0
    assert push.sent == []


def test_alert_survives_a_restart_without_repeating(client):
    """Метка живёт в базе, а не в памяти процесса."""
    _make_cm(client)
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD)
    _ticket_with(client, user_minutes_ago=90, cm_minutes_ago=61)

    assert _watch(client, FakePush()) == 1
    fresh = WaitingWatcher(client.app.state.service.tickets, FakePush())
    assert fresh.run(NOW) == 0


def test_thresholds_come_from_settings(client):
    """На демонстрации сроки сжимают до минут — код при этом не трогают."""
    _make_cm(client)
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD)
    ticket = _ticket_with(client, user_minutes_ago=5, cm_minutes_ago=None)

    # По умолчанию пять минут молчания — ещё норма.
    assert WaitingWatcher(client.app.state.service.tickets).run(NOW) == 0

    push = FakePush()
    quick = WaitingWatcher(
        client.app.state.service.tickets, push, awaiting_user_minutes=4, awaiting_cm_minutes=3
    )
    assert quick.run(NOW) == 1
    assert client.get(f"/api/tickets/{ticket.id}").json()["ticket"]["waiting_for"] == "cm"


def test_notification_names_the_actual_deadline(client):
    """Фраза «в течение часа» при пороге в четыре минуты была бы враньём."""
    _make_cm(client)
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD)
    _ticket_with(client, user_minutes_ago=30, cm_minutes_ago=5)

    push = FakePush()
    WaitingWatcher(client.app.state.service.tickets, push, awaiting_user_minutes=4).run(NOW)
    assert "в течение 4 мин" in push.sent[0].body

    push = FakePush()
    _ticket_with(client, user_minutes_ago=200, cm_minutes_ago=70)
    WaitingWatcher(client.app.state.service.tickets, push).run(NOW)
    assert "в течение часа" in push.sent[0].body


# --- значок в панели -----------------------------------------------------

def test_read_but_unanswered_ticket_still_lights_the_badge(client):
    """Значок гаснет, когда менеджер сходил, а не когда он просто посмотрел.

    Раньше просмотр диалога обнулял непрочитанное, и обращение с горящими
    часиками «Ждёт ответа» пропадало из значков насовсем: «новым» оно уже не
    считалось, непрочитанного в нём не осталось.
    """
    _make_cm(client)
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD)
    ticket = _ticket_with(client, user_minutes_ago=16, cm_minutes_ago=40)
    _watch(client)

    # Открытие диалога = прочитано.
    assert client.get(f"/api/tickets/{ticket.id}").json()["ticket"]["waiting_for"] == "cm"

    row = client.get("/api/tickets/counters").json()["tournaments"]["super_mixer"]
    assert row["new"] == 0       # взят в работу
    assert row["unread"] == 0    # всё просмотрено
    assert row["awaiting"] == 1  # но ход за менеджером
    assert row["actions"] == 1


def test_unanswered_ticket_is_counted_once(client):
    """Непрочитанное и ожидание — про одно и то же обращение: значок считает
    дела, а не причины."""
    _make_cm(client)
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD)
    _ticket_with(client, user_minutes_ago=16, cm_minutes_ago=40)
    _watch(client)  # диалог намеренно не открываем — сообщение непрочитано

    row = client.get("/api/tickets/counters").json()["tournaments"]["super_mixer"]
    assert (row["unread"], row["awaiting"]) == (1, 0)
    assert row["actions"] == 1


def test_unclaimed_ticket_reminds_the_whole_shift(client):
    """Ничейное обращение — самое опасное, а раньше сторож его не видел вовсе.

    Фильтр `assigned_cm_id IS NOT NULL` означал, что у тикета, которого никто не
    взял, не появлялось ни часиков, ни напоминания — никогда. Обращение
    D2508-20 так провисело 21 минуту: единственным сигналом был push в момент
    создания, и после него система молчала.
    """
    cm_id = _make_cm(client)
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD)
    ticket = seed_ticket(client)  # никто не берёт в работу
    with client.app.state.db.connect() as conn:
        conn.execute(
            "UPDATE ticket_messages SET created_at_utc = ? WHERE ticket_id = ? AND direction = 'in'",
            (_at(16), ticket.id),
        )

    push = FakePush()
    watcher = WaitingWatcher(client.app.state.service.tickets, push, users=client.app.state.users)
    assert watcher.run(NOW) == 1
    assert push.sent[0].cm_ids == [cm_id], "владельца нет — зовём смену"
    assert "ожидает вашего ответа" in push.sent[0].body
    assert client.get(f"/api/tickets/{ticket.id}").json()["ticket"]["waiting_for"] == "cm"


def test_long_forgotten_pool_ticket_does_not_wake_anyone(client):
    """Ничейное обращение, ждущее часами, — это завал, а не событие.

    Значок и часики его показывают, но рассылать по нему push не нужно: в
    первый запуск после правки залп ушёл бы по всему застрявшему пулу разом.
    """
    _make_cm(client)
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD)
    ticket = seed_ticket(client)
    with client.app.state.db.connect() as conn:
        conn.execute(
            "UPDATE ticket_messages SET created_at_utc = ? WHERE ticket_id = ? AND direction = 'in'",
            (_at(300), ticket.id),  # пять часов назад
        )

    push = FakePush()
    watcher = WaitingWatcher(client.app.state.service.tickets, push, users=client.app.state.users)
    watcher.run(NOW)
    assert push.sent == []
    # …но в панели обращение всё равно помечено как ждущее ответа.
    assert client.get(f"/api/tickets/{ticket.id}").json()["ticket"]["waiting_for"] == "cm"


def test_unclaimed_ticket_is_not_counted_twice(client):
    """Тикет в статусе `open` уже считается «новым»: попасть в сумму значка
    второй раз, как ждущий ответа, он не должен."""
    _make_cm(client)
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD)
    ticket = seed_ticket(client)
    with client.app.state.db.connect() as conn:
        conn.execute(
            "UPDATE ticket_messages SET created_at_utc = ? WHERE ticket_id = ? AND direction = 'in'",
            (_at(16), ticket.id),
        )
    WaitingWatcher(client.app.state.service.tickets, users=client.app.state.users).run(NOW)

    row = client.get("/api/tickets/counters").json()["tournaments"]["super_mixer"]
    assert (row["new"], row["awaiting"]) == (1, 0)
    assert row["actions"] == 1


def test_waiting_for_the_player_does_not_wake_the_shift(client):
    """«Ждём игрока» по ничейному обращению никого ни к чему не обязывает —
    рассылать это всем значит приучить не смотреть на уведомления."""
    _make_cm(client)
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD)
    ticket = _ticket_with(client, user_minutes_ago=90, cm_minutes_ago=61)
    # Снимаем владельца: тикет вернулся в пул, последним говорил менеджер.
    with client.app.state.db.connect() as conn:
        conn.execute("UPDATE tickets SET assigned_cm_id = NULL WHERE id = ?", (ticket.id,))

    push = FakePush()
    watcher = WaitingWatcher(client.app.state.service.tickets, push, users=client.app.state.users)
    watcher.run(NOW)
    assert push.sent == []
    assert client.get(f"/api/tickets/{ticket.id}").json()["ticket"]["waiting_for"] == "user"


def test_badge_goes_out_as_soon_as_the_manager_answers(client):
    """Ответ снимает ожидание сразу, не дожидаясь фоновой проверки."""
    _make_cm(client)
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD)
    ticket = _ticket_with(client, user_minutes_ago=16, cm_minutes_ago=40)
    _watch(client)
    client.get(f"/api/tickets/{ticket.id}")
    assert client.get("/api/tickets/counters").json()["tournaments"]["super_mixer"]["actions"] == 1

    client.post(f"/api/tickets/{ticket.id}/reply", json={"text": "отвечаю"})

    assert client.get(f"/api/tickets/{ticket.id}").json()["ticket"]["waiting_for"] is None
    assert client.get("/api/tickets/counters").json()["tournaments"]["super_mixer"]["actions"] == 0
