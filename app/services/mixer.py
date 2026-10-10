"""Клиент игровой платформы MIXER.

Нужен ровно для одного: превратить ник, который аналитик ввёл в панели, в
SteamID64 — единственный идентификатор, общий у платформы и у Sumsub.

Ограничение, заложенное самим API: сущности «пользователь» в нём нет. Есть
только составы турниров, и список турниров не отдаёт статусы NEW и COMPLETE.
Значит игрок, не участвующий сейчас ни в одном турнире, по нику не находится
вовсе — это ограничение контракта, а не поиска.
"""
from __future__ import annotations

import logging
import re
import time
import unicodedata
from typing import Any

import httpx

from app.services.steam import to_steam64

logger = logging.getLogger(__name__)

_SPACES = re.compile(r"\s+")


class MixerError(RuntimeError):
    """MIXER ответил не тем: неверный ключ, лимит, кривой id турнира."""


def nickname_key(nickname: str) -> str:
    """Ключ для сравнения ников.

    Ники игроков — произвольный текст с пробелами и юникодом, поэтому сравнивать
    их «как есть» нельзя: разница в регистре или двойном пробеле оставит
    аналитика без результата. casefold, а не lower — из-за кириллицы.

    Невидимые символы выбрасываются: служебные (Cf — например, пробел нулевой
    ширины) и частного назначения (Co — значки из шрифтов игры). На экране их
    нет, набрать их нельзя, а сравнение они ломают: ник «普通人的靈魂不會提»
    на платформе начинается с U+E024, и судья его не находил.
    """
    visible = "".join(ch for ch in (nickname or "")
                      if unicodedata.category(ch) not in ("Cf", "Co"))
    return _SPACES.sub(" ", visible.strip()).casefold()


class MixerClient:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        contour: str,
        timeout: float = 15.0,
        roster_ttl_seconds: int = 300,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._base = base_url.rstrip("/")
        self._key = api_key
        # Контур задаётся адресом, а не разбором названия турнира: у каждого
        # контура свой хост, и это единственный надёжный признак. Имена хостов
        # тут не помогут — WINLINE Super Mixer живёт на хосте со словом
        # «mixer-cup», как и Pari Mixer.
        self.contour = contour
        # transport подменяется в тестах, чтобы набор не ходил в сеть.
        self._client = httpx.Client(timeout=timeout, transport=transport)
        self._ttl = roster_ttl_seconds
        self._participations: list[dict[str, Any]] = []
        self._tournaments: list[dict[str, Any]] = []
        self._loaded_at = 0.0

    @property
    def ready(self) -> bool:
        return bool(self._base and self._key)

    def _get(self, path: str) -> Any:
        res = self._client.get(
            self._base + path, headers={"Authorization": f"Bearer {self._key}"}
        )
        if res.status_code == 429:
            raise MixerError("rate limit")
        if res.status_code != 200:
            raise MixerError(f"{res.status_code} on {path}: {res.text[:200]}")
        return res.json()

    def tournaments(self) -> list[dict[str, Any]]:
        return self._get("/v1/mixer/tournaments")

    def participants(self, tournament_id: int | str) -> list[dict[str, Any]]:
        return self._get(f"/v1/mixer/tournaments/{tournament_id}/participants")

    def participations(self, *, force: bool = False) -> list[dict[str, Any]]:
        """Плоский список «игрок в турнире» — по строке на каждое участие.

        Именно участие, а не игрок: один и тот же человек может играть в
        нескольких турнирах, и в разбивке по турнирам он обязан быть виден в
        каждом. Схлопывать по нику здесь нельзя — это делает `roster` для поиска.

        ponytail: составы держатся в памяти процесса на roster_ttl_seconds.
        Потолок — размер турнирной сетки: сейчас это пара запросов и сотни
        игроков, и полный обход дешевле любого хранилища. Если турниров станет
        десятки, обход надо унести в фоновую задачу с записью в SQLite.
        """
        if not force and self._participations and (time.monotonic() - self._loaded_at) < self._ttl:
            return self._participations

        rows: list[dict[str, Any]] = []
        # Список турниров запоминается вместе с составами: он нужен разбивке,
        # а отдельный запрос за ним на каждое открытие вкладки — лишний расход
        # лимита у платформы.
        self._tournaments = self.tournaments()
        for tournament in self._tournaments:
            tournament_id = tournament.get("id")
            try:
                players = self.participants(tournament_id)
            except MixerError as exc:
                # Один недоступный турнир не должен ронять список по остальным.
                logger.warning("mixer participants failed",
                               extra={"_tournament": tournament_id, "_error": str(exc)})
                continue
            for player in players:
                if not nickname_key(player.get("nickname", "")):
                    continue
                # Формат steam_id у контуров разный: Pari Mixer отдаёт
                # SteamID64, WINLINE — вперемешку SteamID64 и accountID.
                # Дальше по системе должен ехать один формат, иначе игрок с
                # accountID не найдётся в индексе связок никогда.
                raw = str(player.get("steam_id") or "")
                rows.append({
                    **player,
                    "steam_id": to_steam64(raw) or raw,
                    "steam_id_raw": raw,
                    # Не распознан ни одним правилом — это битый идентификатор
                    # на стороне платформы, и молчать об этом нельзя.
                    "steam_id_valid": to_steam64(raw) is not None,
                    "tournament_id": tournament_id,
                    "tournament_name": tournament.get("name"),
                    "tournament_status": tournament.get("status"),
                    "contour": self.contour,
                })

        self._participations, self._loaded_at = rows, time.monotonic()
        return rows

    def known_tournaments(self) -> list[dict[str, Any]]:
        """Турниры из того же кэша, что и составы.

        Нужны разбивке: турнир без единого участника в составах не встречается,
        но показать его надо — «ноль игроков» это тоже ответ.
        """
        self.participations()
        return [{**t, "contour": self.contour} for t in self._tournaments]

    def roster(self, *, force: bool = False) -> dict[str, dict[str, Any]]:
        """Ник → игрок, для поиска по нику.

        Участия схлопываются: ищут человека, а не его конкретное участие.
        Побеждает первый турнир из списка — он идёт от свежих к старым.
        """
        roster: dict[str, dict[str, Any]] = {}
        for row in self.participations(force=force):
            roster.setdefault(nickname_key(row["nickname"]), row)
        return roster

    def find(self, nickname: str) -> dict[str, Any] | None:
        """Игрок по нику. None — среди доступных составов такого нет."""
        return self.roster().get(nickname_key(nickname))

    def steam_id_for(self, nickname: str) -> str | None:
        player = self.find(nickname)
        steam_id = player.get("steam_id") if player else None
        return str(steam_id) if steam_id else None

    def close(self) -> None:
        self._client.close()
