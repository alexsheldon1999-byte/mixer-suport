"""Архив прежней платформы как временная опора и список «не в турнире».

Обе вещи существуют из-за одного факта: перенести проверки Sumsub в Didit
нельзя, платформа чужие результаты не принимает. Пока люди не прошли заново,
их статус берётся из выгрузки — но берётся **отдельным** статусом, чтобы
снимок не выдавали за живую проверку.
"""
from __future__ import annotations

import json
import sqlite3

import httpx
import pytest

from app.services.kyc import KycService
from app.services.kyc_archive import SumsubArchive
from app.services.mixer import MixerClient
from app.storage.db import Database
from app.storage.didit_sessions import DiditSessionRepository

IN_ROSTER = "76561198364917154"
OUTSIDE = "76561198288341788"

TOURNAMENTS = [{"id": 30, "name": "Mixer Cup", "status": "ACTIVE"}]
ROSTER = [{"nickname": "angel grove", "steam_id": IN_ROSTER, "mmr": 5000}]


def mixer() -> MixerClient:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/tournaments"):
            return httpx.Response(200, json=TOURNAMENTS)
        if request.url.path.endswith("/tournaments/30/participants"):
            return httpx.Response(200, json=ROSTER)
        return httpx.Response(404, text="nope")

    return MixerClient("https://api.mixer-cup.gg", "test-key", "mixer_cup",
                       transport=httpx.MockTransport(handler))


@pytest.fixture()
def sessions(tmp_path) -> DiditSessionRepository:
    db = Database(tmp_path / "panel.db")
    db.initialize()
    return DiditSessionRepository(db)


@pytest.fixture()
def archive(tmp_path) -> SumsubArchive:
    """Мини-архив той же формы, что строит scripts/build_sumsub_db.py."""
    path = tmp_path / "sumsub.db"
    conn = sqlite3.connect(path)
    conn.executescript("""
        CREATE TABLE applicants (
            applicant_id TEXT PRIMARY KEY, steam_id64 TEXT, review_answer TEXT,
            applicant_status TEXT, created_at TEXT, first_name TEXT, last_name TEXT,
            middle_name TEXT, dob TEXT, country TEXT, email TEXT, mrz_line1 TEXT,
            id_doc_type TEXT, id_doc_number TEXT, id_doc_country TEXT,
            id_doc_issued TEXT, id_doc_valid_until TEXT,
            -- Ответ платформы целиком: кошелёк отдельной колонкой не
            -- выгружался, и достаётся он отсюда.
            api_json TEXT);
        CREATE TABLE documents (
            id INTEGER PRIMARY KEY, applicant_id TEXT, section TEXT,
            file_name TEXT, content BLOB, content_type TEXT);
    """)
    # Анкета Sumsub в том виде, в каком её сохраняла выгрузка.
    def payload(wallet: str, steam: str) -> str:
        return json.dumps({"applicant": {"questionnaires": [{"sections": {"s": {"items": {
            "wallet": {"value": wallet}, "steam": {"value": steam},
        }}}}]}}, ensure_ascii=False)

    conn.execute(
        "INSERT INTO applicants (applicant_id, steam_id64, review_answer, applicant_status,"
        " created_at, first_name, last_name, dob, country, id_doc_type, id_doc_number, api_json)"
        " VALUES ('a-old', ?, 'GREEN', 'Approved', '2026-09-01', 'ИВАН', 'ПЕТРОВ',"
        " '2000-01-01', 'RUS', 'PASSPORT', '1234567890', ?)",
        (IN_ROSTER, payload("oldguy.pcash", IN_ROSTER)))
    conn.execute(
        "INSERT INTO applicants (applicant_id, steam_id64, review_answer, applicant_status,"
        " created_at, api_json) VALUES ('a-out', ?, 'GREEN', 'Approved', '2026-09-02', ?)",
        (OUTSIDE, payload("gone.pcash", OUTSIDE)))
    conn.execute("INSERT INTO documents (id, applicant_id, section, file_name, content,"
                 " content_type) VALUES (1, 'a-old', 'IDENTITY', 'front.jpg', ?, 'image/jpeg')",
                 (b"\xff\xd8jpeg",))
    conn.commit()
    conn.close()
    return SumsubArchive(path)


def test_an_archived_check_is_not_passed_off_as_a_live_one(sessions, archive):
    """Статус из выгрузки — `archive`, а не `verified`.

    Смешивать их нельзя: одно означает «проверен сейчас», другое «был проверен
    на прежней платформе». Аналитик должен видеть разницу, иначе он посчитает
    данные свежими.
    """
    svc = KycService({"mixer_cup": mixer()}, None, sessions, archive)
    row = {r["steam_id64"]: r for r in svc.players()}[IN_ROSTER]

    assert row["status"] == "archive"
    assert row["source"] == "archive"
    assert row["applicant_id"] == "a-old"


# --- Какую проверку показывать, когда есть обе -------------------------------
#
# Прежде живая всегда перебивала архив. Ручная сверка 276 участников показала,
# что это неверно: одобренных в Sumsub панель записывала в «отказ» или «в
# проверке» из-за неудачной или брошенной попытки в Didit. Каждый тест ниже —
# случай из той сверки.

def status_with(sessions, archive, live_status: str, archive_answer: str | None = "GREEN"):
    if archive_answer != "GREEN":
        conn = sqlite3.connect(archive.path)
        conn.execute("UPDATE applicants SET review_answer = ? WHERE applicant_id = 'a-old'",
                     (archive_answer,))
        conn.commit()
        conn.close()
    sessions.upsert("live-1", vendor_data=IN_ROSTER, status=live_status, source="webhook")
    svc = KycService({"mixer_cup": mixer()}, None, sessions, archive)
    return {r["steam_id64"]: r for r in svc.players()}[IN_ROSTER]


def test_approval_anywhere_beats_a_live_decline(sessions, archive):
    """Forgiven, «боб доты»: одобрены в Sumsub, в Didit отказ — верифицированы."""
    row = status_with(sessions, archive, "Declined")
    assert row["status"] == "archive"
    assert row["applicant_id"] == "a-old", "показываем ту проверку, где есть документ"


def test_an_abandoned_live_attempt_does_not_hide_an_approval(sessions, archive):
    """ПОДПИВАСНИK: одобрен в Sumsub, в Didit начал и бросил — верифицирован."""
    assert status_with(sessions, archive, "In Progress")["status"] == "archive"


def test_a_live_approval_wins(sessions, archive):
    """Свежая проверка — самая точная, если она пройдена."""
    row = status_with(sessions, archive, "Approved")
    assert row["status"] == "verified"
    assert row["applicant_id"] == "live-1"


def test_an_abandoned_live_attempt_does_not_hide_a_rejection(sessions, archive):
    """ErIDDun: отказ в Sumsub, в Didit начал и бросил — по-прежнему отказ.
    Брошенная попытка — не решение и перебивать решение не может."""
    assert status_with(sessions, archive, "In Progress", "RED")["status"] == "rejected"


def test_a_real_review_after_a_rejection_shows_as_pending(sessions, archive):
    """хладнокровие: отказ в Sumsub, в Didit заявка подана и ждёт ручной
    проверки. Это новое решение в работе, а не брошенная попытка, — «в проверке»."""
    assert status_with(sessions, archive, "In Review", "RED")["status"] == "pending"


def test_without_an_archive_nothing_changes(sessions):
    """Архив необязателен: без него панель работает как прежде."""
    svc = KycService({"mixer_cup": mixer()}, None, sessions, None)
    assert {r["status"] for r in svc.players()} == {"unlinked"}


def test_verified_people_outside_tournaments_are_listed(sessions, archive):
    """Отдельный список для тех, кого нет ни в одном составе.

    API турниров отдаёт только идущие, завершённые скрывает. Без этого списка
    проверенный человек пропадает из поля зрения совсем.
    """
    sessions.upsert("live-out", vendor_data="76561198000000009", status="Approved",
                    source="webhook")

    rows = KycService({"mixer_cup": mixer()}, None, sessions, archive).outside_tournaments()
    by_steam = {r["steam_id64"]: r for r in rows}

    assert IN_ROSTER not in by_steam, "кто в составе — тот не «вне турнира»"
    assert by_steam["76561198000000009"]["archived"] is False
    assert by_steam[OUTSIDE]["archived"] is True, "архивные тоже видны, но помечены"


def test_the_outside_list_carries_no_personal_data(sessions, archive):
    rows = KycService({"mixer_cup": mixer()}, None, sessions, archive).outside_tournaments()

    forbidden = {"first_name", "last_name", "dob", "email", "documents", "number"}
    for row in rows:
        assert forbidden.isdisjoint(row), f"персональные поля: {forbidden & set(row)}"


def test_an_archived_card_opens_with_its_scans(sessions, archive):
    """Карточка архивного человека должна открываться: иначе опора бесполезна."""
    svc = KycService({"mixer_cup": mixer()}, None, sessions, archive)

    identity = svc.identity("a-old")
    assert identity is not None
    assert identity["archived"] is True
    assert identity["documents"][0]["number"] == "1234567890"

    got = svc.document_image("a-old", "1")
    assert got is not None
    assert got[0].startswith(b"\xff\xd8")


def test_a_missing_archive_file_is_survivable(sessions, tmp_path):
    """Файла нет — панель обязана работать, а не падать."""
    svc = KycService({"mixer_cup": mixer()}, None, sessions,
                     SumsubArchive(tmp_path / "нет-такого.db"))

    assert {r["status"] for r in svc.players()} == {"unlinked"}
    assert svc.outside_tournaments() == []


def test_the_outside_endpoint_answers(client):
    """Кнопка «Не в турнире» обязана отвечать, а не 422.

    `tournament_filter` — обычная функция, и через `Depends` FastAPI принимал
    её аргументы за query-параметры. Тестами сервиса это не ловилось: они
    зовут метод напрямую, минуя маршрут.
    """
    from tests.conftest import SUPERUSER, SUPERUSER_PASSWORD, login

    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    res = client.get("/api/kyc/outside")
    assert res.status_code in (200, 503), res.text
    if res.status_code == 200:
        assert "players" in res.json()


def test_search_finds_a_player_by_wallet(sessions, archive):
    """Поиск по кошельку — то, ради чего он и заводился.

    Кошелёк диктуют по телефону, поэтому ищем подстроку: по «honeyb» должен
    находиться «honeyb.pcash».
    """
    sessions.upsert("w-1", vendor_data=IN_ROSTER, status="Approved",
                    wallet="honeyb.pcash", source="webhook")

    svc = KycService({"mixer_cup": mixer()}, None, sessions, archive)
    rows = svc.find("honeyb")

    assert len(rows) == 1
    assert rows[0]["wallet"] == "honeyb.pcash"
    assert rows[0]["nickname"] == "angel grove", "ник подставляется, если человек в составе"
    assert rows[0]["in_tournament"] is True


def test_search_finds_people_outside_tournaments(sessions, archive):
    """Главное требование: находить и тех, кого в составах нет.

    Завершённые турниры платформа не отдаёт, и человек из прошлого сезона иначе
    не находится вовсе.
    """
    sessions.upsert("w-2", vendor_data="76561198000000123", status="Approved",
                    wallet="ghost.pcash", source="webhook")

    rows = KycService({"mixer_cup": mixer()}, None, sessions, archive).find("ghost")

    assert len(rows) == 1
    assert rows[0]["in_tournament"] is False
    assert rows[0]["nickname"] is None


def test_search_also_matches_a_steam_id(sessions, archive):
    """По Steam ID находятся обе проверки человека — живая и архивная.

    Живая идёт первой: у неё настоящий статус, у архивной снимок на дату
    переезда, и аналитику важно видеть именно текущее положение.
    """
    sessions.upsert("w-3", vendor_data=IN_ROSTER, status="Approved",
                    wallet="x.pcash", source="webhook")

    rows = KycService({"mixer_cup": mixer()}, None, sessions, archive).find(IN_ROSTER)

    assert rows[0]["applicant_id"] == "w-3"
    assert rows[0]["archived"] is False
    assert {r["applicant_id"] for r in rows} == {"w-3", "a-old"}


def test_a_too_short_query_finds_nothing(sessions, archive):
    """Две буквы совпадут с половиной кошельков и ничего не объяснят."""
    sessions.upsert("w-4", vendor_data=IN_ROSTER, status="Approved",
                    wallet="honeyb.pcash", source="webhook")

    assert KycService({"mixer_cup": mixer()}, None, sessions, archive).find("ho") == []


def test_a_live_match_ranks_above_an_archived_one(sessions, archive):
    """Живая проверка выше архивной: у одного снимок, у другого настоящий статус."""
    sessions.upsert("live-w", vendor_data="76561198000000777", status="Approved",
                    wallet="dup.pcash", source="webhook")

    rows = KycService({"mixer_cup": mixer()}, None, sessions, archive).find("pcash")

    if len(rows) > 1:
        assert rows[0]["archived"] is False


def test_a_broad_query_does_not_crowd_out_the_archive(sessions, archive):
    """Широкий запрос не должен вытеснять архив.

    Живых проверок больше, и при общем лимите они занимали его целиком —
    выглядело это как «архив не ищется», хотя он искал исправно.
    """
    for i in range(30):
        sessions.upsert(f"live-{i}", vendor_data=f"7656119900000{i:04d}",
                        status="Approved", wallet=f"user{i}.pcash", source="webhook")

    rows = KycService({"mixer_cup": mixer()}, None, sessions, archive).find("pcash", limit=10)

    assert rows, "должно хоть что-то найтись"
    assert any(r["archived"] for r in rows), "архив обязан попасть в выдачу"
    assert any(not r["archived"] for r in rows), "и живые тоже"


def test_an_archived_players_wallet_is_searchable_in_the_table(sessions, archive):
    """Кошелёк архивного игрока обязан быть в строке таблицы.

    Иначе поиск по нему не находит человека нигде: в таблице кошелька нет, а
    блок «вне турниров» его отбрасывает — он же в составе. Ровно так и вышло с
    `kappa1.pcash`: проверка в архиве есть, кошелёк есть, а панель молчала.
    """
    svc = KycService({"mixer_cup": mixer()}, None, sessions, archive)
    row = {r["steam_id64"]: r for r in svc.players()}[IN_ROSTER]

    assert row["status"] == "archive"
    assert row["wallet"] == "oldguy.pcash", "кошелёк должен приехать из архива"


def test_a_live_wallet_wins_over_the_archived_one(sessions, archive):
    """Кошелёк могли сменить: живая анкета свежее архивной."""
    sessions.upsert("live-w", vendor_data=IN_ROSTER, status="Approved",
                    wallet="new.pcash", source="webhook")

    svc = KycService({"mixer_cup": mixer()}, None, sessions, archive)
    row = {r["steam_id64"]: r for r in svc.players()}[IN_ROSTER]

    assert row["wallet"] == "new.pcash"


def test_an_archived_identity_never_touches_the_network(sessions, archive):
    """Архивную карточку читаем из файла, а не через отказ платформы.

    Наоборот выходило так: на каждую архивную запись уходил бесполезный запрос
    в Didit за 404 — по 0.2 с. На выгрузке из 145 архивных людей это полминуты
    ожидания, и кнопка выглядела мёртвой.
    """
    class Counting:
        asked = 0

        def decision(self, session_id):
            Counting.asked += 1
            return None

        def workflow_label(self, workflow_id):
            return None

    svc = KycService({"mixer_cup": mixer()}, Counting(), sessions, archive)

    assert svc.identity("a-old") is not None
    assert svc.document_images("a-old"), "снимки тоже из архива"
    assert svc.document_image("a-old", "1") is not None
    assert Counting.asked == 0, "за архивной записью в платформу ходить незачем"


def test_a_live_identity_still_goes_to_the_platform(sessions, archive):
    """Обратная сторона: живую проверку архив не подменяет."""
    class Answering:
        asked = 0

        def decision(self, session_id):
            Answering.asked += 1
            return {"session_id": session_id, "status": "Approved",
                    "id_verifications": [{"first_name": "IVAN", "document_type": "Passport"}]}

        def workflow_label(self, workflow_id):
            return "Вериф миксер"

    svc = KycService({"mixer_cup": mixer()}, Answering(), sessions, archive)
    got = svc.identity("live-session-id")

    assert Answering.asked == 1
    assert got["first_name"] == "IVAN"


# --- Steam ID из анкеты, когда колонка пуста ---------------------------------
#
# Колонку `steam_id64` сборщик архива заполнял из старой таблицы связок, а не из
# самой заявки. У 118 записей из 399 она осталась пустой, хотя Steam ID лежал в
# анкете — и панель показывала 69 проверенных людей как «нет связки».

def add_applicant(path, applicant_id: str, answers: dict, answer: str = "GREEN"):
    """Запись без колонки Steam ID — как у трети настоящего архива."""
    conn = sqlite3.connect(path)
    conn.execute(
        "INSERT INTO applicants (applicant_id, steam_id64, review_answer, applicant_status,"
        " created_at, api_json) VALUES (?, NULL, ?, 'Approved', '2026-09-10', ?)",
        (applicant_id, answer, json.dumps({"applicant": {"questionnaires": [{"sections": {
            "personalInformation": {"items": {k: {"value": v} for k, v in answers.items()}},
        }}]}}, ensure_ascii=False)))
    conn.commit()
    conn.close()


@pytest.mark.parametrize("written", [
    "76561198985533598",
    "76561198985533598/",                                   # хвост из адресной строки
    "https://steamcommunity.com/profiles/76561198985533598/",
    "https://steamid.io/lookup/76561198985533598",          # сторонний справочник
])
def test_an_empty_column_is_filled_from_the_questionnaire(tmp_path, archive, written):
    add_applicant(archive.path, "a-q", {"name": "paimqq.pcash", "title": written})
    assert archive.statuses()["76561198985533598"]["applicant_id"] == "a-q"


def test_the_steam_id_is_found_when_fields_are_swapped(archive):
    """Игроки путают поля: профиль Steam в «имени», кошелёк в «заголовке»."""
    add_applicant(archive.path, "a-swap", {"name": "76561198985533598", "title": "x.pcash"})
    assert "76561198985533598" in archive.statuses()


def test_two_steam_ids_in_one_questionnaire_link_nobody(archive):
    """Угадывать между двумя профилями нельзя: ошибка привязала бы паспорт
    одного человека к игроку, который проверку не проходил."""
    add_applicant(archive.path, "a-two", {"name": "76561198985533598",
                                          "title": "76561198131662856"})
    statuses = archive.statuses()
    assert "76561198985533598" not in statuses
    assert "76561198131662856" not in statuses


def test_a_vanity_link_is_still_not_guessed(archive):
    """Ссылку /id/<имя> без запроса к Steam в номер не превратить — и цифры в
    имени не делают её номером: /id/4134431521 — это имя, а не accountID."""
    add_applicant(archive.path, "a-van", {"title": "https://steamcommunity.com/id/4134431521"})
    assert all(v["applicant_id"] != "a-van" for v in archive.statuses().values())


def test_a_questionnaire_steam_id_links_the_player_in_the_roster(sessions, archive):
    """Сквозная проверка: игрок турнира, чей Steam ID лежит только в анкете,
    больше не «нет связки», а проверен."""
    conn = sqlite3.connect(archive.path)
    conn.execute("DELETE FROM applicants WHERE applicant_id = 'a-old'")
    conn.commit()
    conn.close()
    add_applicant(archive.path, "a-roster", {"title": f"{IN_ROSTER}/"})

    row = KycService({"mixer_cup": mixer()}, None, sessions, archive=archive).players()[0]
    assert row["nickname"] == "angel grove"
    assert row["status"] == "archive"


def test_search_by_wallet_returns_the_questionnaire_steam_id(archive):
    """Поиск судьи по кошельку берёт Steam ID отсюда — пустой он не находил
    игрока в составе, даже найдя его проверку."""
    add_applicant(archive.path, "a-w", {"name": "paimqq.pcash",
                                        "title": "https://steamid.io/lookup/76561198985533598"})
    assert archive.search("paimqq.pcash")[0]["steam_id64"] == "76561198985533598"


# --- Селфи для судьи ----------------------------------------------------------

def add_selfie(path, applicant_id: str, content: bytes = b"\x89PNGselfie"):
    conn = sqlite3.connect(path)
    conn.execute("INSERT INTO documents (applicant_id, section, file_name, content, content_type)"
                 " VALUES (?, 'SELFIE', 'selfie.png', ?, 'image/png')", (applicant_id, content))
    conn.commit()
    conn.close()


def test_a_judge_gets_the_selfie_and_not_the_document(sessions, archive):
    """У человека два снимка — паспорт и селфи. Судье уходит только селфи."""
    add_selfie(archive.path, "a-old")
    got = KycService({"mixer_cup": mixer()}, None, sessions, archive).selfie(IN_ROSTER)
    assert got is not None
    assert got[0] == b"\x89PNGselfie", "отдан не тот снимок — возможно, скан паспорта"


def test_a_rejected_player_has_no_selfie_for_the_judge(sessions, archive):
    """Селфи отклонённой заявки ничего не подтверждает — это может быть кто
    угодно, и показывать его как «вот этот человек» нельзя."""
    add_selfie(archive.path, "a-old")
    conn = sqlite3.connect(archive.path)
    conn.execute("UPDATE applicants SET review_answer = 'RED' WHERE applicant_id = 'a-old'")
    conn.commit()
    conn.close()
    assert KycService({"mixer_cup": mixer()}, None, sessions, archive).selfie(IN_ROSTER) is None


def test_an_unknown_player_has_no_selfie(sessions, archive):
    assert KycService({"mixer_cup": mixer()}, None, sessions, archive).selfie(
        "76561198000000001") is None


def test_a_player_without_a_selfie_gets_nothing_rather_than_the_passport(sessions, archive):
    """Нет селфи — нет ответа. Подставить вместо него скан паспорта нельзя ни
    в каком виде: на нём ФИО и номер документа."""
    assert KycService({"mixer_cup": mixer()}, None, sessions, archive).selfie(IN_ROSTER) is None
