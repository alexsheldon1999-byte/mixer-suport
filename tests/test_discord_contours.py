"""Два сервера Discord — два контура.

У каждого турнира свой бот: он состоит только в своём сервере. Значит ответ
менеджера обязан уходить ботом того контура, откуда пришло обращение, а поиск
открытого обращения — вестись в пределах своего турнира.
"""
from app.core.config import Settings
from app.models import InboundMessage
from tests.conftest import (
    SUPERUSER, SUPERUSER_PASSWORD, RecordingAdapter, login, seed_ticket,
    use_recording_adapter,
)

CM_PASSWORD = "cm-password-1"
ENV = {"telegram_bot_token": "123456:test", "environment": "test"}


def _writes(client, tournament: str, user_id: str = "301", text: str = "не заходит в лобби"):
    return client.app.state.service.handle_inbound(InboundMessage(
        platform="discord", external_user_id=user_id, display_name="Игрок",
        external_username="player", conversation_ref={"channel_id": 777},
        text=text, source="discord", tournament=tournament,
    ))


def test_each_contour_gets_its_own_bot():
    """Токены разъезжаются по ключам «discord:<контур>» — по ним служебная
    часть и выбирает, чем отвечать."""
    settings = Settings(
        discord_bot_token="mixer-cup-token", discord_tournament="mixer_cup",
        super_mixer_discord_bot_token="super-mixer-token", **ENV,
    )
    assert settings.discord_tokens() == {
        "mixer_cup": "mixer-cup-token", "super_mixer": "super-mixer-token",
    }


def test_one_contour_is_still_fine():
    settings = Settings(discord_bot_token="only-token", discord_tournament="mixer_cup", **ENV)
    assert settings.discord_tokens() == {"mixer_cup": "only-token"}
    without = Settings(discord_bot_token=None, **ENV)  # None: рядом лежит .env разработчика
    assert without.discord_tokens() == {}, "без Discord — пусто, а не пустой токен"


def test_a_reply_goes_out_through_the_right_bot(client):
    """Главное, ради чего контуры разведены: ответ не должен уйти ботом чужого
    сервера — там он не состоит, и сообщение просто не дойдёт."""
    mixer_cup, super_mixer = RecordingAdapter(), RecordingAdapter()
    adapters = client.app.state.service.adapters
    adapters["discord:mixer_cup"] = mixer_cup
    adapters["discord:super_mixer"] = super_mixer

    ticket = _writes(client, "super_mixer")

    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    client.post("/api/cms", json={
        "username": "anna", "password": CM_PASSWORD, "display_name": "Анна",
    })
    login(client, "anna", CM_PASSWORD)
    client.post(f"/api/tickets/{ticket.id}/claim")
    client.post(f"/api/tickets/{ticket.id}/reply", json={"text": "смотрим"})

    assert [text for _ref, text in super_mixer.sent] == ["смотрим"]
    assert mixer_cup.sent == [], "в чужой сервер не пишем"


def test_discord_is_not_touched_by_the_registration_rule(client):
    """Регистрация живёт в Telegram: у аккаунта Discord её записи быть не может,
    и правило «только авторизованные» на него не распространяется."""
    use_recording_adapter(client)
    client.app.state.service.adapters["discord:super_mixer"] = RecordingAdapter()

    ticket = _writes(client, "super_mixer")
    assert ticket.status == "open", "иначе весь контур Discord оказался бы вне очереди"

    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    assert [t["id"] for t in client.get("/api/tickets?scope=all").json()["tickets"]] == [ticket.id]
    assert client.get("/api/tickets?scope=unauthorized").json()["tickets"] == []


def test_an_open_ticket_is_looked_up_within_its_own_contour(client):
    """На это опирается кнопка «Создать тикет»: человек, состоящий в обоих
    серверах, не должен получить ссылку на тред из другого турнира."""
    client.app.state.service.adapters["discord:mixer_cup"] = RecordingAdapter()
    client.app.state.service.adapters["discord:super_mixer"] = RecordingAdapter()
    in_mixer_cup = _writes(client, "mixer_cup", user_id="42")
    in_super_mixer = _writes(client, "super_mixer", user_id="42")
    assert in_mixer_cup.id != in_super_mixer.id, "разные турниры — разные обращения"

    repo = client.app.state.service.tickets
    assert repo.get_open_for_user("discord", "42", "super_mixer").id == in_super_mixer.id
    assert repo.get_open_for_user("discord", "42", "mixer_cup").id == in_mixer_cup.id


def test_no_registration_marker_where_registration_does_not_exist(client):
    """Метка «зарегистрирован / гость» врала бы: в Discord человек регистрацию
    пройти не может, и все обращения оттуда выглядели бы гостевыми."""
    client.app.state.service.adapters["discord:super_mixer"] = RecordingAdapter()
    client.app.state.service.adapters["discord:mixer_cup"] = RecordingAdapter()
    _writes(client, "super_mixer", user_id="501")
    _writes(client, "mixer_cup", user_id="502")

    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    tickets = client.get("/api/tickets?scope=all").json()["tickets"]
    assert [t["is_registered"] for t in tickets] == [None, None]


def test_the_marker_stays_where_registration_exists(client):
    """Там, где регистрация есть, метка по-прежнему что-то значит."""
    use_recording_adapter(client)
    guest = seed_ticket(client, user_id="601", authorized=False)
    member = seed_ticket(client, user_id="602", msg_id="77")

    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    marks = {t["id"]: t["is_registered"]
             for t in client.get("/api/tickets?scope=all").json()["tickets"]}
    marks.update({t["id"]: t["is_registered"]
                  for t in client.get("/api/tickets?scope=unauthorized").json()["tickets"]})
    assert marks[member.id] is True
    assert marks[guest.id] is False
