"""Общее для тестов вопросов судьям. Только локально: поддельный транспорт
служебной группы, поддельные каналы игроков, управляемые часы."""
from __future__ import annotations

import itertools
from datetime import datetime, timedelta, timezone

import pytest

from app.services.judge import MockJudgeTransport
from tests.conftest import SUPERUSER, SUPERUSER_PASSWORD, login, seed_ticket, use_recording_adapter

GROUP = "-1009001"          # служебная группа турнира super_mixer
OTHER_GROUP = "-1009002"    # служебная группа другого турнира
_keys = itertools.count(1)


class Clock:
    def __init__(self):
        self.now = datetime.now(timezone.utc)

    def __call__(self):
        return self.now

    def advance(self, **kwargs):
        self.now += timedelta(**kwargs)


def make_user(client, username, role="cm", name=None):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    user = client.post("/api/cms", json={"username": username, "password": "pass-word-123",
                                          "display_name": name or username, "role": role}).json()
    # Тесты переключают пользователей одним клиентом, и старые сессии остаются
    # живыми: без снятия лимита повторный вход упирался бы в «одно устройство».
    client.patch(f"/api/cms/{user['id']}", json={"max_sessions": 0})
    client.post("/api/auth/logout")
    return user


def as_user(client, username, role="cm"):
    client.post("/api/auth/logout")
    login(client, username, "pass-word-123", shift=(role == "cm"))


def key() -> str:
    return f"key-{next(_keys):06d}"


@pytest.fixture()
def jenv(client):
    """Включённые вопросы судьям, mock-группа для двух турниров, КМ на смене
    с тикетом, на который он уже ответил, и судья."""
    state = client.app.state
    judge = state.judge
    clock = Clock()
    judge.clock = clock
    judge.mock = MockJudgeTransport()
    judge.transport = judge.mock
    judge.mode = "mock"
    state.settings.set("judge_requests_enabled", True)
    state.settings.set("judge_telegram_enabled", True)
    state.settings.set("judge_telegram_chats", {
        "super_mixer": {"chat_id": GROUP, "thread_id": None},
        "mixer_cup": {"chat_id": OTHER_GROUP, "thread_id": 7},
    })
    adapter = use_recording_adapter(client)

    cm = make_user(client, "cm_artem", name="Артём")
    referee = make_user(client, "judge_misha", role="judge", name="Михаил")
    as_user(client, "cm_artem")
    ticket = seed_ticket(client)
    client.post(f"/api/tickets/{ticket.id}/claim")
    assert client.post(f"/api/tickets/{ticket.id}/reply", json={"text": "Разбираемся"}).status_code == 200
    return {"client": client, "judge": judge, "clock": clock, "cm": cm, "referee": referee,
            "ticket": ticket, "adapter": adapter, "mock": judge.mock}


def ask(env, text="Уточните причину технического поражения", ticket_id=None, idem=None):
    return env["client"].post(
        f"/api/tickets/{ticket_id or env['ticket'].id}/judge-requests",
        json={"question": text, "idempotency_key": idem or key()},
    )


def answer(env, request_id, text="Техническое поражение по пункту 6.3"):
    """Ответ от имени судьи и возврат в сессию КМ."""
    client = env["client"]
    as_user(client, "judge_misha", role="judge")
    res = client.post(f"/api/judge-requests/{request_id}/answer", json={"answer": text})
    as_user(client, "cm_artem")
    return res


def row(env, sql, *args):
    with env["client"].app.state.db.connect() as conn:
        return [dict(r) for r in conn.execute(sql, args).fetchall()]


__all__ = ["GROUP", "OTHER_GROUP", "Clock", "make_user", "as_user", "key", "jenv", "ask", "answer", "row",
           "SUPERUSER", "SUPERUSER_PASSWORD", "login", "seed_ticket"]
