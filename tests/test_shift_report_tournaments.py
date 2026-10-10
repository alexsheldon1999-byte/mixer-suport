"""Отчёт по смене в разрезе контуров.

Менеджер ведёт оба турнира из одного аккаунта, а спрашивают с него по каждому
отдельно. Разбивка считается при закрытии смены и хранится вместе с отчётом:
пересчитать её потом нечем — политика хранения вычищает обращения.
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


def _work(client, tournament, user_id, msg_id, close=True):
    """Провести обращение: взять, ответить и (по желанию) закрыть."""
    ticket = seed_ticket(client, user_id=user_id, msg_id=msg_id, tournament=tournament)
    client.post(f"/api/tickets/{ticket.id}/claim")
    client.post(f"/api/tickets/{ticket.id}/reply", json={"text": "отвечаю"})
    if close:
        client.post(f"/api/tickets/{ticket.id}/close")
    return ticket


def _shift_with_both_contours(client):
    _make_cm(client)
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD, shift=False)
    client.post("/api/shift/open")

    _work(client, "super_mixer", "1", "m1")
    _work(client, "super_mixer", "2", "m2")
    _work(client, "mixer_cup", "3", "m3")
    tail = _work(client, "mixer_cup", "4", "m4", close=False)

    return client.post("/api/shift/close").json()["shift"]["report"], tail


def test_the_report_is_split_by_contour(client):
    report, _tail = _shift_with_both_contours(client)

    assert report["closed"] == 3, "общий отчёт остаётся общим"
    assert report["by_tournament"]["super_mixer"]["closed"] == 2
    assert report["by_tournament"]["mixer_cup"]["closed"] == 1
    assert report["by_tournament"]["super_mixer"]["claimed"] == 2
    assert report["by_tournament"]["mixer_cup"]["claimed"] == 2  # включая хвост


def test_the_parts_add_up_to_the_whole(client):
    """Иначе менеджер увидит в сумме не то, что в общем отчёте, и не поверит ни
    одной из цифр."""
    report, _tail = _shift_with_both_contours(client)
    parts = report["by_tournament"].values()

    for field in ("claimed", "closed", "answered"):
        assert sum(part[field] for part in parts) == report[field], field
    assert sum(len(part["open_tails"]) for part in parts) == len(report["open_tails"])
    assert sum(part["kpi"]["total"] for part in parts) == report["kpi"]["total"]


def test_tails_go_to_the_contour_they_belong_to(client):
    """Хвост передаётся смещику именно того турнира, где он висит."""
    report, tail = _shift_with_both_contours(client)
    by_tournament = report["by_tournament"]

    assert [t["id"] for t in by_tournament["mixer_cup"]["open_tails"]] == [tail.id]
    assert by_tournament["super_mixer"]["open_tails"] == []


def test_an_empty_contour_reports_zeros(client):
    """Смена целиком в одном турнире: во втором честные нули, а не отсутствие
    раздела — иначе панели нечего показать при переключении."""
    _make_cm(client)
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD, shift=False)
    client.post("/api/shift/open")
    _work(client, "super_mixer", "7", "m7")

    report = client.post("/api/shift/close").json()["shift"]["report"]
    empty = report["by_tournament"]["mixer_cup"]
    assert empty["claimed"] == empty["closed"] == empty["answered"] == 0
    assert empty["by_topic"] == [] and empty["open_tails"] == []
    assert empty["avg_reaction_seconds"] is None


def test_the_split_survives_in_history(client):
    """История отдаёт сохранённый отчёт целиком — фильтр контура должен
    работать и через год, когда самих обращений уже нет."""
    _shift_with_both_contours(client)

    stored = client.get("/api/shift/history").json()["shifts"][0]["report"]
    assert stored["by_tournament"]["super_mixer"]["closed"] == 2
    assert stored["by_tournament"]["mixer_cup"]["closed"] == 1
