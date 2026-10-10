"""Оценки поддержки (CSAT): закрытие, голос, комментарий, рейтинг, архив тредов.

Ни одного запроса в настоящие Telegram/Discord: адаптеры поддельные, время
управляется подменой часов сервиса.
"""
from __future__ import annotations

import json
import threading
import urllib.error
from datetime import datetime, timedelta, timezone

import pytest

from app.models import InboundMessage, OutboundResult
from app.services.csat import (
    ALREADY_VOTED, COMMENT_THANKS, EXPIRED, NOT_FOUND, NOT_YOURS, ThreadGone, summarize, vote_id,
)
from tests.conftest import SUPERUSER, SUPERUSER_PASSWORD, login, seed_ticket


# ---------------------------------------------------------------- fakes
class FakeTelegram:
    platform = "telegram"

    def __init__(self):
        self.sent, self.surveys, self.edits, self.prompts = [], [], [], []
        self.answers, self.closed = [], []
        self.fail: Exception | None = None
        self._n = 100

    def _id(self):
        self._n += 1
        return str(self._n)

    def send(self, ref, text, attachments=None):
        self.sent.append((ref, text))
        return OutboundResult(self._id())

    def send_media(self, ref, data, filename, mime, caption=None):
        return OutboundResult(self._id())

    def close_conversation(self, ref):
        self.closed.append(ref)

    def send_survey(self, ref, text, token):
        if self.fail is not None:
            raise self.fail
        mid = self._id()
        self.surveys.append({"ref": ref, "text": text, "token": token, "message_id": mid})
        return OutboundResult(mid)

    def edit_survey(self, ref, message_id, text, skip_token):
        self.edits.append((message_id, text, skip_token))

    def send_comment_prompt(self, ref, text, force_reply):
        mid = self._id()
        self.prompts.append({"message_id": mid, "force_reply": force_reply})
        return OutboundResult(mid)

    def answer_callback(self, callback_id, text=None):
        self.answers.append((callback_id, text))


class FakeDiscord:
    platform = "discord"

    def __init__(self):
        self.sent, self.surveys, self.archived, self.closed = [], [], [], []
        self.archive_error: Exception | None = None

    def send(self, ref, text, attachments=None):
        self.sent.append((ref, text))
        return OutboundResult("d-out")

    def close_conversation(self, ref):
        self.closed.append(ref)

    def send_survey(self, ref, text, token):
        self.surveys.append({"ref": ref, "text": text, "token": token})
        return OutboundResult(f"d-{len(self.surveys)}")

    def archive_thread(self, ref):
        if self.archive_error is not None:
            raise self.archive_error
        self.archived.append(ref["channel_id"])


class Clock:
    def __init__(self):
        self.now = datetime.now(timezone.utc)

    def __call__(self):
        return self.now

    def advance(self, **kwargs):
        self.now += timedelta(**kwargs)


@pytest.fixture()
def env(client):
    """Включённые оценки, поддельные каналы, управляемые часы, менеджер на смене."""
    adapters = client.app.state.service.adapters
    tg, dc = FakeTelegram(), FakeDiscord()
    for key in [k for k in adapters if k.startswith("telegram")] + ["telegram", "telegram:mixer_cup"]:
        adapters[key] = tg
    adapters["discord:mixer_cup"] = dc
    adapters["discord:super_mixer"] = dc
    csat = client.app.state.csat
    clock = Clock()
    csat.clock = clock
    client.app.state.settings.set("csat_enabled", True)

    cm = _make_cm(client, "cm_one", "Первый")
    login(client, "cm_one", "cm-password-1")
    return {"client": client, "tg": tg, "dc": dc, "csat": csat, "clock": clock, "cm": cm}


def _make_cm(client, username, name):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    cm = client.post("/api/cms", json={"username": username, "password": "cm-password-1",
                                        "display_name": name}).json()
    client.post("/api/auth/logout")
    return cm


def _discord_ticket(client, user_id="77", thread=9001, tournament="mixer_cup", msg="m1"):
    return client.app.state.service.ingest_inbound(InboundMessage(
        platform="discord", external_user_id=user_id, display_name="D",
        conversation_ref={"channel_id": thread}, text="помогите", external_message_id=msg,
        tournament=tournament, source="discord",
    ))


def _close(client, ticket_id):
    return client.post(f"/api/tickets/{ticket_id}/close")


def _survey(env, ticket_id):
    rows = env["csat"].repo.for_ticket(ticket_id)
    assert len(rows) == 1
    return rows[0]


def _sent_survey(env, ticket):
    assert _close(env["client"], ticket.id).status_code == 200
    env["csat"].run_once()
    return _survey(env, ticket.id)


def _press(env, survey, score, *, user=42, chat=555, cb="cb1", tournament="super_mixer"):
    callback = {"id": cb, "from": {"id": user}, "data": vote_id(survey["token"], score),
                "message": {"message_id": int(survey["message_id"]), "chat": {"id": chat}}}
    return env["csat"].handle_telegram_callback(tournament, callback)


def _responses(env):
    with env["client"].app.state.db.connect() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM csat_responses ORDER BY id")]


# ------------------------------------------------------------- closing
def test_close_creates_exactly_one_survey_and_sends_it(env):
    ticket = seed_ticket(env["client"])
    survey = _sent_survey(env, ticket)

    assert survey["delivery_state"] == "sent"
    assert survey["cm_id"] == env["cm"]["id"]
    assert survey["ticket_code"] == ticket.ticket_code
    assert env["tg"].surveys[0]["token"] == survey["token"]
    assert env["tg"].surveys[0]["ref"] == {"chat_id": 555}
    # Карточка оценки заменяет прежнее «Обращение закрыто».
    assert env["tg"].closed == []


def test_disabled_flag_keeps_the_old_close(env):
    env["client"].app.state.settings.set("csat_enabled", False)
    ticket = seed_ticket(env["client"])

    assert _close(env["client"], ticket.id).status_code == 200
    env["csat"].run_once()

    assert env["csat"].repo.for_ticket(ticket.id) == []
    assert env["tg"].surveys == []
    assert env["tg"].closed == [{"chat_id": 555}]


def test_repeat_close_changes_nothing_and_creates_no_second_survey(env):
    client = env["client"]
    ticket = seed_ticket(client)
    first = _close(client, ticket.id).json()["ticket"]
    again = _close(client, ticket.id)

    assert again.status_code == 200
    assert again.json()["ticket"]["closed_at_utc"] == first["closed_at_utc"]
    assert len(env["csat"].repo.for_ticket(ticket.id)) == 1


def test_closing_someone_elses_ticket_is_forbidden(env):
    client = env["client"]
    ticket = seed_ticket(client)
    client.post(f"/api/tickets/{ticket.id}/claim")
    client.post("/api/auth/logout")
    _make_cm(client, "cm_two", "Второй")
    login(client, "cm_two", "cm-password-1")

    assert _close(client, ticket.id).status_code == 403
    after = client.app.state.service.tickets.get_by_id(ticket.id)
    assert after.status == "in_progress" and after.closed_at_utc is None
    assert env["csat"].repo.for_ticket(ticket.id) == []


def test_discarded_ticket_cannot_be_closed(env):
    client = env["client"]
    ticket = seed_ticket(client)
    client.post(f"/api/tickets/{ticket.id}/discard")
    assert _close(client, ticket.id).status_code == 409


def test_failed_delivery_keeps_the_ticket_closed_and_is_retried(env):
    client = env["client"]
    env["tg"].fail = urllib.error.URLError("сеть недоступна")
    ticket = seed_ticket(client)

    assert _close(client, ticket.id).status_code == 200
    env["csat"].run_once()
    survey = _survey(env, ticket.id)
    assert client.app.state.service.tickets.get_by_id(ticket.id).status == "closed"
    assert survey["delivery_state"] == "pending" and "сеть" in survey["last_error"]

    # Попытки кончились — опрос в диагностике, ручной повтор шлёт ТОТ ЖЕ опрос.
    for _ in range(6):
        env["clock"].advance(hours=2)
        env["csat"].run_once()
    assert _survey(env, ticket.id)["delivery_state"] == "failed"
    client.post("/api/auth/logout")
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    assert [s["id"] for s in client.get("/api/csat/problems").json()["surveys"]] == [survey["id"]]

    env["tg"].fail = None
    assert client.post(f"/api/csat/surveys/{survey['id']}/retry").status_code == 200
    env["csat"].run_once()
    assert _survey(env, ticket.id)["delivery_state"] == "sent"
    assert env["tg"].surveys[0]["token"] == survey["token"]


def test_lost_confirmation_is_not_resent(env):
    env["tg"].fail = TimeoutError()
    ticket = seed_ticket(env["client"])
    _close(env["client"], ticket.id)
    env["csat"].run_once()
    env["csat"].run_once()

    survey = _survey(env, ticket.id)
    assert survey["delivery_state"] == "unknown"
    assert survey["delivery_attempts"] == 1


def test_reply_after_close_is_rejected(env):
    client = env["client"]
    ticket = seed_ticket(client)
    _close(client, ticket.id)

    assert client.post(f"/api/tickets/{ticket.id}/reply", json={"text": "ещё"}).status_code == 409
    assert client.app.state.service.tickets.get_by_id(ticket.id).status == "closed"


def test_unauthorized_ticket_closes_without_a_survey(env):
    client = env["client"]
    ticket = seed_ticket(client, user_id="501", authorized=False)
    assert _close(client, ticket.id).status_code == 200
    assert env["csat"].repo.for_ticket(ticket.id) == []


# -------------------------------------------------------------- voting
@pytest.mark.parametrize("score", [1, 2, 3, 4, 5])
def test_each_score_is_stored_as_is(env, score):
    survey = _sent_survey(env, seed_ticket(env["client"]))
    assert _press(env, survey, score)

    responses = _responses(env)
    assert [(r["score"], r["cm_id"]) for r in responses] == [(score, env["cm"]["id"])]
    if score == 5:
        assert env["tg"].prompts == []
        assert _survey(env, survey["ticket_id"])["comment_state"] == "none"
    else:
        assert env["tg"].prompts[0]["force_reply"] is True  # личка бота
        assert _survey(env, survey["ticket_id"])["comment_state"] == "awaiting"


def test_second_press_does_not_change_the_score(env):
    survey = _sent_survey(env, seed_ticket(env["client"]))
    _press(env, survey, 2, cb="a")
    _press(env, survey, 5, cb="b")

    assert [r["score"] for r in _responses(env)] == [2]
    assert env["tg"].answers[-1] == ("b", ALREADY_VOTED)


def test_stranger_cannot_vote(env):
    survey = _sent_survey(env, seed_ticket(env["client"]))
    _press(env, survey, 1, user=999)
    assert _responses(env) == []
    assert env["tg"].answers[-1][1] == NOT_YOURS


def test_other_tournament_bot_cannot_vote(env):
    survey = _sent_survey(env, seed_ticket(env["client"]))
    _press(env, survey, 5, tournament="mixer_cup")
    assert _responses(env) == []
    assert env["tg"].answers[-1][1] == NOT_FOUND


def test_expired_survey_rejects_votes(env):
    survey = _sent_survey(env, seed_ticket(env["client"]))
    env["clock"].advance(minutes=1441)
    _press(env, survey, 5)  # ещё до фонового прохода — срок проверяется при голосе
    assert _responses(env) == []
    assert env["tg"].answers[-1][1] == EXPIRED

    env["csat"].run_once()
    assert _survey(env, survey["ticket_id"])["vote_state"] == "expired"


def test_parallel_presses_store_one_response(env):
    survey = _sent_survey(env, seed_ticket(env["client"]))
    threads = [threading.Thread(target=_press, args=(env, survey, s), kwargs={"cb": f"p{s}"})
               for s in (1, 2, 3, 4, 5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(_responses(env)) == 1


def test_same_callback_delivered_twice_is_one_vote(env):
    survey = _sent_survey(env, seed_ticket(env["client"]))
    _press(env, survey, 4, cb="same")
    _press(env, survey, 4, cb="same")
    assert len(_responses(env)) == 1


def test_comment_is_attached_and_creates_no_ticket(env):
    client = env["client"]
    ticket = seed_ticket(client)
    survey = _sent_survey(env, ticket)
    _press(env, survey, 2)
    prompt = env["tg"].prompts[0]["message_id"]

    reply = {"message_id": 900, "from": {"id": 42}, "chat": {"id": 555, "type": "private"},
             "text": "<b>долго</b> отвечали", "reply_to_message": {"message_id": int(prompt)}}
    assert env["csat"].handle_telegram_message("super_mixer", reply) is True

    assert _responses(env)[0]["comment"] == "<b>долго</b> отвечали"
    assert client.app.state.service.tickets.get_open_for_user("telegram", "42") is None
    assert env["tg"].sent[-1][1] == COMMENT_THANKS


def test_plain_message_after_close_is_not_a_comment(env):
    survey = _sent_survey(env, seed_ticket(env["client"]))
    _press(env, survey, 3)
    plain = {"message_id": 901, "from": {"id": 42}, "chat": {"id": 555, "type": "private"}, "text": "привет"}
    assert env["csat"].handle_telegram_message("super_mixer", plain) is False
    assert _responses(env)[0]["comment"] is None


def test_someone_elses_reply_to_the_prompt_is_ignored(env):
    survey = _sent_survey(env, seed_ticket(env["client"]))
    _press(env, survey, 3)
    prompt = env["tg"].prompts[0]["message_id"]
    foreign = {"message_id": 902, "from": {"id": 7}, "chat": {"id": 555}, "text": "чужой",
               "reply_to_message": {"message_id": int(prompt)}}
    assert env["csat"].handle_telegram_message("super_mixer", foreign) is False


def test_missing_comment_keeps_the_score(env):
    survey = _sent_survey(env, seed_ticket(env["client"]))
    _press(env, survey, 1)
    env["clock"].advance(minutes=11)
    env["csat"].run_once()

    assert _survey(env, survey["ticket_id"])["comment_state"] == "expired"
    assert [(r["score"], r["is_valid"]) for r in _responses(env)] == [(1, 1)]


def test_skip_button_ends_the_comment_step(env):
    survey = _sent_survey(env, seed_ticket(env["client"]))
    _press(env, survey, 4)
    callback = {"id": "s", "from": {"id": 42}, "data": f"csats:{survey['token']}",
                "message": {"message_id": int(survey["message_id"]), "chat": {"id": 555}}}
    env["csat"].handle_telegram_callback("super_mixer", callback)
    assert _survey(env, survey["ticket_id"])["comment_state"] == "skipped"
    assert _responses(env)[0]["score"] == 4


def test_too_long_comment_is_refused(env):
    survey = _sent_survey(env, seed_ticket(env["client"]))
    _press(env, survey, 2)
    fresh = env["csat"].repo.get(survey["id"])
    assert "не больше 1000" in env["csat"].submit_comment(fresh, "x" * 1001)
    assert _responses(env)[0]["comment"] is None


# -------------------------------------------------------------- rating
def test_rating_covers_whole_history_and_all_tournaments(env):
    client = env["client"]
    cm_id = env["cm"]["id"]
    scores = [5, 5, 4, 5, 3, 5, 4, 5, 5, 4]  # сумма 45
    for i, score in enumerate(scores):
        tournament = "super_mixer" if i % 2 else "mixer_cup"
        ticket = seed_ticket(client, user_id=str(1000 + i), msg_id=str(i), tournament=tournament)
        survey = _sent_survey(env, ticket)
        assert _press(env, survey, score, user=1000 + i, cb=f"c{i}", tournament=tournament)
        env["clock"].advance(days=40)  # старые оценки не выпадают по возрасту
    assert env["csat"].rating(cm_id)["average_rating"] == 4.5

    ticket = seed_ticket(client, user_id="2000", msg_id="x")
    _press(env, _sent_survey(env, ticket), 2, user=2000, cb="last")
    rating = env["csat"].rating(cm_id)
    assert rating["rating_sum"] == 47 and rating["rating_count"] == 11
    assert rating["average_rating"] == round(47 / 11, 4)
    assert rating["distribution"] == {"1": 0, "2": 1, "3": 1, "4": 3, "5": 6}

    # Контур, который панель подставляет в запрос, на рейтинг не влияет.
    for scope in ("super_mixer", "mixer_cup", "pari", "winline"):
        assert client.get(f"/api/csat/me?tournament={scope}").json() == rating
    client.post("/api/auth/logout")
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    rows = {c["id"]: c for c in client.get("/api/cms?tournament=mixer_cup").json()["cms"]}
    assert rows[cm_id]["rating"] == {"average_rating": rating["average_rating"], "rating_count": 11}


def test_no_ratings_means_null_not_zero(env):
    rating = env["client"].get("/api/csat/me").json()
    assert rating["average_rating"] is None and rating["rating_count"] == 0
    assert summarize({}) == rating


def test_rating_survives_ticket_purge(env):
    client = env["client"]
    ticket = seed_ticket(client)
    _press(env, _sent_survey(env, ticket), 5)
    client.app.state.service.tickets.delete_tickets([ticket.id])

    assert env["csat"].rating(env["cm"]["id"])["rating_count"] == 1
    client.post("/api/auth/logout")
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    review = client.get(f"/api/csat/cms/{env['cm']['id']}/reviews").json()["reviews"][0]
    assert review["ticket_exists"] is False and review["ticket_code"] == ticket.ticket_code


def test_new_vote_does_not_touch_closed_shift_or_payroll(env):
    client = env["client"]
    ticket = seed_ticket(client)
    survey = _sent_survey(env, ticket)
    report = client.post("/api/shift/close").json()["shift"]["report"]
    _press(env, survey, 1)

    client.post("/api/auth/logout")
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    shifts = client.get("/api/stats/shifts").json()["shifts"]
    stored = client.app.state.cm_shifts.history(env["cm"]["id"])[0]["report"]
    assert stored == report
    assert "rating" not in json.dumps(shifts[0]["payout"])


def test_exclusion_and_restore_are_audited(env):
    client = env["client"]
    _press(env, _sent_survey(env, seed_ticket(client)), 1)
    response_id = _responses(env)[0]["id"]
    client.post("/api/auth/logout")
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    cm_id = env["cm"]["id"]

    assert client.post(f"/api/csat/responses/{response_id}/exclude", json={"reason": ""}).status_code == 422
    excluded = client.post(f"/api/csat/responses/{response_id}/exclude", json={"reason": "накрутка"})
    assert excluded.status_code == 200
    assert excluded.json()["rating"]["average_rating"] is None
    assert client.post(f"/api/csat/responses/{response_id}/exclude",
                       json={"reason": "ещё раз"}).status_code == 409
    review = client.get(f"/api/csat/cms/{cm_id}/reviews").json()["reviews"][0]
    assert review["score"] == 1 and review["is_valid"] is False and review["excluded_reason"] == "накрутка"

    restored = client.post(f"/api/csat/responses/{response_id}/restore", json={"reason": "проверили"})
    assert restored.json()["rating"]["average_rating"] == 1.0
    events = [e["event"] for e in client.get(f"/api/csat/responses/{response_id}/events").json()["events"]]
    assert events[-2:] == ["excluded", "restored"]
    assert {"created", "sent", "voted"} <= set(events)


# -------------------------------------------------------------- Discord
def test_discord_survey_goes_into_the_same_thread_and_keeps_it_open(env):
    ticket = _discord_ticket(env["client"])
    survey = _sent_survey(env, ticket)

    assert env["dc"].surveys[0]["ref"] == {"channel_id": 9001}
    assert env["dc"].closed == [] and env["dc"].archived == []
    assert survey["thread_state"] == "open" and survey["thread_id"] == "9001"
    assert env["csat"].blocks_thread("mixer_cup", 9001)


def test_discord_five_stars_archives_the_thread(env):
    survey = _sent_survey(env, _discord_ticket(env["client"]))
    reply = env["csat"].discord_action("mixer_cup", vote_id(survey["token"], 5), "77", "9001", "i1")
    assert reply.kind == "final"
    env["csat"].archive_now(reply.survey_id)

    assert env["dc"].archived == [9001]
    assert _survey(env, survey["ticket_id"])["thread_state"] == "archived"
    assert not env["csat"].blocks_thread("mixer_cup", 9001)


@pytest.mark.parametrize("finish", ["comment", "skip"])
def test_discord_low_score_then_comment_or_skip(env, finish):
    csat = env["csat"]
    survey = _sent_survey(env, _discord_ticket(env["client"]))
    reply = csat.discord_action("mixer_cup", vote_id(survey["token"], 3), "77", "9001", "i1")
    assert reply.kind == "ask_comment"
    assert csat.discord_action("mixer_cup", f"csatc:{survey['token']}", "77", "9001").kind == "modal"

    if finish == "comment":
        done = csat.discord_action("mixer_cup", f"csatm:{survey['token']}", "77", "9001", text="грубо")
        assert _responses(env)[0]["comment"] == "грубо"
    else:
        done = csat.discord_action("mixer_cup", f"csats:{survey['token']}", "77", "9001")
    assert done.kind == "final"
    csat.archive_now(done.survey_id)
    assert env["dc"].archived == [9001]
    assert _responses(env)[0]["score"] == 3


def test_discord_ignored_survey_is_archived_after_the_deadline(env):
    survey = _sent_survey(env, _discord_ticket(env["client"]))
    env["clock"].advance(minutes=119)
    env["csat"].run_once()
    assert env["dc"].archived == []
    env["clock"].advance(minutes=2)
    env["csat"].run_once()
    assert env["dc"].archived == [9001]
    assert _survey(env, survey["ticket_id"])["vote_state"] == "expired"


def test_discord_ignored_comment_is_archived_after_its_deadline(env):
    survey = _sent_survey(env, _discord_ticket(env["client"]))
    env["csat"].discord_action("mixer_cup", vote_id(survey["token"], 2), "77", "9001", "i1")
    env["clock"].advance(minutes=11)
    env["csat"].run_once()
    assert env["dc"].archived == [9001]
    assert _responses(env)[0]["score"] == 2


def test_discord_other_server_or_user_is_refused(env):
    survey = _sent_survey(env, _discord_ticket(env["client"]))
    other = env["csat"].discord_action("super_mixer", vote_id(survey["token"], 5), "77", "9001", "i1")
    stranger = env["csat"].discord_action("mixer_cup", vote_id(survey["token"], 5), "78", "9001", "i2")
    assert (other.text, stranger.text) == (NOT_FOUND, NOT_YOURS)
    assert _responses(env) == []


def test_archive_jobs_survive_a_web_restart_and_handle_gone_threads(env):
    from app.services.csat import CsatService
    from app.storage.csat import CsatRepository

    survey = _sent_survey(env, _discord_ticket(env["client"]))
    env["csat"].discord_action("mixer_cup", vote_id(survey["token"], 5), "77", "9001", "i1")
    env["dc"].archive_error = RuntimeError("discord 500")
    env["csat"].run_once()
    assert _survey(env, survey["ticket_id"])["thread_state"] == "archive_due"

    # Новый процесс: свежий сервис на той же базе продолжает задание.
    state = env["client"].app.state
    restarted = CsatService(CsatRepository(state.db), state.settings, state.service._resolve_adapter,
                            clock=env["clock"])
    env["dc"].archive_error = ThreadGone("unknown channel")
    env["clock"].advance(minutes=5)
    restarted.run_once()
    assert _survey(env, survey["ticket_id"])["thread_state"] == "gone"


def test_gateway_ignores_player_messages_in_a_closed_thread(env):
    import asyncio
    import types

    from app.workers.discord_gateway import _build_bot

    client = env["client"]
    ticket = _discord_ticket(client)
    _sent_survey(env, ticket)
    service = client.app.state.service
    bot, _ = _build_bot(service, ticket_channel_id=777, tournament="mixer_cup")

    author = types.SimpleNamespace(id=77, name="p", display_name="P", bot=False)
    channel = types.SimpleNamespace(id=9001, parent_id=777, name=ticket.ticket_code)
    message = types.SimpleNamespace(id=55, channel=channel, author=author, content="спасибо!", attachments=[])
    asyncio.run(bot.on_message(message))

    assert service.tickets.get_open_for_user("discord", "77", "mixer_cup") is None


def test_gateway_buttons_work_without_any_view_in_memory(env):
    """Перезапуск шлюза: обработчик держится на custom_id, а не на объекте
    View, поэтому вчерашняя карточка остаётся рабочей."""
    import asyncio
    import types

    from app.workers.discord_gateway import handle_csat_interaction

    survey = _sent_survey(env, _discord_ticket(env["client"]))
    calls = []

    class Response:
        def __init__(self):
            self.done = False

        async def edit_message(self, content=None, view=None):
            calls.append(("edit", content, view))
            self.done = True

        async def send_message(self, text, ephemeral=False):
            calls.append(("send", text, ephemeral))
            self.done = True

        def is_done(self):
            return self.done

    interaction = types.SimpleNamespace(
        data={"custom_id": vote_id(survey["token"], 5)}, user=types.SimpleNamespace(id=77),
        channel_id=9001, id=4242, response=Response(),
    )
    assert asyncio.run(handle_csat_interaction(env["csat"], interaction, "mixer_cup")) is True
    assert calls[0][0] == "edit" and calls[0][2] is None
    assert env["dc"].archived == [9001]

    foreign = types.SimpleNamespace(data={"custom_id": "create_ticket"})
    assert asyncio.run(handle_csat_interaction(env["csat"], foreign, "mixer_cup")) is False


def test_discord_client_relocks_an_auto_archived_thread():
    import io

    from app.channels.discord import DiscordClient

    client = DiscordClient("token")
    calls = []

    def patch(thread_id, payload):
        calls.append(payload)
        if len(calls) == 1:
            raise urllib.error.HTTPError("u", 400, "bad", {}, io.BytesIO(b'{"code": 50083}'))

    client._patch_channel = patch
    client.archive_thread(1)
    assert calls == [{"archived": True, "locked": True}, {"archived": False, "locked": True},
                     {"archived": True, "locked": True}]

    def gone(thread_id, payload):
        raise urllib.error.HTTPError("u", 404, "gone", {}, io.BytesIO(b'{"code": 10003}'))

    client._patch_channel = gone
    with pytest.raises(ThreadGone):
        client.archive_thread(1)


# -------------------------------------------------------------- Telegram poller
def test_poller_routes_callbacks_and_comment_replies(env):
    from app.channels.telegram import TelegramPoller

    class Client:
        answered = []

        def answer_callback_query(self, cid, text=None):
            self.answered.append(cid)

    seen, callbacks, intercepted = [], [], []
    poller = TelegramPoller(
        Client(), on_message=seen.append, tournament="mixer_cup",
        on_callback=lambda t, cb: callbacks.append((t, cb["id"])) or cb["data"].startswith("csat"),
        intercept=lambda t, m: intercepted.append(t) or "reply_to_message" in m,
    )
    poller._handle({"update_id": 1, "callback_query": {"id": "x", "data": "csat:abcdefghij:5"}})
    poller._handle({"update_id": 2, "callback_query": {"id": "y", "data": "other"}})
    poller._handle({"update_id": 3, "message": {"message_id": 1, "from": {"id": 1}, "chat": {"id": 1, "type": "private"},
                                                "text": "ответ", "reply_to_message": {"message_id": 5}}})
    poller._handle({"update_id": 4, "message": {"message_id": 2, "from": {"id": 1}, "chat": {"id": 1, "type": "private"},
                                                "text": "обычное"}})

    assert callbacks == [("mixer_cup", "x"), ("mixer_cup", "y")]
    assert Client.answered == ["y"]  # чужую кнопку тоже «отпускаем»
    assert [m.text for m in seen] == ["обычное"]


# -------------------------------------------------------------- access
def test_access_is_enforced_on_the_backend(env):
    client = env["client"]
    cm_id = env["cm"]["id"]
    # Менеджер: только своё и только агрегат.
    for path in (f"/api/csat/cms/{cm_id}", f"/api/csat/cms/{cm_id}/reviews", "/api/csat/settings",
                 "/api/csat/problems"):
        assert client.get(path).status_code == 403, path
    assert client.post("/api/csat/responses/1/exclude", json={"reason": "abc"}).status_code == 403

    client.post("/api/auth/logout")
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    for role in ("manager", "analyst", "judge"):
        client.post("/api/cms", json={"username": f"u_{role}", "password": "pass-word-1",
                                      "display_name": role, "role": role})
    assert client.get("/api/csat/me").status_code == 403  # у супервайзера нет своего рейтинга
    assert client.get(f"/api/csat/cms/{cm_id}/reviews?review_tournament=x' OR 1=1--").status_code == 400
    assert client.get(f"/api/csat/cms/{cm_id}/reviews?score=6").status_code == 422
    assert client.patch("/api/csat/settings", json={"comment_max_length": 99999}).status_code == 422
    client.post("/api/auth/logout")

    for role in ("manager", "analyst", "judge"):
        login(client, f"u_{role}", "pass-word-1")
        for path in ("/api/csat/me", f"/api/csat/cms/{cm_id}", f"/api/csat/cms/{cm_id}/reviews",
                     "/api/csat/settings"):
            assert client.get(path).status_code in (403, 428), (role, path)
        client.post("/api/auth/logout")


def test_disabling_cancels_unsent_but_keeps_sent_surveys(env):
    client = env["client"]
    sent = _sent_survey(env, _discord_ticket(client))
    pending_ticket = _discord_ticket(client, user_id="88", thread=9002, msg="m2")
    _close(client, pending_ticket.id)

    client.post("/api/auth/logout")
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    assert client.patch("/api/csat/settings", json={"enabled": False}).json()["enabled"] is False
    env["csat"].run_once()

    cancelled = _survey(env, pending_ticket.id)
    assert cancelled["delivery_state"] == "cancelled"
    assert 9002 in env["dc"].archived  # тред без опроса не висит открытым
    # Уже отправленный опрос доживает срок: человек видит кнопки.
    reply = env["csat"].discord_action("mixer_cup", vote_id(sent["token"], 5), "77", "9001", "i9")
    assert reply.kind == "final"


# -------------------------------------------------------------- migration
def test_migrations_are_idempotent_on_existing_data(tmp_path):
    from app.storage.db import Database

    db = Database(tmp_path / "app.db")
    db.initialize()
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO csat_surveys (token, episode_key, ticket_id, platform, tournament, "
            "external_user_id, cm_id, closed_at_utc, created_at_utc, conversation_ref) "
            "VALUES ('abcdefghij', '1:x', 1, 'telegram', 'super_mixer', '42', 1, 'x', 'x', '{}')"
        )
    db.initialize()
    db.initialize()
    with db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM csat_surveys").fetchone()[0] == 1
        with pytest.raises(Exception):
            conn.execute("INSERT INTO csat_responses (survey_id, cm_id, score, voter_external_id, "
                         "received_at_utc) VALUES (1, 1, 6, '42', 'x')")
