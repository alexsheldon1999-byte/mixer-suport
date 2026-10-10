"""Общее для тестов оценок: поддельные каналы, часы, фикстура окружения.

Ни одного запроса в настоящие Telegram/Discord.
"""
from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone

import pytest

from app.models import InboundMessage, OutboundResult
from app.services.csat import vote_id
from tests.conftest import SUPERUSER, SUPERUSER_PASSWORD, login


class FakeTelegram:
    platform = "telegram"

    def __init__(self):
        self.sent, self.surveys, self.edits, self.prompts = [], [], [], []
        self.media, self.answers, self.closed = [], [], []
        self.fail: Exception | None = None
        self.prompt_fail: Exception | None = None
        # Управляемые точки: поток ответа замирает внутри send, пока тест не
        # отпустит его, — так гонка воспроизводится без sleep.
        self.entered = threading.Event()
        self.release: threading.Event | None = None
        self.send_error: Exception | None = None
        self.next_message_id: int | None = None
        self._n = 100

    def _id(self):
        if self.next_message_id is not None:
            value, self.next_message_id = self.next_message_id, None
            return str(value)
        self._n += 1
        return str(self._n)

    def _gate(self):
        self.entered.set()
        if self.release is not None:
            assert self.release.wait(10), "тест не отпустил отправку"
        if self.send_error is not None:
            raise self.send_error

    def send(self, ref, text, attachments=None):
        self._gate()
        self.sent.append((ref, text))
        return OutboundResult(self._id())

    def send_media(self, ref, data, filename, mime, caption=None):
        self._gate()
        self.media.append((ref, filename))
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
        if self.prompt_fail is not None:
            raise self.prompt_fail
        mid = self._id()
        self.prompts.append({"message_id": mid, "force_reply": force_reply, "ref": ref})
        return OutboundResult(mid)

    def answer_callback(self, callback_id, text=None):
        self.answers.append((callback_id, text))


class FakeDiscord:
    """Тред Discord с историей: карточка, «созданная» до сбоя, находится сверкой."""

    platform = "discord"

    def __init__(self):
        self.sent, self.surveys, self.archived, self.closed = [], [], [], []
        self.archive_error: Exception | None = None
        self.prepare_error: Exception | None = None
        self.find_error: Exception | None = None
        # Сбой после создания карточки: сообщение в треде есть, а ответа нет.
        self.fail_after_post: Exception | None = None
        self.fail_before_post: Exception | None = None
        self.history: dict[int, list[dict]] = {}
        self.prepared: list[int] = []

    def send(self, ref, text, attachments=None):
        self.sent.append((ref, text))
        return OutboundResult("d-out")

    def close_conversation(self, ref):
        self.closed.append(ref)

    def send_survey(self, ref, text, token):
        if self.prepare_error is not None:
            raise self.prepare_error
        self.prepared.append(ref["channel_id"])
        if self.fail_before_post is not None:
            raise self.fail_before_post
        message_id = f"d-{len(self.surveys) + 1}"
        self.surveys.append({"ref": ref, "text": text, "token": token, "message_id": message_id})
        self.history.setdefault(ref["channel_id"], []).append({
            "id": message_id, "timestamp": datetime.now(timezone.utc).isoformat(),
            "custom_ids": [vote_id(token, s) for s in range(1, 6)],
        })
        if self.fail_after_post is not None:
            raise self.fail_after_post
        return OutboundResult(message_id)

    def find_survey_message(self, ref, token):
        if self.find_error is not None:
            raise self.find_error
        for message in self.history.get(ref["channel_id"], []):
            if any(cid.startswith(f"csat:{token}:") for cid in message["custom_ids"]):
                return message["id"], message["timestamp"]
        return None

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

    cm = make_cm(client, "cm_one", "Первый")
    login(client, "cm_one", "cm-password-1")
    return {"client": client, "tg": tg, "dc": dc, "csat": csat, "clock": clock, "cm": cm}


def make_cm(client, username, name):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    cm = client.post("/api/cms", json={"username": username, "password": "cm-password-1",
                                        "display_name": name}).json()
    client.post("/api/auth/logout")
    return cm


def as_superuser(client):
    client.post("/api/auth/logout")
    login(client, SUPERUSER, SUPERUSER_PASSWORD)


def discord_ticket(client, user_id="77", thread=9001, tournament="mixer_cup", msg="m1"):
    return client.app.state.service.ingest_inbound(InboundMessage(
        platform="discord", external_user_id=user_id, display_name="D",
        conversation_ref={"channel_id": thread}, text="помогите", external_message_id=msg,
        tournament=tournament, source="discord",
    ))


def close(client, ticket_id):
    return client.post(f"/api/tickets/{ticket_id}/close")


def survey_of(env, ticket_id):
    rows = env["csat"].repo.for_ticket(ticket_id)
    assert len(rows) == 1
    return rows[0]


def sent_survey(env, ticket):
    assert close(env["client"], ticket.id).status_code == 200
    env["csat"].run_once()
    return survey_of(env, ticket.id)


def press(env, survey, score, *, user=42, chat=555, cb="cb1", tournament="super_mixer"):
    callback = {"id": cb, "from": {"id": user}, "data": vote_id(survey["token"], score),
                "message": {"message_id": int(survey["message_id"]), "chat": {"id": chat}}}
    return env["csat"].handle_telegram_callback(tournament, callback)


def responses(env):
    with env["client"].app.state.db.connect() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM csat_responses ORDER BY id")]


def events(env, survey_id):
    with env["client"].app.state.db.connect() as conn:
        return [r["event"] for r in conn.execute(
            "SELECT event FROM csat_events WHERE survey_id = ? ORDER BY id", (survey_id,))]
