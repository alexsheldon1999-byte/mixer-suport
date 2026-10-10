from tests.conftest import SUPERUSER, SUPERUSER_PASSWORD, login, seed_ticket, use_recording_adapter


def _freeze_now(monkeypatch, fixed):
    import app.api.stats as stats_api

    class FrozenDateTime:
        @classmethod
        def now(cls, tz=None):
            return fixed.astimezone(tz) if tz else fixed.replace(tzinfo=None)

        @classmethod
        def fromisoformat(cls, value):
            from datetime import datetime

            return datetime.fromisoformat(value)

    monkeypatch.setattr(stats_api, "datetime", FrozenDateTime)


def _make_cm(client, username="cm1"):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    client.post("/api/cms", json={"username": username, "password": "cm-password-1", "display_name": "CM"})
    client.post("/api/auth/logout")


def test_overview_stats_counts_open_and_unassigned(client):
    seed_ticket(client, user_id="1", msg_id="1")
    seed_ticket(client, user_id="2", msg_id="2")
    login(client, SUPERUSER, SUPERUSER_PASSWORD)

    stats = client.get("/api/overview/stats").json()
    assert stats["open"] == 2
    assert stats["unassigned"] == 2
    assert stats["assigned"] == 0
    assert stats["closed_today"] == 0


def test_overview_stats_uses_current_shift_not_calendar_day(client, monkeypatch):
    """В 05:00 МСК идёт ночная смена 20:00→08:00, даже через полночь."""
    from datetime import datetime, timezone

    _make_cm(client)
    before_shift = seed_ticket(client, user_id="10", msg_id="10")
    in_shift = seed_ticket(client, user_id="11", msg_id="11")
    with client.app.state.db.connect() as conn:
        # now = 2026-08-26 02:00 UTC = 05:00 МСК. Текущая ночная смена началась
        # 2026-08-25 17:00 UTC. Первый тикет закрыт раньше смены, второй внутри.
        conn.execute(
            """
            UPDATE tickets SET status = 'closed', closed_by_cm_id = 2,
                closed_at_utc = '2026-08-25T16:30:00+00:00',
                first_response_by_cm_id = 2,
                first_response_at_utc = '2026-08-25T16:29:00+00:00'
            WHERE id = ?
            """,
            (before_shift.id,),
        )
        conn.execute(
            """
            UPDATE tickets SET status = 'closed', closed_by_cm_id = 2,
                closed_at_utc = '2026-08-25T17:30:00+00:00',
                first_response_by_cm_id = 2,
                first_response_at_utc = '2026-08-25T17:02:00+00:00',
                created_at_utc = '2026-08-25T17:00:00+00:00'
            WHERE id = ?
            """,
            (in_shift.id,),
        )

    _freeze_now(monkeypatch, datetime(2026, 8, 26, 2, 0, tzinfo=timezone.utc))
    login(client, SUPERUSER, SUPERUSER_PASSWORD)

    stats = client.get("/api/overview/stats").json()
    assert stats["closed_today"] == 1
    assert stats["avg_reaction_today_seconds"] == 120


def test_overview_stats_requires_superuser(client):
    _make_cm(client)
    login(client, "cm1", "cm-password-1")
    assert client.get("/api/overview/stats").status_code == 403


def test_me_stats_reflects_cm_activity(client):
    _make_cm(client)
    login(client, "cm1", "cm-password-1")
    ticket = seed_ticket(client)
    use_recording_adapter(client)
    client.post(f"/api/tickets/{ticket.id}/reply", json={"text": "hi"})

    # Показатели менеджера считаются по смене, а не по календарным суткам.
    stats = client.get("/api/me/stats").json()
    assert stats["open_count"] == 1
    assert stats["avg_reaction_shift_seconds"] is not None

    client.post(f"/api/tickets/{ticket.id}/close")
    assert client.get("/api/me/stats").json()["closed_shift"] == 1


def test_me_stats_requires_cm(client):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    assert client.get("/api/me/stats").status_code == 403
