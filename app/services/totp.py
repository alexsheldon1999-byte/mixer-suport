"""Одноразовые коды по RFC 6238 — второй фактор для ролей с доступом к ПДн.

Своя реализация, а не библиотека: алгоритм — это HMAC от счётчика времени плюс
динамическая усечка, тридцать строк, и он проверяется официальными тест-векторами
из приложения B к RFC. Ради этого тянуть зависимость незачем.

А вот на чём экономить нельзя и здесь не экономлено: сравнение за постоянное
время и защита от повтора. Без второго подсмотренный через плечо код работает
второй раз — в пределах своих тридцати секунд его может предъявить кто угодно.
Поэтому `verify` возвращает счётчик принятого кода, а вызывающий обязан его
сохранить и передать обратно как `last_counter`.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
import time
from urllib.parse import quote

DIGITS = 6
PERIOD = 30
# ±1 шаг: часы телефона и сервера расходятся, и без окна пользователь ловит
# «неверный код» на ровном месте. Больше одного шага — это уже минута с лишним
# жизни у кода, что для второго фактора многовато.
WINDOW = 1


def generate_secret(length: int = 20) -> str:
    """Base32 без выравнивания — в таком виде секрет понимают аутентификаторы."""
    return base64.b32encode(secrets.token_bytes(length)).decode().rstrip("=")


def _decode(secret_b32: str) -> bytes:
    # Приложения показывают секрет без "=", а декодер их требует — дополняем.
    padded = secret_b32.strip().replace(" ", "") + "=" * (-len(secret_b32.strip().replace(" ", "")) % 8)
    return base64.b32decode(padded, casefold=True)


def code_for_counter(secret_b32: str, counter: int, digits: int = DIGITS) -> str:
    mac = hmac.new(_decode(secret_b32), struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = mac[-1] & 0x0F
    truncated = struct.unpack(">I", mac[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(truncated % (10 ** digits)).zfill(digits)


def code_at(secret_b32: str, at: float | None = None, digits: int = DIGITS,
            period: int = PERIOD) -> str:
    """Текущий код. Нужен тестам и привязке; в проверке не используется."""
    return code_for_counter(secret_b32, int((at if at is not None else time.time()) // period), digits)


def verify(
    secret_b32: str,
    code: str,
    *,
    at: float | None = None,
    last_counter: int | None = None,
    digits: int = DIGITS,
    period: int = PERIOD,
    window: int = WINDOW,
) -> int | None:
    """Проверить код. Возвращает счётчик принятого кода или None.

    `last_counter` — счётчик предыдущего успешного входа этого пользователя.
    Коды не старше его отвергаются, поэтому один код нельзя использовать дважды.
    """
    cleaned = (code or "").strip().replace(" ", "")
    if not cleaned.isdigit() or len(cleaned) != digits:
        return None

    now = int((at if at is not None else time.time()) // period)
    for counter in range(now - window, now + window + 1):
        if last_counter is not None and counter <= last_counter:
            continue
        if hmac.compare_digest(code_for_counter(secret_b32, counter, digits), cleaned):
            return counter
    return None


def provisioning_uri(secret_b32: str, account: str, issuer: str = "Mixer Cup Support") -> str:
    """Ссылка otpauth:// — её и кодируем в QR для приложения."""
    label = quote(f"{issuer}:{account}", safe="")
    return (
        f"otpauth://totp/{label}?secret={secret_b32}&issuer={quote(issuer, safe='')}"
        f"&algorithm=SHA1&digits={DIGITS}&period={PERIOD}"
    )
