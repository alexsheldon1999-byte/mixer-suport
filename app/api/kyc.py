"""Сверка игрока с его верификацией. Доступ — только роль аналитика.

Каждое обращение пишется в журнал (`kyc_lookups`), включая безрезультатные:
это единственное место системы, где сотрудник видит паспорт живого человека.
"""
from __future__ import annotations

import csv
import io
import logging
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status

from app.api.deps import (
    current_user, require_analyst, require_superuser,
    require_verification_lookup, tournament_filter,
)
from app.core.config import Settings, get_settings
from app.models import User
from app.services.kyc import KycService, document_label, filter_players, full_name
from app.services.mixer import MixerError
from app.services.steam import to_steam64
from app.services.tournaments import TOURNAMENTS
from app.services.watermark import WatermarkUnavailable, stamp
from app.services.didit import steam_id_from_decision, wallet_from_decision
from app.services.didit import verify_webhook as verify_didit_webhook
from app.storage.didit_sessions import DiditSessionRepository
from app.storage.kyc_lookups import KycLookupRepository

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/kyc")

# Подписи для выгрузки берём из общего словаря контуров: её открывают в Excel,
# а не читают кодом, и «super_mixer» там объясняет меньше, чем название с брендом.
_CONTOUR_RU = TOURNAMENTS

# Краткая выгрузка — ровно то, что просили: кто, по какому документу.
_SHORT_COLUMNS = ["ФИО", "Серия номер", "Документ"]

# Полная — всё, что знаем о человеке. Строк столько же, сколько в таблице на
# экране: непроверенные тоже видны, просто паспортные колонки у них пустые.
_FULL_COLUMNS = [
    "ФИО", "Дата рождения", "Гражданство", "Серия номер", "Документ",
    "Страна документа", "Выдан", "Действует до", "Ник", "Steam ID",
    "Кошелёк pcash", "Контур", "Турниры", "MMR", "Статус", "Уровень проверки",
    "Проверка", "Email", "Источник данных",
]

# Откуда взялись паспортные поля. Без этого «Проверен ранее» в файле не
# отличить от живой проверки, а это разная свежесть.
_SOURCE_RU = {"archive": "архив прежней платформы"}

# У кого есть паспорт, который можно выгрузить. Архивные — наравне с живыми:
# после переезда на Didit почти вся история осталась в выгрузке прежней
# платформы, и без них файл «Документы» получался пустым.
_WITH_DOCUMENTS = ("verified", "archive")

_STATUS_RU = {
    "verified": "Проверен", "rejected": "Отказ", "pending": "В проверке",
    "archive": "Проверен ранее", "unlinked": "Нет связки",
    "invalid_steam": "Неверный Steam ID",
}


def get_kyc(request: Request) -> KycService:
    service = getattr(request.app.state, "kyc", None)
    if service is None:
        # Раздел выключен, пока не заданы ключи обеих систем.
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                            detail="Сверка не настроена: нет ключей Didit или MIXER.")
    return service


def get_lookups(request: Request) -> KycLookupRepository:
    return request.app.state.kyc_lookups


@router.get("/status")
def index_status(request: Request, _user: User = Depends(require_analyst)) -> dict:
    """Состояние раздела и индекса связок.

    Не зависит от get_kyc намеренно: когда ключи не заданы, ответить всё равно
    надо — иначе аналитик видит ошибку вместо объяснения, что раздел выключен.
    """
    service = getattr(request.app.state, "kyc", None)
    if service is None:
        return {"configured": False, "total": 0, "players": 0, "verified": 0}
    return {"configured": True, **service.links.stats()}


@router.get("/match")
def match(
    nickname: str = Query(..., min_length=1, max_length=120),
    user: User = Depends(require_analyst),
    kyc: KycService = Depends(get_kyc),
    lookups: KycLookupRepository = Depends(get_lookups),
) -> dict:
    """Ник → заявка на верификацию. Персональных данных не возвращает."""
    found = kyc.match(nickname)
    lookups.record(
        user.id, "match",
        result="ok" if found.found else found.reason,
        nickname=nickname, steam_id64=found.steam_id64, applicant_id=found.applicant_id,
    )
    return {
        "nickname": found.nickname,
        "found": found.found,
        "verified": found.verified,
        "reason": found.reason,
        "explanation": found.explanation,
        "steam_id64": found.steam_id64,
        "applicant_id": found.applicant_id,
        "review_answer": found.review_answer,
        "review_status": found.review_status,
        "level_name": found.level_name,
        "source": found.source,
        "other_attempts": found.other_attempts,
        "player": found.player,
    }


@router.get("/players")
def players(
    tournament: str | None = None,
    user: User = Depends(require_analyst),
    kyc: KycService = Depends(get_kyc),
    lookups: KycLookupRepository = Depends(get_lookups),
) -> dict:
    """Все игроки доступных турниров со статусом верификации.

    Персональных данных не отдаёт — только ник, Steam ID, турнир и статус.
    Паспорт открывается отдельным обращением, и оно пишется в журнал своей
    строкой. Здесь же пишется одна строка на открытие списка: это тоже доступ
    к данным, пусть и не к документам.
    """
    # Контур берётся из общего для панели параметра ?tournament=, который
    # проставляет переключатель в шапке. None — «оба сразу».
    contour = tournament_filter(tournament, user)
    try:
        rows = kyc.players(contour)
        known = kyc.tournaments(contour)
    except MixerError as exc:
        logger.warning("mixer roster failed", extra={"_error": str(exc)})
        lookups.record(user.id, "roster", result="error")
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY,
                            detail="Платформа не отвечает — список игроков недоступен.")

    counts = {kind: 0 for kind in
              ("verified", "rejected", "pending", "unlinked", "invalid_steam")}
    per_tournament: dict = {}
    for row in rows:
        counts[row["status"]] = counts.get(row["status"], 0) + 1
        per_tournament[row["tournament_id"]] = per_tournament.get(row["tournament_id"], 0) + 1

    # Разбивка строится по списку турниров платформы, а не по строкам состава:
    # турнир без участников в строках не встретится, но показать его надо —
    # «ноль игроков» это тоже ответ, а не повод спрятать турнир из вкладки.
    tournaments = [
        {
            "id": row.get("id"),
            "name": row.get("name"),
            "status": row.get("status"),
            "contour": row.get("contour"),
            "total": per_tournament.get(row.get("id"), 0),
        }
        for row in known
    ]

    lookups.record(user.id, "roster", result="ok")
    return {
        "players": rows,
        "total": len(rows),
        "counts": counts,
        "tournaments": tournaments,
        "contour": contour,
    }


@router.get("/export.csv")
def export_csv(
    tournament: str | None = None,
    tournament_id: int | None = None,
    tournament_status: str | None = None,
    player_status: str | None = Query(default=None, alias="status"),
    full: bool = False,
    mmr_min: int | None = None,
    mmr_max: int | None = None,
    q: str | None = None,
    user: User = Depends(require_analyst),
    kyc: KycService = Depends(get_kyc),
    lookups: KycLookupRepository = Depends(get_lookups),
) -> Response:
    """Выгрузка списка. Две формы, обе по строке на человека.

    `full=false` — краткая: ФИО, серия-номер, документ. Только **прошедшие
    верификацию**: строка без документа в таком файле бессмысленна.

    `full=true` — полная: все строки, что сейчас в таблице, со всем, что мы о
    человеке знаем. Паспортные колонки заполняются **только у проверенных**. У
    отклонённых и у незавершённых документ в заявке тоже есть, но выносить его
    в файл нельзя: такую выгрузку открывают как список подтверждённых людей.

    По строке на человека, а не на участие: играющий в двух турнирах — один
    человек с одним паспортом, и его турниры перечисляются в одной ячейке.
    Иначе в файле он выглядел бы как два разных человека с одинаковым документом.

    Содержит персональные данные, поэтому: только роль аналитика, запись в
    журнал с числом строк и областью выборки, никакого кэширования.

    ponytail: заявки читаются по одной, последовательно. Потолок — время ответа
    платформа: на сотне это десятки секунд, на тысячах запрос не уложится в таймаут
    прокси. Тогда выгрузку надо делать фоновой задачей со ссылкой на готовый файл.
    """
    contour = tournament_filter(tournament, user)
    try:
        rows = filter_players(
            kyc.players(contour),
            status=player_status, tournament_id=tournament_id,
            tournament_status=tournament_status,
            mmr_min=mmr_min, mmr_max=mmr_max, query=q,
        )
    except MixerError as exc:
        logger.warning("mixer roster failed", extra={"_error": str(exc)})
        lookups.record(user.id, "export", result="error")
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY,
                            detail="Платформа не отвечает — выгрузка недоступна.")

    # Группируем по человеку: заявка одна, участий может быть несколько.
    # Ключ — заявка, а когда её нет (полная выгрузка показывает и таких) —
    # Steam ID: строка обязана остаться одной на человека в обоих случаях.
    people: dict[str, dict] = {}
    for row in rows:
        if not full and (row.get("status") not in _WITH_DOCUMENTS
                         or not row.get("applicant_id")):
            continue
        key = row.get("applicant_id") or row.get("steam_id64") or row.get("nickname") or ""
        person = people.setdefault(key, {**row, "tournaments": [], "contours": []})
        if row.get("tournament_name") and row["tournament_name"] not in person["tournaments"]:
            person["tournaments"].append(row["tournament_name"])
        if row.get("contour") and row["contour"] not in person["contours"]:
            person["contours"].append(row["contour"])

    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";")
    writer.writerow(_FULL_COLUMNS if full else _SHORT_COLUMNS)

    written = failed = 0
    for person in people.values():
        # Паспортные поля читаются только у прошедших проверку — живую или
        # архивную. У отклонённых и незавершённых документ на платформе тоже
        # лежит, но выносить его в файл нельзя: выгрузку открывают как список
        # подтверждённых людей.
        identity = None
        if person.get("status") in _WITH_DOCUMENTS and person.get("applicant_id"):
            identity = kyc.identity(person["applicant_id"])
            if identity is None:
                failed += 1
                if not full:
                    continue        # краткой выгрузке без документа писать нечего
        document = ((identity or {}).get("documents") or [{}])[0]
        personal = [
            full_name(identity) if identity else "",
            document.get("number") or "",
            document_label(document) if document else "",
        ]

        if not full:
            writer.writerow(personal)
        else:
            writer.writerow([
                personal[0],
                (identity or {}).get("dob") or "",
                (identity or {}).get("country") or "",
                personal[1],
                personal[2],
                document.get("country") or "",
                document.get("issued") or "",
                document.get("valid_until") or "",
                person.get("nickname") or "",
                person.get("steam_id64") or "",
                (identity or {}).get("wallet") or person.get("wallet") or "",
                ", ".join(_CONTOUR_RU.get(c, c) for c in person["contours"]),
                ", ".join(person["tournaments"]),
                person.get("mmr") if person.get("mmr") is not None else "",
                _STATUS_RU.get(person.get("status"), person.get("status") or ""),
                (identity or {}).get("level_name") or "",
                person.get("applicant_id") or "",
                (identity or {}).get("email") or "",
                _SOURCE_RU.get(person.get("source") or "", "Didit")
                if person.get("status") in _WITH_DOCUMENTS else "",
            ])
        written += 1

    scope = ", ".join(filter(None, [
        f"контур {contour}" if contour else "все контуры",
        f"турнир {tournament_id}" if tournament_id else None,
        f"поиск «{q}»" if q else None,
    ]))
    kind = "полная" if full else "документы"
    lookups.record(user.id, "export",
                   details=f"{kind}, строк {written} · {scope}"
                           + (f" · не прочитано {failed}" if failed else ""))
    logger.info("export produced",
                extra={"_user": user.id, "_rows": written, "_failed": failed, "_full": full})

    body = "﻿" + buffer.getvalue()
    return Response(
        content=body,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition":
                f'attachment; filename="{"players-full" if full else "documents"}.csv"',
            "Cache-Control": "no-store, private",
            # Сколько людей не удалось прочитать: часть проверок на платформе
            # не отдаёт решения вовсе. Молча терять строки в файле, который
            # открывают как список подтверждённых, нельзя — кнопка показывает
            # это число рядом с «файл готов».
            "X-Export-Rows": str(written),
            "X-Export-Failed": str(failed),
            "Access-Control-Expose-Headers": "X-Export-Rows, X-Export-Failed",
        },
    )


@router.get("/find")
def find(
    q: str = Query(..., min_length=3, description="кошелёк PayCash или Steam ID"),
    tournament: str | None = None,
    user: User = Depends(require_analyst),
    kyc: KycService = Depends(get_kyc),
    lookups: KycLookupRepository = Depends(get_lookups),
) -> dict:
    """Поиск по кошельку или Steam ID, включая тех, кого нет в составах.

    Пишется в журнал: это доступ к данным, пусть и не к документам. Сам поиск
    персональных полей не отдаёт — только идентификаторы, статус и ник.
    """
    rows = kyc.find(q, tournament_filter(tournament, user))
    lookups.record(user.id, "match", result="ok" if rows else "not_found", nickname=q)
    return {"players": rows}


# Сколько записей судья может проверить одним запросом. Состав турнира — это
# десятки людей; предел нужен не от судьи, а от случайной вставки всей таблицы.
_CHECK_LIMIT = 200

# Что вообще может уйти судье. Проверяется тестом на каждый ответ: роль
# заводилась ради узкого доступа, и «случайно добавили поле» — ровно тот способ,
# которым такая роль перестаёт быть узкой.
CHECK_FIELDS = frozenset({"query", "found", "nickname", "steam_id64", "wallet",
                          "verified", "status"})

# То же для списка игроков: плюс турнир, по которому судья фильтрует.
ROSTER_FIELDS = frozenset({"nickname", "steam_id64", "wallet", "tournament_id",
                           "tournament_name", "contour", "verified", "status"})


@router.get("/roster")
def roster(
    user: User = Depends(require_verification_lookup),
    kyc: KycService = Depends(get_kyc),
) -> dict:
    """Все игроки доступных турниров со статусом проверки. Для роли судьи.

    Контур не принимается намеренно: отдаём все турниры сразу, а режет их сам
    судья на экране. Так фильтр отзывается мгновенно и, главное, не зависит от
    переключателя в шапке — которого у судьи нет, а «все кампании» ему по
    правам недоступны.

    В журнал не пишется, в отличие от поиска: это не обращение к данным
    конкретного человека, а список, который судья открывает на весь турнир и
    держит перед глазами. Писать по строке на каждое открытие — значит
    засыпать журнал и спрятать в нём настоящие обращения.
    """
    try:
        return {"players": kyc.roster_view()}
    except MixerError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY,
                            detail=f"Платформа турниров не отвечает: {exc}")


@router.post("/check")
def check(
    payload: dict,
    tournament: str | None = None,
    user: User = Depends(require_verification_lookup),
    kyc: KycService = Depends(get_kyc),
    lookups: KycLookupRepository = Depends(get_lookups),
) -> dict:
    """Проверен человек или нет. Для роли судьи.

    POST, а не GET: на вход идёт список (судья вставляет состав целиком), и в
    строку запроса он не умещается — да и попадать в логи прокси целиком ему
    незачем.

    Ответ намеренно беден: ник, Steam ID, кошелёк, признак проверки. Паспортных
    полей здесь нет и быть не может — [KycService.check_many] их не собирает.

    Пишется в журнал наравне с обращениями аналитика: узкий доступ — всё равно
    доступ, и по журналу видно, кто и что сверял перед матчем.
    """
    queries = payload.get("queries")
    if isinstance(queries, str):
        # Одна строка с переносами — как человек вставляет список из таблицы.
        queries = queries.splitlines()
    if not isinstance(queries, list):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail="Нужен список запросов: queries")
    # Дубли судья присылает постоянно — один игрок в двух составах. Убираем,
    # сохраняя порядок: сверяют глазами сверху вниз.
    seen: dict[str, None] = {}
    for raw in queries:
        value = str(raw or "").strip()
        if value:
            seen.setdefault(value, None)
    if not seen:
        return {"results": []}
    if len(seen) > _CHECK_LIMIT:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"За один раз можно проверить не больше {_CHECK_LIMIT} записей "
                   f"(в запросе {len(seen)}).",
        )

    rows = kyc.check_many(list(seen), tournament_filter(tournament, user))
    found = sum(1 for row in rows if row["found"])
    lookups.record(user.id, "match", result="ok" if found else "not_found",
                   nickname=f"проверка списка: {len(rows)} записей")
    return {"results": rows}


@router.get("/selfie/{steam_id64}")
def selfie(
    steam_id64: str,
    user: User = Depends(require_verification_lookup),
    kyc: KycService = Depends(get_kyc),
    lookups: KycLookupRepository = Depends(get_lookups),
) -> Response:
    """Селфи проверенного игрока — чтобы судья сверил лицо. Для роли судьи.

    Единственное, что судья видит из самой проверки. Поэтому строже, чем
    остальной его раздел:

    * только по кнопке — фото не грузится вместе со списком;
    * каждый просмотр в журнале, с тем, кто смотрел и кого;
    * на снимке водяной знак смотрящего — как на сканах у аналитика;
    * только у проверенных: селфи отклонённой заявки ничего не подтверждает.

    На вход — Steam ID, а не номер заявки: номеров судья не видит, и узнавать
    их ему незачем.
    """
    steam = to_steam64(steam_id64)
    if steam is None:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail="Нужен Steam ID игрока")
    got = kyc.selfie(steam)
    if got is None:
        lookups.record(user.id, "selfie", result="not_found", steam_id64=steam)
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail="Фото нет: игрок не проверен или снимок недоступен.")
    content, _ = got

    marks = [
        user.display_name or user.username,
        f"@{user.username}",
        datetime.now(timezone.utc).strftime("%d.%m.%Y %H:%M UTC"),
        steam,
    ]
    try:
        content = stamp(content, marks)
    except WatermarkUnavailable as exc:
        # Как и со сканами: без отметки смотрящего не отдаём вовсе.
        logger.error("watermark failed", extra={"_error": str(exc)})
        lookups.record(user.id, "selfie", result="error", steam_id64=steam)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Фото нельзя показать: не удалось нанести отметку смотрящего.")

    lookups.record(user.id, "selfie", steam_id64=steam)
    return Response(content=content, media_type="image/png",
                    headers={"Cache-Control": "no-store, private"})


@router.get("/steam-mismatch")
def steam_mismatch(
    tournament: str | None = None,
    user: User = Depends(require_analyst),
    kyc: KycService = Depends(get_kyc),
) -> dict:
    """Пройденные проверки, которые не привязать к игроку из-за Steam ID.

    Персональных данных не несёт: идентификатор проверки, кошелёк, введённый
    Steam ID и причина. Карточка открывается отдельным обращением и пишется в
    журнал своей строкой.
    """
    rows = kyc.steam_mismatch(tournament_filter(tournament, user))
    counts: dict[str, int] = {"missing": 0, "malformed": 0, "unknown": 0}
    for row in rows:
        counts[row["reason"]] = counts.get(row["reason"], 0) + 1
    return {"rows": rows, "counts": counts, "total": len(rows)}


@router.get("/outside")
def outside(
    tournament: str | None = None,
    user: User = Depends(require_analyst),
    kyc: KycService = Depends(get_kyc),
) -> dict:
    """Проверенные, которых нет ни в одном доступном составе.

    Персональных данных не несёт: идентификатор, статус и откуда взялось.
    Карточка открывается отдельным обращением и пишется в журнал своей строкой.
    """
    # `tournament_filter` — обычная функция, а не зависимость FastAPI: через
    # Depends фреймворк принимает её аргументы за query-параметры и отвечает
    # 422. Контур разбираем сами, как это делают остальные эндпоинты раздела.
    return {"players": kyc.outside_tournaments(tournament_filter(tournament, user))}


# Выгрузка «проверены, но не в составе»: те же колонки, что и в полной, плюс
# причина. Ник и турнир сюда не идут — их у этих людей и нет, в том и дело.
_OUTSIDE_COLUMNS = [
    "ФИО", "Дата рождения", "Гражданство", "Серия номер", "Документ",
    "Страна документа", "Выдан", "Действует до", "Steam ID", "Кошелёк pcash",
    "Статус", "Проверка", "Заведена", "Почему не в составе",
]


@router.get("/export-outside.csv")
def export_outside(
    tournament: str | None = None,
    include_unlinked: bool = True,
    user: User = Depends(require_analyst),
    kyc: KycService = Depends(get_kyc),
    lookups: KycLookupRepository = Depends(get_lookups),
) -> Response:
    """Прошедшие проверку в Didit, которых нет ни в одном доступном составе.

    Обычные выгрузки строятся от состава турниров и таких людей не показывают
    вовсе: платформа не отдаёт завершённые турниры, и участник прошлого сезона
    выпадает из поля зрения, хотя проверку прошёл.

    Содержит персональные данные, поэтому: только роль аналитика, запись в
    журнал, никакого кэширования.
    """
    try:
        targets = kyc.didit_outside(tournament_filter(tournament, user),
                                    include_unlinked=include_unlinked)
    except MixerError as exc:
        logger.warning("mixer roster failed", extra={"_error": str(exc)})
        lookups.record(user.id, "export", result="error")
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY,
                            detail="Платформа не отвечает — выгрузка недоступна.")

    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";")
    writer.writerow(_OUTSIDE_COLUMNS)

    written = failed = 0
    for row in targets:
        identity = kyc.identity(row["session_id"])
        if identity is None:
            # Платформа не отдала решение. Строку не пишем: без паспорта в этом
            # файле нет смысла, а число непрочитанных уходит в журнал.
            failed += 1
            continue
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
            row.get("reason") or "",
        ])
        written += 1

    lookups.record(user.id, "export",
                   details=f"вне составов, строк {written}"
                           + (f" · не прочитано {failed}" if failed else ""))
    logger.info("export produced", extra={"_user": user.id, "_rows": written,
                                          "_failed": failed, "_kind": "outside"})
    return Response(
        content="﻿" + buffer.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="didit-outside.csv"',
            "Cache-Control": "no-store, private",
            "X-Export-Rows": str(written),
            "X-Export-Failed": str(failed),
            "Access-Control-Expose-Headers": "X-Export-Rows, X-Export-Failed",
        },
    )


@router.get("/applicant/{applicant_id}")
def applicant(
    applicant_id: str,
    user: User = Depends(require_analyst),
    kyc: KycService = Depends(get_kyc),
    lookups: KycLookupRepository = Depends(get_lookups),
) -> dict:
    """Паспортные данные проверки. Читаются из Didit на лету и не сохраняются."""
    identity = kyc.identity(applicant_id)
    # Проверку, которая есть у нас в журнале, «не найденной» назвать нельзя:
    # она существует, просто платформа не отдала данные. Так и было с
    # ответами длиннее 16 КБ, застревавшими у провайдера: карточка
    # проверенного игрока говорила «Заявка не найдена», и это вводило в
    # заблуждение — искать было нечего, ждать или чинить связь было что.
    known = identity is None and kyc.sessions.get(applicant_id) is not None
    lookups.record(user.id, "identity",
                   result="ok" if identity else ("error" if known else "not_found"),
                   applicant_id=applicant_id)
    if known:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Didit не отдал данные этой проверки. Проверка существует — "
                   "попробуйте открыть карточку позже.")
    if identity is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Заявка не найдена")
    return {**identity, "images": kyc.document_images(applicant_id)}


@router.get("/applicant/{applicant_id}/image/{image_id}")
def document_image(
    applicant_id: str,
    image_id: str,
    user: User = Depends(require_analyst),
    kyc: KycService = Depends(get_kyc),
    lookups: KycLookupRepository = Depends(get_lookups),
) -> Response:
    """Скан документа — через нас, а не прямой ссылкой в браузер.

    Так у картинки остаётся проверка роли и запись в журнал; прямая ссылка
    жила бы в истории браузера и уходила бы в реферер. У Didit она к тому же
    короткоживущая: отданная наружу, она протухла бы прямо на глазах.
    """
    got = kyc.document_image(applicant_id, image_id)
    if got is None:
        lookups.record(user.id, "document", result="not_found",
                       applicant_id=applicant_id, image_id=image_id)
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Скан недоступен")
    content, mime = got

    # Отметка смотрящего — на сервере: в браузере её сняли бы за десять секунд.
    # Данные под NDA, и утёкший скриншот должен указывать на свою сессию.
    marks = [
        user.display_name or user.username,
        f"@{user.username}",
        datetime.now(timezone.utc).strftime("%d.%m.%Y %H:%M UTC"),
        applicant_id,
    ]
    try:
        content, mime = stamp(content, marks), "image/png"
    except WatermarkUnavailable as exc:
        # Отдать документ без отметки нельзя: это молчаливое снятие защиты.
        logger.error("watermark failed", extra={"_error": str(exc)})
        lookups.record(user.id, "document", result="error",
                       applicant_id=applicant_id, image_id=image_id)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Документ нельзя показать: не удалось нанести отметку смотрящего.",
        )

    lookups.record(user.id, "document", applicant_id=applicant_id, image_id=image_id)
    # no-store: документ не должен осесть в кэше браузера или прокси.
    return Response(content=content, media_type=mime,
                    headers={"Cache-Control": "no-store, private"})


@router.get("/audit")
def audit(
    limit: int = Query(200, ge=1, le=1000),
    _su: User = Depends(require_superuser),
    lookups: KycLookupRepository = Depends(get_lookups),
) -> dict:
    """Журнал обращений. Смотрит супервайзер — в том числе свои собственные."""
    return {"lookups": lookups.recent(limit)}


@router.get("/my-audit")
def my_audit(
    user: User = Depends(current_user),
    lookups: KycLookupRepository = Depends(get_lookups),
) -> dict:
    """Свой журнал. Видеть, что записано про тебя, — часть честного аудита."""
    return {"lookups": lookups.by_user(user.id)}


def get_didit_sessions(request: Request) -> DiditSessionRepository:
    return request.app.state.didit_sessions


@router.post("/didit-webhook", include_in_schema=False)
async def didit_webhook(
    request: Request,
    sessions: DiditSessionRepository = Depends(get_didit_sessions),
    settings: Settings = Depends(get_settings),
) -> dict:
    """Уведомление Didit о ходе проверки.

    Проверка подписи обязательна: эндпоинт открыт наружу без сессии, и без неё
    наполнять наш след смог бы кто угодно.

    Отвечаем 200 на всё, что подписано верно, даже если разобрать не смогли:
    у Didit всего две попытки доставки (примерно через минуту и через четыре),
    и растрачивать их на наши ошибки разбора незачем — пропущенное доберёт
    суточная сверка. А вот неверная подпись обязана получить отказ.
    """
    secret = settings.didit_webhook_secret
    if not secret:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                            detail="didit webhook secret not configured")

    body = await request.body()
    if not verify_didit_webhook(
        body,
        signature=request.headers.get("X-Signature-V2"),
        timestamp=request.headers.get("X-Timestamp"),
        secret=secret,
    ):
        logger.warning("didit webhook with bad signature")
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="bad signature")

    try:
        payload = await request.json()
    except ValueError:
        return {"status": "ignored"}

    # Идентификатор сессии платформа кладёт по-разному в зависимости от события.
    session_id = (payload.get("session_id") or payload.get("sessionId")
                  or (payload.get("decision") or {}).get("session_id"))
    if not session_id:
        logger.info("didit webhook without session id",
                    extra={"_event": payload.get("event_type") or payload.get("webhook_type")})
        return {"status": "ignored"}

    decision = payload.get("decision") or {}
    # Связка с игроком: сначала `vendor_data` (его кладём мы при создании),
    # иначе — SteamID64 из анкеты. Второе спасает проверки, заведённые мимо
    # панели: там `vendor_data` пуст, а анкету человек заполнил.
    vendor_data = (payload.get("vendor_data") or decision.get("vendor_data")
                   or (steam_id_from_decision(decision) if decision else None))
    sessions.upsert(
        str(session_id),
        vendor_data=vendor_data,
        status=payload.get("status") or decision.get("status"),
        workflow_id=payload.get("workflow_id") or decision.get("workflow_id"),
        created_at_utc=decision.get("created_at"),
        wallet=wallet_from_decision(decision) if decision else None,
        source="webhook",
    )
    logger.info("didit webhook", extra={
        "_session": str(session_id),
        "_status": payload.get("status"),
        "_linked": bool(vendor_data),
    })
    return {"status": "ok"}
