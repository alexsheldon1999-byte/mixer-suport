"""Архив проверок прежней платформы — временная опора на время переезда.

Didit не принимает чужие результаты: 399 человек, прошедших верификацию в
Sumsub, туда не перенести (см. docs/KYC.md §8). Пока они не прошли заново, их
статус берём из выгрузки — иначе панель показывает проверенных людей
непроверенными и аналитик идёт разбираться на пустом месте.

Это **временная** опора, и она честно помечена: статус из архива называется
`archive`, а не `verified`, и в панели выглядит иначе. Как только человек
пройдёт проверку в Didit, живой статус перебьёт архивный.

Файл открывается только на чтение и лежит вне каталога приложения: в нём
паспортные данные и сканы, и попасть в обычные бэкапы панели он не должен.
"""
from __future__ import annotations

import json
import logging
import sqlite3
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# Словарь Sumsub на языке панели — тот же перевод, что у Didit.
_ANSWER = {"GREEN": "GREEN", "RED": "RED"}


def _wallet_of(row) -> str | None:
    """Кошелёк из сохранённого ответа Sumsub.

    Отдельной колонки под него в выгрузке нет, но весь ответ платформы сохранён
    целиком — ровно на такой случай, когда понадобится поле, о котором при
    выгрузке не подумали.
    """
    from app.services.sumsub import wallet_from_applicant

    try:
        api = json.loads(row["api_json"] or "{}").get("applicant") or {}
    except (ValueError, TypeError, IndexError, KeyError):
        return None
    try:
        return wallet_from_applicant(api)
    except Exception:          # noqa: BLE001 — косметика не должна ронять карточку
        return None


def _steam_of(row) -> str | None:
    """SteamID64 записи: из колонки, а если она пуста — из анкеты.

    Колонку при сборке архива заполняли из нашей старой таблицы связок, а не из
    самой заявки. Кого в той таблице не было — получил пустое поле, хотя
    Steam ID лежал в анкете: так 118 записей из 399 выпали из сопоставления, и
    панель показывала проверенных людей как «нет связки».

    Смотрим все ответы анкеты, а не одно поле: игроки путают, куда что писать,
    и кошелёк с профилем Steam нередко стоят местами. Годится ответ только
    если Steam ID в анкете один — два разных значат, что угадывать нельзя.
    """
    from app.services.steam import to_steam64

    if row["steam_id64"]:
        return row["steam_id64"]
    try:
        api = json.loads(row["api_json"] or "{}").get("applicant") or {}
    except (ValueError, TypeError, AttributeError):
        return None
    found = set()
    for questionnaire in api.get("questionnaires") or []:
        for section in (questionnaire.get("sections") or {}).values():
            for item in ((section or {}).get("items") or {}).values():
                steam = to_steam64((item or {}).get("value"))
                if steam:
                    found.add(steam)
    return found.pop() if len(found) == 1 else None


def _apply_manual(best: dict[str, dict[str, Any]], rows, path: Path) -> None:
    """Ручные привязки: SteamID64 на платформе -> заявка в архиве.

    Нужны там, где Steam ID в проверке и на платформе разошлись: опечатка в
    анкете или вовсе другой аккаунт Steam. Связать такое автоматически нельзя —
    для одной стороны это описка, для другой два разных человека, и алгоритм их
    не различит, а цена ошибки это чужой паспорт в чужой карточке. Поэтому
    решение принимает человек, а файл лишь записывает принятое.

    Файл лежит рядом с архивом, а не в каталоге приложения: он про привязку
    паспортов и в обычные бэкапы панели попадать не должен. Формат —
    {"<steam64 на платформе>": "<applicant_id>"}.

    ponytail: временная заплатка на время переезда с Sumsub. Потолок — десятки
    записей и правка руками по ssh, интерфейса и журнала у неё нет. Когда таких
    случаев станет больше, это должна быть кнопка «привязать» в карточке игрока
    с записью в журнал обращений: кто связал и на каком основании.
    """
    manual_path = path.parent / "manual-links.json"
    try:
        manual = json.loads(manual_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return
    except (ValueError, OSError) as exc:
        logger.warning("kyc manual links unreadable", extra={"_error": str(exc)})
        return

    by_applicant = {row["applicant_id"]: row for row in rows}
    for steam64, applicant_id in (manual or {}).items():
        # Ключи с подчёркиванием — пояснения к соседней записи: почему связали
        # руками. JSON комментариев не знает, а причина обязана лежать рядом.
        if steam64.startswith("_"):
            continue
        row = by_applicant.get(applicant_id)
        if row is None:
            logger.warning("kyc manual link points nowhere",
                           extra={"_applicant": applicant_id, "_steam": steam64})
            continue
        best[str(steam64)] = {
            "applicant_id": row["applicant_id"],
            "review_answer": _ANSWER.get(row["review_answer"] or ""),
            "review_status": row["applicant_status"],
            "created_at": row["created_at"],
            "wallet": _wallet_of(row),
        }


class SumsubArchive:
    """Только чтение: архив никогда не пополняется, он снимок на дату переезда."""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        # Архив неизменен — это снимок на дату переезда. Разбирать 399
        # сохранённых ответов ради кошельков на каждую отрисовку списка
        # игроков незачем, читаем один раз за жизнь процесса.
        self._statuses: dict[str, dict[str, Any]] | None = None

    @property
    def available(self) -> bool:
        return self.path.is_file()

    def _connect(self) -> sqlite3.Connection | None:
        if not self.available:
            return None
        try:
            conn = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True)
            conn.row_factory = sqlite3.Row
            return conn
        except sqlite3.Error as exc:
            logger.warning("kyc archive unavailable", extra={"_error": str(exc)})
            return None

    def statuses(self) -> dict[str, dict[str, Any]]:
        """SteamID64 → лучшая проверка этого человека в архиве.

        Читается целиком и разом: архив маленький (399 строк), а нужен он на
        каждую отрисовку списка игроков.
        """
        if self._statuses is not None:
            return self._statuses
        conn = self._connect()
        if conn is None:
            return {}
        best: dict[str, dict[str, Any]] = {}
        try:
            # Все строки, а не только с заполненной колонкой: у трети архива
            # Steam ID есть лишь в анкете (см. `_steam_of`).
            rows = conn.execute(
                "SELECT applicant_id, steam_id64, review_answer, applicant_status, created_at,"
                " api_json FROM applicants"
            ).fetchall()
        except sqlite3.Error as exc:
            logger.warning("kyc archive read failed", extra={"_error": str(exc)})
            return {}
        finally:
            conn.close()

        for row in rows:
            key = _steam_of(row)
            if not key:
                continue
            current = best.get(key)
            # Пройденная проверка бьёт отказ: у человека могло быть несколько
            # попыток, и аналитику нужна та, по которой есть документ.
            if current is None or (row["review_answer"] == "GREEN"
                                   and current["review_answer"] != "GREEN"):
                best[key] = {
                    "applicant_id": row["applicant_id"],
                    "review_answer": _ANSWER.get(row["review_answer"] or ""),
                    "review_status": row["applicant_status"],
                    "created_at": row["created_at"],
                    # Кошелёк здесь же: без него поиск по нему не находил
                    # людей, у которых проверка только архивная, — а таких
                    # сейчас большинство.
                    "wallet": _wallet_of(row),
                }
        _apply_manual(best, rows, self.path)
        self._statuses = best
        return best

    def search(self, needle: str, limit: int = 50) -> list[dict[str, Any]]:
        """Поиск по кошельку или Steam ID в архиве.

        Кошелёк отдельной колонкой не выгружался, поэтому его приходится
        доставать из сохранённого ответа — перебором. Архив маленький (399
        строк), и это дешевле, чем перестраивать файл ради одного поля.
        """
        conn = self._connect()
        if conn is None:
            return []
        needle = needle.strip().casefold()
        found: list[dict[str, Any]] = []
        try:
            for row in conn.execute(
                "SELECT applicant_id, steam_id64, review_answer, applicant_status,"
                " created_at, api_json FROM applicants"
            ):
                wallet = _wallet_of(row)
                steam = _steam_of(row)
                haystack = f"{wallet or ''} {steam or ''}".casefold()
                if needle not in haystack:
                    continue
                found.append({
                    "applicant_id": row["applicant_id"],
                    "steam_id64": steam,
                    "wallet": wallet,
                    "review_answer": _ANSWER.get(row["review_answer"] or ""),
                    "review_status": row["applicant_status"],
                    "created_at": row["created_at"],
                })
                if len(found) >= limit:
                    break
        except sqlite3.Error as exc:
            logger.warning("kyc archive search failed", extra={"_error": str(exc)})
        finally:
            conn.close()
        return found

    def identity(self, applicant_id: str) -> dict[str, Any] | None:
        """Паспортные данные из архива — в той же форме, что отдаёт Didit."""
        conn = self._connect()
        if conn is None:
            return None
        try:
            row = conn.execute("SELECT * FROM applicants WHERE applicant_id = ?",
                               (applicant_id,)).fetchone()
            if row is None:
                return None
            images = [
                {"kind": d["section"], "type": row["id_doc_type"],
                 "image_id": str(d["id"]), "label": d["file_name"]}
                for d in conn.execute(
                    "SELECT id, section, file_name FROM documents WHERE applicant_id = ? "
                    "ORDER BY section DESC, id", (applicant_id,))
            ]
        except sqlite3.Error as exc:
            logger.warning("kyc archive identity failed", extra={"_error": str(exc)})
            return None
        finally:
            conn.close()

        documents = []
        if row["id_doc_type"] or row["id_doc_number"]:
            documents.append({
                "type": row["id_doc_type"],
                "number": row["id_doc_number"],
                "country": row["id_doc_country"],
                "issued": row["id_doc_issued"],
                "valid_until": row["id_doc_valid_until"],
            })
        return {
            "applicant_id": row["applicant_id"],
            "inspection_id": row["applicant_id"],
            # Кошелёк прежняя платформа тоже собирала анкетой — он лежит в
            # сохранённом ответе целиком, разбирать его умеет старый код.
            "wallet": _wallet_of(row),
            "first_name": row["first_name"],
            "last_name": row["last_name"],
            "middle_name": row["middle_name"],
            "dob": row["dob"],
            "country": row["country"],
            "email": row["email"],
            "review_answer": _ANSWER.get(row["review_answer"] or ""),
            "review_status": row["applicant_status"],
            "level_name": "архив Sumsub",
            "documents": documents,
            "images": images,
            "mrz": row["mrz_line1"],
            "vendor_data": _steam_of(row),
            # Явный признак для панели: это снимок, а не живая проверка.
            "archived": True,
        }

    def image(self, image_id: str) -> tuple[bytes, str] | None:
        """Скан из архива. Лежит прямо в файле, ходить наружу не нужно."""
        conn = self._connect()
        if conn is None:
            return None
        try:
            row = conn.execute(
                "SELECT content, content_type FROM documents WHERE id = ?",
                (image_id,)).fetchone()
        except sqlite3.Error:
            return None
        finally:
            conn.close()
        if row is None:
            return None
        return bytes(row["content"]), row["content_type"] or "image/jpeg"
