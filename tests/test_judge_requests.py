"""Вопросы судьям: создание, ответ, отмена, уточнение — и точная пауза
ожидания судьи. Всё локально, без сети."""
from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone

import pytest

from app.services.judge import compute_breakdown
from tests.judge_support import (  # noqa: F401 - jenv — фикстура
    answer, as_user, ask, jenv, key, make_user, row, seed_ticket,
)


def _intervals(env, ticket_id=None):
    return row(env, "SELECT * FROM ticket_time_intervals WHERE ticket_id = ? ORDER BY id",
               ticket_id or env["ticket"].id)


# ------------------------------------------------------------- создание
def test_create_records_request_and_open_interval(jenv):
    res = ask(jenv)
    assert res.status_code == 201
    request = res.json()["request"]
    assert request["status"] == "open" and request["round"] == 1
    [interval] = _intervals(jenv)
    assert interval["interval_type"] == "judge_wait" and interval["source_id"] == request["id"]
    assert interval["started_at_utc"] == request["created_at_utc"] and interval["ended_at_utc"] is None
    # Вопрос судьям — не первичная реакция и не сообщение игроку.
    assert [t for _, t in jenv["adapter"].sent] == ["Разбираемся"]


def test_question_requires_a_real_first_reply(jenv):
    client = jenv["client"]
    fresh = seed_ticket(client, user_id="77", msg_id="b")
    client.post(f"/api/tickets/{fresh.id}/claim")
    res = ask(jenv, ticket_id=fresh.id)
    assert res.status_code == 409 and "ответьте игроку" in res.json()["detail"]
    assert _intervals(jenv, fresh.id) == []


def test_question_requires_an_open_shift_and_own_ticket(jenv):
    client = jenv["client"]
    make_user(client, "cm_other", name="Другой")
    as_user(client, "cm_other")
    assert ask(jenv).status_code == 403  # тикет закреплён за другим
    client.post("/api/shift/close")
    assert ask(jenv).status_code == 403  # смена закрыта


def test_question_length_and_flag(jenv):
    assert ask(jenv, text="x" * 2001).status_code == 422
    assert ask(jenv, text="   ").status_code == 422
    jenv["client"].app.state.settings.set("judge_requests_enabled", False)
    res = ask(jenv)
    assert res.status_code == 409 and "выключены" in res.json()["detail"]


def test_double_click_returns_the_same_question(jenv):
    idem = key()
    first = ask(jenv, idem=idem)
    second = ask(jenv, idem=idem)
    assert first.status_code == second.status_code == 201
    assert second.json()["created"] is False
    assert first.json()["request"]["id"] == second.json()["request"]["id"]
    assert len(_intervals(jenv)) == 1


def test_only_one_open_question_per_ticket_even_in_parallel(jenv):
    judge = jenv["judge"]
    barrier = threading.Barrier(4)
    outcomes = []

    def go(i):
        barrier.wait()
        try:
            judge.create(jenv["ticket"].id, jenv["cm"]["id"], f"вопрос {i}", f"par-{i:06d}")
            outcomes.append("ok")
        except Exception as exc:
            outcomes.append(getattr(exc, "code", str(exc)))

    threads = [threading.Thread(target=go, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert outcomes.count("ok") == 1 and outcomes.count("already_open") == 3
    assert len(_intervals(jenv)) == 1


# ------------------------------------------------------------- ответ
def test_answer_closes_the_wait_and_notifies_the_cm(jenv):
    request = ask(jenv).json()["request"]
    jenv["clock"].advance(minutes=40)
    res = answer(jenv, request["id"])
    assert res.status_code == 200
    [interval] = _intervals(jenv)
    assert interval["end_reason"] == "answered"
    assert interval["ended_at_utc"] == res.json()["answer"]["created_at_utc"]
    gap = datetime.fromisoformat(interval["ended_at_utc"]) - datetime.fromisoformat(interval["started_at_utc"])
    assert gap == timedelta(minutes=40)
    notes = jenv["client"].get("/api/judge-requests/notifications").json()
    assert notes["unread"] == 1 and notes["notifications"][0]["kind"] == "answer"


def test_two_judges_answer_at_once_only_one_wins(jenv):
    request = ask(jenv).json()["request"]
    other = make_user(jenv["client"], "judge_two", role="judge")
    judge = jenv["judge"]
    barrier = threading.Barrier(2)
    results = []

    def go(judge_id, text):
        barrier.wait()
        try:
            judge.answer(request["id"], judge_id, text)
            results.append("ok")
        except Exception as exc:
            results.append(exc.code)

    threads = [threading.Thread(target=go, args=(jid, f"ответ {jid}"))
               for jid in (jenv["referee"]["id"], other["id"])]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == ["already_answered", "ok"]
    assert len(row(jenv, "SELECT * FROM judge_answers")) == 1


def test_answer_racing_cancel_leaves_one_consistent_outcome(jenv):
    request = ask(jenv).json()["request"]
    judge = jenv["judge"]
    cm_user = type("U", (), {"id": jenv["cm"]["id"], "role": "cm"})()
    barrier = threading.Barrier(2)
    results = []

    def do_answer():
        barrier.wait()
        try:
            judge.answer(request["id"], jenv["referee"]["id"], "ответ")
            results.append("answered")
        except Exception as exc:
            results.append(exc.code)

    def do_cancel():
        barrier.wait()
        try:
            judge.cancel(request["id"], cm_user, "уже не нужно")
            results.append("cancelled")
        except Exception as exc:
            results.append(exc.code)

    for t in (threads := [threading.Thread(target=do_answer), threading.Thread(target=do_cancel)]):
        t.start()
    for t in threads:
        t.join()
    final = row(jenv, "SELECT status FROM judge_requests")[0]["status"]
    assert final in ("answered", "cancelled") and final in results
    [interval] = _intervals(jenv)
    assert interval["ended_at_utc"] is not None and interval["end_reason"] == final


def test_judge_answers_hours_later_after_the_cm_shift_ended(jenv):
    client = jenv["client"]
    request = ask(jenv).json()["request"]
    client.post("/api/shift/close")
    jenv["clock"].advance(hours=5)
    assert answer(jenv, request["id"]).status_code == 200
    [interval] = _intervals(jenv)
    seconds = (datetime.fromisoformat(interval["ended_at_utc"])
               - datetime.fromisoformat(interval["started_at_utc"])).total_seconds()
    assert seconds == 5 * 3600


def test_handover_does_not_touch_the_wait(jenv):
    client = jenv["client"]
    request = ask(jenv).json()["request"]
    client.app.state.service.tickets.hand_over_shift(datetime.now(timezone.utc).isoformat())
    [interval] = _intervals(jenv)
    assert interval["ended_at_utc"] is None
    # Подхватил другой менеджер — ответ судьи уведомит и автора, и нового.
    new_cm = make_user(client, "cm_night")
    as_user(client, "cm_night")
    client.post(f"/api/tickets/{jenv['ticket'].id}/claim")
    jenv["clock"].advance(minutes=10)
    answer(jenv, request["id"])
    recipients = {r["user_id"] for r in row(jenv, "SELECT user_id FROM judge_notifications WHERE kind = 'answer'")}
    assert recipients == {jenv["cm"]["id"], new_cm["id"]}


# ------------------------------------------------------------- отмена и закрытие
def test_ticket_with_open_question_cannot_be_closed_until_cancelled(jenv):
    client = jenv["client"]
    request = ask(jenv).json()["request"]
    res = client.post(f"/api/tickets/{jenv['ticket'].id}/close")
    assert res.status_code == 409 and "судей" in res.json()["detail"]
    assert client.post(f"/api/tickets/{jenv['ticket'].id}/discard").status_code == 409

    assert client.post(f"/api/judge-requests/{request['id']}/cancel", json={"reason": ""}).status_code == 422
    jenv["clock"].advance(minutes=3)
    assert client.post(f"/api/judge-requests/{request['id']}/cancel",
                       json={"reason": "игрок сам разобрался"}).status_code == 200
    [interval] = _intervals(jenv)
    assert interval["end_reason"] == "cancelled"
    assert client.post(f"/api/tickets/{jenv['ticket'].id}/close").status_code == 200
    # Отмена не стирает историю.
    assert row(jenv, "SELECT status, cancellation_reason FROM judge_requests")[0] == \
        {"status": "cancelled", "cancellation_reason": "игрок сам разобрался"}
    assert answer(jenv, request["id"]).status_code == 409


def test_closed_ticket_gets_no_new_question(jenv):
    client = jenv["client"]
    client.post(f"/api/tickets/{jenv['ticket'].id}/close")
    assert ask(jenv).status_code == 409


def test_someone_else_cannot_cancel(jenv):
    client = jenv["client"]
    request = ask(jenv).json()["request"]
    make_user(client, "cm_x")
    as_user(client, "cm_x")
    assert client.post(f"/api/judge-requests/{request['id']}/cancel",
                       json={"reason": "просто так"}).status_code == 403


# ------------------------------------------------------------- уточнение
def test_clarification_is_a_new_round_with_its_own_wait(jenv):
    client = jenv["client"]
    first = ask(jenv).json()["request"]
    jenv["clock"].advance(minutes=30)
    answer(jenv, first["id"])
    jenv["clock"].advance(minutes=10)
    res = client.post(f"/api/judge-requests/{first['id']}/clarify",
                      json={"question": "А если команда опоздала по вине сервера?", "idempotency_key": key()})
    assert res.status_code == 201
    second = res.json()["request"]
    assert (second["round"], second["parent_request_id"]) == (2, first["id"])
    jenv["clock"].advance(minutes=30)
    answer(jenv, second["id"])

    waits = _intervals(jenv)
    assert [w["source_id"] for w in waits] == [first["id"], second["id"]]
    assert all(w["ended_at_utc"] for w in waits)
    # Первоначальный ответ не перезаписан.
    assert len(row(jenv, "SELECT * FROM judge_answers")) == 2


def test_clarify_needs_an_answered_question(jenv):
    first = ask(jenv).json()["request"]
    res = jenv["client"].post(f"/api/judge-requests/{first['id']}/clarify",
                              json={"question": "ещё", "idempotency_key": key()})
    assert res.status_code == 409


# ------------------------------------------------------------- время
def _t(minutes):
    return (datetime(2026, 10, 14, 10, 0, tzinfo=timezone.utc) + timedelta(minutes=minutes)).isoformat()


def _wait(i, start, end):
    return {"id": i, "source_id": i, "interval_type": "judge_wait", "started_at_utc": _t(start),
            "ended_at_utc": _t(end) if end is not None else None, "end_reason": "answered"}


def test_breakdown_example_from_the_spec():
    """10:00 создан, 10:04 вопрос, 10:44 ответ, 10:49 закрыт → 49, 40, 9 минут."""
    result = compute_breakdown(_t(0), _t(49), [_wait(1, 4, 44)], datetime.now(timezone.utc))
    assert (result["lifetime_seconds"], result["judge_wait_seconds"], result["net_seconds"]) == (49 * 60, 40 * 60, 9 * 60)
    assert result["provisional"] is False


def test_breakdown_sums_sequential_and_merges_overlapping_pauses():
    seq = compute_breakdown(_t(0), _t(100), [_wait(1, 20, 50), _wait(2, 60, 90)], datetime.now(timezone.utc))
    assert seq["judge_wait_seconds"] == 60 * 60
    overlap = compute_breakdown(_t(0), _t(100), [_wait(1, 20, 50), _wait(2, 40, 70)], datetime.now(timezone.utc))
    assert overlap["judge_wait_seconds"] == 50 * 60  # 20–70, а не 30+30


def test_breakdown_with_open_pause_is_provisional():
    now = datetime(2026, 10, 14, 11, 0, tzinfo=timezone.utc)
    result = compute_breakdown(_t(0), None, [_wait(1, 30, None)], now)
    assert result["provisional"] and result["open_pauses"] == 1
    assert (result["lifetime_seconds"], result["judge_wait_seconds"]) == (3600, 1800)


def test_time_breakdown_api_and_restart(jenv):
    client = jenv["client"]
    request = ask(jenv).json()["request"]
    # «Перезапуск»: новый сервис на той же базе видит открытую паузу.
    from app.services.judge import JudgeService
    from app.storage.judge import JudgeRepository

    state = client.app.state
    restarted = JudgeService(JudgeRepository(state.db), state.settings, clock=jenv["clock"])
    jenv["clock"].advance(minutes=15)
    restarted.answer(request["id"], jenv["referee"]["id"], "решение")
    data = client.get(f"/api/tickets/{jenv['ticket'].id}/time-breakdown").json()
    assert data["judge_wait_seconds"] == 15 * 60 and data["open_pauses"] == 0


# ------------------------------------------------------------- KPI не меняется
def test_old_kpi_and_shift_report_ignore_judge_waits(jenv):
    client = jenv["client"]
    request = ask(jenv).json()["request"]
    jenv["clock"].advance(minutes=40)
    answer(jenv, request["id"])
    report = client.post("/api/shift/close").json()["shift"]["report"]
    assert "judge" not in str(report).lower()
    assert set(report["kpi"]) == {"total", "passed", "percent", "failed_first_response",
                                  "failed_resolution", "failures"}


def test_history_survives_ticket_purge(jenv):
    client = jenv["client"]
    request = ask(jenv).json()["request"]
    answer(jenv, request["id"])
    client.app.state.service.tickets.delete_tickets([jenv["ticket"].id])
    assert len(_intervals(jenv)) == 1
    assert row(jenv, "SELECT ticket_code FROM judge_requests")[0]["ticket_code"] == jenv["ticket"].ticket_code


def test_disabling_keeps_open_questions_answerable(jenv):
    request = ask(jenv).json()["request"]
    jenv["client"].app.state.settings.set("judge_requests_enabled", False)
    assert answer(jenv, request["id"]).status_code == 200


@pytest.mark.parametrize("bad_role", ["analyst", "manager"])
def test_other_roles_cannot_ask(jenv, bad_role):
    client = jenv["client"]
    make_user(client, f"u_{bad_role}", role=bad_role)
    as_user(client, f"u_{bad_role}", role=bad_role)
    assert ask(jenv).status_code in (401, 403, 428)


# ------------------------------------------------- исправление №2: отмена после передачи
def _cancel(client, request_id, reason="больше не нужно"):
    return client.post(f"/api/judge-requests/{request_id}/cancel", json={"reason": reason})


def _handover_to_second_cm(env):
    client = env["client"]
    client.app.state.service.tickets.hand_over_shift(datetime.now(timezone.utc).isoformat())
    second = make_user(client, "cm_olga", name="Ольга")
    as_user(client, "cm_olga")
    assert client.post(f"/api/tickets/{env['ticket'].id}/claim").status_code == 200
    return second


def _snapshot(env):
    return (row(env, "SELECT status, cancelled_at_utc, cancelled_by FROM judge_requests"),
            row(env, "SELECT ended_at_utc, end_reason FROM ticket_time_intervals"),
            row(env, "SELECT event FROM judge_events WHERE event = 'cancelled'"))


def test_former_owner_cannot_cancel_after_handover(jenv):
    client = jenv["client"]
    request = ask(jenv).json()["request"]
    _handover_to_second_cm(jenv)
    before = _snapshot(jenv)
    as_user(client, "cm_artem")
    assert _cancel(client, request["id"]).status_code == 403
    assert _snapshot(jenv) == before
    assert before[1] == [{"ended_at_utc": None, "end_reason": None}]


def test_new_owner_cancels_after_handover(jenv):
    client = jenv["client"]
    request = ask(jenv).json()["request"]
    second = _handover_to_second_cm(jenv)
    jenv["clock"].advance(minutes=7)
    assert _cancel(client, request["id"], "игрок сам разобрался").status_code == 200
    [interval] = _intervals(jenv)
    assert (interval["end_reason"], interval["ended_by_user_id"]) == ("cancelled", second["id"])
    seconds = (datetime.fromisoformat(interval["ended_at_utc"])
               - datetime.fromisoformat(interval["started_at_utc"])).total_seconds()
    assert seconds == 7 * 60
    assert row(jenv, "SELECT cancelled_by, cancellation_reason FROM judge_requests")[0] == \
        {"cancelled_by": second["id"], "cancellation_reason": "игрок сам разобрался"}
    # Второй раз — не отменяется, интервал не закрывается дважды.
    assert _cancel(client, request["id"]).status_code == 409
    assert len(_intervals(jenv)) == 1


def test_supervisor_cancels_even_after_ticket_purge(jenv):
    from tests.judge_support import SUPERUSER, SUPERUSER_PASSWORD, login

    client = jenv["client"]
    request = ask(jenv).json()["request"]
    client.app.state.service.tickets.delete_tickets([jenv["ticket"].id])
    assert _cancel(client, request["id"]).status_code == 403  # тикета нет — КМ не может
    client.post("/api/auth/logout")
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    assert _cancel(client, request["id"], "тикет удалён по сроку").status_code == 200
    assert _intervals(jenv)[0]["end_reason"] == "cancelled"
    assert row(jenv, "SELECT event FROM judge_events WHERE event = 'cancelled'") == [{"event": "cancelled"}]


# ------------------------------------------------- исправление №6: нумерация
def _numbers(env):
    return [(r["question_no"], r["clarification_no"]) for r in
            row(env, "SELECT question_no, clarification_no FROM judge_requests ORDER BY id")]


def test_questions_and_clarifications_are_numbered_unambiguously(jenv):
    client = jenv["client"]
    q1 = ask(jenv).json()["request"]
    answer(jenv, q1["id"])
    c1 = client.post(f"/api/judge-requests/{q1['id']}/clarify",
                     json={"question": "уточнение", "idempotency_key": key()}).json()["request"]
    answer(jenv, c1["id"])
    q2 = ask(jenv, text="Другой вопрос").json()["request"]
    answer(jenv, q2["id"])
    client.post(f"/api/judge-requests/{q2['id']}/clarify",
                json={"question": "уточнение 2", "idempotency_key": key()})
    assert _numbers(jenv) == [(1, 0), (1, 1), (2, 0), (2, 1)]


def test_numbering_continues_after_restart(jenv):
    from app.services.judge import JudgeService
    from app.storage.judge import JudgeRepository

    q1 = ask(jenv).json()["request"]
    answer(jenv, q1["id"])
    state = jenv["client"].app.state
    restarted = JudgeService(JudgeRepository(state.db), state.settings, clock=jenv["clock"])
    request, _ = restarted.create(jenv["ticket"].id, jenv["cm"]["id"], "после перезапуска", key())
    assert (request["question_no"], request["clarification_no"]) == (2, 0)


def test_migration_numbers_existing_history(tmp_path):
    """Обновление базы, где вопросы уже есть: самостоятельные по порядку
    создания, уточнения — номером своего вопроса. Тексты и время не меняются."""
    import sqlite3

    from app.storage.db import MIGRATIONS_DIR, Database

    path = tmp_path / "app.db"
    conn = sqlite3.connect(path)
    for migration in sorted(MIGRATIONS_DIR.glob("*.sql")):
        if migration.name >= "058":
            break
        try:
            conn.executescript(migration.read_text(encoding="utf-8"))
        except sqlite3.OperationalError as exc:
            assert "duplicate column" in str(exc).lower()
    rows = [  # id, ticket, parent, round, created
        (1, 10, None, 1, "2026-10-01T10:00:00+00:00"),
        (2, 10, 1, 2, "2026-10-01T11:00:00+00:00"),
        (3, 10, None, 1, "2026-10-01T12:00:00+00:00"),
        (4, 20, None, 1, "2026-10-01T09:00:00+00:00"),
        (5, 10, 2, 3, "2026-10-01T13:00:00+00:00"),
    ]
    for rid, ticket, parent, rnd, created in rows:
        conn.execute(
            "INSERT INTO judge_requests (id, ticket_id, tournament, cm_id, parent_request_id, round, question_text, "
            "status, created_at_utc, updated_at_utc) VALUES (?, ?, 'super_mixer', 1, ?, ?, ?, 'answered', ?, ?)",
            (rid, ticket, parent, rnd, f"текст {rid}", created, created),
        )
    conn.commit()
    conn.close()

    db = Database(path)
    db.initialize()
    db.initialize()
    with db.connect() as c:
        got = {r["id"]: (r["question_no"], r["clarification_no"], r["question_text"], r["created_at_utc"])
               for r in c.execute("SELECT * FROM judge_requests")}
    assert {k: v[:2] for k, v in got.items()} == {1: (1, 0), 2: (1, 1), 3: (2, 0), 4: (1, 0), 5: (1, 2)}
    assert got[3][2:] == ("текст 3", "2026-10-01T12:00:00+00:00")
