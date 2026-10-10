"""Steam ID для архивных записей со ссылкой вида steamcommunity.com/id/<имя>.

Из такой ссылки номер не вычислить — его знает только Steam. Без номера
человек, прошедший проверку в Sumsub, не связывается с игроком турнира и
показывается в панели как «нет связки». Остальные формы (номер, /profiles/,
сторонние справочники) разбираются на лету в `kyc_archive._steam_of`; здесь —
только то, для чего нужен запрос наружу.

Делается один раз и пишется в архив, а не при каждом чтении: иначе список
игроков зависел бы от доступности Steam и платил бы за неё при каждом старте.

Цифры в имени не делают его номером: /id/4134431521 разворачивается в
76561198360312044, а не в accountID 4134431521 — это другой человек.

    python scripts/resolve_archive_vanity.py            # посмотреть, что найдётся
    python scripts/resolve_archive_vanity.py --write    # записать
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
import time
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import get_settings  # noqa: E402

_VANITY = re.compile(r"steamcommunity\.com/id/([A-Za-z0-9_\-\.]+)", re.IGNORECASE)
_STEAM64 = re.compile(r"<steamID64>(7656119\d{10})</steamID64>")


def vanity_names(api_json: str | None) -> set[str]:
    """Все имена /id/<имя> из ответов анкеты."""
    try:
        api = json.loads(api_json or "{}").get("applicant") or {}
    except (ValueError, AttributeError):
        return set()
    names = set()
    for questionnaire in api.get("questionnaires") or []:
        for section in (questionnaire.get("sections") or {}).values():
            for item in ((section or {}).get("items") or {}).values():
                names.update(m.lower() for m in _VANITY.findall(str((item or {}).get("value") or "")))
    return names


_BARE = re.compile(r"^[A-Za-z0-9_\-]{3,32}$")


def bare_names(api_json: str | None) -> set[str]:
    """Ответы, похожие на голое имя профиля: «InsultT1», «2sadanddepressed».

    Такое слово может оказаться чьим угодно именем — в отличие от ссылки, оно
    не говорит, что это вообще Steam. Поэтому отсюда берутся только
    кандидаты, а засчитываются они лишь при подтверждении составом турнира.
    Кошельки (.pcash) и числа сюда не попадают — для них свои правила.
    """
    try:
        api = json.loads(api_json or "{}").get("applicant") or {}
    except (ValueError, AttributeError):
        return set()
    names = set()
    for questionnaire in api.get("questionnaires") or []:
        for section in (questionnaire.get("sections") or {}).values():
            for item in ((section or {}).get("items") or {}).values():
                value = str((item or {}).get("value") or "").strip()
                if _BARE.match(value) and not value.isdigit():
                    names.add(value.lower())
    return names


def roster_steam_ids() -> set[str]:
    """SteamID64 всех участников доступных турниров — подтверждение для голых имён."""
    from app.services.mixer import MixerClient

    settings = get_settings()
    ids: set[str] = set()
    for contour, (base, key) in settings.mixer_endpoints().items():
        client = MixerClient(base, key, contour,
                             roster_ttl_seconds=settings.mixer_roster_ttl_seconds)
        ids.update(str(p.get("steam_id")) for p in client.participations() if p.get("steam_id"))
    return ids


def resolve(client: httpx.Client, name: str) -> str | None:
    """Имя → SteamID64 через публичный XML профиля. Ключ API не нужен."""
    try:
        res = client.get(f"https://steamcommunity.com/id/{name}/?xml=1")
    except httpx.HTTPError:
        return None
    found = _STEAM64.search(res.text) if res.status_code == 200 else None
    return found.group(1) if found else None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--write", action="store_true", help="записать найденное в архив")
    args = parser.parse_args()

    path = Path(get_settings().sumsub_archive_path or "")
    if not path.is_file():
        raise SystemExit(f"архив не найден: {path}")

    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    rows = conn.execute("SELECT applicant_id, review_answer, api_json FROM applicants "
                        "WHERE steam_id64 IS NULL OR steam_id64 = ''").fetchall()

    plan: list[tuple[str, str, str]] = []
    unresolved: list[tuple[str, str]] = []
    roster: set[str] | None = None
    with httpx.Client(timeout=15.0, follow_redirects=True) as client:
        for row in rows:
            names = vanity_names(row["api_json"])
            bare = False
            if not names:
                # Ссылки нет — пробуем голое имя, но с подтверждением составом.
                names = bare_names(row["api_json"])
                bare = True
            if not names:
                continue
            ids = {name: resolve(client, name) for name in sorted(names)}
            time.sleep(0.5)   # Steam режет частые запросы с одного адреса
            resolved = {v for v in ids.values() if v}
            if bare and resolved:
                if roster is None:
                    roster = roster_steam_ids()
                # Слово, ведущее ровно на участника турнира, — не совпадение;
                # ведущее куда-то ещё — вполне может быть чужим профилем.
                resolved &= roster
            # Как и в разборе анкеты: два разных профиля — не угадываем.
            if len(resolved) == 1:
                label = ", ".join(names) + (" (имя без ссылки)" if bare else "")
                plan.append((row["applicant_id"], label, resolved.pop()))
            elif not bare:
                unresolved.append((row["applicant_id"], ", ".join(f"{k}→{v}" for k, v in ids.items())))

    for applicant_id, names, steam in plan:
        print(f"  {applicant_id}  {names:28} → {steam}")
    print(f"\nразрешено: {len(plan)}")
    for applicant_id, why in unresolved:
        print(f"  НЕ РАЗРЕШЕНО {applicant_id}: {why}")

    if not args.write:
        print("\nничего не записано — запустите с --write")
        return 0

    # Откат — файлом команд, а не копией архива. Полная копия весит 360 МБ и
    # однажды заполнила диск сервера целиком: панель легла. А правка здесь —
    # только заполнение пустых ячеек, и вернуть её можно точно и дёшево.
    rollback = path.with_name(f"{path.stem}.rollback-{time.strftime('%Y%m%d-%H%M%S')}.sql")
    rollback.write_text("".join(
        f"UPDATE applicants SET steam_id64 = NULL WHERE applicant_id = '{applicant_id}';\n"
        for applicant_id, _, _ in plan), encoding="utf-8")
    rollback.chmod(0o600)
    with conn:
        conn.executemany("UPDATE applicants SET steam_id64 = ? WHERE applicant_id = ? "
                         "AND (steam_id64 IS NULL OR steam_id64 = '')",
                         [(steam, applicant_id) for applicant_id, _, steam in plan])
    # Утилиты sqlite3 на сервере нет — откат через тот же Python.
    print(f"\nзаписано: {len(plan)}; откат:\n  python -c \"import sqlite3,sys; "
          f"c=sqlite3.connect(sys.argv[1]); c.executescript(open(sys.argv[2]).read())\" "
          f"{path} {rollback}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
