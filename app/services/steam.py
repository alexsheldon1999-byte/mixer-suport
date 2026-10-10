"""Приведение свободного ввода игрока к SteamID64.

Поле «Steam ID» в анкете Sumsub — свободный текст, и вписывают туда всё подряд:
сам SteamID64, ссылку на профиль, старые форматы `STEAM_0:…` и `[U:1:…]`,
голый accountId, vanity-имя. MIXER API отдаёт только чистый SteamID64, поэтому
сводить надо к нему.

Функция намеренно возвращает None вместо догадки. Здесь это не перестраховка:
по результату сопоставления аналитику показывают паспорт, и ошибка означает
паспорт постороннего человека под чужим ником.
"""
from __future__ import annotations

import re

# SteamID64 = STEAM_BASE + accountId, где accountId влезает в uint32. Проверка
# по этому диапазону отсеивает выдуманные числа надёжнее, чем счёт цифр.
STEAM_BASE = 76561197960265728
MAX_ACCOUNT_ID = 2**32 - 1

_PROFILE_URL = re.compile(r"steamcommunity\.com/profiles/(\d{17})")
# SteamID64 внутри произвольного текста. Границы — не цифры, чтобы не выкусить
# 17 цифр из середины числа подлиннее.
_EMBEDDED_64 = re.compile(r"(?<!\d)(7656119\d{10})(?!\d)")
_STEAM2 = re.compile(r"^STEAM_[0-5]:([01]):(\d+)$", re.IGNORECASE)
_STEAM3 = re.compile(r"^\[?U:1:(\d+)\]?$", re.IGNORECASE)


def _from_account_id(account_id: int) -> str | None:
    if 1 <= account_id <= MAX_ACCOUNT_ID:
        return str(STEAM_BASE + account_id)
    return None


def to_steam64(raw: str | None) -> str | None:
    """Свободный ввод → SteamID64 строкой. None, если распознать нельзя."""
    if not raw or not isinstance(raw, str):
        return None
    # Хвостовую косую черту оставляет копирование из адресной строки:
    # «76561198985533598/». В архиве Sumsub так записан не один игрок.
    value = raw.strip().rstrip("/").strip()
    if not value:
        return None

    url = _PROFILE_URL.search(value)
    if url:
        value = url.group(1)
    else:
        # Ссылки на сторонние справочники: steamid.io/lookup/7656…,
        # steamid.xyz/7656… и подобные. SteamID64 узнаваем сам по себе —
        # 17 цифр с префиксом 7656119, — поэтому берём его откуда угодно, но
        # только если он в строке ровно один: два номера — это уже не ответ,
        # а загадка, и угадывать между ними нельзя.
        found = set(_EMBEDDED_64.findall(value))
        if len(found) == 1 and not value.isdigit():
            value = found.pop()

    # Пишут «id76561198…». Префикс отбрасываем только если дальше одни цифры,
    # иначе это vanity-имя вида steamcommunity.com/id/<name>.
    if len(value) > 2 and value[:2].lower() == "id" and value[2:].isdigit():
        value = value[2:]

    legacy = _STEAM2.match(value)
    if legacy:
        parity, half = int(legacy.group(1)), int(legacy.group(2))
        return _from_account_id(half * 2 + parity)

    modern = _STEAM3.match(value)
    if modern:
        return _from_account_id(int(modern.group(1)))

    if value.isdigit():
        number = int(value)
        # Больше базы — это уже SteamID64; всё равно проверяем диапазон, чтобы
        # 17-значный мусор не прошёл только за то, что он длинный.
        account_id = number - STEAM_BASE if number > STEAM_BASE else number
        return _from_account_id(account_id)

    # ponytail: vanity-имя не разворачиваем — для этого нужен ключ Steam Web API
    # (ISteamUser/ResolveVanityURL). Появится потребность — добавим резолвер с
    # кэшем; пока честнее вернуть None, чем угадать не того игрока.
    return None
