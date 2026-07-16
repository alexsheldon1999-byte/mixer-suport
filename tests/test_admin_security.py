import pytest
from fastapi import Response

from app.api.admin import LoginPayload, admin_me, admin_token
from app.api.admin_auth import create_jwt, decode_jwt, require_support
from app.api.routes import ticket_panel_ui
from app.core.config import Settings


def _settings(**overrides):
    values = {
        "environment": "production",
        "telegram_bot_token": "1234567890:token",
        "telegram_webhook_secret_token": "x" * 32,
        "google_spreadsheet_id": "spreadsheet-id",
        "admin_jwt_secret": "change-me-in-production",
        "admin_support_password": "support",
        "admin_cookie_secure": False,
    }
    values.update(overrides)
    return Settings(**values)


def test_production_rejects_default_admin_secrets() -> None:
    with pytest.raises(ValueError, match="ADMIN_JWT_SECRET"):
        _settings()


def test_production_accepts_strong_admin_secrets() -> None:
    settings = _settings(
        admin_jwt_secret="j" * 32,
        admin_support_password="s" * 12,
    )

    assert settings.admin_jwt_secret == "j" * 32


def test_jwt_rejects_unexpected_header() -> None:
    token = create_jwt("support", "secret")
    _header, body, sig = token.split(".")
    tampered = "eyJhbGciOiJub25lIn0." + body + "." + sig

    with pytest.raises(ValueError, match="invalid token header"):
        decode_jwt(tampered, "secret")


def test_admin_login_sets_httponly_cookie_without_returning_token() -> None:
    settings = _settings(
        environment="local",
        admin_jwt_secret="j" * 32,
        admin_support_password="support-password",
    )
    response = Response()

    body = admin_token(LoginPayload(username="support", password="support-password"), response, settings)

    assert body == {"role": "support"}
    cookie = response.headers["set-cookie"]
    assert "admin_session=" in cookie
    assert "HttpOnly" in cookie
    assert "Secure" not in cookie


def test_admin_login_can_set_secure_cookie() -> None:
    settings = _settings(
        environment="local",
        admin_jwt_secret="j" * 32,
        admin_support_password="support-password",
        admin_cookie_secure=True,
    )
    response = Response()

    admin_token(LoginPayload(username="support", password="support-password"), response, settings)

    assert "Secure" in response.headers["set-cookie"]


def test_admin_login_rejects_unknown_role_user() -> None:
    settings = _settings(
        environment="local",
        admin_jwt_secret="j" * 32,
        admin_support_password="support-password",
    )
    response = Response()

    with pytest.raises(Exception, match="invalid credentials"):
        admin_token(LoginPayload(username="broadcast", password="anything"), response, settings)


def test_admin_api_accepts_cookie_session_without_authorization_header() -> None:
    settings = _settings(environment="local", admin_jwt_secret="j" * 32)
    token = create_jwt("support", settings.admin_jwt_secret)

    payload = require_support(authorization=None, admin_session=token, settings=settings)

    assert payload["role"] == "support"


def test_admin_me_returns_cookie_role() -> None:
    assert admin_me({"role": "support"}) == {"role": "support"}


def test_legacy_internal_ui_redirects_to_admin_without_secret() -> None:
    assert ticket_panel_ui() == "/tickets"
