import pytest

from app.core.security import create_jwt, decode_jwt, hash_password, verify_password


def test_password_hash_roundtrip():
    stored = hash_password("correct horse")
    assert stored.startswith("scrypt$")
    assert verify_password("correct horse", stored)
    assert not verify_password("wrong", stored)


def test_password_hash_is_salted():
    assert hash_password("same") != hash_password("same")


def test_jwt_roundtrip():
    token = create_jwt({"user_id": 5, "role": "cm"}, "secret" * 6, 8)
    payload = decode_jwt(token, "secret" * 6)
    assert payload["user_id"] == 5
    assert payload["role"] == "cm"


def test_jwt_rejects_tampered_signature():
    token = create_jwt({"user_id": 1, "role": "superuser"}, "s" * 32, 8)
    header, body, _sig = token.split(".")
    forged = create_jwt({"user_id": 1, "role": "superuser"}, "other-secret", 8).split(".")[2]
    with pytest.raises(ValueError):
        decode_jwt(f"{header}.{body}.{forged}", "s" * 32)


def test_jwt_rejects_expired():
    token = create_jwt({"user_id": 1}, "s" * 32, -1)
    with pytest.raises(ValueError, match="expired"):
        decode_jwt(token, "s" * 32)
