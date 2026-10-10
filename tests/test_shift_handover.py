"""Пересдача смены в 8:00 и 20:00: тикеты возвращаются в общий пул."""
from datetime import datetime, timedelta, timezone

import pytest

from app.services.shifts import SETTING_MARKER, ShiftHandover, shift_start
from tests.conftest import SUPERUSER, SUPERUSER_PASSWORD, login

MSK = 3
MSK_TZ = timezone(timedelta(hours=MSK))


@pytest.mark.parametrize("local_hour,expected_hour,same_day", [
    (8, 8, True),    # ровно на границе — уже новая дневная
    (13, 8, True),   # середина дня
    (19, 8, True),   # последний час дневной
    (20, 20, True),  # ровно на границе — началась ночная
    (23, 20, True),  # ночная того же дня
    (2, 20, False),  # после полуночи — смена началась вчера вечером
    (7, 20, False),  # последний час ночной
])
def test_shift_start_finds_the_current_shift(local_hour, expected_hour, same_day):
    now = datetime(2026, 8, 11, local_hour, 30, tzinfo=MSK_TZ).astimezone(timezone.utc)
    start = shift_start(now, MSK, 8, 20).astimezone(MSK_TZ)
    assert start.hour == expected_hour
    assert start.day == (11 if same_day else 10)


def _approve(service, user_id: str, tournament: str = "super_mixer") -> None:
    """Зарегистрировать игрока и одобрить заявку.

    Обращение в Super Mixer заводится только от зарегистрированного: у
    остальных оно уходит в отдельный статус, вне очереди и статистики.
    """
    service.registrations.create_request("telegram", user_id, None, None, tournament=tournament)
    record = service.registrations.get("telegram", user_id)
    if record["status"] != "approved":
        service.registrations.set_status(record["id"], "approved", cm_id=1)


def _open_ticket(client, service, text: str):
    from app.models import InboundMessage

    _approve(service, "900")
    service.handle_inbound(InboundMessage(
        platform="telegram", external_user_id="900", display_name="Игрок",
        conversation_ref={"chat_id": 900}, text=text,
    ))


def test_tickets_return_to_the_pool_at_the_shift_boundary(client):
    """Смена кончилась — менеджер ушёл, и его тикеты не должны остаться
    закреплёнными за отсутствующим человеком."""
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    client.post("/api/cms", json={"username": "cm10", "password": "cm-password-1", "display_name": "CM"})
    service = client.app.state.service
    _open_ticket(client, service, "вопрос по выплате")

    login(client, "cm10", "cm-password-1")
    ticket_id = client.get("/api/tickets?scope=unassigned").json()["tickets"][0]["id"]
    client.post(f"/api/tickets/{ticket_id}/claim")
    assert client.get("/api/tickets?scope=mine").json()["tickets"]  # взят в работу

    repo = client.app.state.service.tickets
    settings_repo = client.app.state.settings
    handover = ShiftHandover(repo, settings_repo, tz_offset=MSK, day_start=8, night_start=20)

    # Первый запуск только запоминает смену: иначе система отобрала бы тикеты
    # у людей посреди рабочего дня.
    before_boundary = datetime(2026, 8, 11, 16, 0, tzinfo=timezone.utc)  # 19:00 МСК
    assert handover.run(before_boundary) == 0
    assert client.get("/api/tickets?scope=mine").json()["tickets"]

    # Наступила граница 20:00 МСК — тикет уходит в пул с отметкой.
    after_boundary = datetime(2026, 8, 11, 17, 5, tzinfo=timezone.utc)
    assert handover.run(after_boundary) == 1

    assert client.get("/api/tickets?scope=mine").json()["tickets"] == []
    pool = client.get("/api/tickets?scope=unassigned").json()["tickets"]
    assert [t["id"] for t in pool] == [ticket_id]
    assert pool[0]["carried_over_at_utc"] is not None

    # Повтор в ту же смену ничего не делает.
    assert handover.run(datetime(2026, 8, 11, 18, 0, tzinfo=timezone.utc)) == 0


def test_taking_the_ticket_again_keeps_the_mark(client):
    """Отметка переноса — не «в пуле», а «это обращение пережило смену». Она
    остаётся навсегда: по ней статистика понимает, что часы ожидания игрока
    нельзя записывать подхватившему (tests/test_carryover_attribution.py)."""
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    client.post("/api/cms", json={"username": "cm11", "password": "cm-password-1", "display_name": "CM"})
    service = client.app.state.service
    _open_ticket(client, service, "не приходит выплата")

    login(client, "cm11", "cm-password-1")
    ticket_id = client.get("/api/tickets?scope=unassigned").json()["tickets"][0]["id"]
    client.post(f"/api/tickets/{ticket_id}/claim")

    repo = client.app.state.service.tickets
    repo.hand_over_shift(datetime.now(timezone.utc).isoformat())
    assert repo.get_by_id(ticket_id).carried_over_at_utc is not None

    client.post(f"/api/tickets/{ticket_id}/claim")
    ticket = repo.get_by_id(ticket_id)
    assert ticket.carried_over_at_utc is not None
    assert ticket.assigned_cm_id is not None
    assert client.get("/api/tickets?scope=mine").json()["tickets"], "подхваченный снова мой"


def test_closed_tickets_are_left_alone(client):
    """Пересдача касается только незакрытых: закрытые обращения в пул не всплывают."""
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    client.post("/api/cms", json={"username": "cm12", "password": "cm-password-1", "display_name": "CM"})
    service = client.app.state.service
    _open_ticket(client, service, "вопрос закрыт")

    login(client, "cm12", "cm-password-1")
    ticket_id = client.get("/api/tickets?scope=unassigned").json()["tickets"][0]["id"]
    client.post(f"/api/tickets/{ticket_id}/claim")
    client.post(f"/api/tickets/{ticket_id}/close")

    repo = client.app.state.service.tickets
    assert repo.hand_over_shift(datetime.now(timezone.utc).isoformat()) == 0
    assert repo.get_by_id(ticket_id).assigned_cm_id is not None


def test_marker_survives_restart(client):
    """Метка живёт в настройках, поэтому перезапуск не приводит к повторной
    пересдаче, а простой в момент границы — наоборот, догоняется."""
    repo = client.app.state.service.tickets
    settings_repo = client.app.state.settings
    make = lambda: ShiftHandover(repo, settings_repo, tz_offset=MSK, day_start=8, night_start=20)

    make().run(datetime(2026, 8, 11, 16, 0, tzinfo=timezone.utc))
    stored = settings_repo.get(SETTING_MARKER)
    assert stored is not None

    make().run(datetime(2026, 8, 11, 16, 30, tzinfo=timezone.utc))  # та же смена
    assert settings_repo.get(SETTING_MARKER) == stored

    make().run(datetime(2026, 8, 11, 17, 5, tzinfo=timezone.utc))   # следующая смена
    assert settings_repo.get(SETTING_MARKER) != stored


# ------------------------------------------------------- нумерация по смене
def test_shift_bounds_cover_exactly_one_shift():
    from datetime import datetime as dt

    from app.services.shifts import shift_bounds

    # Середина дневной смены: 08:00 → 20:00 по Москве.
    since, until = shift_bounds(dt(2026, 8, 11, 13, 0, tzinfo=MSK_TZ), MSK, 8, 20)
    assert since.startswith("2026-08-11T05:00")  # 08:00 МСК
    assert until.startswith("2026-08-11T17:00")  # 20:00 МСК

    # Середина ночной: 20:00 предыдущего дня → 08:00 текущего.
    since, until = shift_bounds(dt(2026, 8, 11, 2, 0, tzinfo=MSK_TZ), MSK, 8, 20)
    assert since.startswith("2026-08-10T17:00")
    assert until.startswith("2026-08-11T05:00")


def test_numbering_restarts_with_the_night_shift(client):
    """Днём последний был -10, ночью первый обязан быть -01, а не -11:
    номер привязан к смене, как и буква D/N в коде."""
    from datetime import datetime as dt

    from app.models import InboundMessage

    service = client.app.state.service
    codes = []
    for moment in (dt(2026, 8, 11, 12, 0, tzinfo=timezone.utc),   # 15:00 МСК — день
                   dt(2026, 8, 11, 13, 0, tzinfo=timezone.utc),   # 16:00 МСК — день
                   dt(2026, 8, 11, 18, 0, tzinfo=timezone.utc)):  # 21:00 МСК — ночь
        _approve(service, f"u{moment.hour}")
        service.handle_inbound(InboundMessage(
            platform="telegram", external_user_id=f"u{moment.hour}", display_name="Игрок",
            conversation_ref={"chat_id": 900 + moment.hour}, text="вопрос", sent_at=moment,
        ))
        codes.append(service.tickets.list_tickets()[0].ticket_code)

    day = [c for c in codes if c.startswith("D")]
    night = [c for c in codes if c.startswith("N")]
    assert len(day) == 2 and len(night) == 1, codes
    assert day[0].endswith("-01") and day[1].endswith("-02"), day
    assert night[0].endswith("-01"), night  # ночная начинает счёт заново


# ------------------------------------------- уведомления по тикетам из пула
def test_carried_over_ticket_still_signals_on_a_new_message(client):
    """Тикет вернулся в пул — владельца нет. Ответ игрока в нём не должен
    остаться неуслышанным: диалог уже вели, и он ждёт продолжения."""
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    client.post("/api/cms", json={"username": "cm40", "password": "cm-password-1", "display_name": "CM"})
    service = client.app.state.service
    _open_ticket(client, service, "не приходит выплата")

    login(client, "cm40", "cm-password-1")
    ticket_id = client.get("/api/tickets?scope=unassigned").json()["tickets"][0]["id"]
    client.post(f"/api/tickets/{ticket_id}/claim")
    client.get(f"/api/tickets/{ticket_id}")  # прочитали переписку

    assert client.get("/api/tickets/counters").json()["unread_by_ticket"] == {}

    service.tickets.hand_over_shift(datetime.now(timezone.utc).isoformat())
    _open_ticket(client, service, "ну что там?")

    counters = client.get("/api/tickets/counters").json()
    row = counters["unread_by_ticket"][str(ticket_id)]
    assert row["unread"] == 1
    assert row["carried_over"] is True, "панель должна отличать подхваченный тикет от своего"
    # «Мои» считает только свои: тикет теперь ничей и в этот фильтр не входит.
    assert counters["mine_unread"] == 0
    assert counters["tournaments"]["super_mixer"]["actions"] >= 1


def test_free_ticket_nobody_touched_does_not_signal_twice(client):
    """Свободный тикет, которого никто не брал, и так виден в пуле как новый —
    второй сигнал на каждое сообщение превратил бы уведомления в шум."""
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    client.post("/api/cms", json={"username": "cm41", "password": "cm-password-1", "display_name": "CM"})
    service = client.app.state.service
    _open_ticket(client, service, "первый вопрос")
    _open_ticket(client, service, "второй вопрос")

    login(client, "cm41", "cm-password-1")
    assert client.get("/api/tickets/counters").json()["unread_by_ticket"] == {}


# --------------------------------------------------- дата в коде — по смене
@pytest.mark.parametrize("day,hour,expected", [
    (11, 8, "D1108"),   # начало дневной
    (11, 19, "D1108"),  # конец дневной
    (11, 20, "N1108"),  # началась ночная
    (11, 23, "N1108"),
    (12, 0, "N1108"),   # полночь смену не обрывает
    (12, 3, "N1108"),
    (12, 7, "N1108"),   # последний час ночной
    (12, 8, "D1208"),   # началась дневная — вот теперь новая дата
])
def test_code_date_follows_the_shift_not_the_calendar(day, hour, expected):
    """Смена с 20:00 до 08:00 переходит через полночь. Дата в коде — день, когда
    смена началась, иначе одна смена разрывается на две даты и код перестаёт
    указывать на конкретный отрезок работы."""
    from datetime import datetime as dt

    from app.services.codes import build_ticket_code

    moment = dt(2026, 8, day, hour, 30, tzinfo=MSK_TZ)
    assert build_ticket_code(moment, 1, MSK, 8, 20) == f"{expected}-01"


def test_night_shift_keeps_one_date_and_one_sequence(client):
    """Сквозная проверка: три обращения по разные стороны полуночи — одна
    смена, одна дата, сквозная нумерация."""
    from datetime import datetime as dt

    from app.models import InboundMessage

    service = client.app.state.service
    codes = []
    for i, moment in enumerate((
        dt(2026, 8, 11, 21, 0, tzinfo=MSK_TZ),  # до полуночи
        dt(2026, 8, 12, 1, 0, tzinfo=MSK_TZ),   # после полуночи
        dt(2026, 8, 12, 7, 0, tzinfo=MSK_TZ),   # перед утренней границей
    )):
        _approve(service, f"n{i}")
        service.handle_inbound(InboundMessage(
            platform="telegram", external_user_id=f"n{i}", display_name="Игрок",
            conversation_ref={"chat_id": 700 + i}, text="вопрос",
            sent_at=moment.astimezone(timezone.utc),
        ))
        codes.append(service.tickets.list_tickets()[0].ticket_code)

    assert codes == ["N1108-01", "N1108-02", "N1108-03"], codes
