"""Telegram: привязка комментария к правильному чату и опросу.

message_id в Telegram уникален только внутри чата: у двух игроков одного
бота приглашения могут иметь одинаковый номер.
"""
from __future__ import annotations

from datetime import datetime, timezone

from app.models import InboundMessage
from app.services.csat import vote_id
from tests.conftest import approve_player
from tests.csat_support import (  # noqa: F401 - env — фикстура
    close, env, responses, survey_of,
)


def _tg_ticket(client, user_id: str, chat_id: int, *, tournament="super_mixer", source="bot_dm",
               ref=None, msg="1"):
    if tournament == "super_mixer":
        approve_player(client, user_id, tournament=tournament)
    return client.app.state.service.ingest_inbound(InboundMessage(
        platform="telegram", external_user_id=user_id, display_name=f"u{user_id}",
        conversation_ref=ref or {"chat_id": chat_id}, text="вопрос", external_message_id=f"{user_id}-{msg}",
        tournament=tournament, source=source, sent_at=datetime(2026, 7, 16, 10, 0, tzinfo=timezone.utc),
    ))


def _survey_sent(env, ticket):
    assert close(env["client"], ticket.id).status_code == 200
    env["csat"].run_once()
    return survey_of(env, ticket.id)


def _vote(env, survey, score, user, chat, tournament="super_mixer", cb=None):
    return env["csat"].handle_telegram_callback(tournament, {
        "id": cb or f"cb-{survey['id']}", "from": {"id": int(user)}, "data": vote_id(survey["token"], score),
        "message": {"message_id": int(survey["message_id"]), "chat": {"id": chat}},
    })


def _reply(env, user, chat, prompt_id, text, tournament="super_mixer", msg_id=900):
    return env["csat"].handle_telegram_message(tournament, {
        "message_id": msg_id, "from": {"id": int(user)}, "chat": {"id": chat, "type": "private"},
        "text": text, "reply_to_message": {"message_id": int(prompt_id)},
    })


def _comment_of(env, survey):
    return env["csat"].repo.response_for(survey["id"])["comment"]


def test_same_prompt_id_in_two_chats_goes_to_the_right_survey(env):
    """Регресс: поиск по одному message_id отдавал последний опрос и
    комментарий первого игрока молча терялся."""
    client = env["client"]
    first = _survey_sent(env, _tg_ticket(client, "42", 555))
    second = _survey_sent(env, _tg_ticket(client, "43", 556))
    for survey, user, chat in ((first, "42", 555), (second, "43", 556)):
        env["tg"].next_message_id = 777  # одинаковый номер приглашения в обоих чатах
        assert _vote(env, survey, 2, user, chat)
    assert {p["message_id"] for p in env["tg"].prompts} == {"777"}

    assert _reply(env, "42", 555, 777, "долго ждал") is True
    assert _reply(env, "43", 556, 777, "грубый ответ") is True

    assert _comment_of(env, first) == "долго ждал"
    assert _comment_of(env, second) == "грубый ответ"
    tickets = client.app.state.service.tickets
    assert tickets.get_open_for_user("telegram", "42") is None
    assert tickets.get_open_for_user("telegram", "43") is None


def test_someone_cannot_comment_on_another_players_survey(env):
    client = env["client"]
    group = {"chat_id": -1001, "reply_to_message_id": 50, "message_thread_id": 7}
    survey = _survey_sent(env, _tg_ticket(client, "42", -1001, source="channel_comment", ref=group))
    assert _vote(env, survey, 3, "42", -1001)
    prompt = env["tg"].prompts[0]
    assert prompt["force_reply"] is True and prompt["ref"] == group  # ответ в той же ветке обсуждения

    assert _reply(env, "43", -1001, prompt["message_id"], "чужой") is False
    assert _comment_of(env, survey) is None


def test_bots_of_different_tournaments_do_not_mix_comments(env):
    client = env["client"]
    winline = _survey_sent(env, _tg_ticket(client, "42", 555, msg="a"))
    env["tg"].next_message_id = 888
    assert _vote(env, winline, 1, "42", 555)

    assert _reply(env, "42", 555, 888, "не тот бот", tournament="mixer_cup") is False
    assert _comment_of(env, winline) is None
    assert _reply(env, "42", 555, 888, "тот бот") is True
    assert _comment_of(env, winline) == "тот бот"


def test_channel_direct_topic_comment_without_force_reply(env):
    client = env["client"]
    ref = {"chat_id": -2002, "direct_messages_topic_id": 31}
    survey = _survey_sent(env, _tg_ticket(client, "42", -2002, source="channel_direct", ref=ref))
    assert env["tg"].surveys[0]["ref"] == ref
    assert _vote(env, survey, 4, "42", -2002)
    prompt = env["tg"].prompts[0]
    assert prompt["force_reply"] is False and prompt["ref"] == ref
    assert _reply(env, "42", -2002, prompt["message_id"], "медленно") is True
    assert _comment_of(env, survey) == "медленно"


def test_late_or_repeated_comment_is_an_ordinary_message(env):
    client = env["client"]
    survey = _survey_sent(env, _tg_ticket(client, "42", 555))
    assert _vote(env, survey, 2, "42", 555)
    prompt = env["tg"].prompts[0]["message_id"]
    assert _reply(env, "42", 555, prompt, "первый") is True
    assert _reply(env, "42", 555, prompt, "второй", msg_id=901) is False  # уже получен
    assert _comment_of(env, survey) == "первый"

    other = _survey_sent(env, _tg_ticket(client, "44", 557))
    assert _vote(env, other, 2, "44", 557)
    env["clock"].advance(minutes=11)
    assert _reply(env, "44", 557, env["tg"].prompts[-1]["message_id"], "поздно") is False
    assert _comment_of(env, other) is None


def test_reply_to_a_different_message_is_not_a_comment(env):
    survey = _survey_sent(env, _tg_ticket(env["client"], "42", 555))
    assert _vote(env, survey, 2, "42", 555)
    assert _reply(env, "42", 555, int(survey["message_id"]), "это на карточку") is False
    assert _reply(env, "42", 555, 12345, "куда-то ещё") is False
    assert _comment_of(env, survey) is None


def test_force_reply_failure_keeps_the_vote(env):
    env["tg"].prompt_fail = TimeoutError()
    survey = _survey_sent(env, _tg_ticket(env["client"], "42", 555))
    assert _vote(env, survey, 1, "42", 555)
    assert [r["score"] for r in responses(env)] == [1]
    env["clock"].advance(minutes=11)
    env["csat"].run_once()
    assert survey_of(env, survey["ticket_id"])["comment_state"] == "expired"


def test_survey_created_before_migration_is_still_matched(env):
    """Опросы без chat_id (до миграции 055) находятся через адрес разговора."""
    survey = _survey_sent(env, _tg_ticket(env["client"], "42", 555))
    assert _vote(env, survey, 2, "42", 555)
    with env["client"].app.state.db.connect() as conn:
        conn.execute("UPDATE csat_surveys SET chat_id = NULL WHERE id = ?", (survey["id"],))
    assert _reply(env, "42", 555, env["tg"].prompts[0]["message_id"], "старый") is True
    assert _comment_of(env, survey) == "старый"


def test_ordinary_message_after_close_opens_a_new_ticket(env):
    client = env["client"]
    survey = _survey_sent(env, _tg_ticket(client, "42", 555))
    assert _vote(env, survey, 3, "42", 555)
    raw = {"message_id": 950, "from": {"id": 42}, "chat": {"id": 555, "type": "private"}, "text": "новый вопрос"}
    assert env["csat"].handle_telegram_message("super_mixer", raw) is False
    _tg_ticket(client, "42", 555, msg="2")
    assert client.app.state.service.tickets.get_open_for_user("telegram", "42") is not None


def test_migration_backfills_chat_id(tmp_path):
    """Обновление существующей базы: опросы до 055 получают chat_id из адреса."""
    import sqlite3

    from app.storage.db import MIGRATIONS_DIR, Database

    path = tmp_path / "app.db"
    conn = sqlite3.connect(path)
    for migration in sorted(MIGRATIONS_DIR.glob("*.sql")):
        if migration.name >= "055":
            break
        try:
            conn.executescript(migration.read_text(encoding="utf-8"))
        except sqlite3.OperationalError as exc:
            assert "duplicate column" in str(exc).lower()
    conn.execute(
        "INSERT INTO csat_surveys (token, episode_key, ticket_id, platform, tournament, external_user_id, "
        "cm_id, closed_at_utc, created_at_utc, conversation_ref) "
        "VALUES ('abcdefghij', '1:x', 1, 'telegram', 'super_mixer', '42', 1, 'x', 'x', '{\"chat_id\": -100777}')"
    )
    conn.commit()
    conn.close()

    db = Database(path)
    db.initialize()
    db.initialize()
    with db.connect() as c:
        assert c.execute("SELECT chat_id FROM csat_surveys").fetchone()[0] == "-100777"
        assert c.execute("SELECT COUNT(*) FROM ticket_send_ops").fetchone()[0] == 0
