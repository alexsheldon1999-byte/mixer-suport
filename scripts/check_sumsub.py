"""Разведка перед ролью аналитика: есть ли мост MIXER → Sumsub.

Sumsub не умеет искать аппликантов — достать можно только по applicantId или по
externalUserId. MIXER API отдаёт по игроку лишь nickname/steam_id/mmr. Значит вся
затея держится на одном допущении: в externalUserId лежит что-то, выводимое из
MIXER. Скрипт это допущение проверяет и больше ничего не делает.

Персональные данные НЕ печатаются: только имена полей, типы и длины. Нам нужна
форма ответа, а не чей-то паспорт.

    python scripts/check_sumsub.py
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import sys
import time
from urllib.parse import quote

import httpx
from dotenv import load_dotenv

load_dotenv()

SUMSUB_BASE = os.getenv("SUMSUB_BASE_URL", "https://api.sumsub.com")
SUMSUB_TOKEN = os.getenv("SUMSUB_APP_TOKEN", "")
SUMSUB_SECRET = os.getenv("SUMSUB_SECRET_KEY", "")
MIXER_BASE = os.getenv("MIXER_API_BASE_URL", "https://api.mixer-cup.gg")
MIXER_KEY = os.getenv("MIXER_API_KEY", "")

# Значения этих полей безопасно показать: это статусы и коды стран, не ПДн.
SAFE_FIELDS = {
    "idDocType", "country", "reviewStatus", "reviewAnswer", "levelName",
    "reviewRejectType", "createdAt", "type", "clientId",
}


def sumsub_headers(method: str, path: str, body: bytes = b"") -> dict[str, str]:
    """Подпись Sumsub: HMAC-SHA256 от ts + METHOD + путь_с_query + тело.

    Окно валидности — минута, поэтому уехавшие часы на сервере дают ровный 401.
    """
    ts = str(int(time.time()))
    msg = ts.encode() + method.upper().encode() + path.encode() + body
    return {
        "X-App-Token": SUMSUB_TOKEN,
        "X-App-Access-Ts": ts,
        "X-App-Access-Sig": hmac.new(SUMSUB_SECRET.encode(), msg, hashlib.sha256).hexdigest(),
        "Accept": "application/json",
    }


def shape(value, path: str = "", out: list[str] | None = None, depth: int = 0) -> list[str]:
    """Структура ответа без значений: имя поля, тип, длина."""
    out = [] if out is None else out
    if depth > 4:
        return out
    if isinstance(value, dict):
        for key, item in value.items():
            here = f"{path}.{key}" if path else key
            if key in SAFE_FIELDS and isinstance(item, (str, int, bool)):
                out.append(f"  {here} = {item!r}")
            elif isinstance(item, (dict, list)):
                shape(item, here, out, depth + 1)
            elif item is None:
                out.append(f"  {here}: null")
            else:
                kind = type(item).__name__
                size = f" len={len(item)}" if isinstance(item, str) else ""
                out.append(f"  {here}: <{kind}{size}>")
    elif isinstance(value, list):
        out.append(f"  {path}: <list len={len(value)}>")
        if value:
            shape(value[0], f"{path}[0]", out, depth + 1)
    return out


def lookup(client: httpx.Client, external_user_id: str):
    """GET /resources/applicants/-;externalUserId={id}/one"""
    encoded = quote(external_user_id, safe="")
    path = f"/resources/applicants/-;externalUserId={encoded}/one"
    res = client.get(SUMSUB_BASE + path, headers=sumsub_headers("GET", path))
    return res


def main() -> int:
    if not SUMSUB_TOKEN or not SUMSUB_SECRET:
        print("нет SUMSUB_APP_TOKEN / SUMSUB_SECRET_KEY в .env")
        return 1

    with httpx.Client(timeout=20.0) as client:
        # 1. Живые игроки из MIXER.
        print(f"[1] MIXER {MIXER_BASE}/v1/mixer/tournaments")
        res = client.get(
            f"{MIXER_BASE}/v1/mixer/tournaments",
            headers={"Authorization": f"Bearer {MIXER_KEY}"},
        )
        print(f"    HTTP {res.status_code}")
        if res.status_code != 200:
            print(f"    тело: {res.text[:400]}")
            return 1
        tournaments = res.json()
        print(f"    турниров: {len(tournaments)} — {[t.get('status') for t in tournaments]}")

        candidates: list[tuple[str, str]] = []
        for tournament in tournaments[:3]:
            tid = tournament.get("id")
            res = client.get(
                f"{MIXER_BASE}/v1/mixer/tournaments/{tid}/participants",
                headers={"Authorization": f"Bearer {MIXER_KEY}"},
            )
            print(f"[2] участники турнира {tid}: HTTP {res.status_code}")
            if res.status_code != 200:
                continue
            players = res.json()
            print(f"    игроков: {len(players)}")
            if players:
                sample = players[0]
                print(f"    поля игрока: {sorted(sample.keys())}")
                print(f"    формат steam_id: {str(sample.get('steam_id'))[:6]}… "
                      f"len={len(str(sample.get('steam_id')))}")
            for player in players[:4]:
                nick, steam = player.get("nickname"), str(player.get("steam_id") or "")
                if nick:
                    candidates.append(("nickname", nick))
                if steam:
                    candidates.append(("steam_id", steam))
                    if steam.startswith("steam_"):
                        candidates.append(("steam_id без префикса", steam[len("steam_"):]))
            if candidates:
                break

        if not candidates:
            print("\nНи одного живого игрока не получено — проверять externalUserId нечем.")
            return 1

        # 2. Главная проверка: отзывается ли Sumsub хоть на один из них.
        print(f"\n[3] Sumsub: пробую {len(candidates)} кандидатов в externalUserId")
        hit = None
        for kind, value in candidates:
            res = lookup(client, value)
            print(f"    {kind:24} {value[:28]:30} → HTTP {res.status_code}")
            if res.status_code == 200:
                hit = (kind, value, res.json())
                break
            if res.status_code == 401:
                print(f"      тело: {res.text[:300]}")
                break
            if res.status_code == 429:
                print("      rate limit, останавливаюсь")
                break

        if hit is None:
            print("\nВЕРДИКТ: моста нет. Ни ник, ни steam_id не являются externalUserId.")
            print("Нужен applicantId из кокпита, чтобы посмотреть, что там на самом деле.")
            return 2

        kind, value, applicant = hit
        print(f"\nВЕРДИКТ: мост есть — externalUserId == {kind} ({value!r})")
        print("\nСтруктура аппликанта (значения ПДн скрыты):")
        for line in shape(applicant):
            print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
