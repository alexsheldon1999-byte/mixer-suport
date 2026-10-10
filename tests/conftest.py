import os

import pytest

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "123456:test-token")
os.environ.setdefault("ENVIRONMENT", "test")

SUPERUSER = "admin"
SUPERUSER_PASSWORD = "admin-password-123"


@pytest.fixture()
def client(tmp_path, monkeypatch):
    """FastAPI TestClient on a fresh temp DB with a seeded superuser.

    ENVIRONMENT=test keeps the Telegram poller from starting (no network).
    """
    from fastapi.testclient import TestClient

    monkeypatch.setenv("SQLITE_PATH", str(tmp_path / "app.db"))
    monkeypatch.setenv("MEDIA_DIR", str(tmp_path / "media"))
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("ADMIN_JWT_SECRET", "x" * 32)
    # Тесты никогда не зовут настоящую модель: .env может содержать
    # рабочий ключ, но набор обязан быть герметичным и бесплатным.
    monkeypatch.setenv("AI_ENABLED", "false")
    monkeypatch.delenv("AI_API_KEY", raising=False)
    # И к провайдеру эмбеддингов тоже. Он включается отдельным флагом, поэтому
    # без этой строки тесты ходили бы в сеть за векторами на живом ключе.
    # delenv тут не помогает: переменную подхватило бы обратно из .env,
    # а setenv перекрывает файл.
    monkeypatch.setenv("AI_EMBEDDINGS_ENABLED", "false")
    # То же про сверку: в .env лежат боевые ключи Sumsub и MIXER, и без этих
    # строк набор пошёл бы в живые системы за чужими паспортами. Тест, которому
    # сверка нужна, подставляет свой объект в app.state.kyc.
    monkeypatch.setenv("SUMSUB_APP_TOKEN", "")
    monkeypatch.setenv("SUMSUB_SECRET_KEY", "")
    monkeypatch.setenv("MIXER_API_KEY", "")
    monkeypatch.setenv("SUMSUB_WEBHOOK_SECRET", "test-webhook-secret")
    monkeypatch.setenv("DIDIT_WEBHOOK_SECRET", "test-didit-secret")
    monkeypatch.setenv("SUPERUSER_USERNAME", SUPERUSER)
    monkeypatch.setenv("SUPERUSER_PASSWORD", SUPERUSER_PASSWORD)

    from app.core.config import get_settings

    get_settings.cache_clear()
    from app.main import create_app

    with TestClient(create_app()) as test_client:
        yield test_client
    get_settings.cache_clear()


def login(client, username, password, *, shift=True):
    """Вход в панель; менеджеру заодно открывается смена.

    Без открытой смены менеджеру запрещены любые изменения, а проверяют это
    отдельные тесты в test_cm_shifts.py. Остальным набор смен неинтересен —
    им нужен работающий менеджер. shift=False даёт сырой вход.
    """
    res = client.post("/api/auth/login", json={"username": username, "password": password})
    if shift and res.status_code == 200 and res.json().get("role") == "cm":
        client.post("/api/shift/open")
    return res


def enroll_totp(client) -> str:
    """Привязать аутентификатор к текущей сессии и вернуть секрет.

    Роли аналитика второй фактор обязателен, поэтому без этого шага раздел
    сверки закрыт даже при верном пароле.
    """
    from app.services.totp import code_at

    secret = client.post("/api/auth/totp/setup").json()["secret"]
    res = client.post("/api/auth/totp/confirm", json={"code": code_at(secret)})
    assert res.status_code == 200, res.text
    return secret


def next_code(secret: str) -> str:
    """Код следующего окна.

    Подтверждение привязки «сжигает» текущий счётчик — это и есть защита от
    повтора. В тестах всё происходит внутри одной тридцатисекундной секунды,
    поэтому берём следующее окно: оно в пределах допуска ±1 и ещё не занято.
    """
    import time

    from app.services.totp import PERIOD, code_at

    return code_at(secret, at=time.time() + PERIOD)


def login_with_code(client, username: str, password: str, secret: str):
    """Вход с одноразовым кодом — так входит аналитик после привязки."""
    return client.post(
        "/api/auth/login",
        json={"username": username, "password": password, "code": next_code(secret)},
    )


class RecordingAdapter:
    """Fake channel adapter that records outbound replies instead of hitting the network."""

    platform = "telegram"

    def __init__(self):
        self.sent = []
        # Картинки записываем отдельно: рассылка приглашений отправляет купон
        # с подписью, и проверять надо именно её, а не строку «[media:...]».
        self.media = []
        self.reactions = []
        self.deleted = []

    def parse_inbound(self, raw):  # pragma: no cover - unused
        return None

    def send(self, conversation_ref, text, attachments=None):
        from app.models import OutboundResult

        self.sent.append((conversation_ref, text))
        return OutboundResult(external_message_id="out-1")

    def send_media(self, conversation_ref, data, filename, mime, caption=None):
        from app.models import OutboundResult

        self.sent.append((conversation_ref, f"[media:{filename}]"))
        self.media.append((conversation_ref, data, filename, mime, caption))
        return OutboundResult(external_message_id="media-1")

    def close_conversation(self, conversation_ref):
        pass

    def delete(self, conversation_ref, external_message_id):
        self.deleted.append((conversation_ref, external_message_id))

    def set_reaction(self, conversation_ref, emoji):
        self.reactions.append((conversation_ref.get("reply_to_message_id"), emoji))


def approve_player(client, user_id: str, platform: str = "telegram",
                   tournament: str = "super_mixer") -> None:
    """Провести игрока через регистрацию и одобрить её.

    В Super Mixer обращение заводится только от зарегистрированного: у
    остальных оно уходит в отдельный статус и не попадает ни в очередь, ни в
    статистику. Тестам почти всегда нужен обычный игрок, поэтому регистрируем.
    """
    registrations = client.app.state.service.registrations
    if registrations is None:
        return
    registrations.create_request(platform, user_id, None, None, tournament=tournament)
    record = registrations.get(platform, user_id)
    if record and record["status"] != "approved":
        registrations.set_status(record["id"], "approved", cm_id=1)


def seed_ticket(client, *, text="hi", user_id="42", msg_id="1", authorized=True,
                tournament="super_mixer"):
    """Create an inbound ticket directly through the service on the app state.

    `authorized=False` — обращение от незарегистрированного: оно живёт отдельно
    от очереди и статистики.
    """
    from datetime import datetime, timezone

    from app.models import InboundMessage

    service = client.app.state.service
    if authorized:
        approve_player(client, user_id, tournament=tournament)
    return service.ingest_inbound(
        InboundMessage(
            platform="telegram",
            external_user_id=user_id,
            display_name="Ann",
            conversation_ref={"chat_id": 555},
            external_username="ann",
            text=text,
            external_message_id=msg_id,
            tournament=tournament,
            sent_at=datetime(2026, 7, 16, 10, 0, tzinfo=timezone.utc),
        )
    )


def use_recording_adapter(client):
    adapter = RecordingAdapter()
    adapters = client.app.state.service.adapters
    # Replace every telegram adapter (per-tournament keys like telegram:super_mixer)
    # plus the platform fallback so replies never hit the network.
    for key in [k for k in adapters if k == "telegram" or k.startswith("telegram:")]:
        adapters[key] = adapter
    adapters["telegram"] = adapter
    return adapter
