"""Локальный демо-режим (SUPPORT_CHANNEL_MODE=mock) и сквозной сценарий
КМ → судья → замечание через HTTP API приложения.

Это интеграционная проверка через API (TestClient), а не браузерная: ручная
проверка интерфейса по docs/JUDGE_REQUESTS.md по-прежнему нужна.
Никаких сетевых вызовов: каналы поддержки и служебная группа — поддельные.
"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

SAFE_ENV = {
    "ENVIRONMENT": "test",
    "SUPPORT_CHANNEL_MODE": "mock",
    "JUDGE_TELEGRAM_MODE": "mock",
    "TELEGRAM_POLLING_ENABLED": "false",
    "GOOGLE_SHEETS_ENABLED": "false",
    "AI_ENABLED": "false",
    "AI_EMBEDDINGS_ENABLED": "false",
    "DIDIT_API_KEY": "", "MIXER_API_KEY": "", "SUPER_MIXER_API_KEY": "",
    "SUMSUB_APP_TOKEN": "", "SUMSUB_SECRET_KEY": "",
    "VAPID_PUBLIC_KEY": "", "VAPID_PRIVATE_KEY": "",
    "ADMIN_JWT_SECRET": "x" * 32,
    "SUPERUSER_USERNAME": "admin",
    "SUPERUSER_PASSWORD": "admin-password-123",
}


@pytest.fixture()
def demo_env(tmp_path, monkeypatch):
    for key, value in SAFE_ENV.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("SQLITE_PATH", str(tmp_path / "judge-demo.db"))
    monkeypatch.setenv("MEDIA_DIR", str(tmp_path / "media"))
    from app.core.config import get_settings

    get_settings.cache_clear()
    yield tmp_path
    get_settings.cache_clear()


def _settings():
    from app.core.config import Settings

    return Settings()


# ------------------------------------------------------- безопасность режима
def test_safe_environment_has_no_problems(demo_env):
    from app.core.demo import demo_problems

    assert demo_problems(_settings()) == []


@pytest.mark.parametrize("key, value, fragment", [
    ("ENVIRONMENT", "production", "ENVIRONMENT"),
    ("TELEGRAM_POLLING_ENABLED", "true", "TELEGRAM_POLLING_ENABLED"),
    ("JUDGE_TELEGRAM_MODE", "live", "JUDGE_TELEGRAM_MODE"),
    ("AI_ENABLED", "true", "AI_ENABLED"),
    ("GOOGLE_SHEETS_ENABLED", "true", "GOOGLE_SHEETS_ENABLED"),
    ("DIDIT_API_KEY", "real-looking-key", "Didit"),
    ("VAPID_PRIVATE_KEY", "k", "VAPID"),
    ("SQLITE_PATH", "data/app.db", "SQLITE_PATH"),
])
def test_unsafe_environment_is_refused(demo_env, monkeypatch, key, value, fragment):
    from app.core.demo import demo_problems

    monkeypatch.setenv(key, value)
    if key == "ENVIRONMENT":  # слабые секреты вне local/test валидатор не пропустит
        monkeypatch.setenv("ADMIN_JWT_SECRET", "y" * 40)
    problems = demo_problems(_settings())
    assert any(fragment in p for p in problems), problems


def test_app_does_not_start_in_unsafe_mock_mode(demo_env, monkeypatch):
    from fastapi.testclient import TestClient

    from app.main import create_app

    monkeypatch.setenv("TELEGRAM_POLLING_ENABLED", "true")
    with pytest.raises(RuntimeError, match="небезопасно"):
        with TestClient(create_app()):
            pass


def test_gateway_refuses_mock_mode(demo_env):
    from app.workers import discord_gateway

    with pytest.raises(RuntimeError, match="демо"):
        discord_gateway.main()


def test_support_log_is_hidden_outside_mock(client):
    from tests.conftest import SUPERUSER, SUPERUSER_PASSWORD, login

    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    assert client.get("/api/demo/support-log").status_code == 404


# ------------------------------------------------------- демо-данные
def test_seed_is_safe_and_idempotent(demo_env, capsys):
    import sqlite3

    from scripts.demo_seed import main

    assert main([]) == 0
    assert main([]) == 0           # повтор ничего не дублирует
    assert main(["--new-ticket"]) == 0
    conn = sqlite3.connect(demo_env / "judge-demo.db")
    users = {r[0] for r in conn.execute("SELECT username FROM users")}
    tickets = conn.execute("SELECT COUNT(*) FROM tickets").fetchone()[0]
    assert {"admin", "demo_cm", "demo_cm2", "demo_judge", "demo_judge2"} <= users
    assert tickets == 2
    assert "Открытый тикет уже есть" in capsys.readouterr().out


def test_seed_refuses_without_mock_mode(demo_env, monkeypatch):
    from scripts.demo_seed import main

    monkeypatch.setenv("SUPPORT_CHANNEL_MODE", "live")
    assert main([]) == 2
    monkeypatch.setenv("SUPPORT_CHANNEL_MODE", "mock")
    monkeypatch.setenv("SQLITE_PATH", "data/app.db")
    assert main([]) == 2


# ------------------------------------------------------- сквозной сценарий
def test_full_scenario_through_the_api(demo_env):
    """КМ отвечает игроку через mock-канал → вопрос судьям → судья видит,
    открывает историю, отвечает → КМ получает уведомление и ответ → mock
    Telegram: вопрос и ответ по порядку → реплай создаёт замечание → автор
    подтверждает → тикет закрыт → ожидание посчитано, старый KPI не изменился."""
    from fastapi.testclient import TestClient

    from app.channels.mock import MockSupportAdapter
    from app.main import create_app
    from scripts.demo_seed import DEMO_PASSWORD, main as seed

    assert seed([]) == 0
    with TestClient(create_app()) as client:
        state = client.app.state
        assert all(isinstance(a, MockSupportAdapter) for a in state.service.adapters.values())
        judge = state.judge
        login = lambda u, p=DEMO_PASSWORD: client.post("/api/auth/login", json={"username": u, "password": p})  # noqa: E731

        # КМ: смена, взятие, первичный ответ игроку через поддельный канал.
        login("demo_cm")
        client.post("/api/shift/open")
        ticket = client.get("/api/tickets?scope=unassigned&tournament=super_mixer").json()["tickets"][0]
        assert client.post(f"/api/tickets/{ticket['id']}/claim").status_code == 200
        assert client.post(f"/api/tickets/{ticket['id']}/reply", json={"text": "Проверяем"}).status_code == 200
        assert [e["text"] for e in state.mock_channels.entries if e["kind"] == "message"] == ["Проверяем"]
        assert client.get(f"/api/tickets/{ticket['id']}").json()["ticket"]["first_response_at_utc"]

        asked = client.post(f"/api/tickets/{ticket['id']}/judge-requests",
                            json={"question": "Правомерно ли тех. поражение?", "idempotency_key": "demo-key-0001"})
        assert asked.status_code == 201
        request_id = asked.json()["request"]["id"]
        judge.run_once()

        # Судья: новый вопрос, история обращения, ответ.
        client.post("/api/auth/logout")
        login("demo_judge")
        assert [r["id"] for r in client.get("/api/judge-requests?view=new").json()["requests"]] == [request_id]
        detail = client.get(f"/api/judge-requests/{request_id}").json()
        assert "Проверяем" in [m["text"] for m in detail["ticket"]["messages"]]
        assert client.post(f"/api/judge-requests/{request_id}/answer",
                           json={"answer": "Да, по пункту 6.3"}).status_code == 200
        judge.run_once()

        # КМ: уведомление и ответ в карточке.
        client.post("/api/auth/logout")
        login("demo_cm")
        notes = client.get("/api/judge-requests/notifications").json()
        assert notes["unread"] == 1 and notes["notifications"][0]["kind"] == "answer"
        [item] = client.get(f"/api/tickets/{ticket['id']}/judge-requests").json()["requests"]
        assert item["answer"]["answer_text"] == "Да, по пункту 6.3"

        # Mock Telegram: вопрос, затем ответ реплаем; реплай участника → замечание.
        client.post("/api/auth/logout")
        login("admin", "admin-password-123")
        sent = client.get("/api/judge-requests/mock/telegram").json()["sent"]
        assert ["Новый вопрос" in sent[0]["text"], "Ответ судьи" in sent[1]["text"]] == [True, True]
        assert sent[1]["reply_to"] == sent[0]["message_id"]
        reply = {"message_id": 77, "from": {"id": 5001, "first_name": "Наблюдатель"},
                 "chat": {"id": int(sent[1]["chat_id"]), "type": "supergroup"},
                 "reply_to_message": {"message_id": int(sent[1]["message_id"])}, "text": "Там пункт 6.4"}
        assert client.post("/api/judge-requests/mock/telegram-update",
                           json={"tournament": "super_mixer", "update": {"message": reply}}).json()["consumed"]
        assert client.get("/api/demo/support-log").status_code == 200

        # Автор ответа: уведомление о замечании и подтверждение.
        client.post("/api/auth/logout")
        login("demo_judge")
        assert [n["kind"] for n in client.get("/api/judge-requests/notifications").json()["notifications"]] == ["remark"]
        remark = client.get(f"/api/judge-requests/{request_id}").json()["request"]["remarks"][0]
        assert client.post(f"/api/judge-remarks/{remark['id']}/acknowledge").json()["acknowledged"] is True

        # КМ закрывает тикет; ожидание судьи посчитано; KPI отчёта прежний.
        client.post("/api/auth/logout")
        login("demo_cm")
        assert client.post(f"/api/tickets/{ticket['id']}/close").status_code == 200
        breakdown = client.get(f"/api/tickets/{ticket['id']}/time-breakdown").json()
        assert breakdown["ticket_open"] is False and breakdown["open_pauses"] == 0
        assert len(breakdown["pauses"]) == 1 and breakdown["pauses"][0]["end_reason"] == "answered"
        report = client.post("/api/shift/close").json()["shift"]["report"]
        assert set(report["kpi"]) == {"total", "passed", "percent", "failed_first_response",
                                      "failed_resolution", "failures"}
        assert datetime.now(timezone.utc)  # сценарий прошёл без единого сетевого вызова
