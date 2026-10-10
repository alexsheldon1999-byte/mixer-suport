"""Клиент Didit — платформы проверки личности на замену Sumsub.

Главное отличие от Sumsub, ради которого и затевался переезд: свой
идентификатор игрока уходит в `vendor_data` при создании сессии, и по нему же
работает поиск. SteamID64 больше не надо выуживать из анкеты эвристиками, а
`GET /v3/sessions/` умеет то, чего у Sumsub не было вовсе, — искать и
перечислять (см. docs/KYC.md §2).

Две особенности платформы, проверенные на живом аккаунте:

  * соединения **нельзя переиспользовать**. Didit закрывает простаивающие, а
    пул httpx об этом не знает и пишет в мёртвый сокет — ответа нет до самого
    таймаута. Выглядело это как «сервис подвисает вразнобой»: замер показал
    чередование 0.7 с и 35 с, а с выключенным keep-alive — ровные 0.4 с.
    Поэтому клиент работает без пула; повторы оставлены на настоящие сбои.

    Отдельная ловушка: **фильтр `status` вместе с выдачей строк смертелен**.
    `limit=5` без него — 0.5 с, `limit=5&status=Approved` — таймаут на 122 с.
    При этом `limit=1&status=…` (счётчик) отвечает мгновенно. Поэтому статус
    фильтруем у себя после обхода, а на сервер отдаём только `vendor_data` и
    даты — они быстрые. Не добавляйте `status` в обход, каким бы логичным он
    ни казался;
  * ссылки на снимки **короткоживущие**. Их нельзя сохранять как постоянные:
    забираем содержимое сразу либо запрашиваем решение заново.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import time
from typing import Any, Iterator

import httpx

logger = logging.getLogger(__name__)

DEFAULT_BASE_URL = "https://verification.didit.me"

# ponytail: потолок нащупан замером (5 из 5 успешных при 1, 0 из 3 при 10).
# Берём с запасом вниз: на наших объёмах это секунды, зато не разваливается.
# Если Didit починит эндпоинт — поднять, это единственное место.
PAGE_SIZE = 5
# Повторы ставились, когда запросы умирали на переиспользованных соединениях.
# Пул отключён, и теперь отказ — настоящий отказ. Четыре попытки по 12 с
# превращали одну зависшую сессию в минуту ожидания: замер показал 66 с на
# одну запись, и та всё равно не прочиталась.
RETRIES = 2

# Решение по одной проверке — отдельно от общих правил, и вот почему.
#
# Замер на боевых данных: выгрузка по 202 людям шла 168 с, из них 156 с —
# шесть проверок, которые не отдают решения вовсе (12 с таймаут × 2 попытки
# ≈ 26 с каждая). Остальные 196 читались за 12 с. Прокси обрывает запрос на
# сотне секунд, и кнопка выгрузки отвечала ошибкой 524.
#
# Здоровый ответ приходит меньше чем за секунду — шесть это шестикратный
# запас. Повтор мёртвой сессии только удваивает ожидание: она не отвечает ни
# с первого раза, ни со второго.
#
# Десять секунд дали 83 с на всю выгрузку — под лимитом прокси, но с запасом
# всего в 17 с: появились бы ещё две молчаливые проверки, и ошибка вернулась
# бы. На шести выгрузка укладывается в минуту, и запаса хватает ещё на семь
# таких проверок.
DECISION_TIMEOUT = 6.0
# Сколько помнить, что проверка не отвечает. Спрашивать её заново в том же
# файле бессмысленно: она молчала секунду назад, промолчит и сейчас. Час —
# чтобы повторная выгрузка шла быстро, но временный сбой сети сам зажил.
DECISION_MUTE_SECONDS = 3600

# Окно подписи вебхука. Шире — открываем окно для повтора чужого запроса.
WEBHOOK_MAX_SKEW_SECONDS = 300


class DiditError(RuntimeError):
    """Платформа ответила отказом или не ответила вовсе."""


def _canonical(body: bytes) -> bytes | None:
    """Тело в том виде, в котором его подписывает Didit для `X-Signature-V2`:
    ключи отсортированы, Unicode не экранирован, разделители без пробелов.

    Именно поэтому нельзя подписывать сырые байты: порядок ключей у отправителя
    произвольный, а кириллица в JSON может приехать и как `И`, и как есть.
    """
    try:
        payload = json.loads(body)
    except (ValueError, TypeError):
        return None
    return json.dumps(payload, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":")).encode()


def verify_webhook(body: bytes, *, signature: str | None, timestamp: str | None,
                   secret: str) -> bool:
    """Подпись `X-Signature-V2` и свежесть `X-Timestamp`.

    Проверяем оба представления тела — каноническое (как считает V2) и сырое
    (как считает старый `X-Signature`). Достаточно совпадения одного: оба
    посчитаны нашим секретом, подделать их одинаково трудно, а принимать только
    одно означало отвергать половину настоящих уведомлений. Именно это и
    происходило: 200 и 401 чередовались в зависимости от порядка ключей.

    Сравнение постоянного времени обязательно: посимвольное сравнение хэша
    подсказывает подбирающему, сколько байт он уже угадал.
    """
    if not signature or not timestamp:
        return False
    try:
        skew = abs(time.time() - int(timestamp))
    except (TypeError, ValueError):
        return False
    if skew > WEBHOOK_MAX_SKEW_SECONDS:
        logger.warning("didit webhook out of time window", extra={"_skew": skew})
        return False

    for name, payload in (("canonical", _canonical(body)), ("raw", body)):
        if payload is None:
            continue
        expected = hmac.new(secret.encode(), payload, hashlib.sha256).hexdigest()
        if hmac.compare_digest(expected, signature):
            if name == "raw":
                logger.info("didit webhook signed over raw body")
            return True
    return False


class DiditClient:
    def __init__(
        self,
        api_key: str,
        workflow_id: str | None = None,
        base_url: str = DEFAULT_BASE_URL,
        # Здоровый ответ приходит меньше чем за секунду. Длинный таймаут был
        # нужен, пока запросы залипали на мёртвых соединениях; теперь он только
        # растягивает ожидание аналитика перед карточкой.
        timeout: float = 12.0,
        # SOCKS-выход за рубеж (см. `didit_socks_proxy` в настройках). Пусто —
        # идём напрямую, и ответы длиннее ~16 КБ застревают у провайдера.
        proxy: str | None = None,
    ) -> None:
        self._key = api_key
        self._workflow = workflow_id
        self._base = base_url.rstrip("/")
        # Без keep-alive: Didit закрывает простаивающие соединения, а пул
        # httpx об этом не знает и пишет в мёртвый сокет — ответа нет до самого
        # таймаута. Замер: с пулом каждый второй запрос висел 35 с, без него —
        # 0.4 с. Лишнее рукопожатие TLS на запрос дешевле такой паузы.
        self._client = httpx.Client(
            timeout=timeout, proxy=proxy or None,
            limits=httpx.Limits(max_keepalive_connections=0))
        self._labels: dict[str, str] | None = None   # кэш названий потоков
        # Проверки, которые не ответили: session_id → до какого момента не
        # спрашивать снова. Живёт в памяти процесса — после перезапуска первая
        # выгрузка снова заплатит за них, и это допустимо: с таймаутом в 10 с
        # она всё равно укладывается в прокси.
        self._muted: dict[str, float] = {}

    @property
    def ready(self) -> bool:
        return bool(self._key and self._workflow)

    def _headers(self) -> dict[str, str]:
        return {"x-api-key": self._key, "Accept": "application/json"}

    def _request(self, method: str, path: str, *, retries: int = 1, **kw) -> httpx.Response:
        """Запрос с повторами. Одиночный таймаут на списке — норма, не отказ."""
        last: Exception | str = "не выполнено"
        for attempt in range(retries):
            try:
                res = self._client.request(method, self._base + path,
                                           headers=self._headers(), **kw)
                if res.status_code < 500:
                    return res
                last = f"HTTP {res.status_code}"
            except httpx.HTTPError as exc:
                last = exc
            if attempt + 1 < retries:
                time.sleep(1.5 * (attempt + 1))
        # Причину сохраняем: вызывающему важно отличить «не дождались ответа»
        # от «ответили отказом». Первое — свойство конкретной проверки, второе —
        # состояние платформы, и запоминать его надолго нельзя.
        raise DiditError(f"{method} {path}: {last}") from (
            last if isinstance(last, Exception) else None)

    # --- сессии ---------------------------------------------------------

    def create_session(self, vendor_data: str, *, callback: str | None = None,
                       workflow_id: str | None = None) -> dict[str, Any]:
        """Новая проверка. `vendor_data` — наш SteamID64: по нему потом искать."""
        workflow = workflow_id or self._workflow
        if not workflow:
            raise DiditError("не задан workflow_id")
        payload: dict[str, Any] = {"workflow_id": workflow, "vendor_data": vendor_data}
        if callback:
            payload["callback"] = callback
        res = self._request("POST", "/v3/session/", json=payload, retries=2)
        if res.status_code >= 400:
            raise DiditError(f"создание сессии: HTTP {res.status_code} {res.text[:200]}")
        return res.json()

    def decision(self, session_id: str) -> dict[str, Any] | None:
        """Итог проверки со всеми полями и ссылками на снимки.

        Проверку, которая один раз не ответила, какое-то время не трогаем —
        см. `DECISION_MUTE_SECONDS`. Иначе каждая выгрузка заново упирается в
        одни и те же мёртвые сессии и не укладывается в таймаут прокси.

        Молчание и отказ — разное: `None` значит «такой проверки нет» (404),
        а исключение — «не смогли прочитать». Вызывающий считает вторые
        отдельно и показывает их число, чтобы пропуск не остался незамеченным.
        """
        until = self._muted.get(session_id)
        if until and time.monotonic() < until:
            raise DiditError(f"решение {session_id}: не отвечало, пропускаем")

        try:
            res = self._request("GET", f"/v3/session/{session_id}/decision/",
                                retries=1, timeout=DECISION_TIMEOUT)
        except DiditError as exc:
            # Запираем только молчунов. HTTP 500 — это ответ: платформа жива и
            # через минуту, возможно, ответит нормально. Запереть её на час за
            # кратковременный сбой значит обнулить выгрузку целиком.
            if isinstance(exc.__cause__, httpx.TimeoutException):
                self._muted[session_id] = time.monotonic() + DECISION_MUTE_SECONDS
            raise
        if res.status_code == 404:
            return None
        if res.status_code >= 400:
            raise DiditError(f"решение {session_id}: HTTP {res.status_code}")
        return res.json()

    def sessions(self, **filters: Any) -> Iterator[dict[str, Any]]:
        """Постранично, с повторами.

        Быстрые фильтры: `vendor_data` (точное совпадение), `date_from`,
        `date_to`. `status` сюда передавать нельзя — он вешает выдачу строк
        (см. заметку в начале модуля); отбирайте статус уже по результату.
        """
        if "status" in filters:
            raise DiditError(
                "status вешает выдачу строк — отбирайте статус после обхода")
        offset = 0
        while True:
            params = {"limit": PAGE_SIZE, "offset": offset,
                      **{k: v for k, v in filters.items() if v is not None}}
            # Обходу можно быть настойчивее: он фоновый, у экрана его не ждут.
            res = self._request("GET", "/v3/sessions/", params=params, retries=RETRIES + 2)
            if res.status_code >= 400:
                raise DiditError(f"список сессий: HTTP {res.status_code}")
            page = res.json().get("results") or []
            if not page:
                return
            yield from page
            if len(page) < PAGE_SIZE:
                return
            offset += PAGE_SIZE

    def count(self, **filters: Any) -> int:
        """Сколько сессий под фильтр. Дешевле перебора: берём одну строку."""
        params = {"limit": 1, **{k: v for k, v in filters.items() if v is not None}}
        res = self._request("GET", "/v3/sessions/", params=params, retries=RETRIES)
        if res.status_code >= 400:
            raise DiditError(f"счётчик сессий: HTTP {res.status_code}")
        return int(res.json().get("count") or 0)

    def by_vendor_data(self, vendor_data: str) -> list[dict[str, Any]]:
        """Все проверки игрока. Ради этого и переезжали: у Sumsub поиска нет."""
        return list(self.sessions(vendor_data=vendor_data))

    def workflow_label(self, workflow_id: str | None) -> str | None:
        """Человеческое название потока по его идентификатору.

        Список потоков маленький и меняется редко, поэтому читаем один раз за
        жизнь процесса. Не достучались — возвращаем None: показать «—» лучше,
        чем уронить карточку из-за косметики.
        """
        if not workflow_id:
            return None
        if self._labels is None:
            try:
                res = self._request("GET", "/v3/workflows/", retries=2)
                rows = res.json().get("results") or [] if res.status_code == 200 else []
            except DiditError:
                rows = []
            # Версий у потока много, а название берём последнее непустое.
            self._labels = {w["workflow_id"]: w.get("workflow_label")
                            for w in rows if w.get("workflow_id") and w.get("workflow_label")}
        return self._labels.get(workflow_id)

    # --- снимки ---------------------------------------------------------

    def fetch_media(self, url: str) -> tuple[bytes, str]:
        """Скачать снимок по ссылке из решения.

        Ссылки подписанные и короткоживущие — сохранять их бессмысленно, нужно
        забирать содержимое сразу. Идут они на сторонний хост, поэтому наши
        заголовки с ключом здесь не нужны и не отправляются.
        """
        res = self._client.get(url)
        if res.status_code >= 400:
            raise DiditError(f"снимок: HTTP {res.status_code}")
        return res.content, res.headers.get("content-type", "application/octet-stream")

    def close(self) -> None:
        self._client.close()


# --- разбор решения ----------------------------------------------------
#
# Панель говорит на словаре Sumsub: GREEN/RED/None, и на нём держатся фильтры,
# раскраска строк и выгрузка. Переводим здесь, на границе, а не переписываем
# половину панели ради чужого словаря.
ANSWER_BY_STATUS = {"Approved": "GREEN", "Declined": "RED"}

# Порядок важен: первым идёт то, что аналитик открывает первым.
_IMAGE_FIELDS = (
    ("IDENTITY", "front_image", "лицевая сторона"),
    ("IDENTITY", "back_image", "оборот"),
    ("IDENTITY", "full_front_image", "лицевая целиком"),
    ("IDENTITY", "full_back_image", "оборот целиком"),
    ("IDENTITY", "portrait_image", "портрет из документа"),
)


def answer_of(status: str | None) -> str | None:
    """Статус Didit на языке панели. Всё незавершённое — None, а не отказ:
    «ещё проверяем» и «отказано» означают разное и красятся по-разному."""
    return ANSWER_BY_STATUS.get(status or "")


def identity_from_decision(decision: dict[str, Any]) -> dict[str, Any]:
    """Паспортные поля из решения — в той же форме, что отдавал Sumsub.

    Форма сохранена намеренно: фронт, выгрузка и журнал обращений уже умеют её
    читать, и менять их ради переезда незачем.
    """
    ids = decision.get("id_verifications") or [{}]
    doc = ids[0] or {}
    mrz = doc.get("mrz") or {}
    documents = []
    if doc.get("document_type") or doc.get("document_number"):
        documents.append({
            "type": doc.get("document_type"),
            "number": doc.get("document_number"),
            "country": doc.get("issuing_state"),
            "issued": doc.get("date_of_issue"),
            "valid_until": doc.get("expiration_date"),
        })
    return {
        "applicant_id": decision.get("session_id"),
        "inspection_id": decision.get("session_id"),
        # Кошелёк живёт в анкете потока — так же, как жил у Sumsub.
        "wallet": wallet_from_decision(decision),
        "first_name": doc.get("first_name"),
        "last_name": doc.get("last_name"),
        # Отчества в отдельном поле нет — оно попадает в имя целиком.
        "middle_name": None,
        "dob": doc.get("date_of_birth"),
        "country": doc.get("issuing_state") or doc.get("nationality"),
        "email": None,
        "review_answer": answer_of(decision.get("status")),
        "review_status": decision.get("status"),
        # Название потока подставит вызывающий: в решении лежит только его
        # идентификатор, а показывать аналитику UUID — не дело.
        "level_name": None,
        "workflow_id": decision.get("workflow_id"),
        "documents": documents,
        # Своё, чего не было у Sumsub: номер сессии для человека и MRZ.
        "session_number": decision.get("session_number"),
        "mrz": mrz.get("mrz_string"),
        # Связка с игроком: сначала `vendor_data` (его кладём мы сами при
        # создании), иначе — SteamID64 из анкеты. Второе спасает проверки,
        # заведённые мимо панели: там `vendor_data` пуст.
        "vendor_data": decision.get("vendor_data") or steam_id_from_decision(decision),
    }


def images_from_decision(decision: dict[str, Any]) -> list[dict[str, Any]]:
    """Какие снимки есть и по какой ссылке лежат.

    Ссылки короткоживущие, поэтому наружу их не отдаём: панель просит снимок по
    имени поля, а ссылку мы получаем заново в момент показа. Иначе аналитик
    открыл бы карточку, отвлёкся, и картинки перестали бы грузиться.
    """
    out: list[dict[str, Any]] = []
    ids = decision.get("id_verifications") or [{}]
    doc = ids[0] or {}
    for kind, field, label in _IMAGE_FIELDS:
        if doc.get(field):
            out.append({"kind": kind, "type": doc.get("document_type"),
                        "image_id": field, "label": label})
    for check in decision.get("liveness_checks") or []:
        if check.get("reference_image"):
            out.append({"kind": "SELFIE", "type": "liveness",
                        "image_id": "reference_image", "label": "фото лица"})
    return out


def image_url(decision: dict[str, Any], image_id: str) -> str | None:
    """Свежая ссылка на снимок по имени поля."""
    doc = (decision.get("id_verifications") or [{}])[0] or {}
    if image_id in doc:
        return doc.get(image_id)
    for check in decision.get("liveness_checks") or []:
        if image_id in check:
            return check.get(image_id)
    return None


# --- анкета ------------------------------------------------------------
#
# Игровые данные игрок вписывает руками в анкете потока: SteamID64 и кошелёк
# PayCash. Это тот же способ, что был у Sumsub, и он остаётся рабочим ключом к
# человеку — особенно для проверок, заведённых мимо панели, где `vendor_data`
# никто не проставил.
#
# Поле опознаём по заголовку, а не по uuid: uuid своя у каждой версии анкеты, и
# при первой же правке в конструкторе привязка к нему развалилась бы молча.
_STEAM_TITLES = ("steamid64", "steam id64", "steam id", "steamid")
_WALLET_TITLES = ("paycash", "кошелёк", "кошелек", "wallet")


def questionnaire_answers(decision: dict[str, Any]) -> dict[str, str]:
    """Ответы анкеты: заголовок поля → значение."""
    out: dict[str, str] = {}
    for form in decision.get("questionnaire_responses") or []:
        for section in form.get("sections") or []:
            for item in section.get("items") or []:
                title = (item.get("title") or "").strip()
                answer = item.get("answer") or {}
                value = answer.get("value") if isinstance(answer, dict) else answer
                if title and value not in (None, "", "None"):
                    out[title] = str(value).strip()
    return out


def _by_title(answers: dict[str, str], needles: tuple[str, ...]) -> str | None:
    for title, value in answers.items():
        low = title.casefold().replace("-", "").replace("_", "")
        if any(n in low for n in needles):
            return value
    return None


def steam_id_from_decision(decision: dict[str, Any]) -> str | None:
    """SteamID64 из анкеты, приведённый к тому же виду, что отдаёт MIXER.

    Поле свободное, и вписывают туда всё подряд: сам SteamID64, ссылку на
    профиль, `STEAM_0:…`, голый accountId. MIXER тоже отдаёт по-разному в
    зависимости от контура — WINLINE вперемешку с accountID. Связка возникает
    только если обе стороны сведены к одному виду, поэтому нормализация здесь
    та же самая, что и на стороне составов (`to_steam64`).

    Считать «17 цифр или мимо» нельзя: игрок с accountID не найдётся никогда.
    """
    from app.services.steam import to_steam64

    return to_steam64(_by_title(questionnaire_answers(decision), _STEAM_TITLES))


def wallet_from_decision(decision: dict[str, Any]) -> str | None:
    """Кошелёк PayCash: по нему платят призовые, и он нужен рядом с человеком."""
    return _by_title(questionnaire_answers(decision), _WALLET_TITLES)
