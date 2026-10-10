"""Второй фактор на входе для роли, работающей с персональными данными."""
from tests.conftest import (
    SUPERUSER, SUPERUSER_PASSWORD, enroll_totp, login, login_with_code, next_code,
)

ANALYST = ("analyst1", "analyst-pass-123")
CM = ("cm1", "cm-pass-12345")


def create(client, username, password, role, display="Сотрудник"):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    res = client.post("/api/cms", json={
        "username": username, "password": password, "display_name": display, "role": role,
    })
    assert res.status_code == 201, res.text
    body = res.json()
    client.post("/api/auth/logout")
    return body["id"]


def test_a_fresh_analyst_logs_in_but_reaches_no_data(client):
    """Привязать приложение можно только войдя, поэтому вход открыт. А данные —
    нет: иначе требование второго фактора обходилось бы простым «ещё не привязал»."""
    create(client, *ANALYST, role="analyst")
    body = login(client, *ANALYST).json()
    assert body["totp_required"] is True and body["totp_enrolled"] is False

    res = client.get("/api/kyc/status")
    assert res.status_code == 403
    assert "аутентификатор" in res.json()["detail"].lower()


def test_after_binding_the_section_opens(client):
    create(client, *ANALYST, role="analyst")
    login(client, *ANALYST)
    enroll_totp(client)

    assert client.get("/api/auth/me").json()["totp_enrolled"] is True
    assert client.get("/api/kyc/status").status_code == 200


def test_once_bound_the_password_alone_is_not_enough(client):
    create(client, *ANALYST, role="analyst")
    login(client, *ANALYST)
    enroll_totp(client)
    client.post("/api/auth/logout")

    res = client.post("/api/auth/login", json={"username": ANALYST[0], "password": ANALYST[1]})
    assert res.status_code == 428, "нужен отдельный код ответа, чтобы панель спросила код"
    assert "код" in res.json()["detail"].lower()


def test_a_wrong_code_does_not_let_in(client):
    create(client, *ANALYST, role="analyst")
    login(client, *ANALYST)
    enroll_totp(client)
    client.post("/api/auth/logout")

    res = client.post("/api/auth/login", json={
        "username": ANALYST[0], "password": ANALYST[1], "code": "000000",
    })
    assert res.status_code == 428


def test_a_right_code_lets_in(client):
    create(client, *ANALYST, role="analyst")
    login(client, *ANALYST)
    secret = enroll_totp(client)
    client.post("/api/auth/logout")

    assert login_with_code(client, *ANALYST, secret).status_code == 200


def test_the_same_code_cannot_be_used_twice(client):
    """Код живёт тридцать секунд, и всё это время его мог бы предъявить любой,
    кто подсмотрел экран. Второй раз он не проходит."""
    create(client, *ANALYST, role="analyst")
    login(client, *ANALYST)
    secret = enroll_totp(client)
    client.post("/api/auth/logout")

    code = next_code(secret)
    first = client.post("/api/auth/login", json={
        "username": ANALYST[0], "password": ANALYST[1], "code": code,
    })
    assert first.status_code == 200
    client.post("/api/auth/logout")

    second = client.post("/api/auth/login", json={
        "username": ANALYST[0], "password": ANALYST[1], "code": code,
    })
    assert second.status_code == 428
    assert "использован" in second.json()["detail"].lower()


def test_binding_cannot_be_silently_replaced(client):
    """Добравшийся до открытой вкладки не должен перепривязать фактор на себя."""
    create(client, *ANALYST, role="analyst")
    login(client, *ANALYST)
    enroll_totp(client)

    assert client.post("/api/auth/totp/setup").status_code == 409


def test_a_wrong_code_does_not_confirm_the_binding(client):
    create(client, *ANALYST, role="analyst")
    login(client, *ANALYST)
    client.post("/api/auth/totp/setup")

    assert client.post("/api/auth/totp/confirm", json={"code": "000000"}).status_code == 400
    assert client.get("/api/auth/me").json()["totp_enrolled"] is False


def test_the_superuser_can_reset_a_lost_authenticator(client):
    """Потерянный телефон иначе запирает учётку навсегда."""
    analyst_id = create(client, *ANALYST, role="analyst")
    login(client, *ANALYST)
    enroll_totp(client)
    client.post("/api/auth/logout")

    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    assert client.post(f"/api/cms/{analyst_id}/totp/reset").status_code == 200
    client.post("/api/auth/logout")

    # Пароль снова пускает, но данные закрыты до новой привязки.
    body = login(client, *ANALYST).json()
    assert body["totp_enrolled"] is False
    assert client.get("/api/kyc/status").status_code == 403


def test_the_reset_is_closed_to_the_analyst(client):
    analyst_id = create(client, *ANALYST, role="analyst")
    login(client, *ANALYST)
    enroll_totp(client)

    assert client.post(f"/api/cms/{analyst_id}/totp/reset").status_code == 403


def test_support_is_not_asked_for_a_code(client):
    """Требование распространяется на роль с доступом к паспортам, а не на всех."""
    create(client, *CM, role="cm")
    body = login(client, *CM).json()
    assert body["totp_required"] is False
    assert client.get("/api/tickets?scope=all").status_code == 200


def test_reopening_the_setup_keeps_the_same_key(client):
    """Регрессия. Ключ обязан пережить перезагрузку страницы.

    Раньше каждый вызов setup заводил новый секрет: человек сканировал ключ,
    обновлял страницу — и на сервере оказывался другой. Приложение честно
    показывало код от прежнего ключа, а панель отвечала «код неверен».
    """
    create(client, *ANALYST, role="analyst")
    login(client, *ANALYST)

    first = client.post("/api/auth/totp/setup").json()["secret"]
    second = client.post("/api/auth/totp/setup").json()["secret"]
    assert first == second, "перезаход в привязку не должен менять ключ"

    # И код от первого ключа обязан подойти после «перезагрузки».
    from app.services.totp import code_at

    assert client.post("/api/auth/totp/confirm", json={"code": code_at(first)}).status_code == 200


def test_a_new_key_is_issued_only_after_a_reset(client):
    """А вот после сброса супервайзером ключ обязан смениться — иначе старое
    приложение продолжало бы пускать."""
    analyst_id = create(client, *ANALYST, role="analyst")
    login(client, *ANALYST)
    before = client.post("/api/auth/totp/setup").json()["secret"]
    enroll_totp(client)
    client.post("/api/auth/logout")

    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    client.post(f"/api/cms/{analyst_id}/totp/reset")
    client.post("/api/auth/logout")

    login(client, *ANALYST)
    assert client.post("/api/auth/totp/setup").json()["secret"] != before
