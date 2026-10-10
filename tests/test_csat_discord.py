"""Discord: тред остаётся доступным для оценки, архивируется по расписанию
из базы, архив можно повторить вручную, старые треды не рождают тикеты."""
from __future__ import annotations

import asyncio
import io
import types
import urllib.error

import pytest

from app.channels.discord import THREAD_AUTO_ARCHIVE, DiscordClient
from app.services.csat import ThreadGone, vote_id
from tests.conftest import login
from tests.csat_support import (  # noqa: F401 - env — фикстура
    as_superuser, close, discord_ticket, env, events, responses, sent_survey, survey_of,
)


def _http(code, body=b"{}"):
    return urllib.error.HTTPError("u", code, "err", {}, io.BytesIO(body))


def _client_with(channel=None, error=None):
    client = DiscordClient("token")
    patches = []

    def get(path):
        if error is not None:
            raise error
        return channel

    client._get = get
    client._patch_channel = lambda thread_id, payload: patches.append(payload)
    return client, patches


# ------------------------------------------------------- подготовка треда
def test_auto_archived_thread_is_reopened_before_the_card():
    """Долгое обращение: Discord уже убрал тред в архив. Перед карточкой его
    возвращают, иначе игрок оценку просто не увидит."""
    client, patches = _client_with({"thread_metadata": {"archived": True, "auto_archive_duration": 1440}})
    client.prepare_thread(1)
    assert patches == [{"archived": False, "auto_archive_duration": THREAD_AUTO_ARCHIVE}]


def test_short_auto_archive_is_extended_and_long_one_left_alone():
    client, patches = _client_with({"thread_metadata": {"archived": False, "auto_archive_duration": 60}})
    client.prepare_thread(1)
    assert patches == [{"auto_archive_duration": THREAD_AUTO_ARCHIVE}]

    client, patches = _client_with({"thread_metadata": {"archived": False, "auto_archive_duration": 10080}})
    client.prepare_thread(1)
    assert patches == []


def test_deleted_thread_is_reported_as_gone():
    client, _ = _client_with(error=_http(404, b'{"code": 10003}'))
    with pytest.raises(ThreadGone):
        client.prepare_thread(1)


def test_find_survey_message_matches_by_button_ids():
    client, _ = _client_with([
        {"id": "1", "timestamp": "t1", "components": []},
        {"id": "2", "timestamp": "t2",
         "components": [{"type": 1, "components": [{"custom_id": "csat:abcdefghij:3"}]}]},
    ])
    assert client.find_survey_message(1, "abcdefghij") == ("2", "t2")
    assert client.find_survey_message(1, "zzzzzzzzzz") is None


def test_inaccessible_thread_fails_the_survey_instead_of_pretending(env):
    env["dc"].prepare_error = _http(403, b'{"code": 50001}')
    ticket = discord_ticket(env["client"])
    close(env["client"], ticket.id)
    env["csat"].run_once()
    survey = survey_of(env, ticket.id)
    assert survey["delivery_state"] == "failed" and env["dc"].surveys == []


def test_deleted_thread_marks_the_survey_gone(env):
    env["dc"].prepare_error = ThreadGone("unknown channel")
    ticket = discord_ticket(env["client"])
    close(env["client"], ticket.id)
    env["csat"].run_once()
    survey = survey_of(env, ticket.id)
    assert (survey["delivery_state"], survey["thread_state"]) == ("failed", "gone")
    assert env["dc"].archived == []


# ------------------------------------------------------- сроки
def test_vote_a_minute_before_the_deadline_counts(env):
    survey = sent_survey(env, discord_ticket(env["client"]))
    env["clock"].advance(minutes=119)
    reply = env["csat"].discord_action("mixer_cup", vote_id(survey["token"], 5), "77", "9001", "i1")
    assert reply.kind == "final"
    assert [r["score"] for r in responses(env)] == [5]


def test_changing_settings_keeps_existing_deadlines(env):
    survey = sent_survey(env, discord_ticket(env["client"]))
    as_superuser(env["client"])
    env["client"].patch("/api/csat/settings", json={"discord_vote_minutes": 5})
    env["clock"].advance(minutes=30)
    env["csat"].run_once()
    assert survey_of(env, survey["ticket_id"])["vote_state"] == "awaiting"
    assert survey_of(env, survey["ticket_id"])["expires_at_utc"] == survey["expires_at_utc"]


def test_closed_modal_leaves_the_vote_and_the_thread_is_archived_later(env):
    survey = sent_survey(env, discord_ticket(env["client"]))
    env["csat"].discord_action("mixer_cup", vote_id(survey["token"], 2), "77", "9001", "i1")
    # Окно комментария открыли и закрыли — Discord нам ничего не присылает.
    env["clock"].advance(minutes=11)
    env["csat"].run_once()
    assert env["dc"].archived == [9001]
    assert [(r["score"], r["comment"]) for r in responses(env)] == [(2, None)]


# ------------------------------------------------------- ручной повтор архива
def test_failed_archive_can_be_retried_by_a_supervisor(env):
    client = env["client"]
    survey = sent_survey(env, discord_ticket(client))
    env["csat"].discord_action("mixer_cup", vote_id(survey["token"], 5), "77", "9001", "i1")
    env["dc"].archive_error = _http(403, b'{"code": 50013}')
    for _ in range(8):
        env["clock"].advance(minutes=10)
        env["csat"].run_once()
    assert survey_of(env, survey["ticket_id"])["thread_state"] == "failed"

    # Менеджер повторить не может.
    assert client.post(f"/api/csat/surveys/{survey['id']}/retry-archive").status_code == 403

    as_superuser(client)
    first = client.post(f"/api/csat/surveys/{survey['id']}/retry-archive")
    again = client.post(f"/api/csat/surveys/{survey['id']}/retry-archive")
    assert first.json()["queued"] is True and again.json()["queued"] is False
    assert survey_of(env, survey["ticket_id"])["archive_attempts"] == 0

    env["dc"].archive_error = None
    env["csat"].run_once()
    assert survey_of(env, survey["ticket_id"])["thread_state"] == "archived"
    assert env["dc"].archived == [9001]
    assert client.post(f"/api/csat/surveys/{survey['id']}/retry-archive").status_code == 409
    assert events(env, survey["id"]).count("archive_retry") == 1
    assert [r["score"] for r in responses(env)] == [5]  # оценка не тронута


def test_retry_archive_is_refused_for_telegram_and_unknown_surveys(env):
    from tests.conftest import seed_ticket

    client = env["client"]
    survey = sent_survey(env, seed_ticket(client))
    as_superuser(client)
    assert client.post(f"/api/csat/surveys/{survey['id']}/retry-archive").status_code == 409
    assert client.post("/api/csat/surveys/99999/retry-archive").status_code == 404


# ------------------------------------------------------- шлюз
class _Response:
    def __init__(self, calls):
        self.calls = calls

    async def defer(self):
        self.calls.append(("defer",))

    async def send_modal(self, modal):
        self.calls.append(("modal", modal.custom_id))


def _interaction(calls, custom_id, *, components=None, user=77):
    async def edit_original_response(content=None, view=None):
        calls.append(("edit", content, view))

    async def followup_send(text, ephemeral=False):
        calls.append(("followup", text, ephemeral))

    data = {"custom_id": custom_id}
    if components is not None:
        data["components"] = components
    return types.SimpleNamespace(
        data=data, user=types.SimpleNamespace(id=user), channel_id=9001, id=len(calls) + 1,
        response=_Response(calls), edit_original_response=edit_original_response,
        followup=types.SimpleNamespace(send=followup_send),
    )


def test_gateway_comment_flow_acks_in_time(env):
    """Голос и отправка окна сначала подтверждаются Discord (defer), а окно
    комментария открывается первым же ответом — отложить его нельзя."""
    from app.workers.discord_gateway import handle_csat_interaction

    survey = sent_survey(env, discord_ticket(env["client"]))
    calls = []
    run = lambda i: asyncio.run(handle_csat_interaction(env["csat"], i, "mixer_cup"))  # noqa: E731

    assert run(_interaction(calls, vote_id(survey["token"], 3)))
    assert calls[0] == ("defer",) and calls[1][0] == "edit" and calls[1][2] is not None

    calls.clear()
    assert run(_interaction(calls, f"csatc:{survey['token']}"))
    assert calls == [("modal", f"csatm:{survey['token']}")]

    calls.clear()
    submitted = [{"type": 1, "components": [{"type": 4, "custom_id": "comment", "value": "долго"}]}]
    assert run(_interaction(calls, f"csatm:{survey['token']}", components=submitted))
    assert calls[0] == ("defer",) and calls[1][0] == "edit"
    assert responses(env)[0]["comment"] == "долго"
    assert env["dc"].archived == [9001]


def test_gateway_notice_for_a_stranger(env):
    from app.workers.discord_gateway import handle_csat_interaction

    survey = sent_survey(env, discord_ticket(env["client"]))
    calls = []
    asyncio.run(handle_csat_interaction(env["csat"], _interaction(calls, vote_id(survey["token"], 5), user=78),
                                        "mixer_cup"))
    assert calls[0] == ("defer",) and calls[1][0] == "followup" and calls[1][2] is True
    assert responses(env) == []


def test_card_edit_failure_does_not_lose_the_vote(env):
    from app.workers.discord_gateway import handle_csat_interaction

    survey = sent_survey(env, discord_ticket(env["client"]))
    calls = []
    interaction = _interaction(calls, vote_id(survey["token"], 5))

    async def broken(content=None, view=None):
        raise RuntimeError("Discord 500")

    interaction.edit_original_response = broken
    asyncio.run(handle_csat_interaction(env["csat"], interaction, "mixer_cup"))
    assert [r["score"] for r in responses(env)] == [5]
    assert env["dc"].archived == [9001]


# ------------------------------------------------------- закрытые треды
def _post_in_thread(service, thread, text="ещё вопрос", tournament="mixer_cup"):
    from app.workers.discord_gateway import _build_bot

    bot, _ = _build_bot(service, ticket_channel_id=777, tournament=tournament)
    sent = []

    async def send(text):
        sent.append(text)

    async def edit(name=None):  # шлюз переименовывает тред в код нового тикета
        channel.name = name

    author = types.SimpleNamespace(id=77, name="p", display_name="P", bot=False)
    channel = types.SimpleNamespace(id=thread, parent_id=777, name="t", send=send, edit=edit)
    message = types.SimpleNamespace(id=55, channel=channel, author=author, content=text, attachments=[])
    asyncio.run(bot.on_message(message))
    asyncio.run(bot.on_message(message))  # подсказка — один раз
    return sent


@pytest.mark.parametrize("stage", ["survey", "archived", "csat_off", "purged"])
def test_old_thread_never_becomes_a_new_ticket(env, stage):
    client = env["client"]
    service = client.app.state.service
    if stage == "csat_off":
        client.app.state.settings.set("csat_enabled", False)
    ticket = discord_ticket(client)
    close(client, ticket.id)
    env["csat"].run_once()
    if stage in ("archived", "purged"):
        survey = survey_of(env, ticket.id)
        env["csat"].discord_action("mixer_cup", vote_id(survey["token"], 5), "77", "9001", "i1")
        env["csat"].run_once()
    if stage == "purged":
        service.tickets.delete_tickets([ticket.id])

    sent = _post_in_thread(service, 9001)
    assert service.tickets.get_open_for_user("discord", "77", "mixer_cup") is None
    assert len(sent) == 1 and "закрыто" in sent[0]


def test_new_thread_still_creates_a_ticket(env):
    service = env["client"].app.state.service
    sent = _post_in_thread(service, 9100, text="первое сообщение")
    assert sent == []
    assert service.tickets.get_open_for_user("discord", "77", "mixer_cup") is not None


def test_gateway_restart_between_card_and_click(env):
    """Новый процесс шлюза — новый бот без единого View в памяти — всё равно
    принимает нажатие по вчерашней карточке."""
    from app.workers.discord_gateway import _build_bot

    survey = sent_survey(env, discord_ticket(env["client"]))
    service = env["client"].app.state.service
    bot, _ = _build_bot(service, ticket_channel_id=777, tournament="mixer_cup")
    calls = []
    asyncio.run(bot.on_interaction(_interaction(calls, vote_id(survey["token"], 4))))
    assert [r["score"] for r in responses(env)] == [4]


def test_supervisor_ui_permissions_for_other_roles(env):
    client = env["client"]
    as_superuser(client)
    client.post("/api/cms", json={"username": "u_judge", "password": "pass-word-1",
                                  "display_name": "j", "role": "judge"})
    client.post("/api/auth/logout")
    login(client, "u_judge", "pass-word-1")
    assert client.post("/api/csat/surveys/1/retry-archive").status_code == 403
