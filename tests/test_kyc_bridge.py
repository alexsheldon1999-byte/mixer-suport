"""Мост «ник в MIXER → проверка в Didit»: поиск игрока и выбор нужной проверки."""
import json

import httpx
import pytest

from app.services.mixer import MixerClient, MixerError, nickname_key
from app.storage.db import Database
from app.storage.didit_sessions import DiditSessionRepository
from app.storage.kyc_links import KycLinkRepository

STEAM64 = "76561198364917154"
OTHER64 = "76561198288341788"

TOURNAMENTS = [
    {"id": 30, "name": "Mixer Cup", "status": "ACTIVE"},
    {"id": 31, "name": "Super Mixer", "status": "REDUCTION"},
]
ROSTERS = {
    30: [{"nickname": "angel grove", "steam_id": STEAM64, "mmr": 5000}],
    31: [{"nickname": "RetSuko", "steam_id": OTHER64, "mmr": 4900}],
}


def mixer(handler=None, contour: str = "mixer_cup") -> MixerClient:
    def default(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer test-key"
        path = request.url.path
        if path.endswith("/tournaments"):
            return httpx.Response(200, json=TOURNAMENTS)
        for tournament_id, players in ROSTERS.items():
            if path.endswith(f"/tournaments/{tournament_id}/participants"):
                return httpx.Response(200, json=players)
        return httpx.Response(404, text="nope")

    return MixerClient(
        "https://api.mixer-cup.gg", "test-key", contour,
        transport=httpx.MockTransport(handler or default),
    )


@pytest.fixture()
def links(tmp_path) -> KycLinkRepository:
    db = Database(tmp_path / "app.db")
    db.initialize()
    return KycLinkRepository(db)


@pytest.fixture()
def sessions(tmp_path) -> DiditSessionRepository:
    """След проверок Didit — то, на чём теперь стоит панель."""
    db = Database(tmp_path / "didit.db")
    db.initialize()
    return DiditSessionRepository(db)


def test_a_nickname_is_matched_regardless_of_case_and_spacing():
    """Ники — свободный текст с пробелами и кириллицей; аналитик наберёт как придётся."""
    assert nickname_key("  Angel   Grove ") == nickname_key("angel grove")
    assert nickname_key("СТРЕЛЯЮ Сиги") == nickname_key("стреляю сиги")


def test_invisible_characters_do_not_break_a_nickname():
    """Значок из шрифта игры (U+E024) и пробел нулевой ширины на экране не
    видны и не набираются — ник «普通人的靈魂不會提» с ними судья не находил."""
    assert nickname_key("普通人的靈魂不會提") == nickname_key("普通人的靈魂不會提")
    assert nickname_key("angel​grove") == nickname_key("angelgrove")
    # Табуляция — не невидимка, а пробел: склеивать слова нельзя.
    assert nickname_key("angel	grove") == nickname_key("angel grove")


def test_a_player_is_found_across_all_tournaments():
    client = mixer()
    assert client.steam_id_for("angel grove") == STEAM64
    assert client.steam_id_for("  RETSUKO  ") == OTHER64


def test_an_unknown_nickname_gives_nothing():
    """Список турниров не отдаёт NEW и COMPLETE, поэтому «не найден» — обычный
    исход, а не сбой. Молчаливой подстановки похожего быть не должно."""
    assert mixer().steam_id_for("кого-то нет") is None


def test_one_broken_tournament_does_not_break_the_search():
    def flaky(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/tournaments"):
            return httpx.Response(200, json=TOURNAMENTS)
        if path.endswith("/tournaments/30/participants"):
            return httpx.Response(500, text="boom")
        return httpx.Response(200, json=ROSTERS[31])

    client = mixer(flaky)
    assert client.steam_id_for("retsuko") == OTHER64


def test_a_rate_limit_is_reported_not_swallowed():
    client = mixer(lambda request: httpx.Response(429, text=""))
    with pytest.raises(MixerError, match="rate limit"):
        client.tournaments()


def test_the_roster_is_cached_between_searches():
    calls: list[str] = []

    def counting(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path.endswith("/tournaments"):
            return httpx.Response(200, json=TOURNAMENTS)
        return httpx.Response(200, json=json.loads(json.dumps(ROSTERS[30])))

    client = mixer(counting)
    client.steam_id_for("angel grove")
    before = len(calls)
    client.steam_id_for("angel grove")
    assert len(calls) == before, "второй поиск не должен ходить в сеть"


def test_a_verified_attempt_wins_over_a_rejected_one(links):
    """Игрок часто подаётся дважды: отказ, потом успех. Показать надо тот,
    по которому есть документ."""
    links.upsert("rejected-1", STEAM64, source="questionnaire",
                 review_answer="RED", created_at_utc="2026-09-01 14:31:06")
    links.upsert("approved-1", STEAM64, source="questionnaire",
                 review_answer="GREEN", created_at_utc="2026-09-01 12:52:03")

    assert links.best_for_steam(STEAM64)["applicant_id"] == "approved-1"


def test_among_equal_attempts_the_freshest_wins(links):
    links.upsert("old", STEAM64, source="questionnaire",
                 review_answer=None, created_at_utc="2026-08-01 10:00:00")
    links.upsert("new", STEAM64, source="questionnaire",
                 review_answer=None, created_at_utc="2026-09-01 10:00:00")

    assert links.best_for_steam(STEAM64)["applicant_id"] == "new"


def test_a_pending_attempt_beats_a_rejection(links):
    """Незавершённая проверка полезнее отказа: по ней ещё будет документ."""
    links.upsert("red", STEAM64, source="questionnaire", review_answer="RED",
                 created_at_utc="2026-09-02 10:00:00")
    links.upsert("pending", STEAM64, source="questionnaire", review_answer=None,
                 review_status="pending", created_at_utc="2026-09-01 10:00:00")

    assert links.best_for_steam(STEAM64)["applicant_id"] == "pending"


def test_rechecking_an_applicant_updates_its_status(links):
    """Вебхук доносит «был pending — стал GREEN», а не плодит вторую строку."""
    links.upsert("a-1", STEAM64, source="questionnaire", review_status="pending")
    links.upsert("a-1", STEAM64, source="questionnaire",
                 review_answer="GREEN", review_status="completed")

    assert links.count() == 1
    assert links.best_for_steam(STEAM64)["review_answer"] == "GREEN"


def test_an_unlinked_player_yields_nothing(links):
    assert links.best_for_steam(STEAM64) is None
    assert links.by_steam(STEAM64) == []


def test_the_player_list_joins_statuses_and_puts_the_unchecked_first(sessions):
    """Список — это состав турниров, склеенный с индексом связок.

    Порядок не косметика: сверху то, что требует внимания (отказ, идущая
    проверка, несопоставленные), а прошедшие верификацию ищутся точечно.
    """
    from app.services.kyc import KycService

    sessions.upsert("a-green", vendor_data=STEAM64, status="Approved", source="webhook")
    service = KycService({"mixer_cup": mixer()}, None, sessions)

    rows = service.players()
    by_nick = {row["nickname"]: row for row in rows}
    assert set(by_nick) == {"angel grove", "RetSuko"}

    # У кого связка есть — статус из неё; у кого нет — «не сопоставлен»,
    # и это не то же самое, что «не прошёл проверку».
    assert by_nick["angel grove"]["status"] == "verified"
    assert by_nick["angel grove"]["applicant_id"] == "a-green"
    assert by_nick["RetSuko"]["status"] == "unlinked"
    assert by_nick["RetSuko"]["applicant_id"] is None

    assert rows[0]["status"] == "unlinked", "непроверенные должны быть сверху"


def test_the_player_list_carries_no_personal_data(sessions):
    """В списке — только идентификаторы и статус. Паспорт открывается отдельным
    обращением, которое пишется в журнал своей строкой."""
    from app.services.kyc import KycService

    sessions.upsert("a-1", vendor_data=STEAM64, status="Approved", source="webhook")
    row = KycService({"mixer_cup": mixer()}, None, sessions).players()[0]

    forbidden = {"first_name", "last_name", "dob", "email", "documents", "number"}
    assert forbidden.isdisjoint(row), f"персональные поля в списке: {forbidden & set(row)}"


def test_a_rejected_attempt_shows_as_rejected_not_as_missing(sessions):
    from app.services.kyc import KycService

    sessions.upsert("a-red", vendor_data=STEAM64, status="Declined", source="webhook")
    rows = {r["nickname"]: r for r in KycService({"mixer_cup": mixer()}, None, sessions).players()}
    assert rows["angel grove"]["status"] == "rejected"


def test_an_unfinished_check_shows_as_pending(sessions):
    from app.services.kyc import KycService

    sessions.upsert("a-none", vendor_data=STEAM64, status="In Review", source="webhook")
    rows = {r["nickname"]: r for r in KycService({"mixer_cup": mixer()}, None, sessions).players()}
    assert rows["angel grove"]["status"] == "pending"


def test_a_player_in_two_tournaments_shows_up_in_each(sessions):
    """Разбивка идёт по участиям, а не по людям: тот же человек, играющий в
    двух турнирах, обязан быть виден в обоих. Схлопывание по нику осталось
    только у поиска, где ищут человека."""
    from app.services.kyc import KycService

    both = {
        30: [{"nickname": "angel grove", "steam_id": STEAM64, "mmr": 5000}],
        31: [{"nickname": "angel grove", "steam_id": STEAM64, "mmr": 5000}],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/tournaments"):
            return httpx.Response(200, json=TOURNAMENTS)
        for tid, players in both.items():
            if request.url.path.endswith(f"/tournaments/{tid}/participants"):
                return httpx.Response(200, json=players)
        return httpx.Response(404, text="nope")

    client = mixer(handler)
    rows = KycService({"mixer_cup": client}, None, sessions).players()
    assert len(rows) == 2
    assert sorted(r["tournament_name"] for r in rows) == ["Mixer Cup", "Super Mixer"]

    # А поиск по нику по-прежнему находит человека один раз.
    assert client.steam_id_for("angel grove") == STEAM64


def test_an_empty_tournament_is_still_listed(sessions):
    """Турнир на стадии редукциона состава ещё не набрал — но существует."""
    from app.services.kyc import KycService

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/tournaments"):
            return httpx.Response(200, json=TOURNAMENTS)
        if request.url.path.endswith("/tournaments/30/participants"):
            return httpx.Response(200, json=ROSTERS[30])
        return httpx.Response(200, json=[])

    service = KycService({"mixer_cup": mixer(handler)}, None, sessions)
    assert len(service.players()) == 1
    assert [t["name"] for t in service.tournaments()] == ["Mixer Cup", "Super Mixer"]


def one_tournament(tid: int):
    """Клиент, отдающий один турнир — как отдельный хост контура."""
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/tournaments"):
            return httpx.Response(200, json=[t for t in TOURNAMENTS if t["id"] == tid])
        if request.url.path.endswith(f"/tournaments/{tid}/participants"):
            return httpx.Response(200, json=ROSTERS[tid])
        return httpx.Response(200, json=[])
    return handler


def test_the_player_list_can_be_cut_by_contour(sessions):
    """Контур задаётся хостом, а не названием турнира: свой клиент на контур.

    Разбор имён выброшен намеренно — по нему WINLINE Super Mixer уезжал бы в
    Mixer Cup, потому что живёт на хосте со словом «mixer-cup».
    """
    from app.services.kyc import KycService

    service = KycService({
        "mixer_cup": mixer(one_tournament(30), contour="mixer_cup"),
        "super_mixer": mixer(one_tournament(31), contour="super_mixer"),
    }, None, sessions)

    assert {row["contour"] for row in service.players()} == {"mixer_cup", "super_mixer"}
    assert [r["nickname"] for r in service.players("mixer_cup")] == ["angel grove"]
    assert [r["nickname"] for r in service.players("super_mixer")] == ["RetSuko"]
    assert [t["name"] for t in service.tournaments("super_mixer")] == ["Super Mixer"]
    # Неизвестный контур — пусто, а не всё подряд.
    assert service.players("нет-такого") == []


def test_steam_ids_are_normalised_at_the_client(sessions):
    """Формат steam_id у контуров разный: Pari Mixer отдаёт SteamID64, WINLINE —
    вперемешку с accountID. Дальше по системе обязан ехать один формат, иначе
    игрок с accountID не найдётся по своей проверке никогда."""
    from app.services.kyc import KycService

    account_id = "153962250"                    # как отдаёт WINLINE
    expected = "76561198114227978"              # он же в SteamID64

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/tournaments"):
            return httpx.Response(200, json=[TOURNAMENTS[0]])
        return httpx.Response(200, json=[
            {"nickname": "winline guy", "steam_id": account_id, "mmr": 4000},
            {"nickname": "битый id", "steam_id": "148814881488", "mmr": 3000},
        ])

    sessions.upsert("a-1", vendor_data=expected, status="Approved", source="webhook")
    service = KycService({"super_mixer": mixer(handler, contour="super_mixer")}, None, sessions)
    rows = {r["nickname"]: r for r in service.players()}

    assert rows["winline guy"]["steam_id64"] == expected
    assert rows["winline guy"]["status"] == "verified", "связка обязана найтись после нормализации"
    assert rows["winline guy"]["steam_id_raw"] == account_id
    assert rows["winline guy"]["steam_id_valid"] is True

    # Нераспознанный идентификатор помечается, а не выдаётся за нормальный.
    assert rows["битый id"]["steam_id_valid"] is False
    assert rows["битый id"]["status"] == "invalid_steam"


def test_a_broken_steam_id_is_told_apart_from_a_missing_link(sessions):
    """«Связку не нашли» и «искать нечем» — разные беды с разным продолжением.

    По первой ждут заявку из Sumsub, по второй идут править данные на площадке.
    Пока оба случая лежали в одной корзине, отличить их на экране было нельзя.
    """
    from app.services.kyc import KycService, filter_players

    def handler(request):
        if request.url.path.endswith("/tournaments"):
            return httpx.Response(200, json=[TOURNAMENTS[0]])
        return httpx.Response(200, json=[
            {"nickname": "ждёт заявку", "steam_id": STEAM64, "mmr": 5000},
            {"nickname": "опечатался", "steam_id": "kkk", "mmr": 4000},
        ])

    rows = KycService({"super_mixer": mixer(handler, contour="super_mixer")},
                      None, sessions).players()
    by_nick = {r["nickname"]: r for r in rows}
    assert by_nick["ждёт заявку"]["status"] == "unlinked"
    assert by_nick["опечатался"]["status"] == "invalid_steam"

    # Тем же фильтром, что и остальные статусы: чип в таблице ничего не знает
    # про Steam ID, он просто просит строки одного статуса.
    only_broken = filter_players(rows, status="invalid_steam")
    assert [r["nickname"] for r in only_broken] == ["опечатался"]
    assert [r["nickname"] for r in filter_players(rows, status="unlinked")] == ["ждёт заявку"]

    # Исходное значение сохраняется — без него непонятно, что именно исправлять.
    assert by_nick["опечатался"]["steam_id_raw"] == "kkk"


# --- Поиск для судьи: одна строка на входе, ответ «проверен или нет» ---------

def judge_service(sessions, archive=None):
    from app.services.kyc import KycService

    return KycService({"mixer_cup": mixer()}, None, sessions, archive=archive)


def test_a_judge_finds_a_player_by_nickname_wallet_or_steam_id(sessions):
    """Три зацепки равноправны: судья берёт их из разных мест — ник из сетки,
    кошелёк из заявки на выплату, Steam ID из профиля."""
    sessions.upsert("s-1", vendor_data=STEAM64, status="Approved",
                    wallet="kappa1.pcash", source="webhook")
    service = judge_service(sessions)

    for needle in ("angel grove", "  ANGEL   GROVE ", STEAM64, "kappa1.pcash",
                   f"https://steamcommunity.com/profiles/{STEAM64}"):
        row = service.check_many([needle])[0]
        assert row["verified"] is True, needle
        assert row["steam_id64"] == STEAM64, needle
        assert row["query"] == needle.strip()


def test_the_judge_answer_carries_no_personal_data(sessions):
    """Тот же запрет, что и для списка игроков, но строже: судье не положен
    даже турнир и MMR."""
    sessions.upsert("s-1", vendor_data=STEAM64, status="Approved",
                    wallet="kappa1.pcash", source="webhook")
    row = judge_service(sessions).check_many(["angel grove"])[0]

    assert set(row) == {"query", "found", "nickname", "steam_id64", "wallet",
                        "verified", "status"}, row


def test_a_judge_sees_an_unverified_player_as_not_verified(sessions):
    """Игрок в составе есть, проверки нет — это «нет», а не «не найден»."""
    row = judge_service(sessions).check_many(["angel grove"])[0]
    assert row["found"] is True
    assert row["verified"] is False
    assert row["status"] == "unlinked"


def test_a_rejected_player_is_not_verified_for_a_judge(sessions):
    sessions.upsert("s-1", vendor_data=STEAM64, status="Declined", source="webhook")
    row = judge_service(sessions).check_many(["angel grove"])[0]
    assert row["verified"] is False and row["status"] == "rejected"


def test_an_unknown_query_is_answered_plainly(sessions):
    row = judge_service(sessions).check_many(["никого такого"])[0]
    assert row == {"query": "никого такого", "found": False, "nickname": None,
                   "steam_id64": None, "wallet": None, "verified": False,
                   "status": "unlinked"}


def test_a_judge_counts_the_old_platform_as_verified(sessions):
    """Архив прежней платформы — тоже пройденная проверка.

    Для судьи это «да»: человек верифицирован, пусть и в Sumsub. Отличие видно
    в `status`, чтобы свежесть не терялась, но в ответе на вопрос — «проверен».
    """
    class Archive:
        def statuses(self):
            return {STEAM64: {"review_answer": "GREEN", "wallet": "old.pcash"}}

        def search(self, needle, limit=50):
            return []

    row = judge_service(sessions, archive=Archive()).check_many(["angel grove"])[0]
    assert row["verified"] is True
    assert row["status"] == "archive"
    assert row["wallet"] == "old.pcash"


def test_a_judge_checks_a_whole_roster_in_one_pass(sessions):
    """Список, а не одно значение: иначе сверка состава — это десятки обходов."""
    sessions.upsert("s-1", vendor_data=STEAM64, status="Approved", source="webhook")
    rows = judge_service(sessions).check_many(["angel grove", "RetSuko", "нет такого"])

    assert [r["verified"] for r in rows] == [True, False, False]
    assert [r["query"] for r in rows] == ["angel grove", "RetSuko", "нет такого"]


def test_blank_queries_are_dropped(sessions):
    assert judge_service(sessions).check_many(["", "   ", None]) == []


def test_the_judge_roster_drops_everything_but_identifiers(sessions):
    """Список для судьи — урезанный [players], и урезание проверяется здесь.

    Иначе новое поле в `players()` (а его туда добавляли уже трижды) уехало бы
    судье само собой: сервис отдаёт, маршрут отдаёт дальше, и никто не заметил.
    """
    sessions.upsert("s-1", vendor_data=STEAM64, status="Approved",
                    wallet="kappa1.pcash", source="webhook")
    rows = judge_service(sessions).roster_view()

    assert rows, "состав пуст — проверять нечего"
    for row in rows:
        assert set(row) == {"nickname", "steam_id64", "wallet", "tournament_id",
                            "tournament_name", "contour", "verified", "status"}, row
    by_nick = {r["nickname"]: r for r in rows}
    assert by_nick["angel grove"]["verified"] is True
    assert by_nick["RetSuko"]["verified"] is False


def test_the_judge_roster_counts_the_archive_as_verified(sessions):
    """Как и в поиске: для судьи архивная проверка — «да»."""
    class Archive:
        def statuses(self):
            return {STEAM64: {"review_answer": "GREEN", "wallet": "old.pcash",
                              "applicant_id": "a-1", "review_status": "completed"}}

        def search(self, needle, limit=50):
            return []

    rows = {r["nickname"]: r for r in judge_service(sessions, archive=Archive()).roster_view()}
    assert rows["angel grove"]["verified"] is True
    assert rows["angel grove"]["status"] == "archive"
