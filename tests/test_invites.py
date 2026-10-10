"""Инвайты: регистрация в турнире по промокоду менеджера."""
from app.models import InboundMessage
from tests.conftest import SUPERUSER, SUPERUSER_PASSWORD, login, use_recording_adapter

PASSWORD = "manager-password-1"
CM_PASSWORD = "cm-password-1"


def _make_cm(client, username="anna", name="Анна"):
    """Очередь заявок читает поддержка — она их и одобряет."""
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    client.post("/api/cms", json={
        "username": username, "password": CM_PASSWORD, "display_name": name,
    })
    client.post("/api/auth/logout")


def _make_manager(client, username="masha", name="Маша"):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    res = client.post("/api/cms", json={
        "username": username, "password": PASSWORD, "display_name": name, "role": "manager",
    })
    assert res.status_code == 201, res.text
    client.post("/api/auth/logout")
    return res.json()["id"]


def _write_to_bot(client, text, user_id="777"):
    """Сообщение игрока боту Super Mixer — там, где работает регистрация."""
    return client.app.state.service.handle_inbound(InboundMessage(
        platform="telegram", external_user_id=user_id, display_name="Игрок",
        conversation_ref={"chat_id": int(user_id)}, text=text,
        tournament="super_mixer",
    ))


def test_manager_creates_a_code_and_a_player_registers_by_it(client):
    manager_id = _make_manager(client)
    use_recording_adapter(client)

    login(client, "masha", PASSWORD)
    created = client.post("/api/invites", json={"code": "LETO", "note": "ролик на ютубе"})
    assert created.status_code == 201, created.text
    assert created.json()["code"] == "LETO"
    assert created.json()["manager_id"] == manager_id

    # Игрок пишет промокод боту — так же, как раньше писал кодовое слово.
    assert _write_to_bot(client, "LETO") is None, "промокод не должен заводить обращение"

    _make_cm(client)
    login(client, "anna", CM_PASSWORD, shift=False)
    pending = client.get("/api/registrations").json()["requests"]
    assert [r["invite_code"] for r in pending] == ["LETO"]


def test_the_code_is_case_insensitive(client):
    """Человек напишет как ему удобно, и это обязан быть тот же промокод."""
    _make_manager(client)
    use_recording_adapter(client)
    login(client, "masha", PASSWORD)
    client.post("/api/invites", json={"code": "Leto"})

    _write_to_bot(client, "  lEtO ")

    _make_cm(client)
    login(client, "anna", CM_PASSWORD, shift=False)
    assert len(client.get("/api/registrations").json()["requests"]) == 1


def test_a_disabled_code_no_longer_registers(client):
    _make_manager(client)
    use_recording_adapter(client)
    login(client, "masha", PASSWORD)
    invite = client.post("/api/invites", json={"code": "OLDCODE"}).json()
    client.patch(f"/api/invites/{invite['id']}", json={"is_active": False})

    # Выключенный код — обычный текст, значит обращение в поддержку.
    ticket = _write_to_bot(client, "OLDCODE")
    assert ticket is not None, "текст не сработавшего кода должен стать обращением"

    _make_cm(client)
    login(client, "anna", CM_PASSWORD, shift=False)
    assert client.get("/api/registrations").json()["requests"] == []


def test_the_code_burns_after_the_first_player(client):
    """Главное свойство: купон именной. Второй игрок с тем же кодом уже опоздал."""
    _make_manager(client)
    use_recording_adapter(client)
    login(client, "masha", PASSWORD)
    invite = client.post("/api/invites", json={"code": "STREAM"}).json()

    assert _write_to_bot(client, "STREAM", user_id="101") is None, "первый регистрируется"
    second = _write_to_bot(client, "STREAM", user_id="102")
    assert second is not None, "второму код уже не сработает — это обычное сообщение"

    login(client, "masha", PASSWORD)
    row = client.get("/api/invites").json()["invites"][0]
    assert row["redeemed_at_utc"], "код должен погаснуть"
    assert row["used"] == 1

    who = client.get(f"/api/invites/{invite['id']}/registrations").json()["registrations"]
    assert len(who) == 1

    _make_cm(client)
    login(client, "anna", CM_PASSWORD, shift=False)
    assert len(client.get("/api/registrations").json()["requests"]) == 1


def test_a_burnt_code_does_not_register_a_second_time(client):
    """Один и тот же человек не должен уметь оживить купон повторной отправкой."""
    _make_manager(client)
    use_recording_adapter(client)
    login(client, "masha", PASSWORD)
    client.post("/api/invites", json={"code": "ONCE"})

    _write_to_bot(client, "ONCE", user_id="55")
    ticket = _write_to_bot(client, "ONCE", user_id="55")
    assert ticket is not None, "повтор кода — просто сообщение в поддержку"


def test_duplicate_codes_are_refused(client):
    _make_manager(client)
    login(client, "masha", PASSWORD)
    assert client.post("/api/invites", json={"code": "SAME"}).status_code == 201
    duplicate = client.post("/api/invites", json={"code": "same"})
    assert duplicate.status_code == 409, "два одинаковых кода — это два разных приглашения"


def test_the_superuser_sees_the_marketing_codes(client):
    """Маркетинг один, но супервайзер обязан видеть его работу."""
    _make_manager(client)
    login(client, "masha", PASSWORD)
    client.post("/api/invites", json={"code": "MASHA1"})

    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    assert [i["code"] for i in client.get("/api/invites").json()["invites"]] == ["MASHA1"]


def test_a_code_is_generated_when_none_is_given(client):
    _make_manager(client)
    login(client, "masha", PASSWORD)
    code = client.post("/api/invites", json={}).json()["code"]
    assert len(code) == 8 and code.isalnum()


def test_junk_codes_are_refused(client):
    """Пробелы и эмодзи в промокоде — гарантированное «у меня не работает»."""
    _make_manager(client)
    login(client, "masha", PASSWORD)
    for bad in ("ab", "с пробелом", "код🙂"):
        assert client.post("/api/invites", json={"code": bad}).status_code == 400, bad


def test_support_managers_have_no_access_to_invites(client):
    """Промокоды — не работа поддержки."""
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    client.post("/api/cms", json={
        "username": "anna", "password": "cm-password-1", "display_name": "Анна",
    })
    login(client, "anna", "cm-password-1", shift=False)
    assert client.get("/api/invites").status_code == 403
    assert client.post("/api/invites", json={"code": "NOPE"}).status_code == 403


def test_the_old_access_word_still_works(client):
    """Кодовое слово из настроек остаётся запасным входом: снимать его нужно
    осознанно, а не мимоходом вместе с переходом на промокоды."""
    use_recording_adapter(client)
    _write_to_bot(client, client.app.state.service.access_code)

    _make_cm(client)
    login(client, "anna", CM_PASSWORD, shift=False)
    pending = client.get("/api/registrations").json()["requests"]
    assert len(pending) == 1
    assert pending[0]["invite_code"] is None


def test_the_coupon_image_carries_the_code(client):
    """Купон рисуется по запросу, поэтому код на картинке всегда тот, что в базе."""
    _make_manager(client)
    login(client, "masha", PASSWORD)
    invite = client.post("/api/invites", json={"code": "COUPON1"}).json()

    res = client.get(f"/api/invites/{invite['id']}/coupon.png")
    assert res.status_code == 200
    assert res.headers["content-type"] == "image/png"
    assert res.content.startswith(bytes.fromhex("89504e47")), "должен вернуться настоящий PNG"
    assert len(res.content) > 10_000, "пустая картинка — значит фон не подгрузился"


def test_the_coupon_is_not_public(client):
    """Картинка содержит рабочий код — отдавать её кому попало нельзя."""
    _make_manager(client)
    login(client, "masha", PASSWORD)
    invite = client.post("/api/invites", json={"code": "SECRET1"}).json()
    client.post("/api/auth/logout")

    assert client.get(f"/api/invites/{invite['id']}/coupon.png").status_code == 401


def test_only_one_marketing_account_exists(client):
    """Маркетинг в команде один: вторая учётка означала бы, что промокоды
    разошлись по разным людям и «чей игрок» перестало быть однозначным."""
    _make_manager(client)

    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    second = client.post("/api/cms", json={
        "username": "petya", "password": PASSWORD, "display_name": "Петя", "role": "manager",
    })
    assert second.status_code == 409

    # Поддержку это не ограничивает — её много.
    assert client.post("/api/cms", json={
        "username": "cm77", "password": PASSWORD, "display_name": "Ещё один",
    }).status_code == 201


def test_marketing_cannot_read_player_conversations(client):
    """Переписка с игроками к работе маркетинга отношения не имеет.

    Раньше «любой, кто вошёл» означало доступ к обращениям: ролей было две, и
    этого хватало. С появлением маркетинга — уже нет.
    """
    _make_manager(client)
    login(client, "masha", PASSWORD)

    for path in ("/api/tickets", "/api/tickets/counters", "/api/tickets/history",
                 "/api/comments", "/api/scripts"):
        assert client.get(path).status_code == 403, path


# ------------------------------------------------ пульт маркетинга
def test_codes_are_created_in_bulk(client):
    """Раздают поштучно, а заводят десятками — вручную столько не набрать."""
    _make_manager(client)
    login(client, "masha", PASSWORD)

    res = client.post("/api/invites/bulk", json={"count": 25, "note": "ролик"})
    assert res.status_code == 201
    assert res.json()["created"] == 25

    codes = {i["code"] for i in client.get("/api/invites").json()["invites"]}
    assert len(codes) == 25, "коды обязаны быть разными"


def test_taking_a_code_twice_gives_two_different_codes(client):
    """Иначе одно приглашение ушло бы двоим, а сработало бы у одного."""
    _make_manager(client)
    login(client, "masha", PASSWORD)
    client.post("/api/invites/bulk", json={"count": 3})

    first = client.post("/api/invites/next").json()
    second = client.post("/api/invites/next").json()
    assert first["code"] != second["code"]
    assert first["handed_out_at_utc"], "выданный код помечается сразу"


def test_running_out_of_codes_is_said_out_loud(client):
    _make_manager(client)
    login(client, "masha", PASSWORD)
    client.post("/api/invites/bulk", json={"count": 1})

    assert client.post("/api/invites/next").status_code == 200
    empty = client.post("/api/invites/next")
    assert empty.status_code == 409
    assert "Свободных кодов" in empty.json()["detail"]


def test_summary_counts_every_state(client):
    """Сводка — то, ради чего маркетинг открывает панель."""
    _make_manager(client)
    use_recording_adapter(client)
    login(client, "masha", PASSWORD)
    client.post("/api/invites/bulk", json={"count": 4})

    handed = client.post("/api/invites/next").json()      # выдан
    used = client.post("/api/invites/next").json()        # выдан и применён
    _write_to_bot(client, used["code"], user_id="501")

    login(client, "masha", PASSWORD)
    summary = client.get("/api/invites/summary").json()
    assert summary["total"] == 4
    assert summary["free"] == 2, "два ещё никому не отправляли"
    assert summary["handed_out"] == 1, "выданный, но не применённый"
    assert summary["redeemed"] == 1
    assert summary["pending"] == 1, "заявка ждёт решения поддержки"
    assert handed["code"] != used["code"]


def test_summary_ignores_registrations_without_an_invite(client):
    """Через кодовое слово из настроек тоже приходят люди, но к работе
    маркетинга они отношения не имеют."""
    _make_manager(client)
    use_recording_adapter(client)
    _write_to_bot(client, client.app.state.service.access_code, user_id="777")

    login(client, "masha", PASSWORD)
    assert client.get("/api/invites/summary").json()["pending"] == 0


# ------------------------------------------------ фильтры и выгрузка
def _states(client):
    """Три кода в разных состояниях: свободный, выданный, применённый."""
    _make_manager(client)
    use_recording_adapter(client)
    login(client, "masha", PASSWORD)
    client.post("/api/invites/bulk", json={"count": 3})

    handed = client.post("/api/invites/next").json()
    used = client.post("/api/invites/next").json()
    _write_to_bot(client, used["code"], user_id="4242")
    login(client, "masha", PASSWORD)
    return handed["code"], used["code"]


def test_codes_are_filtered_by_state(client):
    handed, used = _states(client)

    def codes(status):
        return {i["code"] for i in client.get(f"/api/invites?status={status}").json()["invites"]}

    assert len(codes("free")) == 1
    assert codes("handed_out") == {handed}
    assert codes("redeemed") == {used}
    assert codes("disabled") == set()
    assert len(codes("")) == 3, "без фильтра — все"


def test_a_disabled_code_lands_in_its_own_bucket(client):
    _make_manager(client)
    login(client, "masha", PASSWORD)
    invite = client.post("/api/invites", json={"code": "OFFCODE"}).json()
    client.patch(f"/api/invites/{invite['id']}", json={"is_active": False})

    assert [i["code"] for i in client.get("/api/invites?status=disabled").json()["invites"]] == ["OFFCODE"]
    assert client.get("/api/invites?status=free").json()["invites"] == []
    assert client.get("/api/invites/summary").json()["disabled"] == 1


def test_codes_are_exported_as_a_plain_list(client):
    """Выгрузка — простой список по одному коду в строке: его вставляют в
    таблицу или в рассылку, и лишнее оформление там только мешает."""
    _make_manager(client)
    login(client, "masha", PASSWORD)
    client.post("/api/invites/bulk", json={"count": 4})

    res = client.get("/api/invites/export.txt")
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("text/plain")
    assert "attachment" in res.headers["content-disposition"]

    lines = [line for line in res.text.split(chr(10)) if line]
    assert len(lines) == 4
    assert all(len(code) == 8 for code in lines)


def test_the_export_follows_the_filter(client):
    handed, used = _states(client)

    free_lines = [c for c in client.get("/api/invites/export.txt?status=free").text.split(chr(10)) if c]
    assert len(free_lines) == 1
    assert handed not in free_lines and used not in free_lines

    used_lines = [c for c in client.get("/api/invites/export.txt?status=redeemed").text.split(chr(10)) if c]
    assert used_lines == [used]


def test_the_export_is_not_public(client):
    """В файле рабочие коды — отдавать их кому попало нельзя."""
    _make_manager(client)
    login(client, "masha", PASSWORD)
    client.post("/api/invites/bulk", json={"count": 1})
    client.post("/api/auth/logout")

    assert client.get("/api/invites/export.txt").status_code == 401
