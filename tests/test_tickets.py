from datetime import datetime, timezone

import pytest

from app.models import InboundMessage, OutboundResult
from app.services.tickets import TicketService
from app.storage.db import Database
from app.storage.tickets import TicketRepository


class FakeAdapter:
    platform = "telegram"

    def __init__(self):
        self.sent = []
        self.media = []

    def parse_inbound(self, raw):  # pragma: no cover - unused here
        return None

    def send(self, conversation_ref, text, attachments=None):
        self.sent.append((conversation_ref, text))
        return OutboundResult(external_message_id="out-1")

    def send_media(self, conversation_ref, data, filename, mime, caption=None):
        self.media.append((conversation_ref, filename, mime, caption))
        return OutboundResult(external_message_id="media-1")


@pytest.fixture()
def service(tmp_path):
    db = Database(tmp_path / "app.db")
    db.initialize()
    adapter = FakeAdapter()
    svc = TicketService(TicketRepository(db), {"telegram": adapter})
    svc._adapter = adapter  # expose for assertions
    return svc


def _inbound(text="hi", msg_id="1"):
    return InboundMessage(
        platform="telegram",
        external_user_id="42",
        display_name="Ann",
        conversation_ref={"chat_id": 555},
        external_username="ann",
        text=text,
        external_message_id=msg_id,
        sent_at=datetime(2026, 7, 16, 10, 0, tzinfo=timezone.utc),
    )


def test_first_message_creates_ticket(service):
    ticket = service.ingest_inbound(_inbound())
    assert ticket.status == "open"
    assert ticket.first_text == "hi"
    assert len(service.tickets.get_messages(ticket.id)) == 1


def test_second_message_appends_to_same_ticket(service):
    first = service.ingest_inbound(_inbound(text="hi", msg_id="1"))
    again = service.ingest_inbound(_inbound(text="still there", msg_id="2"))
    assert again.id == first.id
    assert len(service.tickets.get_messages(first.id)) == 2


def test_duplicate_update_is_idempotent(service):
    service.ingest_inbound(_inbound(msg_id="1"))
    service.ingest_inbound(_inbound(msg_id="1"))  # reprocessed same update
    ticket = service.tickets.get_open_for_user("telegram", "42")
    assert len(service.tickets.get_messages(ticket.id)) == 1


def test_reply_sends_claims_and_sets_first_response(service):
    ticket = service.ingest_inbound(_inbound())
    updated = service.reply(ticket.id, cm_id=7, text="how can I help?")
    assert service._adapter.sent == [({"chat_id": 555}, "how can I help?")]
    assert updated.assigned_cm_id == 7
    assert updated.first_response_at_utc is not None
    assert updated.first_response_by_cm_id == 7
    assert updated.status == "in_progress"


def test_first_response_not_overwritten_by_second_reply(service):
    ticket = service.ingest_inbound(_inbound())
    first = service.reply(ticket.id, cm_id=7, text="one")
    second = service.reply(ticket.id, cm_id=9, text="two")
    assert second.first_response_by_cm_id == 7
    assert second.first_response_at_utc == first.first_response_at_utc


def test_reply_media_sends_file_and_logs_attachment(service):
    ticket = service.ingest_inbound(_inbound())
    updated = service.reply_media(ticket.id, cm_id=7, content=b"JPEGDATA", filename="pic.jpg", mime="image/jpeg", caption="вот")

    assert service._adapter.media == [({"chat_id": 555}, "pic.jpg", "image/jpeg", "вот")]
    assert updated.status == "in_progress"
    assert updated.first_response_by_cm_id == 7

    out = [m for m in service.tickets.get_messages(ticket.id) if m.direction == "out"][-1]
    assert out.attachments[0]["type"] == "photo"
    assert out.attachments[0]["media_id"]
    assert out.text == "вот"


def test_close_marks_closed_by_cm(service):
    ticket = service.ingest_inbound(_inbound())
    closed = service.close(ticket.id, cm_id=7)
    assert closed.status == "closed"
    assert closed.closed_by_cm_id == 7
    assert closed.category is None  # closing without a category is allowed
    assert service.tickets.get_open_for_user("telegram", "42") is None


def test_tournaments_isolate_the_same_user(service):
    # Same Telegram user writes to both tournaments' bots → two separate tickets.
    sm = service.ingest_inbound(_inbound(text="в супермиксере", msg_id="1"))  # default super_mixer
    mc = service.ingest_inbound(
        InboundMessage(
            platform="telegram", external_user_id="42", display_name="Ann",
            conversation_ref={"chat_id": 555}, text="в микс-капе", external_message_id="2",
            sent_at=datetime(2026, 7, 16, 10, 5, tzinfo=timezone.utc), tournament="mixer_cup",
        )
    )
    assert sm.id != mc.id
    assert sm.tournament == "super_mixer" and mc.tournament == "mixer_cup"

    # each tournament has its own open ticket for this user, and lists are scoped
    assert service.tickets.get_open_for_user("telegram", "42", "mixer_cup").id == mc.id
    assert service.tickets.get_open_for_user("telegram", "42", "super_mixer").id == sm.id
    assert [t.id for t in service.tickets.list_tickets(tournament="mixer_cup")] == [mc.id]
    assert [t.id for t in service.tickets.list_tickets(tournament="super_mixer")] == [sm.id]
    assert {t.id for t in service.tickets.list_tickets()} == {sm.id, mc.id}  # no filter → both


def test_close_stores_category(service):
    ticket = service.ingest_inbound(_inbound())
    closed = service.close(ticket.id, cm_id=7, category="Финансы")
    assert closed.category == "Финансы"


def test_open_tickets_are_listed_before_in_progress(service):
    working = service.ingest_inbound(_inbound(text="old", msg_id="1"))
    service.tickets.set_topic(working.id, "finance", 1)
    service.reply(working.id, cm_id=7, text="ответ")
    fresh = service.ingest_inbound(
        InboundMessage(
            platform="telegram", external_user_id="99", display_name="Bob",
            conversation_ref={"chat_id": 99}, text="new", external_message_id="2",
            sent_at=datetime(2026, 7, 16, 10, 1, tzinfo=timezone.utc),
        )
    )
    service.tickets.set_topic(fresh.id, "other", 4)

    assert [t.id for t in service.tickets.list_tickets()][:2] == [fresh.id, working.id]


def test_user_history_lists_past_tickets_newest_first(service):
    # Same user opens, gets closed, opens again — the second ticket's history
    # should surface the first one.
    first = service.ingest_inbound(_inbound(msg_id="1"))
    service.close(first.id, cm_id=7, category="Регистрация")
    second = service.ingest_inbound(_inbound(text="снова", msg_id="2"))

    history = service.tickets.user_history("telegram", "42", exclude_id=second.id)
    assert [t.id for t in history] == [first.id]
    assert history[0].category == "Регистрация"


def test_user_history_excludes_other_users_and_self(service):
    mine1 = service.ingest_inbound(_inbound(msg_id="1"))
    service.close(mine1.id, cm_id=7)
    mine2 = service.ingest_inbound(_inbound(text="снова", msg_id="2"))
    service.ingest_inbound(  # a different user — must never appear in user 42's history
        InboundMessage(
            platform="telegram", external_user_id="999", display_name="Other",
            conversation_ref={"chat_id": 1}, text="hi", external_message_id="9",
            sent_at=datetime(2026, 7, 16, 11, 0, tzinfo=timezone.utc),
        )
    )
    history = service.tickets.user_history("telegram", "42", exclude_id=mine2.id)
    assert [t.id for t in history] == [mine1.id]  # only the same user, excluding current


def _msg(source, ref, msg_id, text="вопрос", user_id="900"):
    from datetime import datetime, timezone

    from app.models import InboundMessage

    return InboundMessage(
        platform="telegram", external_user_id=user_id, display_name="U",
        conversation_ref=ref, text=text, external_message_id=msg_id,
        sent_at=datetime(2026, 8, 7, 10, 0, tzinfo=timezone.utc), source=source,
    )


def test_comment_does_not_merge_into_a_channel_dm_ticket(service):
    """A channel DM and a comment from the same person are different
    conversations: merging them would send the CM's reply to the wrong place."""
    direct = service.ingest_inbound(
        _msg("channel_direct", {"chat_id": -100, "direct_messages_topic_id": 900}, "d-1")
    )
    comment = service.ingest_inbound(
        _msg("channel_comment", {"chat_id": -200, "reply_to_message_id": 555}, "c-1")
    )

    assert comment.id != direct.id, "комментарий подклеился к тикету из другого источника"
    assert comment.source == "channel_comment"
    # Each ticket still answers into its own conversation.
    assert direct.conversation_ref == {"chat_id": -100, "direct_messages_topic_id": 900}
    assert comment.conversation_ref == {"chat_id": -200, "reply_to_message_id": 555}


def test_second_message_of_the_same_source_still_appends(service):
    """The one-open-ticket rule is unchanged inside a single source."""
    first = service.ingest_inbound(_msg("bot_dm", {"chat_id": 900}, "m-1"))
    second = service.ingest_inbound(_msg("bot_dm", {"chat_id": 900}, "m-2", text="ещё"))

    assert second.id == first.id
    assert len(service.tickets.get_messages(first.id)) == 2


def test_new_comment_thread_moves_the_reply_target(service):
    """Same person comments under another post: one ticket, but the answer goes
    to the thread they wrote in last."""
    first = service.ingest_inbound(
        _msg("channel_comment", {"chat_id": -200, "reply_to_message_id": 1}, "c-1")
    )
    again = service.ingest_inbound(
        _msg("channel_comment", {"chat_id": -200, "reply_to_message_id": 2}, "c-2", text="ещё")
    )

    assert again.id == first.id
    assert again.conversation_ref["reply_to_message_id"] == 2
