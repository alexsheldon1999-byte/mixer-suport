"""Отдаёт ли API турниров этих участников.

Проверка под конкретный вопрос: «вот люди, которые точно зарегистрированы —
видит ли их наша панель?». Если нет, это либо пробел в API (завершённые
турниры он не отдаёт вовсе), либо расхождение в написании ника, либо человек
в другом контуре.

На вход — файл со списком, по одной записи на строку. Понимает и ники, и
Steam ID в любом виде: SteamID64, accountID, ссылку на профиль, `STEAM_0:…`.

    python scripts/check_roster_coverage.py список.txt
    python scripts/check_roster_coverage.py список.txt --contour mixer_cup
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import get_settings  # noqa: E402
from app.services.mixer import MixerClient, MixerError, nickname_key  # noqa: E402
from app.services.steam import to_steam64  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("path", type=Path, help="файл со списком, по записи на строку")
    parser.add_argument("--contour", action="append", help="ограничить контуром")
    args = parser.parse_args()

    wanted = [line.strip() for line in
              args.path.read_text(encoding="utf-8").splitlines() if line.strip()]
    print(f"в списке записей: {len(wanted)}")

    settings = get_settings()
    endpoints = settings.mixer_endpoints()
    if args.contour:
        endpoints = {k: v for k, v in endpoints.items() if k in args.contour}

    # Собираем всё, что вообще отдаёт платформа, по всем доступным контурам.
    by_nick: dict[str, dict] = {}
    by_steam: dict[str, dict] = {}
    for contour, (base, key) in endpoints.items():
        client = MixerClient(base, key, contour,
                             roster_ttl_seconds=settings.mixer_roster_ttl_seconds)
        try:
            rows = client.participations()
        except MixerError as exc:
            print(f"  контур {contour}: ОШИБКА {exc}")
            continue
        print(f"  контур {contour:18} участий {len(rows):4}  "
              f"турниров {len(client.known_tournaments())}")
        for row in rows:
            nick = row.get("nickname")
            if nick:
                by_nick.setdefault(nickname_key(nick), row)
            steam = str(row.get("steam_id") or "")
            if steam:
                by_steam.setdefault(steam, row)

    print(f"\nв API всего: {len(by_nick)} ников, {len(by_steam)} Steam ID\n")

    found, missing = [], []
    for entry in wanted:
        # Запись может быть и ником, и идентификатором — пробуем оба пути.
        steam = to_steam64(entry)
        row = by_steam.get(steam) if steam else None
        if row is None:
            row = by_nick.get(nickname_key(entry))
        (found if row else missing).append((entry, row))

    print(f"=== НАЙДЕНЫ: {len(found)} из {len(wanted)} ===")
    for entry, row in found[:10]:
        print(f"  {entry:28} → {row.get('nickname')!r} "
              f"[{row.get('contour')}] {row.get('tournament_name')}")
    if len(found) > 10:
        print(f"  … и ещё {len(found) - 10}")

    print(f"\n=== НЕ НАЙДЕНЫ: {len(missing)} ===")
    for entry, _ in missing:
        print(f"  {entry}")

    if missing:
        print("\nПочему их может не быть:")
        print("  • турнир завершён — список турниров платформы не включает")
        print("    статусы NEW и COMPLETE, такие составы API не отдаёт вовсе;")
        print("  • человек в контуре, который сейчас пуст или недоступен;")
        print("  • ник записан иначе, чем на платформе (пробелы, регистр — учтены,")
        print("    но опечатка или смена ника — нет).")
    return 0 if not missing else 1


if __name__ == "__main__":
    sys.exit(main())
