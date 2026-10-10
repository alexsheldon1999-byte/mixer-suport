"""Разовое наполнение индекса связок по выгрузке из кокпита Sumsub.

Зачем скрипт, а не запрос: Sumsub не умеет искать и не отдаёт список
аппликантов через API — выгрузка живёт только в кокпите. Поэтому историю
приходится заносить руками один раз, а дальше индекс поддерживает вебхук.

Как получить входной файл: кокпит → Individual applicants → Download custom CSV.
Достаточно двух колонок — applicantId и externalUserId; персональные поля
выгружать не нужно, скрипт их не читает.

    python scripts/backfill_kyc_links.py "Applicant CSV Report.csv"
    python scripts/backfill_kyc_links.py report.csv --limit 50 --dry-run
"""
from __future__ import annotations

import argparse
import csv
import logging
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import get_settings  # noqa: E402
from app.services.steam import to_steam64  # noqa: E402
from app.services.sumsub import SumsubClient, SumsubError, steam_id_from_applicant  # noqa: E402
from app.storage.db import Database  # noqa: E402
from app.storage.kyc_links import KycLinkRepository  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(message)s")
logger = logging.getLogger("backfill")


def applicant_ids(path: Path) -> list[str]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    if not rows or "applicantId" not in rows[0]:
        raise SystemExit(f"в {path.name} нет колонки applicantId")
    return [row["applicantId"].strip() for row in rows if row.get("applicantId", "").strip()]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv_path", type=Path, help="выгрузка Applicant CSV Report")
    parser.add_argument("--limit", type=int, default=0, help="обработать только первые N")
    parser.add_argument("--dry-run", action="store_true", help="ничего не записывать")
    parser.add_argument("--pause", type=float, default=0.2,
                        help="пауза между запросами, секунд (лимит Sumsub)")
    args = parser.parse_args()

    settings = get_settings()
    if not (settings.sumsub_app_token and settings.sumsub_secret_key):
        raise SystemExit("нет SUMSUB_APP_TOKEN / SUMSUB_SECRET_KEY в .env")

    ids = applicant_ids(args.csv_path)
    if args.limit:
        ids = ids[: args.limit]
    logger.info("аппликантов в выгрузке: %d", len(ids))

    client = SumsubClient(
        settings.sumsub_app_token, settings.sumsub_secret_key, settings.sumsub_base_url
    )
    db = Database(settings.sqlite_path)
    db.initialize()
    links = KycLinkRepository(db)

    linked = missing = no_steam = failed = 0
    for position, applicant_id in enumerate(ids, start=1):
        try:
            applicant = client.applicant(applicant_id)
        except SumsubError as exc:
            logger.warning("  %s — ошибка: %s", applicant_id, exc)
            failed += 1
            continue
        if applicant is None:
            missing += 1
            continue

        # Если платформа уже кладёт в externalUserId настоящий SteamID64 —
        # это надёжнее анкеты, которую игрок заполняет руками.
        external = to_steam64(applicant.get("externalUserId"))
        steam64 = external or steam_id_from_applicant(applicant)
        if not steam64:
            no_steam += 1
            continue

        review = applicant.get("review") or {}
        if not args.dry_run:
            links.upsert(
                applicant_id,
                steam64,
                source="external_user_id" if external else "questionnaire",
                review_answer=(review.get("reviewResult") or {}).get("reviewAnswer"),
                review_status=review.get("reviewStatus"),
                level_name=review.get("levelName") or applicant.get("levelName"),
                created_at_utc=applicant.get("createdAt"),
            )
        linked += 1
        logger.info("  %s → %s (%s)", applicant_id, steam64,
                    "externalUserId" if external else "анкета")

        if position < len(ids):
            time.sleep(args.pause)

    logger.info(
        "\nсвязано: %d | без Steam ID: %d | не найдено: %d | ошибок: %d",
        linked, no_steam, missing, failed,
    )
    if no_steam and not linked:
        logger.info(
            "\nНи одной связки. Проверьте в кокпите, к какому уровню верификации\n"
            "прицеплена анкета со Steam ID: если игроки проходят другой уровень,\n"
            "поле просто не собирается и связывать нечего."
        )
    client.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
