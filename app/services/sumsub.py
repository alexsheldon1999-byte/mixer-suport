"""Клиент Sumsub и разбор анкеты игрока.

Особенность, определяющая устройство модуля: **Sumsub не умеет искать**.
Аппликанта можно достать только по `applicantId` или по `externalUserId` —
эндпоинта поиска по произвольному полю нет, экспорт живёт только в кокпите.
Поэтому связку «SteamID64 → applicantId» приходится держать у себя (см.
app/storage/kyc_links.py), а этот модуль отвечает лишь за «сходить и разобрать».
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import time
from typing import Any
from urllib.parse import quote

import httpx

from app.services.steam import to_steam64

logger = logging.getLogger(__name__)

DEFAULT_BASE_URL = "https://api.sumsub.com"


class SumsubError(RuntimeError):
    """Sumsub ответил не тем, чем должен: неверная подпись, лимит, отказ."""


def steam_id_from_applicant(applicant: dict[str, Any]) -> str | None:
    """SteamID64 из ответов анкеты — по форме значения, а не по имени поля.

    В API анкета приходит с внутренними идентификаторами полей
    (`personalInformation.name`, `personalInformation.title`), а подписи
    «Steam ID» и «tb+ логин» существуют только в кокпите. Хуже того, смысл у
    них перевёрнут: в `name` лежит кошелёк, в `title` — Steam ID. Любая правка
    анкеты может поменять эти идентификаторы местами, и разбор по имени поля
    начнёт молча читать кошелёк вместо стима.

    Поэтому опознаём по значению: Steam ID — единственный ответ, который
    сворачивается в валидный SteamID64. Кошелёк вида `honeyb.pcash` в него не
    сворачивается никогда.
    """
    found = {
        steam64
        for form in applicant.get("questionnaires") or []
        for section in (form.get("sections") or {}).values()
        for item in (section.get("items") or {}).values()
        if (steam64 := to_steam64(item.get("value")))
    }
    if len(found) == 1:
        return found.pop()
    if found:
        # Два разных Steam ID в одной анкете — гадать нельзя, это чей-то паспорт.
        logger.warning(
            "ambiguous steam id in questionnaire",
            extra={"_applicant": applicant.get("id"), "_count": len(found)},
        )
    return None


def wallet_from_applicant(applicant: dict[str, Any]) -> str | None:
    """Кошелёк pcash из ответов анкеты — тоже по форме значения, а не по имени.

    Причина та же, что и у Steam ID: внутренние идентификаторы полей
    (`personalInformation.name` / `.title`) перевёрнуты по смыслу и могут
    поменяться местами при любой правке анкеты.

    Опознаём в два захода. Сначала по слову `pcash` — оно есть в самом адресе
    (`honeyb.pcash`), и это самый надёжный признак. Если такого ответа нет,
    берём единственный, который не сворачивается в SteamID64: в анкете всего
    два поля, и второе — как раз кошелёк.

    ponytail: разделитель у людей гуляет — встречается и `honeyb.pcash`, и
    `honeyb pcash`. Значение возвращается как введено, без починки: подставлять
    точку вместо пробела значило бы выдумывать чужой адрес. Потолок — третье
    свободное поле в анкете: тогда второй заход начнёт путать его с кошельком,
    и опознавать придётся строго по `pcash`.
    """
    values = [
        str(item.get("value")).strip()
        for form in applicant.get("questionnaires") or []
        for section in (form.get("sections") or {}).values()
        for item in (section.get("items") or {}).values()
        if item.get("value")
    ]
    named = {v for v in values if "pcash" in v.casefold()}
    found = named or {v for v in values if to_steam64(v) is None}
    if len(found) == 1:
        return found.pop()
    if found:
        logger.warning(
            "ambiguous wallet in questionnaire",
            extra={"_applicant": applicant.get("id"), "_count": len(found)},
        )
    return None


class SumsubClient:
    """Синхронный клиент. Вызывается из потоков через asyncio.to_thread, как и
    остальные внешние интеграции в проекте."""

    def __init__(
        self,
        app_token: str,
        secret_key: str,
        base_url: str = DEFAULT_BASE_URL,
        timeout: float = 15.0,
    ) -> None:
        self._token = app_token
        self._secret = secret_key.encode()
        self._base = base_url.rstrip("/")
        self._client = httpx.Client(timeout=timeout)

    @property
    def ready(self) -> bool:
        return bool(self._token and self._secret)

    def _headers(self, method: str, path: str, body: bytes = b"") -> dict[str, str]:
        """Подпись: HMAC-SHA256 от ts + METHOD + путь_с_query + тело.

        Окно валидности — минута, поэтому уехавшие часы на сервере дают ровный
        401 без внятного объяснения. Если появится «неверная подпись» на живом
        стенде — сверяйте время, а не код.
        """
        ts = str(int(time.time()))
        message = ts.encode() + method.upper().encode() + path.encode() + body
        return {
            "X-App-Token": self._token,
            "X-App-Access-Ts": ts,
            "X-App-Access-Sig": hmac.new(self._secret, message, hashlib.sha256).hexdigest(),
            "Accept": "application/json",
        }

    def _get(self, path: str) -> httpx.Response:
        return self._client.get(self._base + path, headers=self._headers("GET", path))

    def _get_json(self, path: str) -> dict[str, Any] | None:
        res = self._get(path)
        if res.status_code == 404:
            return None
        if res.status_code != 200:
            raise SumsubError(f"{res.status_code} on {path}: {res.text[:200]}")
        return res.json()

    def applicant(self, applicant_id: str) -> dict[str, Any] | None:
        """Аппликант по внутреннему id Sumsub. None — такого нет."""
        return self._get_json(f"/resources/applicants/{quote(applicant_id, safe='')}/one")

    def applicant_by_external_id(self, external_user_id: str) -> dict[str, Any] | None:
        """Аппликант по нашему идентификатору.

        Сейчас платформа кладёт в `externalUserId` случайное `unil-…` на каждую
        сессию верификации, поэтому метод почти всегда возвращает None. Он тут
        ради того дня, когда платформа начнёт класть туда SteamID64 — тогда весь
        локальный индекс становится не нужен.
        """
        encoded = quote(external_user_id, safe="")
        return self._get_json(f"/resources/applicants/-;externalUserId={encoded}/one")

    def required_id_docs_status(self, applicant_id: str) -> dict[str, Any] | None:
        """Идентификаторы загруженных сканов по типам документа.

        В самом аппликанте их нет: `info.idDocs[]` содержит распознанные поля,
        но не картинки. Список imageIds отдаёт только этот эндпоинт — по ключам
        IDENTITY (документ) и SELFIE.
        """
        return self._get_json(
            f"/resources/applicants/{quote(applicant_id, safe='')}/requiredIdDocsStatus"
        )

    def document_image(self, inspection_id: str, image_id: str) -> tuple[bytes, str]:
        """Скан документа. Отдаём байтами, чтобы проксировать через своё API с
        проверкой роли и записью в аудит — прямой ссылки в браузер быть не должно."""
        path = f"/resources/inspections/{quote(inspection_id, safe='')}/resources/{quote(image_id, safe='')}"
        res = self._get(path)
        if res.status_code != 200:
            raise SumsubError(f"{res.status_code} on document image: {res.text[:200]}")
        return res.content, res.headers.get("content-type", "application/octet-stream")

    def close(self) -> None:
        self._client.close()
