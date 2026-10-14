"""Служебная Telegram-группа судей — только через mock-транспорт и поддельные
updates. Ни одного обращения к настоящему Telegram."""
from __future__ import annotations

import urllib.error
from datetime import datetime

from app.channels.telegram import TelegramPoller
from app.services.judge import mock_reply
from tests.judge_support import (  # noqa: F401 - jenv — фикстура
    GROUP, OTHER_GROUP, answer, as_user, ask, jenv, row,
)


def _publish(env):
    return env["judge"].run_once()


def _answered(env, text="Техническое поражение по пункту 6.3"):
    request = ask(env).json()["request"]
    _publish(env)
    env["clock"].advance(minutes=24)
    answer(env, request["id"], text)
    _publish(env)
    return request


def _answer_message(env):
    return next(m for m in env["mock"].sent if "Ответ судьи" in m["text"])


def test_question_and_answer_are_published_as_a_thread(jenv):
    request = _answered(jenv)
    question, reply = jenv["mock"].sent
    assert question["chat_id"] == GROUP and "Новый вопрос судьям" in question["text"]
    assert jenv["ticket"].ticket_code in question["text"] and "Артём" in question["text"]
    assert "Ann" not in question["text"]  # ни имени игрока, ни переписки
    assert reply["reply_to"] == question["message_id"]
    assert "Михаил" in reply["text"] and "24 мин" in reply["text"]
    links = row(jenv, "SELECT chat_id, message_id, message_type FROM judge_telegram_messages ORDER BY id")
    assert [lk["message_type"] for lk in links] == ["question", "judge_answer"]
    assert row(jenv, "SELECT state FROM judge_outbox WHERE judge_request_id = ?", request["id"]) == \
        [{"state": "sent"}, {"state": "sent"}]


def test_user_text_is_escaped_for_telegram_html(jenv):
    ask(jenv, text="<b>жирный</b> & <script>")
    _publish(jenv)
    assert "&lt;b&gt;жирный&lt;/b&gt; &amp; &lt;script&gt;" in jenv["mock"].sent[0]["text"]


def test_wait_does_not_depend_on_publication(jenv):
    jenv["mock"].fail = urllib.error.URLError("нет сети")
    request = ask(jenv).json()["request"]
    _publish(jenv)
    [interval] = row(jenv, "SELECT * FROM ticket_time_intervals")
    assert interval["started_at_utc"] == request["created_at_utc"]
    assert row(jenv, "SELECT state FROM judge_outbox")[0]["state"] == "pending"
    # Судья отвечает через веб, Telegram лежит — ответ сохранён, пауза закрыта.
    assert answer(jenv, request["id"]).status_code == 200
    assert row(jenv, "SELECT ended_at_utc FROM ticket_time_intervals")[0]["ended_at_utc"]


def test_reply_to_judge_answer_becomes_a_remark(jenv):
    request = _answered(jenv)
    target = _answer_message(jenv)
    update = mock_reply(GROUP, target["message_id"], text="Там другой пункт регламента", message_id=777)
    assert jenv["judge"].handle_telegram_message("super_mixer", update) is True

    [remark] = row(jenv, "SELECT * FROM judge_remarks")
    assert remark["judge_request_id"] == request["id"] and remark["remark_text"] == "Там другой пункт регламента"
    assert remark["author_display_name"] == "Наблюдатель"
    # Адресат — автор ответа; новой паузы нет, ответ не изменён.
    notes = row(jenv, "SELECT user_id, kind FROM judge_notifications WHERE kind = 'remark'")
    assert notes == [{"user_id": jenv["referee"]["id"], "kind": "remark"}]
    assert len(row(jenv, "SELECT * FROM ticket_time_intervals")) == 1
    assert row(jenv, "SELECT answer_text FROM judge_answers")[0]["answer_text"] == "Техническое поражение по пункту 6.3"


def test_same_update_twice_is_one_remark_and_many_remarks_are_kept(jenv):
    _answered(jenv)
    target = _answer_message(jenv)["message_id"]
    first = mock_reply(GROUP, target, message_id=900)
    jenv["judge"].handle_telegram_message("super_mixer", first)
    jenv["judge"].handle_telegram_message("super_mixer", first)
    jenv["judge"].handle_telegram_message("super_mixer", mock_reply(GROUP, target, message_id=901, text="и ещё"))
    assert len(row(jenv, "SELECT * FROM judge_remarks")) == 2


def test_reply_to_anything_else_is_swallowed_without_a_remark(jenv):
    _answered(jenv)
    question = jenv["mock"].sent[0]["message_id"]
    judge = jenv["judge"]
    assert judge.handle_telegram_message("super_mixer", mock_reply(GROUP, question)) is True  # на вопрос
    assert judge.handle_telegram_message("super_mixer", mock_reply(GROUP, 424242)) is True    # на чужое
    plain = {"message_id": 5, "from": {"id": 1}, "chat": {"id": int(GROUP), "type": "supergroup"}, "text": "привет"}
    assert judge.handle_telegram_message("super_mixer", plain) is True
    assert row(jenv, "SELECT * FROM judge_remarks") == []


def test_foreign_group_and_other_bot_are_ignored(jenv):
    _answered(jenv)
    target = _answer_message(jenv)["message_id"]
    judge = jenv["judge"]
    # Тот же номер сообщения в другой группе — не наш ответ.
    assert judge.handle_telegram_message("super_mixer", mock_reply("-100555", target)) is False
    # Группа другого турнира через бот другого турнира — номер совпал, чат нет.
    assert judge.handle_telegram_message("mixer_cup", mock_reply(OTHER_GROUP, target)) is True
    assert row(jenv, "SELECT * FROM judge_remarks") == []


def test_same_message_id_in_two_groups_is_not_confused(jenv):
    _answered(jenv)
    target = _answer_message(jenv)
    with jenv["client"].app.state.db.connect() as conn:  # чужая группа, совпавший номер
        conn.execute(
            "INSERT INTO judge_telegram_messages (chat_id, message_id, tournament, judge_request_id, "
            "judge_answer_id, message_type, sent_at_utc) VALUES (?, ?, 'mixer_cup', 999, 999, 'judge_answer', 'x')",
            (OTHER_GROUP, target["message_id"]),
        )
    jenv["judge"].handle_telegram_message("super_mixer", mock_reply(GROUP, target["message_id"], message_id=1))
    [remark] = row(jenv, "SELECT judge_request_id FROM judge_remarks")
    assert remark["judge_request_id"] != 999


def test_allowlist_and_missing_username(jenv):
    _answered(jenv)
    target = _answer_message(jenv)["message_id"]
    jenv["client"].app.state.settings.set("judge_remark_allowlist", ["5001"])
    stranger = mock_reply(GROUP, target, user_id=6000, message_id=50)
    jenv["judge"].handle_telegram_message("super_mixer", stranger)
    assert row(jenv, "SELECT * FROM judge_remarks") == []
    anon = mock_reply(GROUP, target, user_id=5001, message_id=51)
    anon["from"] = {"id": 5001, "is_bot": False}
    jenv["judge"].handle_telegram_message("super_mixer", anon)
    assert row(jenv, "SELECT author_display_name FROM judge_remarks") == [{"author_display_name": None}]


def test_remark_for_inactive_judge_goes_to_all_judges(jenv):
    from tests.judge_support import make_user

    _answered(jenv)
    spare = make_user(jenv["client"], "judge_spare", role="judge")
    with jenv["client"].app.state.db.connect() as conn:
        conn.execute("UPDATE users SET is_active = 0 WHERE id = ?", (jenv["referee"]["id"],))
    jenv["judge"].handle_telegram_message("super_mixer", mock_reply(GROUP, _answer_message(jenv)["message_id"]))
    assert [r["user_id"] for r in row(jenv, "SELECT user_id FROM judge_notifications WHERE kind = 'remark'")] \
        == [spare["id"]]


def test_judge_sees_and_acknowledges_the_remark(jenv):
    client = jenv["client"]
    request = _answered(jenv)
    jenv["judge"].handle_telegram_message("super_mixer", mock_reply(GROUP, _answer_message(jenv)["message_id"]))
    as_user(client, "judge_misha", role="judge")
    assert [r["id"] for r in client.get("/api/judge-requests?view=remarks").json()["requests"]] == [request["id"]]
    detail = client.get(f"/api/judge-requests/{request['id']}").json()
    [remark] = detail["request"]["remarks"]
    assert client.post(f"/api/judge-remarks/{remark['id']}/acknowledge").json()["acknowledged"] is True
    assert client.get("/api/judge-requests/notifications").json()["unread"] == 0


def test_poller_routes_group_messages_before_tickets(jenv):
    """Через настоящий поллер: служебный реплай не создаёт тикет и не
    попадает в комментарии под постом."""
    _answered(jenv)
    target = _answer_message(jenv)["message_id"]
    state = jenv["client"].app.state
    seen = []

    class Client:
        def answer_callback_query(self, *_a, **_k):
            pass

    poller = TelegramPoller(
        Client(), on_message=seen.append, tournament="super_mixer",
        intercept=lambda t, m: state.judge.handle_telegram_message(t, m) or state.csat.handle_telegram_message(t, m),
    )
    poller._handle({"update_id": 1, "message": mock_reply(GROUP, target, message_id=321)})
    poller._handle({"update_id": 2, "message": {"message_id": 322, "from": {"id": 9}, "text": "флуд",
                                                "chat": {"id": int(GROUP), "type": "supergroup"}}})
    assert seen == []
    assert len(row(jenv, "SELECT * FROM judge_remarks")) == 1


def test_unknown_publication_result_is_not_retried_blindly(jenv):
    jenv["mock"].fail = TimeoutError()
    ask(jenv)
    _publish(jenv)
    _publish(jenv)
    [job] = row(jenv, "SELECT state, attempts FROM judge_outbox")
    assert job == {"state": "unknown", "attempts": 1}


def test_crashed_publication_recovers_as_unknown(jenv):
    ask(jenv)
    judge = jenv["judge"]
    now = jenv["clock"].now
    judge.repo.claim_outbox(now.isoformat(), now.isoformat())  # «упали» после захвата
    jenv["clock"].advance(minutes=5)
    judge.run_once()
    assert row(jenv, "SELECT state FROM judge_outbox")[0]["state"] == "unknown"
    assert jenv["mock"].sent == []


def test_failed_publication_can_be_retried_by_supervisor(jenv):
    from tests.judge_support import SUPERUSER, SUPERUSER_PASSWORD, login

    client = jenv["client"]
    jenv["mock"].fail = urllib.error.HTTPError("u", 403, "forbidden", {}, None)
    ask(jenv)
    _publish(jenv)
    [job] = row(jenv, "SELECT id, state FROM judge_outbox")
    assert job["state"] == "failed"
    client.post("/api/auth/logout")
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    assert client.get("/api/judge-requests/settings").json()["problems"][0]["id"] == job["id"]
    jenv["mock"].fail = None
    assert client.post(f"/api/judge-requests/outbox/{job['id']}/retry").status_code == 200
    _publish(jenv)
    assert row(jenv, "SELECT state FROM judge_outbox")[0]["state"] == "sent"


def test_forum_topic_is_respected(jenv):
    from tests.conftest import seed_ticket

    client = jenv["client"]
    cup = seed_ticket(client, user_id="61", msg_id="c", tournament="mixer_cup")
    client.post(f"/api/tickets/{cup.id}/claim")
    client.post(f"/api/tickets/{cup.id}/reply", json={"text": "смотрим"})
    ask(jenv, ticket_id=cup.id)
    _publish(jenv)
    [message] = jenv["mock"].sent
    assert (message["chat_id"], message["thread_id"]) == (OTHER_GROUP, 7)


def test_off_mode_never_calls_any_transport(client):
    """Предохранитель: даже при включённых в панели флагах без mock/live в
    окружении служебные сообщения никуда не уходят."""
    state = client.app.state
    state.settings.set("judge_telegram_enabled", True)
    state.settings.set("judge_telegram_chats", {"super_mixer": {"chat_id": GROUP}})
    assert state.judge.transport is None
    assert state.judge.run_once(datetime.now().astimezone())["published"] == 0


def test_mock_endpoints_simulate_a_reply_end_to_end(jenv):
    from tests.judge_support import SUPERUSER, SUPERUSER_PASSWORD, login

    client = jenv["client"]
    _answered(jenv)
    target = _answer_message(jenv)["message_id"]
    client.post("/api/auth/logout")
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    log = client.get("/api/judge-requests/mock/telegram").json()["sent"]
    assert len(log) == 2
    res = client.post("/api/judge-requests/mock/telegram-update",
                      json={"tournament": "super_mixer", "update": {"message": mock_reply(GROUP, target)}})
    assert res.json()["consumed"] is True
    assert len(row(jenv, "SELECT * FROM judge_remarks")) == 1
