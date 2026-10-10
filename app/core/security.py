"""Password hashing (scrypt, stdlib) and HS256 JWT (stdlib). No dependencies."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time

# scrypt cost params — ~16 MB memory, tuned for interactive login latency.
_SCRYPT_N = 2 ** 14
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_MAXMEM = 64 * 1024 * 1024
_SCRYPT_DKLEN = 32


# Look-alike characters (0/O, 1/l/I) are left out: a generated password is read
# off the panel and typed by hand on another device.
_PASSWORD_ALPHABET = "abcdefghijkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def generate_password(groups: int = 3, group_size: int = 4) -> str:
    """Readable random password, e.g. `Kf7q-pQx2-mR9v` (~70 bits)."""
    return "-".join(
        "".join(secrets.choice(_PASSWORD_ALPHABET) for _ in range(group_size))
        for _ in range(groups)
    )


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(
        password.encode(), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P,
        maxmem=_SCRYPT_MAXMEM, dklen=_SCRYPT_DKLEN,
    )
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt_hex, hash_hex = stored.split("$")
        if scheme != "scrypt":
            return False
        dk = hashlib.scrypt(
            password.encode(), salt=bytes.fromhex(salt_hex),
            n=int(n), r=int(r), p=int(p), maxmem=_SCRYPT_MAXMEM, dklen=len(hash_hex) // 2,
        )
        return hmac.compare_digest(dk.hex(), hash_hex)
    except (ValueError, TypeError):
        return False


# --- JWT (HS256) ---

def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _b64url_decode(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * ((4 - len(s) % 4) % 4))


_HEADER_B64 = _b64url_encode(b'{"alg":"HS256","typ":"JWT"}')


def create_jwt(claims: dict, secret: str, ttl_hours: int) -> str:
    payload = {**claims, "exp": int(time.time()) + ttl_hours * 3600}
    body = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode())
    msg = f"{_HEADER_B64}.{body}".encode()
    sig = _b64url_encode(hmac.new(secret.encode(), msg, hashlib.sha256).digest())
    return f"{_HEADER_B64}.{body}.{sig}"


def decode_jwt(token: str, secret: str) -> dict:
    try:
        header, body, sig = token.split(".")
    except ValueError:
        raise ValueError("malformed token")
    if header != _HEADER_B64:
        raise ValueError("invalid token header")
    expected = _b64url_encode(hmac.new(secret.encode(), f"{header}.{body}".encode(), hashlib.sha256).digest())
    if not hmac.compare_digest(sig, expected):
        raise ValueError("invalid signature")
    try:
        payload = json.loads(_b64url_decode(body))
    except Exception as exc:
        raise ValueError("invalid token payload") from exc
    if payload.get("exp", 0) < time.time():
        raise ValueError("token expired")
    return payload
