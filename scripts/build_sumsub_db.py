"""Сборка единой базы по выгрузке Sumsub: анкеты, документы и селфи в одном файле.

Источников два, и они дополняют друг друга:

  * ответы API (`<applicantId>.json` из export_sumsub.py) — паспортные поля,
    MRZ, согласия, статус документов;
  * выгрузка кокпита (CSV) — почта, телефон, риск-метки, причины отказа,
    возраст на момент проверки. Через API этих полей нет.

Поэтому в базу кладём и разобранные колонки (по ним удобно искать), и оба
исходника целиком — `api_json` и `cockpit_json`. Так перенос не потеряет поле,
которое я не догадался разложить.

Картинки лежат прямо в базе: один файл проще передать и невозможно растерять
по дороге. Достать их обратно — `--extract <каталог>`.

    python scripts/build_sumsub_db.py /tmp/sumsub-final --csv /tmp/cockpit.csv --out /tmp/sumsub.db
    python scripts/build_sumsub_db.py --db /tmp/sumsub.db --extract /tmp/photos
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS applicants (
    applicant_id      TEXT PRIMARY KEY,
    external_user_id  TEXT,
    steam_id64        TEXT,          -- наша связка с игроком; в кокпите её нет
    created_at        TEXT,
    level_name        TEXT,
    applicant_status  TEXT,          -- Approved | Rejected | Documents Requested | ...
    review_status     TEXT,          -- completed | init
    review_answer     TEXT,          -- GREEN | RED | NULL
    review_reject_type TEXT,
    reject_labels     TEXT,
    client_comment    TEXT,

    first_name        TEXT,
    first_name_en     TEXT,
    middle_name       TEXT,
    middle_name_en    TEXT,
    last_name         TEXT,
    last_name_en      TEXT,
    dob               TEXT,
    country           TEXT,
    nationality       TEXT,
    gender            TEXT,
    place_of_birth    TEXT,
    email             TEXT,
    phone             TEXT,
    age_at_verification TEXT,
    ip_country        TEXT,
    language          TEXT,

    id_doc_type       TEXT,
    id_doc_country    TEXT,
    id_doc_number     TEXT,
    id_doc_issued     TEXT,
    id_doc_valid_until TEXT,
    id_doc_authority  TEXT,
    mrz_line1         TEXT,
    mrz_line2         TEXT,

    agreement_accepted_at TEXT,
    agreement_ip      TEXT,
    inspection_id     TEXT,
    documents_count   INTEGER NOT NULL DEFAULT 0,

    api_json          TEXT,          -- ответ API целиком
    cockpit_json      TEXT           -- строка CSV целиком
);

CREATE TABLE IF NOT EXISTS documents (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    applicant_id  TEXT NOT NULL REFERENCES applicants(applicant_id),
    section       TEXT NOT NULL,     -- IDENTITY | SELFIE | ...
    image_id      TEXT NOT NULL,
    file_name     TEXT NOT NULL,
    content_type  TEXT,
    byte_size     INTEGER NOT NULL,
    sha256        TEXT NOT NULL,
    content       BLOB NOT NULL,
    UNIQUE (applicant_id, image_id)
);

CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);

CREATE INDEX IF NOT EXISTS idx_applicants_steam ON applicants(steam_id64);
CREATE INDEX IF NOT EXISTS idx_applicants_email ON applicants(email);
CREATE INDEX IF NOT EXISTS idx_applicants_answer ON applicants(review_answer);
CREATE INDEX IF NOT EXISTS idx_documents_applicant ON documents(applicant_id);

-- Фото лица отдельно: при переносе они нужны чаще остальных сканов.
CREATE VIEW IF NOT EXISTS selfies AS
    SELECT d.applicant_id, a.last_name_en, a.first_name_en, d.file_name, d.byte_size
      FROM documents d JOIN applicants a USING (applicant_id)
     WHERE d.section = 'SELFIE';
"""

EXT_TO_TYPE = {".jpg": "image/jpeg", ".png": "image/png", ".pdf": "application/pdf"}


def cockpit_rows(path: Path | None) -> dict[str, dict]:
    if path is None:
        return {}
    with path.open(encoding="utf-8-sig", newline="") as fh:
        return {r["applicantId"].strip(): r for r in csv.DictReader(fh)
                if r.get("applicantId", "").strip()}


def steam_ids(db_path: Path | None) -> dict[str, str]:
    """Связка аппликант → SteamID64 из нашего индекса. В Sumsub её нет."""
    if db_path is None or not db_path.exists():
        return {}
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        return {a: s for a, s in conn.execute("SELECT applicant_id, steam_id64 FROM kyc_links")}
    except sqlite3.Error:
        return {}
    finally:
        conn.close()


def build(export_dir: Path, csv_path: Path | None, links_db: Path | None, out: Path) -> int:
    if out.exists():
        out.unlink()
    conn = sqlite3.connect(out)
    conn.executescript(SCHEMA)

    cockpit = cockpit_rows(csv_path)
    steam = steam_ids(links_db)
    docs_root = export_dir / "documents"

    files = sorted(export_dir.glob("*.json"))
    print(f"анкет в выгрузке: {len(files)}")
    print(f"строк в CSV кокпита: {len(cockpit)}")

    inserted = images = 0
    for path in files:
        payload = json.loads(path.read_text(encoding="utf-8"))
        api = payload.get("applicant") or {}
        applicant_id = api.get("id") or path.stem
        info = api.get("info") or {}
        doc = (info.get("idDocs") or [{}])[0]
        review = api.get("review") or {}
        result = review.get("reviewResult") or {}
        agreement = api.get("agreement") or {}
        row = cockpit.get(applicant_id, {})

        # Число «?» считаем от самих значений: руками их пересчитывать при
        # каждой правке схемы — верный способ однажды ошибиться.
        values = (
                applicant_id,
                api.get("externalUserId") or row.get("externalUserId"),
                steam.get(applicant_id),
                api.get("createdAt") or row.get("createdAt"),
                api.get("levelName") or row.get("levelName"),
                row.get("applicantStatus"),
                review.get("reviewStatus") or row.get("reviewStatus"),
                result.get("reviewAnswer") or row.get("reviewAnswer"),
                result.get("reviewRejectType") or row.get("reviewRejectType"),
                row.get("rejectLabels"),
                row.get("clientComment"),

                info.get("firstName") or row.get("firstName"),
                info.get("firstNameEn") or row.get("firstNameEn"),
                info.get("middleName") or row.get("middleName"),
                info.get("middleNameEn") or row.get("middleNameEn"),
                info.get("lastName") or row.get("lastName"),
                info.get("lastNameEn") or row.get("lastNameEn"),
                info.get("dob") or row.get("dateOfBirth"),
                info.get("country") or row.get("country"),
                row.get("nationality"),
                row.get("gender"),
                row.get("placeOfBirth"),
                row.get("email"),
                info.get("phone") or row.get("phone"),
                row.get("ageAtVerification"),
                row.get("ipCountry"),
                row.get("language"),

                doc.get("idDocType"),
                doc.get("country"),
                doc.get("number"),
                doc.get("issuedDate"),
                doc.get("validUntil"),
                doc.get("issueAuthorityCode"),
                doc.get("mrzLine1"),
                doc.get("mrzLine2"),

                agreement.get("acceptedAt"),
                # IP лежит в items[0], а не рядом с acceptedAt: на верхнем
                # уровне его нет вовсе, и чтение `agreement.ip` молча давало
                # пустую колонку у всех 399.
                (agreement.get("items") or [{}])[0].get("ip"),
                api.get("inspectionId"),
                0,
                json.dumps(payload, ensure_ascii=False),
                json.dumps(row, ensure_ascii=False) if row else None,
        )
        conn.execute(
            "INSERT INTO applicants VALUES (" + ",".join(["?"] * len(values)) + ")", values)
        inserted += 1

        folder = docs_root / applicant_id
        if folder.is_dir():
            count = 0
            for image in sorted(folder.iterdir()):
                if not image.is_file():
                    continue
                section, _, rest = image.stem.partition("_")
                content = image.read_bytes()
                conn.execute(
                    "INSERT OR IGNORE INTO documents "
                    "(applicant_id, section, image_id, file_name, content_type, byte_size, sha256, content) "
                    "VALUES (?,?,?,?,?,?,?,?)",
                    (applicant_id, section, rest or image.stem, image.name,
                     EXT_TO_TYPE.get(image.suffix.lower()), len(content),
                     hashlib.sha256(content).hexdigest(), content),
                )
                count += 1
            conn.execute("UPDATE applicants SET documents_count = ? WHERE applicant_id = ?",
                         (count, applicant_id))
            images += count

    for key, value in {
        "built_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source_export": str(export_dir),
        "source_cockpit_csv": str(csv_path) if csv_path else "",
        "applicants": str(inserted),
        "documents": str(images),
    }.items():
        conn.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", (key, value))
    conn.commit()

    # Проверка на месте: база бесполезна, если в ней потерялся человек или скан.
    got = conn.execute("SELECT COUNT(*) FROM applicants").fetchone()[0]
    got_docs = conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
    assert got == inserted == len(files), f"анкет {got}, ожидалось {len(files)}"
    assert got_docs == images, f"сканов {got_docs}, ожидалось {images}"
    if cockpit:
        unmatched = conn.execute(
            "SELECT COUNT(*) FROM applicants WHERE cockpit_json IS NULL").fetchone()[0]
        print(f"без строки в CSV кокпита: {unmatched}")
    conn.close()

    size_mb = out.stat().st_size / 1024 / 1024
    print(f"\nбаза: {out}  ({size_mb:.0f} МБ)")
    print(f"  людей:  {inserted}")
    print(f"  сканов: {images}")
    return 0


def extract(db: Path, target: Path) -> int:
    """Достать изображения из базы обратно в файлы."""
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    target.mkdir(parents=True, exist_ok=True)
    n = 0
    for applicant_id, name, content in conn.execute(
        "SELECT applicant_id, file_name, content FROM documents"
    ):
        folder = target / applicant_id
        folder.mkdir(exist_ok=True)
        (folder / name).write_bytes(content)
        n += 1
    conn.close()
    print(f"извлечено файлов: {n} → {target}")
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("export_dir", nargs="?", type=Path, help="каталог выгрузки export_sumsub.py")
    p.add_argument("--csv", type=Path, help="выгрузка кокпита (для полей, которых нет в API)")
    p.add_argument("--links-db", type=Path, help="база панели: оттуда берётся SteamID64")
    p.add_argument("--out", type=Path, default=Path("sumsub.db"), help="куда положить базу")
    p.add_argument("--db", type=Path, help="готовая база (для --extract)")
    p.add_argument("--extract", type=Path, help="достать изображения из базы в каталог")
    args = p.parse_args()

    if args.extract:
        if not args.db:
            raise SystemExit("--extract требует --db")
        return extract(args.db, args.extract)
    if not args.export_dir:
        raise SystemExit("нужен каталог выгрузки")
    return build(args.export_dir, args.csv, args.links_db, args.out)


if __name__ == "__main__":
    sys.exit(main())
