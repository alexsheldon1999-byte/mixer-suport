"""Выгрузка данных из Sumsub перед переездом на другую платформу.

Sumsub не отдаёт список аппликантов через API — забрать можно только по id
(см. docs/KYC.md §2). Поэтому список id берётся снаружи:

  * `--from-index` — из локального индекса `kyc_links` (то, что мы уже знаем);
  * `--from-csv`   — из выгрузки кокпита (кокпит → Individual applicants →
                     Download custom CSV). Это единственный полный источник.

Итог — один JSON на аппликанта в каталоге выгрузки плюс `index.csv` со сводкой.
Сканы документов тянутся только с `--documents`: это отдельный запрос на каждое
изображение и самые чувствительные данные, поэтому по умолчанию выключено.

    python scripts/export_sumsub.py out/ --from-index
    python scripts/export_sumsub.py out/ --from-csv report.csv --documents
    python scripts/export_sumsub.py out/ --from-index --limit 5 --dry-run
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import get_settings  # noqa: E402
from app.services.sumsub import SumsubClient, SumsubError  # noqa: E402
from app.storage.db import Database  # noqa: E402

# Сводка: по ней видно, что выгрузилось, без чтения самих анкет.
SUMMARY_FIELDS = [
    "applicant_id", "external_user_id", "steam_id64", "created_at",
    "review_answer", "review_status", "level_name", "country",
    "id_doc_type", "documents_saved", "error",
]


def ids_from_index(db_path: Path) -> list[tuple[str, str | None]]:
    """(applicant_id, steam_id64) из локального индекса связок."""
    import sqlite3

    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "SELECT applicant_id, steam_id64 FROM kyc_links ORDER BY created_at_utc"
    ).fetchall()
    conn.close()
    return [(r["applicant_id"], r["steam_id64"]) for r in rows]


def ids_from_csv(path: Path) -> list[tuple[str, str | None]]:
    """(applicant_id, None) из выгрузки кокпита. Имя колонки у Sumsub плавает,
    поэтому ищем по подстроке, а не по точному совпадению."""
    with path.open(encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        if not reader.fieldnames:
            return []
        key = next((f for f in reader.fieldnames if f.lower().replace(" ", "") == "applicantid"), None)
        if key is None:
            key = next((f for f in reader.fieldnames if "applicant" in f.lower() and "id" in f.lower()), None)
        if key is None:
            raise SystemExit(f"в CSV нет колонки с applicantId: {reader.fieldnames}")
        return [(row[key].strip(), None) for row in reader if row.get(key, "").strip()]


def save_documents(client: SumsubClient, applicant: dict, status: dict | None,
                   docs_dir: Path) -> int:
    """Сканы документов и селфи. Каждое изображение — отдельный запрос.

    Идентификаторы лежат в `requiredIdDocsStatus`, разделами `IDENTITY`,
    `SELFIE` и т.п., а не в анкете: в `requiredIdDocs.docSets` только состав
    требуемого набора, без самих изображений. Раздел попадает в имя файла —
    иначе паспорт от селфи потом не отличить.
    """
    inspection_id = applicant.get("inspectionId")
    if not inspection_id or not status:
        return 0
    saved = 0
    for section, body in status.items():
        if not isinstance(body, dict):
            continue
        for image_id in body.get("imageIds") or []:
            try:
                content, content_type = client.document_image(inspection_id, str(image_id))
            except SumsubError as exc:
                print(f"      {section} {image_id}: ошибка {exc}")
                continue
            ext = {"image/jpeg": ".jpg", "image/png": ".png", "application/pdf": ".pdf"}.get(
                content_type.split(";")[0].strip(), ".bin"
            )
            docs_dir.mkdir(parents=True, exist_ok=True)
            (docs_dir / f"{section}_{image_id}{ext}").write_bytes(content)
            saved += 1
    return saved


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("out", type=Path, help="каталог выгрузки")
    parser.add_argument("--from-index", action="store_true", help="id из локального kyc_links")
    parser.add_argument("--from-csv", type=Path, help="id из выгрузки кокпита")
    parser.add_argument("--documents", action="store_true", help="тянуть и сканы документов")
    parser.add_argument("--limit", type=int, help="взять только первые N (для пробы)")
    parser.add_argument("--dry-run", action="store_true", help="показать план и выйти")
    args = parser.parse_args()

    if not args.from_index and not args.from_csv:
        raise SystemExit("нужен источник id: --from-index или --from-csv")

    settings = get_settings()
    if not (settings.sumsub_app_token and settings.sumsub_secret_key):
        raise SystemExit("нет ключей Sumsub в окружении")

    pairs = (ids_from_csv(args.from_csv) if args.from_csv
             else ids_from_index(Path(settings.sqlite_path)))
    # В выгрузке кокпита Steam ID нет — он есть только у нас. Без подстановки
    # связка «аппликант ↔ игрок» потерялась бы именно там, где она и нужна:
    # при переносе в новую систему.
    if args.from_csv:
        known = dict(ids_from_index(Path(settings.sqlite_path)))
        pairs = [(a, s or known.get(a)) for a, s in pairs]
    # Один человек мог подаваться несколько раз — id уникальны, дублей быть не должно.
    seen: set[str] = set()
    pairs = [(a, s) for a, s in pairs if not (a in seen or seen.add(a))]
    if args.limit:
        pairs = pairs[: args.limit]

    print(f"аппликантов к выгрузке: {len(pairs)}")
    print(f"каталог: {args.out.resolve()}")
    print(f"сканы документов: {'ДА' if args.documents else 'нет'}")
    if args.dry_run:
        print("\nсухой прогон — ничего не выгружено")
        return 0

    args.out.mkdir(parents=True, exist_ok=True)
    client = SumsubClient(settings.sumsub_app_token, settings.sumsub_secret_key,
                          settings.sumsub_base_url)
    summary: list[dict] = []
    ok = failed = 0
    try:
        for i, (applicant_id, steam_id) in enumerate(pairs, 1):
            row = {k: "" for k in SUMMARY_FIELDS}
            row["applicant_id"] = applicant_id
            row["steam_id64"] = steam_id or ""
            try:
                applicant = client.applicant(applicant_id)
                if applicant is None:
                    row["error"] = "не найден"
                    failed += 1
                else:
                    status = client.required_id_docs_status(applicant_id)
                    payload = {"applicant": applicant, "required_id_docs_status": status}
                    (args.out / f"{applicant_id}.json").write_text(
                        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
                    info = applicant.get("info") or {}
                    review = applicant.get("review") or {}
                    result = review.get("reviewResult") or {}
                    row.update(
                        external_user_id=applicant.get("externalUserId", ""),
                        created_at=applicant.get("createdAt", ""),
                        review_answer=result.get("reviewAnswer", ""),
                        review_status=review.get("reviewStatus", ""),
                        level_name=applicant.get("levelName", ""),
                        country=info.get("country", ""),
                        id_doc_type=(info.get("idDocs") or [{}])[0].get("idDocType", ""),
                    )
                    if args.documents:
                        row["documents_saved"] = save_documents(
                            client, applicant, status, args.out / "documents" / applicant_id)
                    ok += 1
            except SumsubError as exc:
                row["error"] = str(exc)[:120]
                failed += 1
            summary.append(row)
            if i % 25 == 0 or i == len(pairs):
                print(f"  {i}/{len(pairs)}  успешно {ok}, с ошибкой {failed}")
            # ponytail: последовательно и без пауз. 221 аппликант проходит за
            # пару минут; на тысячах упрёмся в лимит Sumsub — тогда добавить
            # паузу и повтор на 429.
            time.sleep(0.05)
    finally:
        client.close()

    with (args.out / "index.csv").open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=SUMMARY_FIELDS)
        writer.writeheader()
        writer.writerows(summary)

    print(f"\nготово: {ok} выгружено, {failed} с ошибкой")
    print(f"сводка: {(args.out / 'index.csv').resolve()}")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
