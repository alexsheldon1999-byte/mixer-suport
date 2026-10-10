"""Device slots: an account may hold only `max_sessions` live logins, the
superuser tunes and resets them, and a password reset is shown once."""
from tests.conftest import SUPERUSER, SUPERUSER_PASSWORD, login

CM_PASSWORD = "cm-password-1"


def _make_cm(client, username="anna"):
    """Create a CM as the superuser and return its account dict."""
    return client.post(
        "/api/cms", json={"username": username, "password": CM_PASSWORD, "display_name": "Anna"}
    ).json()


def _as_superuser(client):
    client.cookies.clear()
    login(client, SUPERUSER, SUPERUSER_PASSWORD)


def test_new_cm_gets_one_device_slot(client):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    assert _make_cm(client)["max_sessions"] == 1


def test_second_device_is_refused_when_the_pool_is_exhausted(client):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    _make_cm(client)
    client.cookies.clear()

    assert login(client, "anna", CM_PASSWORD).status_code == 200
    client.cookies.clear()  # another device — the first session stays alive
    res = login(client, "anna", CM_PASSWORD)
    assert res.status_code == 403
    assert "пул устройств исчерпан" in res.json()["detail"]


def test_logout_frees_the_slot(client):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    _make_cm(client)
    client.cookies.clear()

    login(client, "anna", CM_PASSWORD)
    client.post("/api/auth/logout")
    assert login(client, "anna", CM_PASSWORD).status_code == 200


def test_superuser_can_widen_the_pool(client):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    cm = _make_cm(client)
    assert client.patch(f"/api/cms/{cm['id']}", json={"max_sessions": 2}).json()["max_sessions"] == 2
    client.cookies.clear()

    assert login(client, "anna", CM_PASSWORD).status_code == 200
    client.cookies.clear()
    assert login(client, "anna", CM_PASSWORD).status_code == 200
    client.cookies.clear()
    assert login(client, "anna", CM_PASSWORD).status_code == 403


def test_zero_means_unlimited(client):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    cm = _make_cm(client)
    client.patch(f"/api/cms/{cm['id']}", json={"max_sessions": 0})
    client.cookies.clear()

    for _ in range(3):
        assert login(client, "anna", CM_PASSWORD).status_code == 200
        client.cookies.clear()


def test_roster_shows_live_session_count(client):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    cm = _make_cm(client)
    client.cookies.clear()
    login(client, "anna", CM_PASSWORD)

    _as_superuser(client)
    row = next(c for c in client.get("/api/cms").json()["cms"] if c["id"] == cm["id"])
    assert row["active_sessions"] == 1


def test_reset_sessions_frees_the_pool_and_logs_the_device_out(client):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    cm = _make_cm(client)
    client.cookies.clear()
    login(client, "anna", CM_PASSWORD)
    cm_cookie = client.cookies.get("session")

    _as_superuser(client)
    assert client.delete(f"/api/cms/{cm['id']}/sessions").json()["dropped"] == 1

    # The revoked device loses access immediately, even though its token is intact.
    client.cookies.clear()
    client.cookies.set("session", cm_cookie)
    assert client.get("/api/auth/me").status_code == 401

    client.cookies.clear()
    assert login(client, "anna", CM_PASSWORD).status_code == 200


def test_password_reset_returns_the_new_password_once(client):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    cm = _make_cm(client)

    body = client.post(f"/api/cms/{cm['id']}/password").json()
    new_password = body["password"]
    assert len(new_password) >= 12
    assert body["cm"]["password_set_at_utc"] > cm["password_set_at_utc"]

    client.cookies.clear()
    assert login(client, "anna", CM_PASSWORD).status_code == 401
    assert login(client, "anna", new_password).status_code == 200


def test_password_reset_revokes_existing_sessions(client):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    cm = _make_cm(client)
    client.cookies.clear()
    login(client, "anna", CM_PASSWORD)  # slot taken

    _as_superuser(client)
    new_password = client.post(f"/api/cms/{cm['id']}/password").json()["password"]

    client.cookies.clear()
    assert login(client, "anna", new_password).status_code == 200


def test_disabling_an_account_drops_its_sessions(client):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    cm = _make_cm(client)
    client.cookies.clear()
    login(client, "anna", CM_PASSWORD)
    cm_cookie = client.cookies.get("session")

    _as_superuser(client)
    client.patch(f"/api/cms/{cm['id']}", json={"is_active": False})

    client.cookies.clear()
    client.cookies.set("session", cm_cookie)
    assert client.get("/api/auth/me").status_code == 401


def test_cm_cannot_touch_account_settings(client):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    cm = _make_cm(client)
    client.cookies.clear()
    login(client, "anna", CM_PASSWORD)

    assert client.post(f"/api/cms/{cm['id']}/password").status_code == 403
    assert client.delete(f"/api/cms/{cm['id']}/sessions").status_code == 403
    assert client.patch(f"/api/cms/{cm['id']}", json={"max_sessions": 5}).status_code == 403
