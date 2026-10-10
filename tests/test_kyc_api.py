"""Доступ к данным верификации и журнал обращений.

Проверяется в первую очередь не то, что раздел работает, а то, что он закрыт:
это единственное место системы, где сотрудник видит паспорт живого человека.
"""
import hashlib
import hmac

from app.services.kyc import Match
from tests.conftest import (
    SUPERUSER, SUPERUSER_PASSWORD, enroll_totp, login, login_with_code,
)

STEAM64 = "76561198364917154"
APPLICANT = "6a96ca73414cdc065efd313f"


class FakeLinks:
    def __init__(self, stats: dict | None = None):
        self._stats = stats or {"total": 2, "players": 1, "verified": 1}

    def stats(self) -> dict:
        return self._stats


class FakeKyc:
    """Подставная сверка: тесты не ходят ни в Sumsub, ни в MIXER."""

    def __init__(self, match: Match | None = None, stats: dict | None = None):
        self._match = match or Match(nickname="angel grove", steam_id64=STEAM64,
                                     applicant_id=APPLICANT, review_answer="GREEN",
                                     review_status="completed", source="questionnaire")
        self.links = FakeLinks(stats)
        self.sumsub = self

    def match(self, nickname: str) -> Match:
        return self._match

    def identity(self, applicant_id: str):
        if applicant_id != APPLICANT:
            return None
        return {
            "applicant_id": APPLICANT, "inspection_id": "insp-1",
            "first_name": "SERGEI", "last_name": "PLOTNIKOV", "dob": "1991-03-02",
            "middle_name": "СЕРГЕЕВИЧ",
            "country": "RUS", "email": "player@example.com",
            "review_answer": "GREEN", "review_status": "completed",
            "level_name": "id-and-liveness",
            "documents": [{"type": "PASSPORT", "number": "1234", "country": "RUS",
                           "issued": None, "valid_until": None}],
        }

    def tournaments(self, contour=None):
        return [
            {"id": 30, "name": "Mixer Cup", "status": "ACTIVE"},
            {"id": 31, "name": "Super Mixer", "status": "REDUCTION"},
            {"id": 32, "name": "Пустой турнир", "status": "REDUCTION"},
        ]

    def players(self, contour=None):
        return [
            {"nickname": "angel grove", "steam_id64": STEAM64, "mmr": 5000,
             "tournament_id": 30, "tournament_name": "Mixer Cup", "contour": "mixer_cup",
             "applicant_id": APPLICANT, "review_answer": "GREEN",
             "review_status": "completed", "source": "questionnaire", "status": "verified"},
            {"nickname": "retsuko", "steam_id64": "76561198288341788", "mmr": 4900,
             "tournament_id": 31, "tournament_name": "Super Mixer", "contour": "super_mixer",
             "applicant_id": None, "review_answer": None, "review_status": None,
             "source": None, "status": "unlinked"},
        ]

    def document_images(self, applicant_id: str):
        return [{"kind": "IDENTITY", "type": "PASSPORT", "image_id": "1792493700"}]

    def document_image(self, inspection_id: str, image_id: str):
        # Содержимое неважно: нанесение отметки в этих тестах подменяется.
        return b"raw-scan-bytes", "image/jpeg"


def make_analyst(client, username="analyst1", password="analyst-pass-123"):
    """Завести аналитика и привязать ему аутентификатор.

    Возвращает готовую к входу тройку: без второго фактора роль до данных не
    допускается, поэтому привязка — часть заведения учётки, а не опция.
    """
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    res = client.post("/api/cms", json={
        "username": username, "password": password,
        "display_name": "Аналитик", "role": "analyst",
    })
    assert res.status_code == 201, res.text
    client.post("/api/auth/logout")

    login(client, username, password)  # до привязки код ещё не спрашивают
    secret = enroll_totp(client)
    client.post("/api/auth/logout")
    return username, password, secret


def test_a_superuser_can_create_an_analyst_account(client):
    username, password, secret = make_analyst(client)
    assert login_with_code(client, username, password, secret).json()["role"] == "analyst"


def test_the_section_is_closed_without_a_session(client):
    assert client.get("/api/kyc/match?nickname=x").status_code == 401


def test_a_support_manager_cannot_reach_verification_data(client):
    """Паспорта не нужны для работы с обращениями — значит и доступа нет."""
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    client.post("/api/cms", json={"username": "cm1", "password": "cm-pass-1234",
                                  "display_name": "КМ", "role": "cm"})
    client.post("/api/auth/logout")
    login(client, "cm1", "cm-pass-1234")

    assert client.get("/api/kyc/match?nickname=x").status_code == 403
    assert client.get(f"/api/kyc/applicant/{APPLICANT}").status_code == 403


def test_without_keys_the_section_says_it_is_not_configured(client):
    """Раздел выключен без ключей — и говорит об этом, а не падает."""
    username, password, secret = make_analyst(client)
    login_with_code(client, username, password, secret)
    res = client.get("/api/kyc/match?nickname=x")
    assert res.status_code == 503
    assert "не настроена" in res.json()["detail"].lower()


def test_the_status_separates_an_unconfigured_section_from_an_empty_index(client):
    """Две разные беды, и лечатся они по-разному: одна — ключами в конфигурации,
    другая — наполнением индекса. Аналитику нельзя показывать их одинаково."""
    username, password, secret = make_analyst(client)
    login_with_code(client, username, password, secret)

    assert client.get("/api/kyc/status").json() == {
        "configured": False, "total": 0, "players": 0, "verified": 0,
    }

    client.app.state.kyc = FakeKyc(stats={"total": 0, "players": 0, "verified": 0})
    body = client.get("/api/kyc/status").json()
    assert body["configured"] is True and body["players"] == 0


def test_the_status_is_closed_to_outsiders(client):
    assert client.get("/api/kyc/status").status_code == 401


def test_a_match_is_returned_and_written_to_the_audit(client):
    username, password, secret = make_analyst(client)
    client.app.state.kyc = FakeKyc()
    login_with_code(client, username, password, secret)

    body = client.get("/api/kyc/match?nickname=angel grove").json()
    assert body["found"] and body["verified"]
    assert body["applicant_id"] == APPLICANT
    # Персональных данных в ответе поиска быть не должно.
    assert "first_name" not in body and "dob" not in body

    mine = client.get("/api/kyc/my-audit").json()["lookups"]
    assert [row["action"] for row in mine] == ["match"]
    assert mine[0]["nickname"] == "angel grove"


def test_a_fruitless_search_is_recorded_too(client):
    """Попытка найти человека — тоже обращение к его данным."""
    username, password, secret = make_analyst(client)
    client.app.state.kyc = FakeKyc(Match(nickname="никого", reason="unknown_nickname"))
    login_with_code(client, username, password, secret)

    body = client.get("/api/kyc/match?nickname=никого").json()
    assert body["found"] is False
    assert body["explanation"], "аналитику надо сказать, почему не нашли"

    mine = client.get("/api/kyc/my-audit").json()["lookups"]
    assert mine[0]["result"] == "unknown_nickname"


def test_opening_the_document_card_is_recorded_separately(client):
    """Поиск и просмотр паспорта — два разных события в журнале."""
    username, password, secret = make_analyst(client)
    client.app.state.kyc = FakeKyc()
    login_with_code(client, username, password, secret)

    client.get("/api/kyc/match?nickname=angel grove")
    card = client.get(f"/api/kyc/applicant/{APPLICANT}").json()
    assert card["last_name"] == "PLOTNIKOV"
    assert card["images"][0]["image_id"] == "1792493700"

    actions = [row["action"] for row in client.get("/api/kyc/my-audit").json()["lookups"]]
    assert sorted(actions) == ["identity", "match"]


def test_the_superuser_sees_everyone_in_the_audit(client):
    username, password, secret = make_analyst(client)
    client.app.state.kyc = FakeKyc()
    login_with_code(client, username, password, secret)
    client.get("/api/kyc/match?nickname=angel grove")
    client.post("/api/auth/logout")

    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    rows = client.get("/api/kyc/audit").json()["lookups"]
    assert any(row["nickname"] == "angel grove" for row in rows)


def test_the_analyst_cannot_read_the_whole_audit(client):
    """Свой журнал — можно, чужой — нет: иначе роль сама себя и проверяет."""
    username, password, secret = make_analyst(client)
    login_with_code(client, username, password, secret)
    assert client.get("/api/kyc/audit").status_code == 403
    assert client.get("/api/kyc/my-audit").status_code == 200




def test_a_document_is_never_shown_without_the_viewer_mark(client, monkeypatch):
    """Отметка смотрящего — единственное, что делает утёкший скриншот
    неанонимным. Не смогли нанести — не показываем, а не показываем молча."""
    from app.api import kyc as kyc_api
    from app.services.watermark import WatermarkUnavailable

    def broken(*_a, **_k):
        raise WatermarkUnavailable("нет шрифтов")

    monkeypatch.setattr(kyc_api, "stamp", broken)

    username, password, secret = make_analyst(client)
    client.app.state.kyc = FakeKyc()
    login_with_code(client, username, password, secret)

    res = client.get(f"/api/kyc/applicant/{APPLICANT}/image/1792493700")
    assert res.status_code == 503
    assert "отметку" in res.json()["detail"].lower()

    # Неудачная попытка тоже обращение — она обязана остаться в журнале.
    rows = [r for r in client.get("/api/kyc/my-audit").json()["lookups"] if r["action"] == "document"]
    assert rows and rows[0]["result"] == "error"


def test_a_marked_document_is_served_and_recorded(client, monkeypatch):
    from app.api import kyc as kyc_api

    seen = {}

    def fake_stamp(content, lines):
        seen["lines"] = lines
        return b"marked-png"

    monkeypatch.setattr(kyc_api, "stamp", fake_stamp)

    username, password, secret = make_analyst(client)
    client.app.state.kyc = FakeKyc()
    login_with_code(client, username, password, secret)

    res = client.get(f"/api/kyc/applicant/{APPLICANT}/image/1792493700")
    assert res.status_code == 200
    assert res.content == b"marked-png"
    assert res.headers["content-type"].startswith("image/png")
    # Документ не должен осесть ни в кэше браузера, ни в промежуточном прокси.
    assert "no-store" in res.headers["cache-control"]

    # В отметке — кто смотрел, когда и что именно.
    assert any("analyst1" in line for line in seen["lines"])
    assert any(APPLICANT == line for line in seen["lines"])

    rows = [r for r in client.get("/api/kyc/my-audit").json()["lookups"] if r["action"] == "document"]
    assert rows and rows[0]["result"] == "ok" and rows[0]["image_id"] == "1792493700"


def test_the_player_list_is_returned_with_counts_and_logged_once(client):
    """Открытие списка — тоже обращение к данным, но одно, а не по строке
    на каждого из сотен игроков."""
    username, password, secret = make_analyst(client)
    client.app.state.kyc = FakeKyc()
    login_with_code(client, username, password, secret)

    body = client.get("/api/kyc/players").json()
    assert body["total"] == 2
    # Турнир без единого участника обязан остаться в разбивке: «ноль игроков» —
    # это ответ, а не повод спрятать турнир.
    by_name = {t["name"]: t["total"] for t in body["tournaments"]}
    assert by_name == {"Mixer Cup": 1, "Super Mixer": 1, "Пустой турнир": 0}
    assert body["counts"]["verified"] == 1 and body["counts"]["unlinked"] == 1
    # Персональных данных в списке быть не должно.
    assert all("first_name" not in row and "dob" not in row for row in body["players"])

    roster = [r for r in client.get("/api/kyc/my-audit").json()["lookups"] if r["action"] == "roster"]
    assert len(roster) == 1 and roster[0]["result"] == "ok"


def test_the_player_list_is_closed_to_support_and_strangers(client):
    assert client.get("/api/kyc/players").status_code == 401

    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    client.post("/api/cms", json={"username": "cm9", "password": "cm-pass-1234",
                                  "display_name": "КМ", "role": "cm"})
    client.post("/api/auth/logout")
    login(client, "cm9", "cm-pass-1234")
    assert client.get("/api/kyc/players").status_code == 403


def test_a_broken_platform_is_reported_and_recorded(client):
    """Список без платформы построить нельзя — и это надо сказать, а не отдать
    пустую таблицу, которая выглядит как «игроков нет»."""
    from app.services.mixer import MixerError

    class Broken(FakeKyc):
        def players(self, contour=None):
            raise MixerError("rate limit")

    username, password, secret = make_analyst(client)
    client.app.state.kyc = Broken()
    login_with_code(client, username, password, secret)

    res = client.get("/api/kyc/players")
    assert res.status_code == 502
    assert "платформа" in res.json()["detail"].lower()

    roster = [r for r in client.get("/api/kyc/my-audit").json()["lookups"] if r["action"] == "roster"]
    assert roster and roster[0]["result"] == "error"


def test_the_short_export_carries_only_the_asked_for_columns(client):
    """ФИО, серия-номер, документ — и ничего сверх того."""
    username, password, secret = make_analyst(client)
    client.app.state.kyc = FakeKyc()
    login_with_code(client, username, password, secret)

    res = client.get("/api/kyc/export.csv")
    assert res.status_code == 200
    assert "text/csv" in res.headers["content-type"]
    assert "no-store" in res.headers["cache-control"]
    assert res.text.startswith("﻿"), "без BOM Excel открывает кириллицу мусором"

    lines = [line for line in res.text.strip().splitlines() if line]
    assert lines[0].lstrip("﻿").split(";") == ["ФИО", "Серия номер", "Документ"]
    assert len(lines) == 2, "шапка и один проверенный игрок"

    cells = lines[1].split(";")
    assert cells == ["PLOTNIKOV SERGEI СЕРГЕЕВИЧ", "1234", "ru passport"],         "три колонки: лишнее в этот файл не просили"


def test_only_verified_people_land_in_the_export(client):
    """Выгрузка означает «эти люди подтверждены». У отклонённого документ в
    заявке тоже есть, но ему в таком файле не место."""
    class Mixed(FakeKyc):
        def players(self, contour=None):
            rows = super().players(contour)
            rejected = dict(rows[0])
            rejected.update(nickname="отклонённый", applicant_id="rejected-1",
                            status="rejected", tournament_id=31)
            pending = dict(rows[0])
            pending.update(nickname="в проверке", applicant_id="pending-1",
                           status="pending", tournament_id=32)
            return rows + [rejected, pending]

        def identity(self, applicant_id):
            # Данные есть у всех троих — отсечь должен статус, а не их отсутствие.
            return {**super().identity(APPLICANT), "applicant_id": applicant_id}

    username, password, secret = make_analyst(client)
    client.app.state.kyc = Mixed()
    login_with_code(client, username, password, secret)

    lines = [l for l in client.get("/api/kyc/export.csv").text.strip().splitlines() if l]
    assert len(lines) == 2, f"ожидался один проверенный, а не {len(lines) - 1}"

    # И экранный фильтр по отказам не должен вытаскивать непроверенных.
    filtered = client.get("/api/kyc/export.csv?status=rejected").text
    assert len([l for l in filtered.strip().splitlines() if l]) == 1, "только шапка"


def test_the_full_export_shows_everyone_but_bares_no_unverified_passport(client):
    """Полная выгрузка показывает всех, кто сейчас в таблице, — но паспорт
    только у подтверждённых.

    У отклонённого и у незавершённой проверки документ в Sumsub тоже лежит.
    Строка о них в файле быть должна, документ в ней — нет: иначе выгрузка
    выносит наружу паспорт человека, которому отказали.
    """
    class Mixed(FakeKyc):
        def players(self, contour=None):
            rows = super().players(contour)
            rejected = dict(rows[0])
            rejected.update(nickname="отклонённый", applicant_id="rejected-1",
                            status="rejected", tournament_id=31)
            unlinked = dict(rows[0])
            unlinked.update(nickname="без связки", applicant_id=None,
                            status="unlinked", tournament_id=32)
            return rows + [rejected, unlinked]

        def identity(self, applicant_id):
            return {**super().identity(APPLICANT), "applicant_id": applicant_id}

    username, password, secret = make_analyst(client)
    client.app.state.kyc = Mixed()
    login_with_code(client, username, password, secret)

    lines = [l for l in client.get("/api/kyc/export.csv?full=true").text.strip().splitlines() if l]
    header = lines[0].lstrip("﻿").split(";")
    rows = {line.split(";")[header.index("Ник")]: line.split(";") for line in lines[1:]}
    assert set(rows) == {"angel grove", "retsuko", "отклонённый", "без связки"},         "полная выгрузка показывает всех, кто есть в таблице"

    name, number = header.index("ФИО"), header.index("Серия номер")
    assert rows["angel grove"][name] == "PLOTNIKOV SERGEI СЕРГЕЕВИЧ"
    assert rows["angel grove"][number] == "1234"
    for nickname in ("отклонённый", "без связки", "retsuko"):
        assert rows[nickname][name] == "", f"паспорт «{nickname}» не должен попасть в файл"
        assert rows[nickname][number] == ""
    # Статус при этом виден — понятно, почему колонки пустые.
    assert rows["отклонённый"][header.index("Статус")] == "Отказ"


def test_one_person_in_two_contours_is_a_single_row(client):
    """Играющий в двух турнирах — один человек с одним паспортом. Две строки
    выглядели бы как два разных человека с одинаковым документом."""
    class Twice(FakeKyc):
        def players(self, contour=None):
            rows = super().players(contour)
            second = dict(rows[0])
            second.update(contour="super_mixer", tournament_id=31,
                          tournament_name="WINLINE Super Mixer #1")
            return rows + [second]

    username, password, secret = make_analyst(client)
    client.app.state.kyc = Twice()
    login_with_code(client, username, password, secret)

    lines = [l for l in client.get("/api/kyc/export.csv?full=true").text.strip().splitlines() if l]
    header = lines[0].lstrip("﻿").split(";")
    nick = header.index("Ник")
    mine = [l.split(";") for l in lines[1:] if l.split(";")[nick] == "angel grove"]
    assert len(mine) == 1, "игравший в двух турнирах обязан остаться одной строкой"
    cells = mine[0]
    contours, tours = header.index("Контур"), header.index("Турниры")
    # Оба контура и оба турнира перечислены в своих ячейках.
    assert "PARI Mixer Cup" in cells[contours] and "Winline Super Mixer" in cells[contours]
    assert "Mixer Cup" in cells[tours] and "WINLINE Super Mixer #1" in cells[tours]


def test_the_export_is_recorded_with_its_scope(client):
    """Выгрузка паспортов — самое чувствительное действие в системе. В журнале
    остаётся, сколько строк ушло и по какой выборке."""
    username, password, secret = make_analyst(client)
    client.app.state.kyc = FakeKyc()
    login_with_code(client, username, password, secret)

    client.get("/api/kyc/export.csv?q=angel")
    rows = [r for r in client.get("/api/kyc/my-audit").json()["lookups"]
            if r["action"] == "export"]
    assert len(rows) == 1
    assert "строк 1" in rows[0]["details"] and "документы" in rows[0]["details"]
    assert "angel" in rows[0]["details"]


def test_the_export_is_closed_to_support_and_strangers(client):
    assert client.get("/api/kyc/export.csv").status_code == 401

    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    client.post("/api/cms", json={"username": "cm7", "password": "cm-pass-1234",
                                  "display_name": "КМ", "role": "cm"})
    client.post("/api/auth/logout")
    login(client, "cm7", "cm-pass-1234")
    assert client.get("/api/kyc/export.csv").status_code == 403


def test_the_export_reports_how_many_people_it_could_not_read(client):
    """Часть проверок на платформе не отдаёт решения вовсе, и такие люди в файл
    не попадают. Файл открывают как список подтверждённых, поэтому недостача
    обязана быть названа: кнопка читает эти заголовки и говорит о ней вслух.
    """
    class Unreadable(FakeKyc):
        def identity(self, applicant_id: str):
            return None         # платформа промолчала

    username, password, secret = make_analyst(client)
    client.app.state.kyc = Unreadable()
    login_with_code(client, username, password, secret)

    res = client.get("/api/kyc/export.csv")
    assert res.status_code == 200
    assert res.headers["X-Export-Failed"] == "1"
    assert res.headers["X-Export-Rows"] == "0"
    # Непрочитанного в краткую выгрузку не пишем: строка без документа в ней
    # бессмысленна — но молча терять её нельзя, для того и заголовок.
    assert [l for l in res.text.strip().splitlines() if l][1:] == []


def test_a_successful_export_reports_no_losses(client):
    username, password, secret = make_analyst(client)
    client.app.state.kyc = FakeKyc()
    login_with_code(client, username, password, secret)

    res = client.get("/api/kyc/export.csv")
    assert res.headers["X-Export-Failed"] == "0"
    assert res.headers["X-Export-Rows"] == "1"


def test_a_known_check_that_did_not_load_is_not_called_missing(client):
    """Проверка есть в нашем журнале, но платформа не отдала данные — это сбой
    связи, а не «заявка не найдена». Карточка проверенного игрока говорила
    именно так, и искать было нечего: ответ застревал у провайдера."""
    class Known:
        def get(self, session_id):
            return {"session_id": session_id, "status": "Approved"}

    class Silent(FakeKyc):
        sessions = Known()

        def identity(self, applicant_id: str):
            return None

    username, password, secret = make_analyst(client)
    client.app.state.kyc = Silent()
    login_with_code(client, username, password, secret)

    res = client.get("/api/kyc/applicant/69960058-b439-4569-ba8f-df5b97a00bd0")
    assert res.status_code == 502
    assert "не отдал" in res.json()["detail"]
    assert "не найдена" not in res.json()["detail"]


def test_an_unknown_check_is_still_reported_missing(client):
    class Unknown:
        def get(self, session_id):
            return None

    class Nothing(FakeKyc):
        sessions = Unknown()

    username, password, secret = make_analyst(client)
    client.app.state.kyc = Nothing()
    login_with_code(client, username, password, secret)

    res = client.get("/api/kyc/applicant/no-such-session")
    assert res.status_code == 404
    assert res.json()["detail"] == "Заявка не найдена"
