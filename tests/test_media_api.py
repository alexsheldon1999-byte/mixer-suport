from tests.conftest import SUPERUSER, SUPERUSER_PASSWORD, login


def test_media_requires_auth(client):
    assert client.get("/api/media/whatever").status_code == 401


def test_media_404_for_unknown(client):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    assert client.get("/api/media/missing").status_code == 404


def test_media_served_to_authenticated_user(client):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    client.app.state.media.save("pic1", ".jpg", b"JPEGDATA")

    res = client.get("/api/media/pic1")
    assert res.status_code == 200
    assert res.content == b"JPEGDATA"


def test_media_rejects_path_traversal(client):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    assert client.get("/api/media/..%2f..%2fapp.db").status_code in (400, 404)
