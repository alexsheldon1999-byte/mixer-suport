"""Поиск по открытым тикетам — включая текст переписки."""
from app.models import InboundMessage
from tests.conftest import (
    SUPERUSER, SUPERUSER_PASSWORD, approve_player, login, use_recording_adapter,
)


def _seed(client):
    service = client.app.state.service
    use_recording_adapter(client)
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    client.post("/api/cms", json={"username": "cm60", "password": "cm-password-1", "display_name": "CM"})
    # Обращение заводится только от зарегистрированного игрока.
    approve_player(client, "601")
    service.handle_inbound(InboundMessage(
        platform="telegram", external_user_id="601", external_username="vasya",
        display_name="Вася", conversation_ref={"chat_id": 601}, text="не приходит выплата",
    ))
    approve_player(client, "602")
    service.handle_inbound(InboundMessage(
        platform="telegram", external_user_id="602", external_username="petya",
        display_name="Петя", conversation_ref={"chat_id": 602}, text="как зарегистрироваться",
    ))
    # Ключевое слово живёт в середине разговора, а не в первом сообщении.
    service.handle_inbound(InboundMessage(
        platform="telegram", external_user_id="602", external_username="petya",
        display_name="Петя", conversation_ref={"chat_id": 602}, text="кошелёк PayCash не открывается",
    ))
    login(client, "cm60", "cm-password-1")
    return service


def _codes(client, q: str, scope: str = "all"):
    res = client.get(f"/api/tickets?scope={scope}&q={q}")
    assert res.status_code == 200, res.text
    return [t["external_username"] for t in res.json()["tickets"]]


def test_search_finds_a_word_from_the_middle_of_the_conversation(client):
    """Смысл поиска именно в этом: менеджер помнит фразу из разговора, а не
    первое сообщение и не номер заявки."""
    _seed(client)
    assert _codes(client, "PayCash") == ["petya"]


def test_search_is_case_insensitive_and_matches_nickname_and_code(client):
    _seed(client)
    assert _codes(client, "ВЫПЛАТА") == ["vasya"]
    assert _codes(client, "vas") == ["vasya"]

    code = client.get("/api/tickets?scope=all").json()["tickets"][0]["ticket_code"]
    found = client.get(f"/api/tickets?scope=all&q={code}").json()["tickets"]
    assert len(found) == 1 and found[0]["ticket_code"] == code


def test_each_ticket_appears_once_even_on_several_matches(client):
    """Соединение с сообщениями даёт строку на каждое совпадение — тикет не
    должен задваиваться в списке."""
    service = _seed(client)
    for _ in range(3):
        service.handle_inbound(InboundMessage(
            platform="telegram", external_user_id="602", external_username="petya",
            display_name="Петя", conversation_ref={"chat_id": 602}, text="PayCash снова",
        ))
    assert _codes(client, "PayCash") == ["petya"]


def test_wildcards_in_the_query_are_not_treated_as_search_syntax(client):
    """«%» в запросе — это символ, который ищут, а не «найди что угодно»."""
    _seed(client)
    assert _codes(client, "%") == []


def test_empty_query_returns_everything(client):
    _seed(client)
    assert len(client.get("/api/tickets?scope=all&q=").json()["tickets"]) == 2
