import base64
import hashlib
import hmac
import json
import time

from fastapi import Cookie, Depends, Header, HTTPException, status

from app.core.config import Settings, get_settings


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _b64url_decode(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * ((4 - len(s) % 4) % 4))


_HEADER_B64 = _b64url_encode(b'{"alg":"HS256","typ":"JWT"}')


def create_jwt(role: str, secret: str, expire_hours: int = 8) -> str:
    payload = {"role": role, "exp": int(time.time()) + expire_hours * 3600}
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
    msg = f"{header}.{body}".encode()
    expected = _b64url_encode(hmac.new(secret.encode(), msg, hashlib.sha256).digest())
    if not hmac.compare_digest(sig, expected):
        raise ValueError("invalid signature")
    try:
        payload = json.loads(_b64url_decode(body))
    except Exception as exc:
        raise ValueError("invalid token payload") from exc
    if payload.get("exp", 0) < time.time():
        raise ValueError("token expired")
    return payload


ADMIN_SESSION_COOKIE = "admin_session"


def _token_from_auth(authorization: str | None, cookie_token: str | None) -> str | None:
    if authorization and authorization.startswith("Bearer "):
        return authorization.removeprefix("Bearer ")
    return cookie_token


def _require_role(role: str, authorization: str | None, cookie_token: str | None, secret: str) -> dict:
    token = _token_from_auth(authorization, cookie_token)
    if not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="missing bearer token")
    try:
        payload = decode_jwt(token, secret)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc))
    if payload.get("role") != role:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="insufficient role")
    return payload


def require_admin(
    authorization: str | None = Header(default=None),
    admin_session: str | None = Cookie(default=None),
    settings: Settings = Depends(get_settings),
) -> dict:
    token = _token_from_auth(authorization, admin_session)
    if not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="missing bearer token")
    try:
        payload = decode_jwt(token, settings.admin_jwt_secret)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc))
    if payload.get("role") not in {"support", "broadcast"}:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="insufficient role")
    return payload


def require_support(
    authorization: str | None = Header(default=None),
    admin_session: str | None = Cookie(default=None),
    settings: Settings = Depends(get_settings),
) -> dict:
    return _require_role("support", authorization, admin_session, settings.admin_jwt_secret)


def require_broadcast(
    authorization: str | None = Header(default=None),
    admin_session: str | None = Cookie(default=None),
    settings: Settings = Depends(get_settings),
) -> dict:
    return _require_role("broadcast", authorization, admin_session, settings.admin_jwt_secret)
