"""Приём уведомлений Didit.

Эндпоинт открыт наружу без сессии — значит подпись решает всё. Проверяем и то,
что верное принимается, и то, что подделка не проходит: без второй половины
тест бесполезен.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import time

SECRET = "test-didit-secret"   # совпадает с conftest
PATH = "/api/kyc/didit-webhook"


def _sign(body: bytes, secret: str = SECRET) -> str:
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def _send(client, payload: dict, *, secret: str = SECRET, timestamp: int | None = None,
          signature: str | None = None):
    body = json.dumps(payload).encode()
    ts = str(timestamp if timestamp is not None else int(time.time()))
    return client.post(
        PATH,
        content=body,
        headers={
            "Content-Type": "application/json",
            "X-Timestamp": ts,
            "X-Signature-V2": signature or _sign(body, secret),
        },
    )


def test_webhook_needs_a_secret(client, monkeypatch):
    """Без секрета приёмник закрыт: иначе наполнять след смог бы любой."""
    from app.core.config import get_settings

    monkeypatch.setenv("DIDIT_WEBHOOK_SECRET", "")
    get_settings.cache_clear()
    try:
        assert _send(client, {"session_id": "s1", "status": "Approved"}).status_code == 503
    finally:
        get_settings.cache_clear()


def test_signed_webhook_is_recorded(client):
    res = _send(client, {
        "session_id": "sess-1",
        "status": "Approved",
        "vendor_data": "76561199242948620",
        "workflow_id": "wf-1",
    })
    assert res.status_code == 200, res.text

    row = client.app.state.didit_sessions.get("sess-1")
    assert row is not None
    assert row["vendor_data"] == "76561199242948620"
    assert row["status"] == "Approved"
    assert row["source"] == "webhook"


def test_forged_signature_is_rejected(client):
    res = _send(client, {"session_id": "sess-forged", "status": "Approved"},
                signature="0" * 64)
    assert res.status_code == 401
    assert client.app.state.didit_sessions.get("sess-forged") is None


def test_signature_from_another_secret_is_rejected(client):
    res = _send(client, {"session_id": "sess-other", "status": "Approved"},
                secret="not-our-secret")
    assert res.status_code == 401
    assert client.app.state.didit_sessions.get("sess-other") is None


def test_stale_timestamp_is_rejected(client):
    """Окно в пять минут: иначе перехваченный запрос можно повторить когда угодно."""
    res = _send(client, {"session_id": "sess-old", "status": "Approved"},
                timestamp=int(time.time()) - 3600)
    assert res.status_code == 401
    assert client.app.state.didit_sessions.get("sess-old") is None


def test_status_change_does_not_erase_the_player_link(client):
    """Уведомление о смене статуса не обязано нести vendor_data.

    Связку с игроком терять нельзя: иначе проверка станет ничьей ровно в тот
    момент, когда она наконец завершилась.
    """
    _send(client, {"session_id": "sess-2", "status": "In Review",
                   "vendor_data": "76561199000000001"})
    _send(client, {"session_id": "sess-2", "status": "Approved"})

    row = client.app.state.didit_sessions.get("sess-2")
    assert row["status"] == "Approved"
    assert row["vendor_data"] == "76561199000000001"


def test_payload_without_session_id_is_accepted_quietly(client):
    """Разобрать не смогли — но подпись верна.

    Отвечаем 200: у Didit всего две попытки доставки, и тратить их на событие,
    которое мы всё равно не поймём, незачем.
    """
    res = _send(client, {"event_type": "workflow.compliance_changed"})
    assert res.status_code == 200
    assert res.json()["status"] == "ignored"


def test_sessions_are_found_by_player(client):
    _send(client, {"session_id": "a", "status": "Declined", "vendor_data": "76561199000000002"})
    _send(client, {"session_id": "b", "status": "Approved", "vendor_data": "76561199000000002"})

    rows = client.app.state.didit_sessions.by_vendor_data("76561199000000002")
    assert [r["session_id"] for r in rows] == ["b", "a"], "пройденная проверка должна быть первой"


def test_canonical_signature_is_accepted(client):
    """Didit подписывает `X-Signature-V2` по каноническому JSON.

    Ключи у отправителя идут в произвольном порядке, а кириллица может приехать
    и экранированной, и как есть. Подпись по сырым байтам сходилась через раз —
    в логах 200 и 401 чередовались, и половина настоящих уведомлений терялась.
    """
    payload = {"status": "Approved", "session_id": "canon-1",
               "vendor_data": "76561199000000003", "comment": "Проверено"}
    # Тело приходит с ключами НЕ по алфавиту — как его сериализовал отправитель.
    body = json.dumps(payload, ensure_ascii=False).encode()
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False,
                           separators=(",", ":")).encode()

    res = client.post(PATH, content=body, headers={
        "Content-Type": "application/json",
        "X-Timestamp": str(int(time.time())),
        "X-Signature-V2": _sign(canonical),
    })

    assert res.status_code == 200, res.text
    assert client.app.state.didit_sessions.get("canon-1")["status"] == "Approved"


def test_a_signature_over_neither_form_is_still_rejected(client):
    """Послабление не должно превращаться в дыру: чужая подпись не проходит."""
    payload = {"session_id": "canon-2", "status": "Approved"}
    body = json.dumps(payload).encode()
    alien = hmac.new(b"not-our-secret", body, hashlib.sha256).hexdigest()

    res = client.post(PATH, content=body, headers={
        "Content-Type": "application/json",
        "X-Timestamp": str(int(time.time())),
        "X-Signature-V2": alien,
    })

    assert res.status_code == 401
    assert client.app.state.didit_sessions.get("canon-2") is None
