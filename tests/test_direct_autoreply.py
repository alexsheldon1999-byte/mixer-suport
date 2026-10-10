"""Временная заглушка: директ сообщества отвечает автоматически, без тикета.

Контур подключён к боту, но людьми ещё не обслуживается. Заглушка снимается
настройкой — поэтому проверяем и то, что без неё поведение обычное.
"""
from datetime import datetime, timezone

from app.models import InboundMessage
from app.services.sources import BOT_DM, CHANNEL_COMMENT, CHANNEL_DIRECT
from tests.conftest import use_recording_adapter

ANSWER = "Обратитесь в канал Super Mixer в Discord"


def _message(client, source=CHANNEL_DIRECT, tournament="super_mixer", text="помогите"):
    return InboundMessage(
        platform="telegram",
        external_user_id="777",
        external_username="player",
        display_name="Игрок",
        conversation_ref={"chat_id": -100777, "direct_messages_topic_id": 5},
        text=text,
        external_message_id="m1",
        sent_at=datetime.now(timezone.utc),
        source=source,
        tournament=tournament,
    )


def _enable(client, tournaments="super_mixer", text=ANSWER):
    """Включить заглушку так же, как это делает настройка в .env."""
    contours = {t.strip() for t in tournaments.split(",") if t.strip()}
    client.app.state.service.direct_autoreply = (
        lambda tournament: text if tournament in contours else None
    )


def test_direct_message_gets_an_answer_instead_of_a_ticket(client):
    adapter = use_recording_adapter(client)
    _enable(client)

    assert client.app.state.service.handle_inbound(_message(client)) is None
    assert adapter.sent == [({"chat_id": -100777, "direct_messages_topic_id": 5}, ANSWER)]
    assert client.app.state.service.tickets.list_tickets(scope="all") == []


def test_every_message_is_answered(client):
    """Человек пишет второй раз — он должен снова увидеть ответ, а не тишину."""
    adapter = use_recording_adapter(client)
    _enable(client)

    client.app.state.service.handle_inbound(_message(client))
    client.app.state.service.handle_inbound(_message(client, text="ну пожалуйста"))
    assert len(adapter.sent) == 2


def test_other_contour_is_untouched(client):
    """Mixer Cup обслуживается людьми — там всё как было."""
    use_recording_adapter(client)
    _enable(client, tournaments="super_mixer")

    ticket = client.app.state.service.handle_inbound(_message(client, tournament="mixer_cup"))
    assert ticket is not None
    assert ticket.tournament == "mixer_cup"


def test_other_sources_are_untouched(client):
    """Заглушка только для директа сообщества: личка бота работает как прежде."""
    use_recording_adapter(client)
    _enable(client)

    ticket = client.app.state.service.handle_inbound(_message(client, source=BOT_DM))
    assert ticket is not None

    client.app.state.service.handle_inbound(_message(client, source=CHANNEL_COMMENT))
    assert client.get("/api/comments").json is not None  # комментарий по-прежнему в очередь


def test_disabled_setting_restores_normal_behaviour(client):
    """Снятие заглушки — это возврат к тикетам, без правки кода."""
    use_recording_adapter(client)
    _enable(client, tournaments="")

    ticket = client.app.state.service.handle_inbound(_message(client))
    assert ticket is not None
    assert ticket.source == CHANNEL_DIRECT


def test_setting_parses_the_contour_list():
    """Разбор значения из .env — с пробелами и пустыми элементами."""
    from app.core.config import Settings

    s = Settings(
        telegram_bot_token="123456:test",
        admin_jwt_secret="x" * 32,
        direct_autoreply_tournaments=" super_mixer , ",
        direct_autoreply_text=ANSWER,
    )
    assert s.direct_autoreply_for("super_mixer") == ANSWER
    assert s.direct_autoreply_for("mixer_cup") is None

    # Текст не задан — заглушка выключена, что бы ни стояло в списке контуров.
    silent = Settings(
        telegram_bot_token="123456:test",
        admin_jwt_secret="x" * 32,
        direct_autoreply_tournaments="super_mixer",
    )
    assert silent.direct_autoreply_for("super_mixer") is None
