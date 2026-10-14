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
