"""Проверенные в Didit, которых нет в составах от API — с паспортными данными.

Зачем отдельный файл: список турниров платформы не отдаёт завершённые, и
человек, прошедший верификацию, легко оказывается вне поля зрения — в таблице
игроков его нет, а проверка есть. Обычные выгрузки строятся от состава и таких
не показывают.

Только живые проверки Didit: архив прежней платформы сюда не входит намеренно,
вопрос был именно про новую систему.

    python scripts/export_didit_outside.py out.csv
    python scripts/export_didit_outside.py out.csv --include-unlinked
"""
from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import get_settings  # noqa: E402
from app.services.didit import DiditClient, DiditError, identity_from_decision  # noqa: E402
from app.services.kyc import KycService, document_label, full_name  # noqa: E402
from app.services.mixer import MixerClient  # noqa: E402
from app.storage.db import Database  # noqa: E402
from app.storage.didit_sessions import DiditSessionRepository  # noqa: E402

COLUMNS = [
    "ФИО", "Дата рождения", "Гражданство", "Серия номер", "Документ",
    "Страна документа", "Выдан", "Действует до", "Steam ID", "Кошелёк pcash",
    "Статус", "Проверка", "Заведена", "Почему не в составе",
]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("out", type=Path, help="куда записать CSV")
    parser.add_argument("--include-unlinked", action="store_true",
                        help="и тех, у кого вовсе нет Steam ID")
    args = parser.parse_args()

    settings = get_settings()
    if not settings.didit_ready:
        raise SystemExit("Didit не настроен")

    db = Database(settings.sqlite_path)
    db.initialize()
    client = DiditClient(settings.didit_api_key, settings.didit_workflow_id,
                         settings.didit_base_url, proxy=settings.didit_socks_proxy)
    # Отбор живёт в сервисе — там же, откуда его берёт кнопка в панели. Иначе
    # файл со скрипта и файл из панели однажды разойдутся, и никто не поймёт,
    # какой из них правильный.
    service = KycService(
        {contour: MixerClient(base, key, contour,
                              roster_ttl_seconds=settings.mixer_roster_ttl_seconds)
         for contour, (base, key) in settings.mixer_endpoints().items()},
        client, DiditSessionRepository(db),
    )
    targets = [(row, row["reason"])
               for row in service.didit_outside(include_unlinked=args.include_unlinked)]

    written = failed = 0
    try:
        with args.out.open("w", encoding="utf-8-sig", newline="") as fh:
            writer = csv.writer(fh, delimiter=";")
            writer.writerow(COLUMNS)
            for i, (row, reason) in enumerate(targets, 1):
                try:
                    decision = client.decision(row["session_id"])
                except DiditError as exc:
                    print(f"  {row['session_id'][:8]}… не прочиталась: {str(exc)[:60]}")
                    failed += 1
                    continue
                if decision is None:
                    failed += 1
                    continue
                identity = identity_from_decision(decision)
                document = (identity.get("documents") or [{}])[0]
                writer.writerow([
                    full_name(identity),
                    identity.get("dob") or "",
                    identity.get("country") or "",
                    document.get("number") or "",
                    document_label(document) if document else "",
                    document.get("country") or "",
                    document.get("issued") or "",
                    document.get("valid_until") or "",
                    row.get("vendor_data") or "",
                    identity.get("wallet") or row.get("wallet") or "",
                    row.get("status") or "",
                    row["session_id"],
                    (row.get("created_at_utc") or "")[:19],
                    reason,
                ])
                written += 1
                if i % 20 == 0:
                    print(f"  … {i}/{len(targets)}")
    finally:
        client.close()

    print(f"\nзаписано строк: {written}")
    if failed:
        print(f"не прочиталось: {failed}")
    print(f"файл: {args.out.resolve()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
