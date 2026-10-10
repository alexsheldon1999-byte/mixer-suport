from tests.conftest import SUPERUSER, SUPERUSER_PASSWORD, login, seed_ticket, use_recording_adapter


def _make_cm(client, username="cm1"):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    cm = client.post(
        "/api/cms", json={"username": username, "password": "cm-password-1", "display_name": "CM One"}
    ).json()
    client.post("/api/auth/logout")
    return cm


def _cm_answers_ticket(client, username, password="cm-password-1"):
    login(client, username, password)
    ticket = seed_ticket(client)
    use_recording_adapter(client)
    client.post(f"/api/tickets/{ticket.id}/reply", json={"text": "hi"})
    client.post(f"/api/tickets/{ticket.id}/close")
    client.post("/api/auth/logout")
    return ticket


def test_roster_reports_closed_today_and_reaction(client):
    cm = _make_cm(client)
    _cm_answers_ticket(client, "cm1")

    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    roster = client.get("/api/cms").json()["cms"]
    row = next(r for r in roster if r["id"] == cm["id"])
    assert row["closed_today"] == 1
    assert row["avg_reaction_today_seconds"] is not None


def test_cm_stats_endpoint_returns_series(client):
    cm = _make_cm(client)
    _cm_answers_ticket(client, "cm1")

    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    stats = client.get(f"/api/cms/{cm['id']}/stats?range=day").json()
    assert stats["range"] == "day"
    assert len(stats["series"]) == 24
    assert stats["count"] == 1
    assert stats["closed_today"] == 1


def test_cm_closed_tickets_today(client):
    cm = _make_cm(client)
    _cm_answers_ticket(client, "cm1")

    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    res = client.get(f"/api/cms/{cm['id']}/tickets?range=day")
    assert res.status_code == 200
    assert len(res.json()["tickets"]) == 1


def test_stats_requires_superuser(client):
    cm = _make_cm(client)
    login(client, "cm1", "cm-password-1")
    assert client.get(f"/api/cms/{cm['id']}/stats").status_code == 403


def test_stats_404_for_unknown_cm(client):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    assert client.get("/api/cms/999/stats").status_code == 404


def test_month_stats_read_from_daily_aggregate(client):
    from datetime import datetime, timedelta, timezone

    cm = _make_cm(client)
    today = datetime.now(timezone(timedelta(hours=3))).date().isoformat()
    client.app.state.daily_stats.upsert(cm["id"], "super_mixer", today, 150, 4)

    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    stats = client.get(f"/api/cms/{cm['id']}/stats?range=month").json()
    assert len(stats["series"]) == 30
    assert stats["avg_reaction_seconds"] == 150
    assert stats["count"] == 4
    bucket = next(b for b in stats["series"] if b["bucket"] == today)
    assert bucket["avg_reaction_seconds"] == 150 and bucket["count"] == 4
