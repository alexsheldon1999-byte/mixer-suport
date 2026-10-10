"""Смены менеджеров: открытие, закрытие, отчёт и слоты."""
from datetime import datetime, timedelta, timezone

from tests.conftest import SUPERUSER, SUPERUSER_PASSWORD, login, seed_ticket, use_recording_adapter

CM_PASSWORD = "cm-password-123"


def _make_cm(client, username, name):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    res = client.post("/api/cms", json={"username": username, "password": CM_PASSWORD, "display_name": name})
    assert res.status_code == 201
    client.post("/api/auth/logout")
    return res.json()["id"]


def _set_slots(client, total):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    assert client.patch("/api/shift/slots", json={"total": total}).status_code == 200
    client.post("/api/auth/logout")


def _work_a_ticket(client, text="нужна помощь", user_id="42", msg_id="1"):
    """Провести обращение целиком: взять, ответить, закрыть."""
    ticket = seed_ticket(client, text=text, user_id=user_id, msg_id=msg_id)
    client.post(f"/api/tickets/{ticket.id}/claim")
    client.post(f"/api/tickets/{ticket.id}/reply", json={"text": "отвечаю"})
    client.post(f"/api/tickets/{ticket.id}/close")
    return ticket


def test_login_alone_does_not_open_a_shift(client):
    """Вход в панель — ещё не заступление: смотреть можно, работать нет."""
    _make_cm(client, "anna", "Анна")
    _set_slots(client, 2)

    assert login(client, "anna", CM_PASSWORD, shift=False).json()["observer"] is True
    assert client.get("/api/shift/slots").json() == {"total": 2, "taken": 0, "free": 2}

    ticket = seed_ticket(client)
    assert client.get(f"/api/tickets/{ticket.id}").status_code == 200  # читать можно
    assert client.post(f"/api/tickets/{ticket.id}/claim").status_code == 403


def test_opening_a_shift_takes_a_slot_and_unlocks_work(client):
    _make_cm(client, "anna", "Анна")
    _set_slots(client, 2)
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD, shift=False)

    opened = client.post("/api/shift/open")
    assert opened.status_code == 200
    assert opened.json()["slots"] == {"total": 2, "taken": 1, "free": 1}
    assert client.get("/api/auth/me").json()["observer"] is False

    ticket = seed_ticket(client)
    assert client.post(f"/api/tickets/{ticket.id}/claim").status_code == 200


def test_shift_cannot_be_opened_when_all_slots_are_busy(client):
    _make_cm(client, "anna", "Анна")
    _make_cm(client, "boris", "Борис")
    _set_slots(client, 1)

    login(client, "anna", CM_PASSWORD, shift=False)
    client.post("/api/shift/open")

    login(client, "boris", CM_PASSWORD, shift=False)
    denied = client.post("/api/shift/open")
    assert denied.status_code == 409
    assert "заняты" in denied.json()["detail"]
    assert client.get("/api/shift/slots").json()["free"] == 0


def test_closing_a_shift_frees_the_slot(client):
    _make_cm(client, "anna", "Анна")
    _make_cm(client, "boris", "Борис")
    _set_slots(client, 1)

    login(client, "anna", CM_PASSWORD, shift=False)
    client.post("/api/shift/open")
    assert client.post("/api/shift/close").status_code == 200
    assert client.get("/api/shift/slots").json()["free"] == 1

    login(client, "boris", CM_PASSWORD, shift=False)
    assert client.post("/api/shift/open").status_code == 200


def test_logout_keeps_the_shift_open(client):
    """Менеджер мог пересесть за другое устройство — смена это переживает."""
    _make_cm(client, "anna", "Анна")
    _set_slots(client, 2)

    login(client, "anna", CM_PASSWORD, shift=False)
    client.post("/api/shift/open")
    client.post("/api/auth/logout")

    assert client.get("/api/shift/slots").json()["taken"] == 1
    assert login(client, "anna", CM_PASSWORD, shift=False).json()["observer"] is False


def test_closing_twice_is_rejected(client):
    _make_cm(client, "anna", "Анна")
    login(client, "anna", CM_PASSWORD, shift=False)
    client.post("/api/shift/open")

    assert client.post("/api/shift/close").status_code == 200
    assert client.post("/api/shift/close").status_code == 409


def test_report_counts_the_work_of_the_shift(client):
    _make_cm(client, "anna", "Анна")
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD, shift=False)
    client.post("/api/shift/open")

    _work_a_ticket(client, user_id="1", msg_id="m1")
    _work_a_ticket(client, user_id="2", msg_id="m2")
    tail = seed_ticket(client, text="это останется висеть", user_id="3", msg_id="m3")
    client.post(f"/api/tickets/{tail.id}/claim")

    report = client.post("/api/shift/close").json()["shift"]["report"]
    assert report["closed"] == 2
    assert report["claimed"] == 3
    assert report["answered"] == 2
    assert report["avg_reaction_seconds"] is not None
    assert report["worst_reaction_seconds"] >= report["avg_reaction_seconds"]
    assert sum(item["count"] for item in report["by_source"]) == 2
    # Оба обращения пришли задолго до смены, так что реакция заведомо критичная.
    assert sum(item["count"] for item in report["by_reaction"]) == 2
    assert [item["key"] for item in report["by_reaction"]] == ["over"]
    assert sum(item["count"] for item in report["by_topic"]) == 2
    # Хвост передаётся смещику — он должен быть назван поимённо.
    assert [t["id"] for t in report["open_tails"]] == [tail.id]


def test_report_ignores_work_done_before_the_shift(client):
    _make_cm(client, "anna", "Анна")
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD, shift=False)

    # Смена открывается позже — всё, что было до неё, в отчёт не идёт.
    client.post("/api/shift/open")
    ticket = _work_a_ticket(client, user_id="9", msg_id="m9")
    opened = client.get("/api/shift/roster").json()["my_shift"]["opened_at_utc"]
    before = (datetime.fromisoformat(opened) - timedelta(minutes=5)).isoformat()
    with client.app.state.db.connect() as conn:
        conn.execute("UPDATE tickets SET closed_at_utc = ? WHERE id = ?", (before, ticket.id))

    report = client.post("/api/shift/close").json()["shift"]["report"]
    assert report["closed"] == 0


def test_history_keeps_reports_and_hides_other_cms(client):
    _make_cm(client, "anna", "Анна")
    _make_cm(client, "boris", "Борис")

    login(client, "anna", CM_PASSWORD, shift=False)
    client.post("/api/shift/open")
    client.post("/api/shift/close")

    login(client, "boris", CM_PASSWORD, shift=False)
    mine = client.get("/api/shift/history").json()["shifts"]
    assert mine == []  # чужие смены менеджеру не видны

    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    all_shifts = client.get("/api/shift/history").json()["shifts"]
    assert len(all_shifts) == 1
    assert all_shifts[0]["display_name"] == "Анна"
    assert all_shifts[0]["report"]["closed"] == 0


def test_manager_can_reopen_an_old_report(client):
    """Отчёт доступен менеджеру и после закрытия смены, а не только в ответе.

    Раньше он показывался ровно один раз — в ответе на «закрыть смену». Обрыв
    связи в эту секунду означал, что человек его больше не увидит: сам отчёт
    лежал в базе, но открыть его мог только супервайзер. На этом и держится
    раздел «Мои смены».
    """
    _make_cm(client, "anna", "Анна")
    login(client, "anna", CM_PASSWORD, shift=False)
    client.post("/api/shift/open")
    at_close = client.post("/api/shift/close").json()["shift"]["report"]

    # Новый запрос, как будто человек зашёл в раздел через час.
    later = client.get("/api/shift/history").json()["shifts"]
    assert len(later) == 1, "своя закрытая смена обязана быть видна"
    assert later[0]["report"] == at_close, "отчёт тот же, что показали при сдаче"
    assert later[0]["closed_at_utc"]


def test_a_forgotten_shift_stays_open(client):
    """Смены закрываются только вручную.

    Раньше забытую смену закрывала автоматика на границе 08:00/20:00. Это
    убрано: система не решает за человека, что его рабочий день кончился —
    в отчёт попадало бы не то, что он на самом деле отработал.
    """
    _make_cm(client, "anna", "Анна")
    login(client, "anna", CM_PASSWORD, shift=False)
    client.post("/api/shift/open")

    # Отматываем открытие на сутки назад — смена явно пережила границу.
    now = datetime.now(timezone.utc)
    with client.app.state.db.connect() as conn:
        conn.execute(
            "UPDATE cm_shifts SET opened_at_utc = ?", ((now - timedelta(days=1)).isoformat(),)
        )

    # Фоновый цикл делает только пересдачу обращений в пул; смену он не трогает.
    from app.services.shifts import ShiftHandover

    handover = ShiftHandover(
        client.app.state.service.tickets, client.app.state.settings,
        tz_offset=3, day_start=8, night_start=20,
    )
    handover.run(now)

    assert client.get("/api/shift/slots").json()["taken"] == 1, "смена обязана остаться открытой"
    assert client.get("/api/shift/history").json()["shifts"] == []


def test_superuser_needs_no_shift(client):
    _make_cm(client, "anna", "Анна")
    _set_slots(client, 1)
    login(client, SUPERUSER, SUPERUSER_PASSWORD)

    roster = client.get("/api/shift/roster").json()
    assert roster["observer"] is False
    assert roster["my_shift"] is None
    assert roster["on_shift"] == []


def test_stats_cover_the_open_shift_only(client):
    _make_cm(client, "anna", "Анна")
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD, shift=False)

    idle = client.get("/api/me/stats").json()
    assert idle == {
        "shift_open": False, "shift_started_at_utc": None,
        "open_count": 0, "closed_shift": 0, "avg_reaction_shift_seconds": None,
    }

    client.post("/api/shift/open")
    _work_a_ticket(client, user_id="7", msg_id="m7")
    live = client.get("/api/me/stats").json()
    assert live["shift_open"] is True
    assert live["closed_shift"] == 1

    # Новая смена начинается с чистого листа.
    client.post("/api/shift/close")
    client.post("/api/shift/open")
    assert client.get("/api/me/stats").json()["closed_shift"] == 0


def test_zero_slots_means_no_limit(client):
    _make_cm(client, "anna", "Анна")
    _make_cm(client, "boris", "Борис")
    _set_slots(client, 0)

    login(client, "anna", CM_PASSWORD, shift=False)
    assert client.post("/api/shift/open").status_code == 200
    login(client, "boris", CM_PASSWORD, shift=False)
    assert client.post("/api/shift/open").status_code == 200
    assert client.get("/api/shift/slots").json()["free"] is None


def test_report_survives_a_timestamp_without_a_timezone(client):
    """Одна кривая отметка времени не должна лишать менеджера отчёта.

    Такие попадаются в данных, перенесённых со старой системы: время без
    часового пояса роняло закрытие смены целиком.
    """
    _make_cm(client, "anna", "Анна")
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD, shift=False)
    client.post("/api/shift/open")
    ticket = _work_a_ticket(client, user_id="5", msg_id="m5")

    with client.app.state.db.connect() as conn:
        conn.execute(
            "UPDATE tickets SET escalated_at_utc = '2026-08-17 10:00:00' WHERE id = ?", (ticket.id,)
        )

    closed = client.post("/api/shift/close")
    assert closed.status_code == 200
    assert closed.json()["shift"]["report"]["closed"] == 1


def test_roster_promises_the_same_tails_the_report_will_list(client):
    """Диалог подтверждения обещает число, которое покажет отчёт.

    Обе величины считаются по всем контурам: статистика на дашборде ограничена
    активным турниром, и её счётчик разошёлся бы со списком хвостов.
    """
    _make_cm(client, "anna", "Анна")
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD, shift=False)
    client.post("/api/shift/open")

    for i, tournament in enumerate(("super_mixer", "mixer_cup")):
        ticket = seed_ticket(client, user_id=str(100 + i), msg_id=f"t{i}")
        with client.app.state.db.connect() as conn:
            conn.execute("UPDATE tickets SET tournament = ? WHERE id = ?", (tournament, ticket.id))
        client.post(f"/api/tickets/{ticket.id}/claim")

    promised = client.get("/api/shift/roster").json()["my_open_tickets"]
    report = client.post("/api/shift/close").json()["shift"]["report"]
    assert promised == len(report["open_tails"]) == 2
