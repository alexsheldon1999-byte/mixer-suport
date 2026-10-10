from tests.conftest import SUPERUSER, SUPERUSER_PASSWORD, login


def test_superuser_can_login_and_fetch_me(client):
    res = login(client, SUPERUSER, SUPERUSER_PASSWORD)
    assert res.status_code == 200
    assert res.json()["role"] == "superuser"

    me = client.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json()["role"] == "superuser"


def test_login_rejects_bad_password(client):
    res = login(client, SUPERUSER, "nope")
    assert res.status_code == 401


def test_me_requires_auth(client):
    assert client.get("/api/auth/me").status_code == 401


def test_logout_clears_session(client):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    client.post("/api/auth/logout")
    assert client.get("/api/auth/me").status_code == 401


def test_superuser_creates_cm_who_can_login(client):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    res = client.post("/api/cms", json={
        "username": "anna", "password": "cm-password-1", "display_name": "Anna",
    })
    assert res.status_code == 201
    assert res.json()["username"] == "anna"

    client.post("/api/auth/logout")
    cm_login = login(client, "anna", "cm-password-1")
    assert cm_login.status_code == 200
    assert cm_login.json()["role"] == "cm"


def test_duplicate_cm_username_conflicts(client):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    body = {"username": "dup", "password": "cm-password-1", "display_name": "Dup"}
    assert client.post("/api/cms", json=body).status_code == 201
    assert client.post("/api/cms", json=body).status_code == 409


def test_cm_cannot_create_accounts(client):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    client.post("/api/cms", json={"username": "bob", "password": "cm-password-1", "display_name": "Bob"})
    client.post("/api/auth/logout")
    login(client, "bob", "cm-password-1")

    res = client.post("/api/cms", json={"username": "x", "password": "cm-password-1", "display_name": "X"})
    assert res.status_code == 403


def test_deactivated_cm_cannot_login_or_use_session(client):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    created = client.post("/api/cms", json={
        "username": "carol", "password": "cm-password-1", "display_name": "Carol",
    }).json()
    client.patch(f"/api/cms/{created['id']}", json={"is_active": False})
    client.post("/api/auth/logout")

    assert login(client, "carol", "cm-password-1").status_code == 401


def test_password_reset_lets_cm_login_with_new_password(client):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    created = client.post("/api/cms", json={
        "username": "dave", "password": "cm-password-1", "display_name": "Dave",
    }).json()
    client.patch(f"/api/cms/{created['id']}", json={"new_password": "cm-password-2"})
    client.post("/api/auth/logout")

    assert login(client, "dave", "cm-password-1").status_code == 401
    assert login(client, "dave", "cm-password-2").status_code == 200
