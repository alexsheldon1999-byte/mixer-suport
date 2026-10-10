"""Проверка вовлечённости: случайное напоминание и скорость реакции на него."""
import random
from datetime import datetime, timedelta, timezone

from app.services.engagement import (
    MAX_INTERVAL, MIN_INTERVAL, TARGET_RESPONSE_SECONDS, EngagementWatcher, next_check_at, summarize,
)
from tests.conftest import SUPERUSER, SUPERUSER_PASSWORD, login

CM_PASSWORD = "cm-password-123"
# От реального времени, а не от фиксированной даты: смена открывается «сейчас»,
# и первая проверка назначается от него же — с константой результат зависел бы
# от того, в котором часу запущен набор.
NOW = datetime.now(timezone.utc)


def _make_cm(client, username="anna", name="Анна"):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    res = client.post("/api/cms", json={"username": username, "password": CM_PASSWORD, "display_name": name})
    client.post("/api/auth/logout")
    return res.json()["id"]


def _watcher(client, rng=None):
    return EngagementWatcher(
        client.app.state.cm_shifts, client.app.state.engagement, None, rng or random.Random(1)
    )


def _due_now(client):
    """Сдвинуть назначенную проверку в прошлое — как будто срок подошёл."""
    with client.app.state.db.connect() as conn:
        conn.execute("UPDATE cm_shifts SET next_check_at_utc = ? WHERE closed_at_utc IS NULL",
                     ((NOW - timedelta(minutes=1)).isoformat(),))


# --- выбор момента -------------------------------------------------------

def test_next_check_lands_between_one_and_three_hours():
    rng = random.Random(7)
    for _ in range(200):
        planned = datetime.fromisoformat(next_check_at(NOW, rng))
        assert NOW + MIN_INTERVAL <= planned <= NOW + MAX_INTERVAL


def test_next_check_is_not_the_same_every_time():
    """Предсказуемое напоминание перестаёт что-либо проверять."""
    rng = random.Random(3)
    moments = {next_check_at(NOW, rng) for _ in range(20)}
    assert len(moments) > 1


# --- фоновая проверка ----------------------------------------------------

def test_opening_a_shift_schedules_the_first_check(client):
    _make_cm(client)
    login(client, "anna", CM_PASSWORD, shift=False)
    client.post("/api/shift/open")

    with client.app.state.db.connect() as conn:
        planned = conn.execute(
            "SELECT next_check_at_utc FROM cm_shifts WHERE closed_at_utc IS NULL"
        ).fetchone()["next_check_at_utc"]
    assert planned is not None
    # Не раньше чем через час: сразу после заступления дёргать незачем.
    assert datetime.fromisoformat(planned) >= datetime.now(timezone.utc) + MIN_INTERVAL - timedelta(minutes=1)


def test_check_appears_only_when_due(client):
    _make_cm(client)
    login(client, "anna", CM_PASSWORD, shift=False)
    client.post("/api/shift/open")

    assert _watcher(client).run(NOW) == 0          # срок ещё не подошёл
    assert client.get("/api/engagement/pending").json()["check"] is None

    _due_now(client)
    assert _watcher(client).run(NOW) == 1
    body = client.get("/api/engagement/pending").json()
    assert body["check"]["id"]
    assert body["prompt"] == "Не забудьте проверить открытые тикеты"


def test_second_check_does_not_appear_while_the_first_hangs(client):
    """Вторая проверка обнулила бы измерение первой."""
    _make_cm(client)
    login(client, "anna", CM_PASSWORD, shift=False)
    client.post("/api/shift/open")

    _due_now(client)
    assert _watcher(client).run(NOW) == 1
    _due_now(client)
    assert _watcher(client).run(NOW) == 0

    with client.app.state.db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) c FROM engagement_checks").fetchone()["c"] == 1


def test_ack_records_how_long_it_took(client):
    _make_cm(client)
    login(client, "anna", CM_PASSWORD, shift=False)
    client.post("/api/shift/open")
    _due_now(client)
    _watcher(client).run(NOW)

    check_id = client.get("/api/engagement/pending").json()["check"]["id"]
    # Спросили две минуты назад — столько и должно записаться.
    with client.app.state.db.connect() as conn:
        conn.execute("UPDATE engagement_checks SET asked_at_utc = ? WHERE id = ?",
                     ((datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat(), check_id))

    res = client.post(f"/api/engagement/{check_id}/ack")
    assert res.status_code == 200
    assert 115 <= res.json()["check"]["response_seconds"] <= 125
    assert client.get("/api/engagement/pending").json()["check"] is None


def test_ack_twice_is_rejected(client):
    _make_cm(client)
    login(client, "anna", CM_PASSWORD, shift=False)
    client.post("/api/shift/open")
    _due_now(client)
    _watcher(client).run(NOW)
    check_id = client.get("/api/engagement/pending").json()["check"]["id"]

    assert client.post(f"/api/engagement/{check_id}/ack").status_code == 200
    # Повторное нажатие не должно переписывать время ответа задним числом.
    first = client.get("/api/stats/engagement?period=week")
    client.post(f"/api/engagement/{check_id}/ack")
    assert client.get("/api/stats/engagement?period=week").json() == first.json()


def test_cm_cannot_ack_someone_elses_check(client):
    anna = _make_cm(client, "anna")
    _make_cm(client, "boris", "Борис")

    login(client, "anna", CM_PASSWORD, shift=False)
    client.post("/api/shift/open")
    _due_now(client)
    _watcher(client).run(NOW)
    check_id = client.get("/api/engagement/pending").json()["check"]["id"]

    login(client, "boris", CM_PASSWORD, shift=False)
    assert client.post(f"/api/engagement/{check_id}/ack").status_code == 404

    # Смотрим в хранилище, а не перевходим Анной: у менеджера одно устройство,
    # её сессия ещё жива, и повторный вход упёрся бы в лимит.
    still_open = client.app.state.engagement.pending(anna)
    assert still_open and still_open["id"] == check_id


def test_closed_shift_gets_no_checks(client):
    _make_cm(client)
    login(client, "anna", CM_PASSWORD, shift=False)
    client.post("/api/shift/open")
    _due_now(client)
    client.post("/api/shift/close")

    assert _watcher(client).run(NOW) == 0


# --- показатель ----------------------------------------------------------

def _row(cm_id=1, seconds=60, acked=True, name="Анна"):
    return {
        "cm_id": cm_id, "display_name": name, "username": "anna",
        "asked_at_utc": NOW.isoformat(),
        "acked_at_utc": NOW.isoformat() if acked else None,
        "response_seconds": seconds if acked else None,
    }


def test_summary_counts_speed_and_misses():
    result = summarize([
        _row(seconds=30),
        _row(seconds=200),          # дольше трёх минут
        _row(acked=False),          # не нажал вовсе
    ])
    cm = result["by_cm"][0]
    assert cm["checks"] == 3
    assert cm["answered"] == 2
    assert cm["ignored"] == 1
    assert cm["over_target"] == 1
    assert cm["avg_seconds"] == 115     # неотвеченная в среднее не идёт
    assert cm["worst_seconds"] == 200
    assert result["totals"]["target_seconds"] == TARGET_RESPONSE_SECONDS


def test_ignored_checks_do_not_improve_the_average():
    """Молчание не должно выглядеть как мгновенный ответ."""
    answered = summarize([_row(seconds=300)])["totals"]["avg_seconds"]
    with_ignored = summarize([_row(seconds=300), _row(acked=False)])["totals"]
    assert with_ignored["avg_seconds"] == answered
    assert with_ignored["ignored"] == 1


def test_summary_separates_managers():
    result = summarize([_row(cm_id=1, seconds=30), _row(cm_id=2, seconds=400, name="Борис")])
    assert [cm["cm_id"] for cm in result["by_cm"]] == [1, 2]  # быстрый первым
    assert result["totals"]["over_target"] == 1


def test_stats_endpoint_is_closed_to_managers(client):
    _make_cm(client, "anna")
    _make_cm(client, "boris", "Борис")

    login(client, "anna", CM_PASSWORD, shift=False)
    client.post("/api/shift/open")
    _due_now(client)
    _watcher(client).run(NOW)
    client.post(f"/api/engagement/{client.get('/api/engagement/pending').json()['check']['id']}/ack")

    login(client, "boris", CM_PASSWORD, shift=False)
    assert client.get("/api/stats/engagement?period=week").status_code == 403

    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    assert client.get("/api/stats/engagement?period=week").json()["totals"]["checks"] == 1

    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    assert client.get("/api/stats/engagement?period=week").json()["totals"]["checks"] == 1


def test_interval_comes_from_settings(client):
    """Демонстрация: проверка раз в пять минут вместо часа-трёх."""
    _make_cm(client)
    login(client, "anna", CM_PASSWORD, shift=False)
    client.post("/api/shift/open")

    watcher = EngagementWatcher(
        client.app.state.cm_shifts, client.app.state.engagement, None,
        random.Random(1), min_minutes=5, max_minutes=5,
    )
    _due_now(client)
    assert watcher.run(NOW) == 1
    with client.app.state.db.connect() as conn:
        planned = conn.execute(
            "SELECT next_check_at_utc FROM cm_shifts WHERE closed_at_utc IS NULL"
        ).fetchone()["next_check_at_utc"]
    # Ровно пять минут: при равных границах разброса нет.
    assert datetime.fromisoformat(planned) == NOW + timedelta(minutes=5)
