"""Раздел «Мои»: порядок как в мессенджере и счётчик по сообщениям."""
from app.models import InboundMessage
from tests.conftest import SUPERUSER, SUPERUSER_PASSWORD, login, use_recording_adapter


def _incoming(service, user_id: str, text: str):
    # Обращение заводится только от зарегистрированного игрока: у остальных оно
    # уходит в отдельный статус и в очереди не появляется.
    _approve(service, user_id)
    service.handle_inbound(InboundMessage(
        platform="telegram", external_user_id=user_id, display_name=f"Игрок {user_id}",
        conversation_ref={"chat_id": int(user_id)}, text=text,
    ))


def _approve(service, user_id: str) -> None:
    service.registrations.create_request("telegram", user_id, None, None, tournament="super_mixer")
    record = service.registrations.get("telegram", user_id)
    if record["status"] != "approved":
        service.registrations.set_status(record["id"], "approved", cm_id=1)


def _take_all(client, service):
    """Заводим три обращения разного приоритета и берём их в работу."""
    use_recording_adapter(client)
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    client.post("/api/cms", json={"username": "cm50", "password": "cm-password-1", "display_name": "CM"})

    for user_id, topic, priority in (("501", "finance", 1), ("502", "gameplay", 3), ("503", "other", 4)):
        _incoming(service, user_id, "вопрос")
        ticket = service.tickets.list_tickets()[0]
        service.tickets.set_topic(ticket.id, topic, priority)

    login(client, "cm50", "cm-password-1")
    ids = {}
    for t in client.get("/api/tickets?scope=unassigned").json()["tickets"]:
        client.post(f"/api/tickets/{t['id']}/claim")
        ids[t["external_username"] or str(t["id"])] = t["id"]
    return ids


def test_mine_is_ordered_by_the_latest_message(client):
    """Менеджер уже выбрал, чем занят: «Мои» — это переписки, и сверху должна
    быть та, где последнее движение, а не та, у кого приоритет темы выше."""
    service = client.app.state.service
    _take_all(client, service)

    order_before = [t["ticket_code"] for t in client.get("/api/tickets?scope=mine").json()["tickets"]]

    # Игрок из самого низкоприоритетного обращения написал последним.
    _incoming(service, "503", "ну что там?")
    order_after = [t["ticket_code"] for t in client.get("/api/tickets?scope=mine").json()["tickets"]]

    assert order_after[0] != order_before[0], "список не отреагировал на новое сообщение"
    top = client.get("/api/tickets?scope=mine").json()["tickets"][0]
    assert top["priority"] == 4, "наверх должен всплыть тикет с последним сообщением, а не самый приоритетный"


def test_pool_still_ranks_by_priority(client):
    """В пуле порядок обратный: там неразобранная очередь, и её выстраивает
    приоритет темы, иначе критичное утонет под свежим пустяком."""
    service = client.app.state.service
    use_recording_adapter(client)
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    client.post("/api/cms", json={"username": "cm51", "password": "cm-password-1", "display_name": "CM"})

    for user_id, topic, priority in (("511", "other", 4), ("512", "finance", 1)):
        _incoming(service, user_id, "вопрос")
        ticket = service.tickets.list_tickets()[0]
        service.tickets.set_topic(ticket.id, topic, priority)
        # Новые обращения идут первыми по статусу — снимаем этот эффект.
        service.tickets.claim(ticket.id, 1)
        service.tickets.hand_over_shift("2026-08-14T00:00:00+00:00")

    login(client, "cm51", "cm-password-1")
    pool = client.get("/api/tickets?scope=unassigned").json()["tickets"]
    assert pool[0]["priority"] == 1, [t["priority"] for t in pool]


def test_mine_badge_counts_messages_not_tickets(client):
    """Значок у «Мои» — сколько сообщений ждёт ответа. Число тикетов менеджеру
    ничего не говорит: два тикета могут держать одно сообщение или двадцать."""
    service = client.app.state.service
    _take_all(client, service)

    # Прочитали всё, что было при взятии.
    for t in client.get("/api/tickets?scope=mine").json()["tickets"]:
        client.get(f"/api/tickets/{t['id']}")
    assert client.get("/api/tickets/counters").json()["mine_unread"] == 0

    _incoming(service, "501", "раз")
    _incoming(service, "501", "два")
    _incoming(service, "502", "три")

    counters = client.get("/api/tickets/counters").json()
    assert counters["mine_unread"] == 3, "ожидали сумму сообщений, а не число тикетов"
    assert len(counters["unread_by_ticket"]) == 2


def test_mine_badge_is_split_by_tournament(client):
    """Значок «Мои» показывает свой контур, а не сумму по обоим.

    Список под значком показывает один турнир, поэтому сквозной счётчик
    загорался от сообщения в соседнем: значок горит, а вкладка пуста — менеджер
    ищет обращение, которого в этом контуре нет.
    """
    service = client.app.state.service
    _take_all(client, service)  # три обращения Super Mixer, все взяты в работу

    for t in client.get("/api/tickets?scope=mine").json()["tickets"]:
        client.get(f"/api/tickets/{t['id']}")  # прочитали всё

    # Игрок дописывает в обращение Super Mixer.
    _incoming(service, "501", "ещё вопрос")

    rows = client.get("/api/tickets/counters").json()["tournaments"]
    assert rows["super_mixer"]["mine_unread"] == 1
    assert rows["mixer_cup"]["mine_unread"] == 0, "чужой контур обязан остаться нулём"

    # Про соседний контур по-прежнему говорит тумблер: непрочитанное входит в
    # actions, поэтому сообщение не потеряется, даже когда значок «Мои» молчит.
    assert rows["super_mixer"]["actions"] >= 1
