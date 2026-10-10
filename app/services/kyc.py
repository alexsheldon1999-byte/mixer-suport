"""Сверка игрока с его верификацией: ник в MIXER → проверка в Didit → документ.

Устройство определяется двумя ограничениями внешних систем:

* MIXER не знает о верификации и не отдаёт сущность «пользователь» — только
  составы турниров, и без завершённых. Ник превращается в SteamID64 обходом
  доступных составов;
* SteamID64 кладётся в `vendor_data` при создании проверки, и по нему же
  ищется. Прежняя связка через анкету (у Sumsub поиска не было вовсе)
  больше не нужна; локальная таблица осталась как быстрый ответ без
  похода наружу. Старое:
  «SteamID64 → applicantId» готовится заранее и лежит у нас (kyc_links).

Паспортные данные здесь только проезжают: они читаются из Didit на каждый
запрос и никуда не сохраняются.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Sequence

from app.services.mixer import MixerClient, MixerError, nickname_key
from app.services.didit import (
    DiditClient, DiditError, answer_of, identity_from_decision,
    image_url, images_from_decision,
)
from app.services.kyc_archive import SumsubArchive
from app.services.steam import to_steam64
from app.storage.didit_sessions import DiditSessionRepository

logger = logging.getLogger(__name__)

# Почему сверка не дала результата. Текст показывается аналитику: «не найдено»
# без причины заставляет гадать, где сломалось — в нике, в связке или в KYC.
REASONS = {
    "ok": "",
    "unknown_nickname": (
        "Игрок не найден в составах доступных турниров. "
        "Список не включает завершённые турниры — возможно, он больше не участвует."
    ),
    "not_linked": (
        "Игрок найден, но заявки на верификацию с таким Steam ID нет. "
        "Либо он не проходил проверку, либо вписал Steam ID в анкету неверно."
    ),
    "mixer_unavailable": "Платформа не отвечает — повторите позже.",
}


# Страны приходят в трёхбуквенном коде, а в выгрузке нужен двухбуквенный
# («ru passport»). Полная таблица ISO тут избыточна: перечислены те, что реально
# встречаются в заявках, остальное падает на трёхбуквенный код в нижнем регистре —
# это заметно глазом и не выдаёт себя за правильный ответ.
_ALPHA2 = {
    "RUS": "ru", "KAZ": "kz", "UKR": "ua", "BLR": "by", "UZB": "uz", "KGZ": "kg",
    "ARM": "am", "AZE": "az", "GEO": "ge", "MDA": "md", "TJK": "tj", "TKM": "tm",
    "EST": "ee", "LVA": "lv", "LTU": "lt", "POL": "pl", "DEU": "de", "NLD": "nl",
    "ESP": "es", "FIN": "fi", "SWE": "se", "CZE": "cz", "TUR": "tr", "USA": "us",
    "ECU": "ec", "HKG": "hk", "IDN": "id", "JPN": "jp", "GBR": "gb", "FRA": "fr",
    "ITA": "it", "ISR": "il", "SRB": "rs", "MNE": "me", "THA": "th", "ARE": "ae",
}

# Типы документов → человеческое название, как просили в выгрузке.
# Ключи в верхнем регистре: Didit пишет «Passport», Sumsub писал
# «PASSPORT», а `document_label` приводит к одному виду.
_DOC_LABEL = {
    "PASSPORT": "passport",
    "DRIVERS": "driver card",
    "ID_CARD": "id card",
    "RESIDENCE_PERMIT": "residence permit",
    "VISA": "visa",
}


def full_name(identity: dict[str, Any]) -> str:
    """ФИО одной строкой. Пустые части просто выпадают."""
    parts = (identity.get("last_name"), identity.get("first_name"),
             identity.get("middle_name"))
    return " ".join(p.strip() for p in parts if p and p.strip())


def document_label(document: dict[str, Any]) -> str:
    """«ru passport», «kz driver card» — страна и тип одной строкой."""
    country = (document.get("country") or "").upper()
    kind = (document.get("type") or "").upper()
    code = _ALPHA2.get(country, country.lower())
    label = _DOC_LABEL.get(kind, kind.lower().replace("_", " "))
    return " ".join(part for part in (code, label) if part)


# Сессии Didit, в которых человек ничего не подал: решения в них нет, и
# перебивать ими настоящее решение из архива нельзя.
_NO_DECISION = frozenset({"Not Started", "In Progress", "Awaiting User",
                          "Expired", "Kyc Expired", "Abandoned"})


def _pick(link: dict | None, old: dict | None) -> tuple[dict | None, dict | None]:
    """Какую проверку показывать: живую из Didit или архивную из Sumsub.

    Возвращает пару, в которой заполнено не больше одного.

    Прежде живая всегда перебивала архив — «настоящая сильнее снимка». Ручная
    сверка 276 участников это опровергла: человек, одобренный в Sumsub и
    начавший, но не закончивший проверку в Didit, показывался «в проверке», а
    получивший в Didit отказ — «отказом», хотя верифицирован. Правило теперь
    такое: одобрение на любой платформе — это «проверен»; иначе решение
    сильнее его отсутствия, а из двух решений берём свежее, то есть Didit.
    """
    if link is None or old is None:
        return link, old
    if answer_of(link["status"]) == "GREEN":
        return link, None
    if old.get("review_answer") == "GREEN":
        return None, old
    if link["status"] in _NO_DECISION:
        return None, old
    return link, None


def _player_status(answer: str | None, *, linked: bool, steam_valid: bool = True,
                   archived: bool = False) -> str:
    """Статус игрока одним словом — им же красится строка и режется фильтр.

    `unlinked` — не «не проверен», а «мы не смогли сопоставить»: заявки может не
    быть вовсе, а может быть и с опечаткой в Steam ID. Смешивать эти случаи с
    отказом нельзя, они означают разное.

    `archive` — проверка есть, но в выгрузке прежней платформы, а не в живой
    системе. Отдельно от `verified` намеренно: это снимок на дату переезда, и
    смешивать его с настоящей проверкой значит врать аналитику о свежести.

    `invalid_steam` отделён от `unlinked` намеренно. Это не «связку не нашли», а
    «искать нечем»: на платформе у игрока вместо идентификатора набор символов,
    и никакая заявка с ним не сойдётся. Разница в том, что делать дальше: по
    `unlinked` ждут заявку, по `invalid_steam` идут исправлять данные.
    """
    if not linked:
        return "unlinked" if steam_valid else "invalid_steam"
    if answer == "GREEN":
        return "archive" if archived else "verified"
    if answer == "RED":
        return "rejected"
    return "pending"


def filter_players(
    rows: list[dict[str, Any]],
    *,
    status: str | None = None,
    tournament_id: int | None = None,
    tournament_status: str | None = None,
    mmr_min: int | None = None,
    mmr_max: int | None = None,
    query: str | None = None,
) -> list[dict[str, Any]]:
    """Отбор строк списка. Общий для таблицы и для выгрузки, чтобы выгруженное
    совпадало с увиденным — иначе аналитик скачает не то, что перед ним."""
    needle = (query or "").strip().casefold()

    def keep(row: dict[str, Any]) -> bool:
        if status and row["status"] != status:
            return False
        if tournament_id is not None and row["tournament_id"] != tournament_id:
            return False
        if tournament_status and row.get("tournament_status") != tournament_status:
            return False
        mmr = row.get("mmr")
        # Игрок без MMR не проходит фильтр по MMR: молча считать его нулём
        # значило бы приписать ему рейтинг, которого нет.
        if (mmr_min is not None or mmr_max is not None) and mmr is None:
            return False
        if mmr_min is not None and mmr < mmr_min:
            return False
        if mmr_max is not None and mmr > mmr_max:
            return False
        if needle:
            haystack = f"{row.get('nickname') or ''} {row.get('steam_id64') or ''}".casefold()
            if needle not in haystack:
                return False
        return True

    return [row for row in rows if keep(row)]


@dataclass(frozen=True, slots=True)
class Match:
    """Результат сверки. Персональных данных не несёт — только идентификаторы."""

    nickname: str
    reason: str = "ok"
    steam_id64: str | None = None
    applicant_id: str | None = None
    review_answer: str | None = None
    review_status: str | None = None
    level_name: str | None = None
    source: str | None = None
    # Прочие попытки того же игрока: аналитику видно, что решение не единственное.
    other_attempts: int = 0
    player: dict[str, Any] = field(default_factory=dict)

    @property
    def found(self) -> bool:
        return self.applicant_id is not None

    @property
    def verified(self) -> bool:
        return self.review_answer == "GREEN"

    @property
    def explanation(self) -> str:
        return REASONS.get(self.reason, "")


class KycService:
    """Сверка поверх нескольких контуров.

    Клиент MIXER — свой на каждый контур: у контуров разные хосты, и это
    единственный надёжный признак принадлежности. Разбирать названия турниров
    больше не нужно и нельзя: WINLINE Super Mixer живёт на хосте со словом
    «mixer-cup» ровно как и Pari Mixer.
    """

    def __init__(
        self,
        mixers: dict[str, MixerClient],
        didit: DiditClient,
        sessions: DiditSessionRepository,
        archive: SumsubArchive | None = None,
    ) -> None:
        self.mixers = mixers
        self.didit = didit
        self.sessions = sessions
        # Временная опора на время переезда: 399 человек прошли проверку в
        # Sumsub, перенести их в Didit нельзя, и без архива панель показывала
        # бы их непроверенными.
        self.archive = archive

    def _clients(self, contour: Sequence[str] | None) -> list[MixerClient]:
        """Клиенты выбранных контуров; None — все сразу.

        Набор, а не одно значение: выбор кампании в шапке означает сразу все её
        турниры, и у PARI их два.
        """
        if contour is None:
            return list(self.mixers.values())
        names = [contour] if isinstance(contour, str) else contour
        return [c for name in names if (c := self.mixers.get(name))]

    def match(self, nickname: str, contour: Sequence[str] | None = None) -> Match:
        """Ник → связка. Без обращения к персональным данным.

        Ищет по всем контурам сразу, если не сказано иное: человек знает свой
        ник, но не обязан знать, в каком контуре он играет.
        """
        player = None
        try:
            for client in self._clients(contour):
                player = client.find(nickname)
                if player:
                    break
        except MixerError as exc:
            logger.warning("mixer lookup failed", extra={"_error": str(exc)})
            return Match(nickname=nickname, reason="mixer_unavailable")

        if not player:
            return Match(nickname=nickname, reason="unknown_nickname")

        steam64 = str(player.get("steam_id") or "")
        # SteamID64 лежит в `vendor_data` проверки — его туда кладём мы сами при
        # создании сессии. Разбирать анкету, как было у Sumsub, больше не нужно.
        attempts = self.sessions.by_vendor_data(steam64) if steam64 else []
        if not attempts:
            return Match(nickname=nickname, reason="not_linked", steam_id64=steam64,
                         player=player)

        best = attempts[0]
        return Match(
            nickname=nickname,
            steam_id64=steam64,
            applicant_id=best["session_id"],
            review_answer=answer_of(best["status"]),
            review_status=best["status"],
            level_name=self.didit.workflow_label(best.get("workflow_id")),
            source=best["source"],
            other_attempts=len(attempts) - 1,
            player=player,
        )

    def players(self, contour: Sequence[str] | None = None) -> list[dict[str, Any]]:
        """Игроки доступных турниров со статусом их верификации.

        `contour` — набор контуров панели, который проставил переключатель в шапке;
        None означает «все кампании сразу».

        Персональных данных не содержит: ник, Steam ID, турнир и статус проверки.
        Паспорт открывается отдельным обращением по конкретному игроку.
        """
        # Не roster: разбивка по турнирам показывает участия, и человек,
        # играющий в двух турнирах, обязан быть виден в каждом.
        roster: list[dict[str, Any]] = []
        for client in self._clients(contour):
            roster += client.participations()
        links = self.sessions.all_best()
        # Какую из двух показывать, решает `_pick`: одобрение на любой
        # платформе сильнее отказа или брошенной попытки на другой.
        archived = self.archive.statuses() if self.archive else {}

        players = []
        for player in roster:
            steam64 = str(player.get("steam_id") or "")
            link, old = _pick(links.get(steam64), archived.get(steam64))
            players.append({
                "nickname": player.get("nickname"),
                "steam_id64": steam64,
                "mmr": player.get("mmr"),
                "tournament_id": player.get("tournament_id"),
                "tournament_name": player.get("tournament_name"),
                "tournament_status": player.get("tournament_status"),
                "contour": player.get("contour"),
                # Идентификатор не разобрался ни одним правилом — это брак на
                # стороне платформы, а не «человек не проходил проверку».
                "steam_id_valid": player.get("steam_id_valid", True),
                "steam_id_raw": player.get("steam_id_raw"),
                "applicant_id": link["session_id"] if link else (
                    old["applicant_id"] if old else None),
                "review_answer": answer_of(link["status"]) if link else (
                    old["review_answer"] if old else None),
                "review_status": link["status"] if link else (
                    old["review_status"] if old else None),
                "source": link["source"] if link else ("archive" if old else None),
                # Кошелёк здесь, чтобы искать по нему прямо в таблице, не
                # дёргая сервер на каждое нажатие клавиши. Берём и из архива:
                # у большинства игроков проверка пока только архивная, и без
                # этого поиск по кошельку их не находил вовсе.
                "wallet": (link or {}).get("wallet") or (old or {}).get("wallet"),
                "status": _player_status(
                    answer_of(link["status"]) if link else (old["review_answer"] if old else None),
                    linked=link is not None or old is not None,
                    steam_valid=bool(player.get("steam_id_valid", True)),
                    archived=link is None and old is not None),
            })
        # Непроверенные — вверх: именно они требуют внимания, а прошедшие
        # верификацию интересны точечно и находятся поиском.
        order = {"rejected": 0, "invalid_steam": 1, "pending": 2,
                 "unlinked": 3, "archive": 4, "verified": 5}
        players.sort(key=lambda p: (order.get(p["status"], 9), (p["nickname"] or "").casefold()))
        return players

    def find(self, needle: str, contour: Sequence[str] | None = None,
             limit: int = 50) -> list[dict[str, Any]]:
        """Поиск по кошельку PayCash или Steam ID — по обоим источникам.

        Отдельно от списка игроков намеренно: тот строится по составам, а
        искать нужно и тех, кого в составах нет. Завершённые турниры платформа
        не отдаёт, и человек, заплативший на кошелёк из прошлого сезона, иначе
        не находится вовсе.

        Ник подставляется, если человек всё-таки в составе, — аналитику важно
        понимать, тот ли это участник.
        """
        needle = (needle or "").strip()
        if len(needle) < 3:
            # Две буквы совпадут с половиной кошельков и ничего не объяснят.
            return []

        nicknames: dict[str, dict[str, Any]] = {}
        for client in self._clients(contour):
            for player in client.participations():
                steam = str(player.get("steam_id") or "")
                if steam:
                    nicknames.setdefault(steam, player)

        # Лимит делим между источниками. Иначе широкий запрос («pcash»)
        # заполняется живыми проверками целиком, архив вытесняется, и выглядит
        # это как «архив не ищется» — хотя он ищется прекрасно.
        share = max(1, limit // 2) if self.archive else limit

        rows: list[dict[str, Any]] = []
        for link in self.sessions.search(needle, limit=share):
            steam = link.get("vendor_data") or ""
            player = nicknames.get(steam)
            rows.append({
                "steam_id64": steam or None,
                "wallet": link.get("wallet"),
                "applicant_id": link["session_id"],
                "review_answer": answer_of(link["status"]),
                "review_status": link["status"],
                "status": _player_status(answer_of(link["status"]), linked=True),
                "source": link["source"],
                "created_at": link.get("created_at_utc"),
                "archived": False,
                "nickname": (player or {}).get("nickname"),
                "in_tournament": player is not None,
            })

        seen = {r["applicant_id"] for r in rows}
        # Архиву — своя доля, плюс то, что живые не выбрали.
        archive_limit = limit - len(rows) if rows else limit
        for old in (self.archive.search(needle, limit=max(share, archive_limit))
                    if self.archive else []):
            if old["applicant_id"] in seen:
                continue
            player = nicknames.get(old["steam_id64"] or "")
            rows.append({
                "steam_id64": old["steam_id64"],
                "wallet": old["wallet"],
                "applicant_id": old["applicant_id"],
                "review_answer": old["review_answer"],
                "review_status": old["review_status"],
                "status": _player_status(old["review_answer"], linked=True, archived=True),
                "source": "archive",
                "created_at": old["created_at"],
                "archived": True,
                "nickname": (player or {}).get("nickname"),
                "in_tournament": player is not None,
            })
        # Живые проверки выше архивных, участники турнира — выше прочих.
        rows.sort(key=lambda r: (r["archived"], not r["in_tournament"]))
        return rows[:limit]

    def outside_tournaments(self, contour: Sequence[str] | None = None) -> list[dict[str, Any]]:
        """Проверенные люди, которых нет ни в одном доступном составе.

        Зачем отдельный список: API турниров отдаёт только идущие — завершённые
        он скрывает. Поэтому человек, прошедший верификацию, легко пропадает из
        поля зрения: в составе его нет, а проверка есть. Раньше таких просто не
        было видно нигде.

        Сюда попадают обе стороны: живые проверки Didit и архив прежней
        платформы, — с пометкой, откуда взялось.
        """
        roster = {str(p.get("steam_id")) for c in self._clients(contour)
                  for p in c.participations() if p.get("steam_id")}

        live = self.sessions.all_best()
        archived = self.archive.statuses() if self.archive else {}

        # Обе стороны разом, и какую показать — решает `_pick`, то же правило,
        # что и в остальной панели. Прежде живая бралась безусловно, а архивная
        # к тому же Steam ID молча отбрасывалась: человек с зелёной проверкой в
        # архиве и брошенной попыткой в Didit выглядел здесь непроверенным,
        # хотя в таблице игроков тот же человек был «Проверен ранее».
        rows: list[dict[str, Any]] = []
        for steam64 in set(live) | set(archived):
            if steam64 in roster:
                continue
            link, old = _pick(live.get(steam64), archived.get(steam64))
            if link is not None:
                rows.append({
                    "steam_id64": steam64,
                    "applicant_id": link["session_id"],
                    "review_answer": answer_of(link["status"]),
                    "review_status": link["status"],
                    "status": _player_status(answer_of(link["status"]), linked=True),
                    "source": link["source"],
                    "created_at": link.get("created_at_utc"),
                    "archived": False,
                })
            elif old is not None:
                rows.append({
                    "steam_id64": steam64,
                    "applicant_id": old["applicant_id"],
                    "review_answer": old["review_answer"],
                    "review_status": old["review_status"],
                    "status": _player_status(old["review_answer"], linked=True, archived=True),
                    "source": "archive",
                    "created_at": old.get("created_at"),
                    "archived": True,
                })
        # Живые проверки выше архивных, внутри — свежие выше старых.
        rows.sort(key=lambda r: (r["archived"], r.get("created_at") or ""), reverse=False)
        return rows

    def roster_view(self, contour: Sequence[str] | None = None) -> list[dict[str, Any]]:
        """Все игроки со статусом проверки — для роли судьи.

        То же, что [players], но урезанное до полей, которые судье положены:
        ник, Steam ID, кошелёк, турнир и признак проверки. MMR, идентификатор
        заявки и источник данных остаются аналитику.

        Отбор полей живёт здесь, а не в маршруте, по той же причине, что и в
        [check_many]: список полей, который собирают на выходе из сервиса,
        однажды пополнят новым и не вспомнят, что его кто-то ещё и отдаёт.
        """
        return [{
            "nickname": row["nickname"],
            "steam_id64": row["steam_id64"],
            "wallet": row["wallet"],
            "tournament_id": row["tournament_id"],
            "tournament_name": row["tournament_name"],
            "contour": row["contour"],
            "verified": row["status"] in ("verified", "archive"),
            "status": row["status"],
        } for row in self.players(contour)]

    def check_many(self, queries: Sequence[str],
                   contour: Sequence[str] | None = None) -> list[dict[str, Any]]:
        """Ответ на один вопрос: проверен человек или нет. Больше ничего.

        Для роли судьи. Он сверяет участников перед матчем и должен знать
        ровно одно — прошёл человек верификацию или нет. Паспортные поля сюда
        не попадают **по построению**, а не по забывчивости вызывающего: метод
        собирает строку из идентификаторов, и добавить туда ФИО можно только
        осознанно, правкой этого кода.

        Ищем по всем трём зацепкам сразу — ник, SteamID64, кошелёк, — потому
        что судья берёт их из разных мест: ник из турнирной сетки, кошелёк из
        заявки на выплату, Steam ID из профиля.

        Список, а не одно значение: перед туром сверяют состав целиком, и
        десять отдельных запросов вместо одного — это десять обходов составов.

        Ник работает только для тех, кто есть в доступных составах: ники живут
        в MIXER и больше нигде — ни в проверках Didit, ни в архиве. Человека
        вне турниров (составы завершённых платформа не отдаёт) судья найдёт по
        кошельку или Steam ID, но не по нику. Это ограничение источника, а не
        недоделка поиска.
        """
        # Состав и проверки читаем по разу на весь список, а не на запрос.
        roster: dict[str, dict[str, Any]] = {}
        by_nick: dict[str, dict[str, Any]] = {}
        for client in self._clients(contour):
            for player in client.participations():
                steam = str(player.get("steam_id") or "")
                if steam:
                    roster.setdefault(steam, player)
                if player.get("nickname"):
                    by_nick.setdefault(nickname_key(player["nickname"]), player)

        live = self.sessions.all_best()
        archived = self.archive.statuses() if self.archive else {}

        rows: list[dict[str, Any]] = []
        for raw in queries:
            needle = (raw or "").strip()
            if not needle:
                continue

            # Три зацепки по очереди: точный Steam ID, ник из состава, кошелёк.
            steam = to_steam64(needle)
            player = roster.get(steam or "") or by_nick.get(nickname_key(needle))
            by_wallet_live = by_wallet_old = None
            if player is None and steam is None:
                # Возможно, это кошелёк — ищем по нашим проверкам, потом в архиве.
                by_wallet_live = next(iter(self.sessions.search(needle, limit=1)), None)
                if by_wallet_live is None and self.archive:
                    by_wallet_old = next(iter(self.archive.search(needle, limit=1)), None)
                hit = by_wallet_live or by_wallet_old
                if hit:
                    steam = hit.get("vendor_data") or hit.get("steam_id64")
                    player = roster.get(steam or "")
            steam = steam or str((player or {}).get("steam_id") or "")

            link, old = _pick(live.get(steam) if steam else None,
                              archived.get(steam) if steam else None)
            # Проверка без Steam ID: по кошельку она нашлась, но привязать её не
            # к кому — `vendor_data` пуст, и поиск по нему ничего не даёт. Такую
            # находку нельзя отбрасывать: человек проверку проходил, и ответить
            # ему «не найден» значит соврать. Отсюда и шли жалобы.
            #
            # Только когда не нашлось вообще ничего. Подставлять находку поверх
            # выбора `_pick` нельзя: у человека с зелёной проверкой в архиве и
            # брошенной попыткой в Didit она возвращала брошенную, и поиск по
            # кошельку отвечал «в проверке» там, где список показывал «проверен».
            if link is None and old is None:
                link, old = by_wallet_live, by_wallet_old
            answer = answer_of(link["status"]) if link else (old or {}).get("review_answer")
            status_name = _player_status(
                answer,
                linked=link is not None or old is not None,
                steam_valid=bool((player or {}).get("steam_id_valid", True)),
                archived=link is None and old is not None,
            )
            rows.append({
                "query": needle,
                "found": bool(player or link or old),
                "nickname": (player or {}).get("nickname"),
                "steam_id64": steam or None,
                "wallet": (link or {}).get("wallet") or (old or {}).get("wallet"),
                # Единственный ответ по существу: прошёл проверку или нет.
                "verified": status_name in ("verified", "archive"),
                "status": status_name,
            })
        return rows

    def steam_mismatch(self, contour: Sequence[str] | None = None) -> list[dict[str, Any]]:
        """Пройденные проверки, которые не привязать к игроку из-за Steam ID.

        Рабочий список аналитика: человек верификацию прошёл, а в панели он
        «не проверен», потому что Steam ID в проверке и на платформе не
        сходятся. Таких ищут по кошельку и привязывают руками.

        Берём только пройденные проверки. Отказ с неверным Steam ID — тоже
        кривые данные, но чинить его незачем: привязка ничего не изменит.

        Причина у каждой строки своя, и чинятся они по-разному:

        * `missing`   — Steam ID не указан вовсе. Человек прошёл проверку по
          ссылке, в которой его не было;
        * `malformed` — указан, но это не SteamID64: опечатка, потерянная
          цифра, ник вместо идентификатора;
        * `unknown`   — похож на настоящий, но на платформе такого нет. Либо
          другой аккаунт Steam, либо турнир уже завершён — завершённые составы
          платформа не отдаёт, и отличить одно от другого отсюда нельзя.

        ponytail: архив прежней платформы даёт только `unknown` — там Steam ID
        либо разобрался, либо записи нет в сопоставлении вовсе. Таких записей
        единицы, и отдельный обход архива ради них не окупается.
        """
        roster = {str(p.get("steam_id")) for c in self._clients(contour)
                  for p in c.participations() if p.get("steam_id")}

        rows: list[dict[str, Any]] = []
        for link in self.sessions.approved():
            raw = (link.get("vendor_data") or "").strip()
            if raw and raw in roster:
                continue                      # привязан, всё в порядке
            if not raw:
                reason = "missing"
            elif to_steam64(raw) is None:
                reason = "malformed"
            else:
                reason = "unknown"
            rows.append({
                "source": "didit",
                "id": link["session_id"],
                "steam_raw": raw or None,
                "reason": reason,
                "wallet": link.get("wallet"),
                "status": "verified",
                "created_at": link.get("created_at_utc"),
            })

        for steam64, old in (self.archive.statuses() if self.archive else {}).items():
            if steam64 in roster or old.get("review_answer") != "GREEN":
                continue
            rows.append({
                "source": "archive",
                "id": old["applicant_id"],
                "steam_raw": steam64,
                "reason": "unknown",
                "wallet": old.get("wallet"),
                "status": "archive",
                "created_at": old.get("created_at"),
            })

        # Сначала те, где ошибка очевидна и чинится, потом спорные.
        order = {"missing": 0, "malformed": 1, "unknown": 2}
        rows.sort(key=lambda r: (order.get(r["reason"], 9), r.get("created_at") or ""))
        return rows

    def didit_outside(self, contour: Sequence[str] | None = None, *,
                      include_unlinked: bool = True) -> list[dict[str, Any]]:
        """Прошедшие проверку в Didit, которых нет в составах от платформы.

        Отдельно от `outside_tournaments`: там обе стороны, живая и архивная, и
        без паспортных полей. Здесь — только живые проверки, и строка готова
        под выгрузку с документом.

        `include_unlinked` — брать ли тех, у кого вовсе нет Steam ID. Их не
        сопоставить ни с кем, но проверку они прошли, и в отчёте им место:
        иначе человек исчезает совсем.
        """
        roster = {str(p.get("steam_id")) for c in self._clients(contour)
                  for p in c.participations() if p.get("steam_id")}

        rows: list[dict[str, Any]] = []
        for link in self.sessions.approved():
            steam = (link.get("vendor_data") or "").strip()
            if steam and steam in roster:
                continue
            if not steam and not include_unlinked:
                continue
            rows.append({
                **link,
                "reason": "нет Steam ID" if not steam else "нет в текущих составах",
            })
        rows.sort(key=lambda r: r.get("created_at_utc") or "")
        return rows

    def tournaments(self, contour: Sequence[str] | None = None) -> list[dict[str, Any]]:
        """Турниры платформы — для разбивки списка. Из кэша составов."""
        rows: list[dict[str, Any]] = []
        for client in self._clients(contour):
            rows += client.known_tournaments()
        return rows

    def identity(self, session_id: str) -> dict[str, Any] | None:
        """Паспортные данные проверки. Читаются на лету и не сохраняются.

        Вызов обязан быть залогирован в аудит вызывающей стороной: это тот самый
        момент, когда сотрудник видит документ живого человека.
        """
        # Архив спрашиваем первым: он лежит файлом рядом и отвечает мгновенно,
        # а пространства идентификаторов не пересекаются — у Didit это UUID
        # сессии, у прежней платформы свой формат.
        #
        # Порядок не косметика. Наоборот выходило так: на каждую архивную
        # запись уходил бесполезный поход в Didit за 404 (0.19 с), и выгрузка
        # на 145 архивных людей растягивалась на полминуты. Кнопка при этом
        # ничего не показывает, и выглядело это как «не нажимается».
        archived = self.archive.identity(session_id) if self.archive else None
        if archived is not None:
            return archived

        decision = self._decision(session_id)
        if decision is None:
            return None
        identity = identity_from_decision(decision)
        identity["level_name"] = self.didit.workflow_label(identity.get("workflow_id"))
        return identity

    def _decision(self, session_id: str) -> dict[str, Any] | None:
        # Идентификатор может быть архивным — тогда живой платформе он ничего
        # не скажет, и спрашивать её незачем.
        if self.didit is None:
            return None
        try:
            return self.didit.decision(session_id)
        except DiditError as exc:
            logger.warning("didit decision failed",
                           extra={"_session": session_id, "_error": str(exc)})
            return None

    def selfie(self, steam_id64: str) -> tuple[bytes, str] | None:
        """Селфи проверенного игрока — для судьи. Больше ничего из проверки.

        Судья сверяет лицо за компьютером с тем, кто проходил верификацию.
        Документ, ФИО и номер заявки ему не нужны и не отдаются: метод сам
        находит лучшую проверку по Steam ID и возвращает только фото лица.

        Только у проверенных — живых или архивных. Селфи отклонённой или
        незавершённой заявки ничего не подтверждает: это может быть кто угодно,
        и показать его судье как «вот этот человек» значило бы ввести в
        заблуждение.
        """
        live = self.sessions.by_vendor_data(steam_id64)
        archived = self.archive.statuses().get(steam_id64) if self.archive else None
        link, old = _pick(live[0] if live else None, archived)
        if link is not None and answer_of(link["status"]) == "GREEN":
            session_id = link["session_id"]
        elif old is not None and old.get("review_answer") == "GREEN":
            session_id = old["applicant_id"]
        else:
            return None
        face = next((img for img in self.document_images(session_id)
                     if img.get("kind") == "SELFIE"), None)
        return self.document_image(session_id, face["image_id"]) if face else None

    def document_images(self, session_id: str) -> list[dict[str, Any]]:
        """Что за снимки есть у проверки. Сами картинки — отдельным запросом,
        чтобы каждый просмотр проходил через проверку роли и попадал в аудит."""
        archived = self.archive.identity(session_id) if self.archive else None
        if archived is not None:
            return archived.get("images", [])
        decision = self._decision(session_id)
        return images_from_decision(decision) if decision else []

    def document_image(self, session_id: str, image_id: str) -> tuple[bytes, str] | None:
        """Сам снимок.

        Ссылку берём заново на каждый показ: они короткоживущие, и сохранённая
        перестала бы работать ровно тогда, когда аналитик до неё дойдёт.
        """
        # Скан архивного человека лежит в том же файле — ходить наружу незачем.
        if self.archive and self.archive.identity(session_id) is not None:
            return self.archive.image(image_id)
        decision = self._decision(session_id)
        if decision is None:
            return None
        url = image_url(decision, image_id)
        if not url:
            return None
        try:
            return self.didit.fetch_media(url)
        except DiditError as exc:
            logger.warning("didit media failed",
                           extra={"_session": session_id, "_image": image_id,
                                  "_error": str(exc)})
            return None
