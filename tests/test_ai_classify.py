"""Topic classification: the ticket must survive any behaviour of the model."""
import pytest

from app.services.ai.classifier import classify_topic
from app.services.ai.worker import AiWorker
from app.services.ai.provider import AiResult
from app.services.topics import priority_of
from app.storage.db import Database
from app.storage.tickets import TicketRepository


class FakeProvider:
    """Returns a scripted answer, or raises to imitate a dead provider."""

    def __init__(self, data=None, error: Exception | None = None):
        self.data = data or {}
        self.error = error
        self.calls = []

    def complete_json(self, system, user):
        self.calls.append((system, user))
        if self.error:
            raise self.error
        return AiResult(data=self.data, tokens_in=120, tokens_out=8)


@pytest.fixture()
def tickets(tmp_path):
    db = Database(tmp_path / "app.db")
    db.initialize()
    return TicketRepository(db)


def _ticket(tickets, text="не приходит выплата"):
    return tickets.create(
        platform="telegram", external_user_id="1", external_username=None, display_name="U",
        conversation_ref={"chat_id": 1}, first_text=text,
        created_at_utc="2026-08-07T10:00:00+00:00", ticket_code="D0708-01",
        tournament="super_mixer", source="bot_dm",
    )


def test_new_ticket_starts_unknown_and_lowest_priority(tickets):
    """Until the model answers — and if it never does — the ticket is usable."""
    ticket = _ticket(tickets)
    assert ticket.topic == "unknown"
    assert ticket.priority == 4


@pytest.mark.parametrize(
    "answer,expected",
    [
        ({"topic": "finance"}, "finance"),
        ({"topic": "authorization"}, "authorization"),
        ({"topic": "gameplay"}, "gameplay"),
        ({"topic": "other"}, "other"),
        ({"topic": "нет такой темы"}, "unknown"),  # выдумал значение
        ({}, "unknown"),                            # вернул не то
    ],
)
def test_classify_accepts_only_known_topics(answer, expected):
    topic, _, _ = classify_topic(FakeProvider(answer), "текст обращения")
    assert topic == expected


def test_dead_provider_never_raises():
    topic, tokens_in, tokens_out = classify_topic(
        FakeProvider(error=RuntimeError("connection refused")), "текст"
    )
    assert (topic, tokens_in, tokens_out) == ("unknown", 0, 0)


def test_empty_message_is_not_sent_to_the_model():
    provider = FakeProvider({"topic": "finance"})
    assert classify_topic(provider, "   ")[0] == "unknown"
    assert provider.calls == [], "пустое сообщение не должно стоить денег"


def test_classified_ticket_gets_topic_and_priority(tickets):
    ticket = _ticket(tickets)
    worker = AiWorker(FakeProvider({"topic": "finance"}), tickets)

    worker.schedule(ticket.id, "не приходит выплата")
    worker._queue.join()

    updated = tickets.get_by_id(ticket.id)
    assert updated.topic == "finance"
    assert updated.priority == priority_of("finance") == 1


def test_unknown_answer_leaves_the_ticket_alone(tickets):
    ticket = _ticket(tickets)
    worker = AiWorker(FakeProvider(error=TimeoutError()), tickets)

    worker.schedule(ticket.id, "текст")
    worker._queue.join()

    updated = tickets.get_by_id(ticket.id)
    assert (updated.topic, updated.priority) == ("unknown", 4)


def test_pool_is_ordered_by_priority(tickets):
    """Money first, then access, then the rest — regardless of arrival order."""
    for index, topic in enumerate(("gameplay", "finance", "authorization")):
        ticket = tickets.create(
            platform="telegram", external_user_id=str(index), external_username=None,
            display_name="U", conversation_ref={"chat_id": index}, first_text="?",
            created_at_utc="2026-08-07T10:00:00+00:00", ticket_code=f"D0708-0{index}",
            tournament="super_mixer", source="bot_dm",
        )
        tickets.set_topic(ticket.id, topic, priority_of(topic))

    assert [t.topic for t in tickets.list_tickets()] == ["finance", "authorization", "gameplay"]
