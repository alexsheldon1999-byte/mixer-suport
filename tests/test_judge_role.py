"""Роль судьи: ответ «проверен или нет» и ничего больше.

Роль заводилась ради узкого доступа, поэтому проверяется в первую очередь не
то, что она работает, а то, чего она не может: ни паспорта, ни выгрузок, ни
списка игроков. Главное утверждение файла —
[test_the_answer_carries_no_personal_data]: оно ловит случайно добавленное поле,
то есть ровно тот способ, которым такая роль перестаёт быть узкой.
"""
from app.api.kyc import CHECK_FIELDS, ROSTER_FIELDS
from tests.conftest import SUPERUSER, SUPERUSER_PASSWORD, login

STEAM64 = "76561198364917154"


class FakeKyc:
    """Подставная сверка: ответ судьи собирает сервис, здесь важен сам ответ."""

    def __init__(self, rows: list[dict] | None = None):
        self.calls: list[list[str]] = []
        self._rows = rows

    def check_many(self, queries, contour=None) -> list[dict]:
        self.calls.append(list(queries))
        if self._rows is not None:
            return self._rows
        return [{
            "query": q, "found": True, "nickname": "angel grove",
            "steam_id64": STEAM64, "wallet": "kappa1.pcash",
            "verified": True, "status": "verified",
        } for q in queries]


    def roster_view(self, contour=None) -> list[dict]:
        return [{
            "nickname": "angel grove", "steam_id64": STEAM64,
            "wallet": "kappa1.pcash", "tournament_id": 30,
            "tournament_name": "Mixer Cup", "contour": "mixer_cup",
            "verified": True, "status": "verified",
        }, {
            "nickname": "retsuko", "steam_id64": "76561198288341788",
            "wallet": None, "tournament_id": 31,
            "tournament_name": "Super Mixer", "contour": "super_mixer",
            "verified": False, "status": "unlinked",
        }]


def make_judge(client, username="judge1", password="judge-pass-123"):
    """Завести судью. Второй фактор ему не требуется — см. TOTP_REQUIRED_ROLES."""
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    res = client.post("/api/cms", json={
        "username": username, "password": password,
        "display_name": "Судья", "role": "judge",
    })
    assert res.status_code == 201, res.text
    client.post("/api/auth/logout")
    return username, password


def login_judge(client, rows=None):
    username, password = make_judge(client)
    assert login(client, username, password).json()["role"] == "judge"
    client.app.state.kyc = FakeKyc(rows)
    return client.app.state.kyc


def test_a_superuser_can_create_a_judge_account(client):
    username, password = make_judge(client)
    assert login(client, username, password).json()["role"] == "judge"


def test_a_judge_enters_without_a_second_factor(client):
    """В отличие от аналитика: судья не видит паспортов, и требование привязать
    аутентификатор кончилось бы общей учёткой на всех судей турнира."""
    login_judge(client)
    assert client.post("/api/kyc/check", json={"queries": [STEAM64]}).status_code == 200


def test_the_check_is_closed_without_a_session(client):
    assert client.post("/api/kyc/check", json={"queries": ["x"]}).status_code == 401


def test_the_answer_carries_no_personal_data(client):
    """Ответ судье — только идентификаторы и признак проверки.

    Сверяется весь набор ключей, а не отсутствие известных паспортных полей:
    список запрещённого пришлось бы пополнять руками при каждом новом поле в
    карточке, и однажды его забудут.
    """
    login_judge(client)
    res = client.post("/api/kyc/check", json={"queries": [STEAM64]})
    assert res.status_code == 200, res.text
    rows = res.json()["results"]
    assert rows and all(set(row) <= CHECK_FIELDS for row in rows), rows
    # Явная страховка от переименования CHECK_FIELDS во что-то широкое.
    body = res.text.lower()
    for leak in ("first_name", "last_name", "dob", "passport", "document",
                 "email", "middle_name", "session_id", "applicant"):
        assert leak not in body, leak


def test_a_judge_cannot_reach_anything_else_in_the_section(client):
    """Узкий доступ — это запреты, а не только разрешение. Проверяются все
    входы в раздел, включая выгрузки: каждый из них отдаёт паспортные данные."""
    login_judge(client)
    forbidden = [
        ("get", "/api/kyc/players"),
        ("get", "/api/kyc/match?nickname=x"),
        ("get", "/api/kyc/find?q=kappa1"),
        ("get", "/api/kyc/outside"),
        ("get", "/api/kyc/status"),
        ("get", "/api/kyc/export.csv"),
        ("get", "/api/kyc/export-outside.csv"),
        ("get", f"/api/kyc/applicant/{STEAM64}"),
        ("get", f"/api/kyc/applicant/{STEAM64}/image/1"),
        ("get", "/api/kyc/audit"),
    ]
    for method, path in forbidden:
        res = getattr(client, method)(path)
        assert res.status_code == 403, f"{path} отдал {res.status_code}"


def test_a_judge_cannot_reach_other_sections(client):
    """Роль живёт только в разделе проверки: ни обращений, ни промокодов,
    ни учёток."""
    login_judge(client)
    assert client.get("/api/tickets").status_code == 403
    assert client.get("/api/cms").status_code == 403
    assert client.get("/api/invites").status_code == 403


def test_a_judge_cannot_open_ticket_attachments(client):
    """Вложения защищены одним лишь фактом входа, и это единственное место, где
    заведение новой роли расширило бы доступ само собой. Игрок присылает в
    обращение скриншоты, а бывает и фотографию документа."""
    login_judge(client)
    assert client.get("/api/media/whatever").status_code == 403


def test_a_support_manager_cannot_use_the_check(client):
    """Доступ не расширился вниз: КМ по-прежнему вне раздела."""
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    client.post("/api/cms", json={"username": "cm9", "password": "cm-pass-1234",
                                  "display_name": "КМ", "role": "cm"})
    client.post("/api/auth/logout")
    login(client, "cm9", "cm-pass-1234")
    assert client.post("/api/kyc/check", json={"queries": ["x"]}).status_code == 403


def test_a_list_is_checked_in_one_request(client):
    """Смысл роли: судья сверяет состав целиком, а не игрока за игроком."""
    kyc = login_judge(client)
    res = client.post("/api/kyc/check", json={"queries": [STEAM64, "kappa1.pcash",
                                                          "angel grove"]})
    assert len(res.json()["results"]) == 3
    assert len(kyc.calls) == 1  # один обход составов на весь список


def test_a_pasted_list_is_accepted_as_one_string(client):
    """Судья вставляет столбец из таблицы, а не собирает JSON-массив."""
    login_judge(client)
    res = client.post("/api/kyc/check",
                      json={"queries": f"{STEAM64}\n\n kappa1.pcash \nangel grove"})
    assert [row["query"] for row in res.json()["results"]] == [
        STEAM64, "kappa1.pcash", "angel grove"]


def test_duplicates_are_asked_about_once(client):
    """Один игрок попадает в список дважды — из двух составов."""
    kyc = login_judge(client)
    res = client.post("/api/kyc/check", json={"queries": [STEAM64, STEAM64, " "]})
    assert kyc.calls == [[STEAM64]]
    assert len(res.json()["results"]) == 1


def test_an_oversized_list_is_refused_with_a_countable_reason(client):
    login_judge(client)
    res = client.post("/api/kyc/check",
                      json={"queries": [str(i) for i in range(201)]})
    assert res.status_code == 422
    assert "201" in res.json()["detail"]


def test_a_malformed_request_does_not_crash(client):
    login_judge(client)
    assert client.post("/api/kyc/check", json={}).status_code == 422
    assert client.post("/api/kyc/check", json={"queries": 5}).status_code == 422
    assert client.post("/api/kyc/check", json={"queries": []}).json() == {"results": []}


def test_an_unverified_player_is_reported_plainly(client):
    """Судье нужен и отрицательный ответ: «не найден» — это тоже ответ."""
    login_judge(client, rows=[{
        "query": "нет такого", "found": False, "nickname": None,
        "steam_id64": None, "wallet": None, "verified": False, "status": "unlinked",
    }])
    row = client.post("/api/kyc/check", json={"queries": ["нет такого"]}).json()["results"][0]
    assert row["found"] is False and row["verified"] is False


def test_the_check_is_written_to_the_audit_log(client):
    """Узкий доступ — всё равно доступ: по журналу видно, кто что сверял."""
    login_judge(client)
    client.post("/api/kyc/check", json={"queries": [STEAM64, "kappa1.pcash"]})

    client.post("/api/auth/logout")
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    entries = client.get("/api/kyc/audit").json()["lookups"]
    mine = [e for e in entries if e["action"] == "match"]
    assert len(mine) == 1, entries
    # В журнале видно объём сверки, а не сами запросы: список судьи — это состав
    # турнира, и складывать его в журнал целиком нет нужды.
    assert "2" in (mine[0]["nickname"] or ""), mine


# --- Вторая вкладка: список игроков ------------------------------------------

def test_a_judge_sees_the_whole_roster_with_statuses(client):
    """Список нужен, чтобы свериться по турниру целиком, а не искать по одному."""
    login_judge(client)
    res = client.get("/api/kyc/roster")
    assert res.status_code == 200, res.text
    rows = res.json()["players"]
    assert [r["nickname"] for r in rows] == ["angel grove", "retsuko"]
    assert [r["verified"] for r in rows] == [True, False]


def test_the_roster_carries_no_personal_data_either(client):
    """Тот же запрет, что и для поиска: список — это те же люди, только все."""
    login_judge(client)
    rows = client.get("/api/kyc/roster").json()["players"]
    assert rows and all(set(row) <= ROSTER_FIELDS for row in rows), rows
    body = client.get("/api/kyc/roster").text.lower()
    for leak in ("first_name", "last_name", "dob", "passport", "email",
                 "applicant", "mmr", "review_answer"):
        assert leak not in body, leak


def test_the_roster_carries_the_tournament_for_filtering(client):
    """Фильтр по турниру судья крутит у себя на экране, поэтому турнир обязан
    приехать вместе со строкой."""
    login_judge(client)
    rows = client.get("/api/kyc/roster").json()["players"]
    assert {r["tournament_name"] for r in rows} == {"Mixer Cup", "Super Mixer"}


def test_the_roster_is_closed_to_everyone_else(client):
    assert client.get("/api/kyc/roster").status_code == 401
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    client.post("/api/cms", json={"username": "cm8", "password": "cm-pass-1234",
                                  "display_name": "КМ", "role": "cm"})
    client.post("/api/auth/logout")
    login(client, "cm8", "cm-pass-1234")
    assert client.get("/api/kyc/roster").status_code == 403


# --- Селфи по кнопке ------------------------------------------------------------

def judge_with_selfie(client, monkeypatch, photo=b"face-bytes"):
    import app.api.kyc as kyc_api

    kyc = login_judge(client)
    kyc.selfie = lambda steam: (photo, "image/jpeg") if photo and steam == STEAM64 else None
    marks = []
    monkeypatch.setattr(kyc_api, "stamp", lambda content, lines: marks.append(lines) or b"stamped")
    return marks


def test_a_judge_loads_a_selfie_with_their_watermark(client, monkeypatch):
    """Каждое фото — с отметкой смотрящего: утёкший скриншот указывает на свою
    сессию. Отдать снимок без неё нельзя."""
    marks = judge_with_selfie(client, monkeypatch)
    res = client.get(f"/api/kyc/selfie/{STEAM64}")
    assert res.status_code == 200
    assert res.content == b"stamped"
    assert res.headers["cache-control"] == "no-store, private"
    assert "@judge1" in marks[0] and STEAM64 in marks[0]


def test_no_selfie_is_a_plain_answer(client, monkeypatch):
    judge_with_selfie(client, monkeypatch, photo=None)
    res = client.get(f"/api/kyc/selfie/{STEAM64}")
    assert res.status_code == 404
    assert "не проверен" in res.json()["detail"]


def test_garbage_instead_of_a_steam_id_is_refused(client, monkeypatch):
    judge_with_selfie(client, monkeypatch)
    assert client.get("/api/kyc/selfie/not-a-steam-id").status_code == 422


def test_each_selfie_view_is_written_to_the_audit_log(client, monkeypatch):
    judge_with_selfie(client, monkeypatch)
    client.get(f"/api/kyc/selfie/{STEAM64}")

    client.post("/api/auth/logout")
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    rows = [e for e in client.get("/api/kyc/audit").json()["lookups"] if e["action"] == "selfie"]
    assert len(rows) == 1 and rows[0]["steam_id64"] == STEAM64


def test_the_selfie_is_closed_to_everyone_else(client):
    assert client.get(f"/api/kyc/selfie/{STEAM64}").status_code == 401
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    client.post("/api/cms", json={"username": "cm7", "password": "cm-pass-1234",
                                  "display_name": "КМ", "role": "cm"})
    client.post("/api/auth/logout")
    login(client, "cm7", "cm-pass-1234")
    assert client.get(f"/api/kyc/selfie/{STEAM64}").status_code == 403
