"""Судейский контур через API: очередь, узкий контекст обращения, права,
уведомления, настройки."""
from __future__ import annotations

from tests.judge_support import (  # noqa: F401 - jenv — фикстура
    SUPERUSER, SUPERUSER_PASSWORD, answer, as_user, ask, jenv, login, make_user, row, seed_ticket,
)


def _as_judge(env):
    as_user(env["client"], "judge_misha", role="judge")


def test_judge_sees_the_queue_and_a_narrow_ticket_context(jenv):
    client = jenv["client"]
    request = ask(jenv).json()["request"]
    _as_judge(jenv)

    queue = client.get("/api/judge-requests?view=new").json()["requests"]
    assert [q["id"] for q in queue] == [request["id"]] and queue[0]["unread"] == 1
    detail = client.get(f"/api/judge-requests/{request['id']}").json()
    ticket = detail["ticket"]
    assert ticket["ticket_code"] == jenv["ticket"].ticket_code
    assert [m["text"] for m in ticket["messages"]] == ["hi", "Разбираемся"]
    assert all("media_id" not in a for m in ticket["messages"] for a in m["attachments"])
    # Открыл — вопрос больше не «новый», уведомление прочитано.
    assert client.get("/api/judge-requests?view=new").json()["requests"] == []
    assert client.get("/api/judge-requests/notifications").json()["unread"] == 0


def test_judge_has_no_access_to_ordinary_tickets(jenv):
    client = jenv["client"]
    other = seed_ticket(client, user_id="88", msg_id="z")
    ask(jenv)
    _as_judge(jenv)
    for path in (f"/api/tickets/{jenv['ticket'].id}", f"/api/tickets/{other.id}", "/api/tickets",
                 f"/api/tickets/{other.id}/judge-requests", "/api/media/anything"):
        assert client.get(path).status_code == 403, path
    assert client.post(f"/api/tickets/{jenv['ticket'].id}/reply", json={"text": "x"}).status_code == 403
    assert client.post(f"/api/tickets/{jenv['ticket'].id}/close").status_code == 403
    assert client.post(f"/api/tickets/{jenv['ticket'].id}/claim").status_code == 403
    assert client.get("/api/judge-requests/999").status_code == 404


def test_judge_answer_appears_in_the_cm_ticket(jenv):
    client = jenv["client"]
    request = ask(jenv).json()["request"]
    answer(jenv, request["id"], "Решение: переигровка")
    block = client.get(f"/api/tickets/{jenv['ticket'].id}/judge-requests").json()
    [item] = block["requests"]
    assert item["status"] == "answered" and item["answer"]["answer_text"] == "Решение: переигровка"
    assert item["answer"]["judge_name"] == "Михаил"
    # Блок открыт — уведомление прочитано.
    assert client.get("/api/judge-requests/notifications").json()["unread"] == 0


def test_superuser_watches_but_cannot_answer_or_ask(jenv):
    client = jenv["client"]
    request = ask(jenv).json()["request"]
    client.post("/api/auth/logout")
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    assert client.get("/api/judge-requests?view=all").status_code == 200
    assert client.get(f"/api/judge-requests/{request['id']}").status_code == 200
    assert client.post(f"/api/judge-requests/{request['id']}/answer", json={"answer": "x"}).status_code == 403
    assert ask(jenv).status_code == 403


def test_analyst_and_cm_have_no_judge_queue(jenv):
    client = jenv["client"]
    assert client.get("/api/judge-requests").status_code == 403  # КМ
    make_user(client, "u_analyst", role="analyst")
    as_user(client, "u_analyst", role="analyst")
    assert client.get("/api/judge-requests").status_code in (401, 403, 428)


def test_queue_filters_by_explicit_tournament(jenv):
    client = jenv["client"]
    ask(jenv)
    _as_judge(jenv)
    assert len(client.get("/api/judge-requests?view=all&request_tournament=super_mixer").json()["requests"]) == 1
    assert client.get("/api/judge-requests?view=all&request_tournament=mixer_cup").json()["requests"] == []
    # Глобальный переключатель контура панели очередь не режет.
    assert len(client.get("/api/judge-requests?view=all&tournament=mixer_cup").json()["requests"]) == 1
    assert client.get("/api/judge-requests?request_tournament=nope").status_code == 400


def test_settings_are_superuser_only_and_validated(jenv):
    client = jenv["client"]
    assert client.get("/api/judge-requests/settings").status_code == 403
    client.post("/api/auth/logout")
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    view = client.get("/api/judge-requests/settings").json()
    assert view["transport_mode"] == "mock" and "token" not in str(view).lower()
    assert client.patch("/api/judge-requests/settings",
                        json={"chats": {"nope": {"chat_id": "-100"}}}).status_code == 400
    assert client.patch("/api/judge-requests/settings", json={"remark_allowlist": ["abc"]}).status_code == 400
    assert client.patch("/api/judge-requests/settings", json={"overdue_minutes": 1}).status_code == 422
    ok = client.patch("/api/judge-requests/settings", json={"overdue_minutes": 30, "remark_allowlist": ["42"]})
    assert ok.json()["overdue_minutes"] == 30 and ok.json()["remark_allowlist"] == ["42"]


def test_feature_is_off_by_default(client):
    from app.services.judge import read_config

    config = read_config(client.app.state.settings)
    assert (config.enabled, config.telegram_enabled) == (False, False)
    assert client.app.state.judge.mode == "off" and client.app.state.judge.transport is None


def test_overdue_notifies_judges_once(jenv):
    client = jenv["client"]
    client.app.state.settings.set("judge_overdue_notify", True)
    ask(jenv)
    jenv["clock"].advance(minutes=61)
    assert jenv["judge"].run_once()["overdue"] == 1
    assert jenv["judge"].run_once()["overdue"] == 0
    kinds = [r["kind"] for r in row(jenv, "SELECT kind FROM judge_notifications WHERE user_id = ?",
                                    jenv["referee"]["id"])]
    assert kinds.count("overdue") == 1


def test_notification_belongs_to_its_owner(jenv):
    client = jenv["client"]
    ask(jenv)
    note_id = row(jenv, "SELECT id FROM judge_notifications")[0]["id"]
    assert client.post(f"/api/judge-requests/notifications/{note_id}/read").status_code == 404  # не мне
    _as_judge(jenv)
    assert client.post(f"/api/judge-requests/notifications/{note_id}/read").status_code == 200


# ------------------------------------------------- исправление №4: персональная новизна
def _new_ids(client):
    return [r["id"] for r in client.get("/api/judge-requests?view=new").json()["requests"]]


def test_new_is_personal_per_judge(jenv):
    client = jenv["client"]
    make_user(client, "judge_irina", role="judge")
    as_user(client, "cm_artem")
    request = ask(jenv).json()["request"]

    _as_judge(jenv)
    assert _new_ids(client) == [request["id"]]
    client.get(f"/api/judge-requests/{request['id']}")
    client.get(f"/api/judge-requests/{request['id']}")  # повторное открытие
    assert _new_ids(client) == []

    as_user(client, "judge_irina", role="judge")
    assert _new_ids(client) == [request["id"]]  # чужой просмотр не снимает отметку
    client.get(f"/api/judge-requests/{request['id']}")
    assert _new_ids(client) == []
    viewed = row(jenv, "SELECT actor_user_id FROM judge_events WHERE event = 'viewed'")
    assert len(viewed) == 2  # по одной отметке на судью


# ------------------------------------------------- исправление №5: подтверждение замечаний
def _remark(env):
    from app.services.judge import mock_reply

    from tests.judge_support import GROUP

    as_user(env["client"], "cm_artem")  # make_user выше разлогинил клиента
    request = ask(env).json()["request"]
    env["judge"].run_once()
    answer(env, request["id"])
    env["judge"].run_once()
    target = next(m for m in env["mock"].sent if "Ответ судьи" in m["text"])
    env["judge"].handle_telegram_message("super_mixer", mock_reply(GROUP, target["message_id"]))
    return request, row(env, "SELECT * FROM judge_remarks")[0]


def test_only_the_answer_author_acknowledges(jenv):
    client = jenv["client"]
    make_user(client, "judge_irina", role="judge")
    _request, remark = _remark(jenv)
    intervals_before = row(jenv, "SELECT * FROM ticket_time_intervals")

    as_user(client, "judge_irina", role="judge")
    assert client.post(f"/api/judge-remarks/{remark['id']}/acknowledge").status_code == 403
    assert row(jenv, "SELECT status FROM judge_remarks")[0]["status"] == "new"

    _as_judge(jenv)
    assert client.post(f"/api/judge-remarks/{remark['id']}/acknowledge").json()["acknowledged"] is True
    assert client.post(f"/api/judge-remarks/{remark['id']}/acknowledge").json()["acknowledged"] is False
    stored = row(jenv, "SELECT * FROM judge_remarks")[0]
    assert (stored["acknowledged_as"], stored["acknowledged_by"]) == ("author", jenv["referee"]["id"])
    assert stored["remark_text"] == remark["remark_text"]  # текст не тронут
    assert row(jenv, "SELECT * FROM ticket_time_intervals") == intervals_before
    assert len(row(jenv, "SELECT * FROM judge_events WHERE event = 'remark_acknowledged'")) == 1


def test_supervisor_delegates_and_the_delegate_acknowledges(jenv):
    client = jenv["client"]
    irina = make_user(client, "judge_irina", role="judge")
    _request, remark = _remark(jenv)
    as_user(client, "judge_irina", role="judge")
    # Подменить себя в запросе нельзя: полномочие только от супервайзера.
    assert client.post(f"/api/judge-remarks/{remark['id']}/delegate",
                       json={"judge_id": irina["id"], "reason": "сама себе"}).status_code == 403

    client.post("/api/auth/logout")
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    assert client.post(f"/api/judge-remarks/{remark['id']}/delegate",
                       json={"judge_id": irina["id"], "reason": "Михаил в отпуске"}).status_code == 200
    as_user(client, "judge_irina", role="judge")
    assert client.post(f"/api/judge-remarks/{remark['id']}/acknowledge").json()["acknowledged"] is True
    [event] = row(jenv, "SELECT details, actor_user_id FROM judge_events WHERE event = 'remark_acknowledged'")
    assert '"delegate"' in event["details"] and "Михаил в отпуске" in event["details"]
    assert event["actor_user_id"] == irina["id"]


def test_substitute_acknowledges_when_the_author_is_disabled(jenv):
    client = jenv["client"]
    irina = make_user(client, "judge_irina", role="judge")
    _request, remark = _remark(jenv)
    with client.app.state.db.connect() as conn:
        conn.execute("UPDATE users SET is_active = 0 WHERE id = ?", (jenv["referee"]["id"],))
    as_user(client, "judge_irina", role="judge")
    assert client.post(f"/api/judge-remarks/{remark['id']}/acknowledge").json()["acknowledged"] is True
    stored = row(jenv, "SELECT acknowledged_as, acknowledged_by FROM judge_remarks")[0]
    assert stored == {"acknowledged_as": "substitute", "acknowledged_by": irina["id"]}


def test_new_remark_after_viewing_is_a_separate_notification(jenv):
    client = jenv["client"]
    request, _remark_row = _remark(jenv)
    _as_judge(jenv)
    client.get(f"/api/judge-requests/{request['id']}")  # просмотр вопроса
    unread = client.get("/api/judge-requests/notifications").json()["notifications"]
    assert [n["kind"] for n in unread] == ["remark"]  # замечание не «прочиталось» просмотром
