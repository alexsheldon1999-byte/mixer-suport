"""Панель управления ИИ: режимы и статистика обработанных сообщений."""
from datetime import datetime, timedelta, timezone

from app.services.ai.stats import build_usage_series
from tests.conftest import SUPERUSER, SUPERUSER_PASSWORD, login


def test_defaults_before_anything_is_configured(client):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    body = client.get("/api/ai/settings").json()

    assert body["mode"] == "classify"
    assert body["auto_topics"] == []
    # Панель обязана показать, что ключа нет — иначе режим выглядит рабочим.
    assert body["provider_ready"] is False
    # Все четыре режима реализованы (фазы 1, 2 и 4).
    assert all(m["implemented"] for m in body["modes"])
    # Панель знает, какие темы опасно отдавать боту, и предупредит о них.
    assert set(body["sensitive_topics"]) == {"finance", "authorization"}


def test_superuser_switches_mode_and_topics(client):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    res = client.patch("/api/ai/settings", json={"mode": "auto", "auto_topics": ["gameplay", "other"]})
    assert res.status_code == 200
    assert res.json()["mode"] == "auto"

    # Настройка переживает перечитывание — она в БД, а не в памяти процесса.
    assert client.get("/api/ai/settings").json()["auto_topics"] == ["gameplay", "other"]


def test_bad_values_are_rejected(client):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    assert client.patch("/api/ai/settings", json={"mode": "турбо"}).status_code == 400
    assert client.patch(
        "/api/ai/settings", json={"mode": "auto", "auto_topics": ["выдуманная"]}
    ).status_code == 400


def test_only_superuser_controls_ai(client):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    client.post("/api/cms", json={"username": "cm9", "password": "cm-password-1", "display_name": "CM"})
    client.cookies.clear()
    login(client, "cm9", "cm-password-1")

    assert client.get("/api/ai/settings").status_code == 403
    assert client.patch("/api/ai/settings", json={"mode": "off"}).status_code == 403
    assert client.get("/api/ai/stats").status_code == 403


def test_off_mode_stops_the_classifier_without_a_restart(client):
    """Переключатель должен действовать сразу — процесс никто не перезапускает."""
    from app.services.ai.worker import AiWorker

    calls = []

    class Provider:
        def complete_json(self, system, user):
            calls.append(user)
            raise RuntimeError("не должно вызываться")

    repo = client.app.state.settings
    worker = AiWorker(Provider(), client.app.state.service.tickets, settings_repo=repo)

    repo.set("ai_mode", "off")
    worker.schedule(1, "текст")
    worker._queue.join()
    assert calls == []

    repo.set("ai_mode", "classify")
    worker.schedule(1, "текст")
    worker._queue.join()
    assert calls, "в рабочем режиме модель должна вызываться"


def test_usage_series_buckets_by_hour_for_a_day():
    now = datetime(2026, 8, 7, 15, 30, tzinfo=timezone.utc)
    rows = [
        {"at_utc": (now - timedelta(hours=2)).isoformat(), "tokens_in": 100, "tokens_out": 10, "cost_usd": 0.001},
        {"at_utc": (now - timedelta(hours=2)).isoformat(), "tokens_in": 100, "tokens_out": 10, "cost_usd": 0.001},
        {"at_utc": now.isoformat(), "tokens_in": 50, "tokens_out": 5, "cost_usd": 0.0005},
    ]
    result = build_usage_series(rows, "day", now, tz_offset=3)

    assert result["total"] == 3
    assert result["tokens_in"] == 250
    assert round(result["cost_usd"], 4) == 0.0025
    assert len(result["series"]) == 24
    assert sum(b["count"] for b in result["series"]) == 3


def test_usage_series_covers_a_full_month_of_buckets():
    now = datetime(2026, 8, 7, 12, 0, tzinfo=timezone.utc)
    result = build_usage_series([], "month", now, tz_offset=3)

    assert len(result["series"]) == 30
    assert result["total"] == 0  # пустой период не ломает график


def test_stats_endpoint_counts_real_calls(client):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    usage = client.app.state.ai_usage
    usage.record("classify", 120, 8)
    usage.record("classify", 130, 9)

    body = client.get("/api/ai/stats?range=day").json()
    assert body["total"] == 2
    assert body["tokens_in"] == 250
    assert sum(b["count"] for b in body["series"]) == 2


def test_topic_filter_flag_is_visible_to_a_manager(client):
    """Фильтр очереди по темам показывается менеджеру, поэтому признак «ИИ
    определяет темы» обязан быть доступен и ему — в отличие от настроек ИИ
    целиком, которые видит только супервайзер."""
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    client.post("/api/cms", json={"username": "cm9", "password": "cm-password-1", "display_name": "CM"})
    client.patch("/api/ai/settings", json={"mode": "off", "auto_topics": []})

    login(client, "cm9", "cm-password-1")
    assert client.get("/api/ai/settings").status_code == 403  # настройки — не его дело
    assert client.get("/api/ai/topics-enabled").json() == {"enabled": False}

    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    client.patch("/api/ai/settings", json={"mode": "classify", "auto_topics": []})
    login(client, "cm9", "cm-password-1")
    assert client.get("/api/ai/topics-enabled").json() == {"enabled": True}


def test_topic_filter_flag_requires_login(client):
    assert client.get("/api/ai/topics-enabled").status_code == 401
