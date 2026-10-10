"""Достать связку с игроком и кошелёк из анкеты.

`vendor_data` проставляется только при создании сессии, и задним числом его не
задать — в API такого эндпоинта нет. Но SteamID64 игрок вписывает руками в
анкету потока, ровно как делал в Sumsub. Оттуда его и берём.

Скрипт нужен разово, для уже накопившихся проверок. Дальше связка ставится сама:
панель создаёт сессию с `vendor_data`, а разбор решения всё равно смотрит в
анкету как в запасной источник.

    python scripts/backfill_didit_links.py --dry-run
    python scripts/backfill_didit_links.py
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import get_settings  # noqa: E402
from app.services.didit import (  # noqa: E402
    DiditClient, DiditError, steam_id_from_decision, wallet_from_decision,
)
from app.storage.db import Database  # noqa: E402
from app.storage.didit_sessions import DiditSessionRepository  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true", help="показать и ничего не писать")
    parser.add_argument("--limit", type=int, help="взять только первые N")
    args = parser.parse_args()

    settings = get_settings()
    if not settings.didit_ready:
        raise SystemExit("Didit не настроен")

    db = Database(settings.sqlite_path)
    db.initialize()
    sessions = DiditSessionRepository(db)
    client = DiditClient(settings.didit_api_key, settings.didit_workflow_id,
                         settings.didit_base_url, proxy=settings.didit_socks_proxy)

    with db.connect() as conn:
        # Берём и тех, у кого нет кошелька: он появился в базе позже связки, и
        # у ранее разобранных проверок колонка пустая.
        pending = [r[0] for r in conn.execute(
            "SELECT session_id FROM didit_sessions "
            "WHERE vendor_data IS NULL OR vendor_data = '' "
            "   OR wallet IS NULL OR wallet = '' ORDER BY created_at_utc")]
    if args.limit:
        pending = pending[: args.limit]
    print(f"проверок без связки: {len(pending)}")

    linked = no_answer = failed = 0
    try:
        for i, session_id in enumerate(pending, 1):
            try:
                decision = client.decision(session_id)
            except DiditError as exc:
                print(f"  {session_id[:8]}… решение не отдалось: {str(exc)[:60]}")
                failed += 1
                continue
            if decision is None:
                failed += 1
                continue
            steam64 = steam_id_from_decision(decision)
            wallet = wallet_from_decision(decision)
            if not steam64 and not wallet:
                no_answer += 1
                continue
            if steam64:
                linked += 1
            mark = f"steam {steam64[:6]}…{steam64[-4:]}" if steam64 else "без связки"
            print(f"  {session_id[:8]}… → {mark}{' + кошелёк' if wallet else ''}")
            if not args.dry_run:
                sessions.upsert(session_id, vendor_data=steam64,
                                status=decision.get("status"),
                                workflow_id=decision.get("workflow_id"),
                                wallet=wallet,
                                source="questionnaire")
            if i % 20 == 0:
                print(f"  … {i}/{len(pending)}")
    finally:
        client.close()

    print(f"\nсвязано: {linked}")
    print(f"без ответа в анкете: {no_answer}")
    print(f"не удалось прочитать: {failed}")
    if args.dry_run:
        print("\nсухой прогон — ничего не записано")
    return 0


if __name__ == "__main__":
    sys.exit(main())
