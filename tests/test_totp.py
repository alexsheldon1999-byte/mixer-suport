"""Одноразовые коды: соответствие RFC 6238 и защита от повтора.

Реализация своя, поэтому первый тест — официальные векторы из приложения B к
RFC. Если они сойдутся, алгоритм совместим с Google Authenticator и любым
другим аутентификатором.
"""
import pytest

from app.services.totp import (
    PERIOD, code_at, code_for_counter, generate_secret, provisioning_uri, verify,
)

# Семя из RFC: ASCII "12345678901234567890" в base32.
RFC_SECRET = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"

# (метка времени, ожидаемый восьмизначный код) — приложение B, режим SHA-1.
RFC_VECTORS = [
    (59, "94287082"),
    (1111111109, "07081804"),
    (1111111111, "14050471"),
    (1234567890, "89005924"),
    (2000000000, "69279037"),
    (20000000000, "65353130"),
]


@pytest.mark.parametrize("timestamp,expected", RFC_VECTORS)
def test_matches_the_rfc_test_vectors(timestamp, expected):
    assert code_at(RFC_SECRET, at=timestamp, digits=8) == expected


def test_a_generated_secret_is_usable_base32():
    secret = generate_secret()
    assert secret.isalnum() and secret.isupper()
    # Секрет должен разбираться собственным кодом — иначе привязка не заработает.
    assert len(code_at(secret, at=0)) == 6


def test_the_current_code_is_accepted():
    secret = generate_secret()
    now = 1_700_000_000
    assert verify(secret, code_at(secret, at=now), at=now) is not None


def test_a_neighbouring_step_is_forgiven():
    """Часы телефона и сервера расходятся — один шаг в обе стороны прощаем."""
    secret = generate_secret()
    now = 1_700_000_000
    assert verify(secret, code_at(secret, at=now - PERIOD), at=now) is not None
    assert verify(secret, code_at(secret, at=now + PERIOD), at=now) is not None


def test_a_distant_code_is_refused():
    secret = generate_secret()
    now = 1_700_000_000
    assert verify(secret, code_at(secret, at=now - PERIOD * 5), at=now) is None
    assert verify(secret, code_at(secret, at=now + PERIOD * 5), at=now) is None


def test_a_used_code_cannot_be_played_twice():
    """Главная защита: подсмотренный код живёт тридцать секунд, и за это время
    его мог бы предъявить кто угодно. Счётчик принятого кода запоминается."""
    secret = generate_secret()
    now = 1_700_000_000
    code = code_at(secret, at=now)

    counter = verify(secret, code, at=now)
    assert counter is not None
    assert verify(secret, code, at=now, last_counter=counter) is None


def test_an_older_code_is_refused_after_a_newer_one():
    """Предыдущий код тоже не подходит: окно не должно открывать дорогу назад."""
    secret = generate_secret()
    now = 1_700_000_000
    counter = verify(secret, code_at(secret, at=now), at=now)
    assert verify(secret, code_at(secret, at=now - PERIOD), at=now, last_counter=counter) is None


def test_garbage_is_refused_without_raising():
    secret = generate_secret()
    for junk in ("", "   ", "abcdef", "12345", "1234567", None, "12 34 56"):
        assert verify(secret, junk) is None


def test_spaces_inside_a_real_code_are_tolerated():
    """Аутентификаторы показывают код как «123 456», и его так и копируют."""
    secret = generate_secret()
    now = 1_700_000_000
    code = code_at(secret, at=now)
    assert verify(secret, f"{code[:3]} {code[3:]}", at=now) is not None


def test_a_wrong_secret_never_matches():
    now = 1_700_000_000
    assert verify(generate_secret(), code_at(generate_secret(), at=now), at=now) is None


def test_the_provisioning_link_is_scannable():
    uri = provisioning_uri("ABCDEF", "analyst")
    assert uri.startswith("otpauth://totp/")
    assert "secret=ABCDEF" in uri and "period=30" in uri and "digits=6" in uri


def test_counters_advance_with_time():
    secret = generate_secret()
    assert code_for_counter(secret, 1) != code_for_counter(secret, 2)
