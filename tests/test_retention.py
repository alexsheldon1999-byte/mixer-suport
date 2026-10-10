import json
from datetime import datetime, timedelta, timezone

import pytest

from app.services.retention import RetentionService
from app.storage.daily_stats import DailyStatsRepository
from app.storage.db import Database
from app.storage.media import MediaStore
from app.storage.tickets import TicketRepository

NOW = datetime(2026, 7, 19, 12, 0, tzinfo=timezone.utc)


def _insert(db, *, days_ago, cm_id, reaction_s=120, activity_days=None, media_id=None, text=None, duration=None):
    created = NOW - timedelta(days=days_ago)
    first = created + timedelta(seconds=reaction_s)
    activity = NOW - timedelta(days=activity_days if activity_days is not None else days_ago)
    with db.connect() as conn:
        cur = conn.execute(
            """
            INSERT INTO tickets (platform, external_user_id, conversation_ref, status, assigned_cm_id,
                created_at_utc, first_response_at_utc, first_response_by_cm_id, closed_at_utc, closed_by_cm_id,
                last_activity_at_utc)
            VALUES ('telegram', 'u', '{}', 'closed', ?, ?, ?, ?, ?, ?, ?)
            """,
            (cm_id, created.isoformat(), first.isoformat(), cm_id, first.isoformat(), cm_id, activity.isoformat()),
        )
        tid = cur.lastrowid
        mid = None
        if media_id:
            att = {"type": "voice", "media_id": media_id}
            if duration is not None:
                att["duration"] = duration
            cur2 = conn.execute(
                "INSERT INTO ticket_messages (ticket_id, direction, author_type, text, attachments_json, created_at_utc) "
                "VALUES (?, 'in', 'user', ?, ?, ?)",
                (tid, text, json.dumps([att]), created.isoformat()),
            )
            mid = cur2.lastrowid
        return tid, mid


def _attachments(db, message_id):
    with db.connect() as conn:
        row = conn.execute("SELECT attachments_json FROM ticket_messages WHERE id=?", (message_id,)).fetchone()
    return json.loads(row["attachments_json"])


@pytest.fixture()
def env(tmp_path):
    db = Database(tmp_path / "app.db")
    db.initialize()
    repo = TicketRepository(db)
    daily = DailyStatsRepository(db)
    store = MediaStore(tmp_path / "media")
    ret = RetentionService(repo, daily, store, tz_offset=3, media_days=2, ticket_days=90, stats_days=30)
    return db, repo, daily, store, ret


# --------------------------------------------------------------------- rollup
def test_rollup_aggregates_reaction_per_cm_per_day(env):
    db, _repo, daily, _store, ret = env
    _insert(db, days_ago=2, cm_id=5, reaction_s=100)
    _insert(db, days_ago=2, cm_id=5, reaction_s=200)

    ret.rollup(NOW)

    with db.connect() as conn:
        rows = conn.execute("SELECT day, avg_reaction_seconds, count FROM daily_reaction_stats WHERE cm_id=5").fetchall()
    assert len(rows) == 1
    assert rows[0]["count"] == 2
    assert rows[0]["avg_reaction_seconds"] == 150


# ---------------------------------------------------------------- media strip
def test_strip_media_replaces_attachment_after_media_days(env):
    db, _repo, _daily, store, ret = env
    store.save("mid1", ".ogg", b"voice-bytes")
    _tid, msg = _insert(db, days_ago=3, cm_id=5, activity_days=3, media_id="mid1", duration=12)

    n = ret.strip_media(NOW)

    assert n == 1
    assert store.find("mid1") is None            # file deleted from disk
    att = _attachments(db, msg)[0]
    assert att["stripped"] is True
    assert "media_id" not in att                 # no longer downloadable
    assert att["type"] == "voice" and att["duration"] == 12  # label survives


def test_strip_media_keeps_recent_media(env):
    db, _repo, _daily, store, ret = env
    store.save("mid2", ".ogg", b"voice-bytes")
    _tid, msg = _insert(db, days_ago=1, cm_id=5, activity_days=1, media_id="mid2")  # < media_days

    assert ret.strip_media(NOW) == 0
    assert store.find("mid2") is not None
    assert _attachments(db, msg)[0]["media_id"] == "mid2"


def test_strip_media_is_idempotent(env):
    db, _repo, _daily, store, ret = env
    store.save("mid3", ".ogg", b"voice-bytes")
    _insert(db, days_ago=3, cm_id=5, activity_days=3, media_id="mid3")

    assert ret.strip_media(NOW) == 1
    assert ret.strip_media(NOW) == 0  # already stripped — nothing matches


def test_strip_media_preserves_caption_text(env):
    db, _repo, _daily, store, ret = env
    store.save("mid4", ".ogg", b"voice-bytes")
    _tid, msg = _insert(db, days_ago=3, cm_id=5, activity_days=3, media_id="mid4", text="смотри вот это")

    ret.strip_media(NOW)

    with db.connect() as conn:
        row = conn.execute("SELECT text FROM ticket_messages WHERE id=?", (msg,)).fetchone()
    assert row["text"] == "смотри вот это"


# ---------------------------------------------------------------------- purge
def test_purge_deletes_stale_tickets_keeps_recent(env):
    db, repo, _daily, _store, ret = env
    (old, _), (recent, _) = (
        _insert(db, days_ago=100, cm_id=5, activity_days=100),
        _insert(db, days_ago=1, cm_id=5, activity_days=1),
    )

    result = ret.purge(NOW)

    assert result["tickets_deleted"] == 1
    assert repo.get_by_id(old) is None
    assert repo.get_by_id(recent) is not None


def test_purge_deletes_leftover_media_of_stale_tickets(env):
    db, _repo, _daily, store, ret = env
    store.save("mid5", ".jpg", b"bytes")
    _insert(db, days_ago=100, cm_id=5, activity_days=100, media_id="mid5")

    ret.purge(NOW)

    assert store.find("mid5") is None


def test_aggregate_survives_ticket_purge(env):
    db, _repo, daily, _store, ret = env
    _insert(db, days_ago=6, cm_id=5, reaction_s=120, activity_days=6)  # within rollup window
    ret.rollup(NOW)
    ret.purge(NOW)  # ticket kept (6d < 90d); aggregate exists regardless

    with db.connect() as conn:
        n = conn.execute("SELECT COUNT(*) c FROM daily_reaction_stats WHERE cm_id=5").fetchone()["c"]
    assert n == 1


def test_old_aggregate_rows_are_purged(env):
    db, _repo, daily, _store, ret = env
    daily.upsert(5, "super_mixer", "2020-01-01", 100, 3)  # far older than 30 days

    ret.purge(NOW)

    with db.connect() as conn:
        n = conn.execute("SELECT COUNT(*) c FROM daily_reaction_stats WHERE day='2020-01-01'").fetchone()["c"]
    assert n == 0


def test_run_executes_all_three_passes(env):
    db, repo, _daily, store, ret = env
    store.save("mid6", ".ogg", b"voice-bytes")
    _insert(db, days_ago=3, cm_id=5, activity_days=3, media_id="mid6")   # media aged out
    (stale, _) = _insert(db, days_ago=100, cm_id=5, activity_days=100)   # ticket aged out

    result = ret.run(NOW)

    assert result["media_stripped"] == 1
    assert result["tickets_deleted"] == 1
    assert store.find("mid6") is None
    assert repo.get_by_id(stale) is None
