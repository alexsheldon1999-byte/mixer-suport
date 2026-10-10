from datetime import datetime, timezone

import pytest

from app.models import InboundMessage, OutboundResult
from app.services.tickets import (
    AUTO_ACK_TEXT,
    REGISTRATION_PENDING_TEXT,
    REGISTRATION_SENT_TEXT,
    TicketService,
)
from app.storage.db import Database
from app.storage.comments import ChannelCommentRepository
from app.storage.registrations import RegistrationRepository
from app.storage.tickets import TicketRepository


class FakeAdapter:
    platform = "telegram"

    def __init__(self):
        self.sent = []

    def parse_inbound(self, raw):  # pragma: no cover
        return None

    def send(self, conversation_ref, text, attachments=None):
        self.sent.append((conversation_ref, text))
        return OutboundResult(external_message_id="x")


@pytest.fixture()
def svc(tmp_path):
    db = Database(tmp_path / "app.db")
    db.initialize()
    adapter = FakeAdapter()
    service = TicketService(
        TicketRepository(db), {"telegram": adapter},
        registrations=RegistrationRepository(db), comments=ChannelCommentRepository(db), access_code="биба",
    )
    service._adapter = adapter
    return service


def _approve(service, uid="42", tournament="super_mixer"):
    """Провести игрока через регистрацию: обращение заводится только от него."""
    service.registrations.create_request("telegram", uid, None, None, tournament=tournament)
    record = service.registrations.get("telegram", uid)
    if record["status"] != "approved":
        service.registrations.set_status(record["id"], "approved", cm_id=1)


def _msg(text, uid="42"):
    return InboundMessage(
        platform="telegram", external_user_id=uid, display_name="Ann",
        conversation_ref={"chat_id": 555}, external_username="ann", text=text,
        external_message_id=f"{uid}-{text}", sent_at=datetime(2026, 7, 18, 10, 0, tzinfo=timezone.utc),
    )


def test_code_word_creates_pending_request_no_ticket(svc):
    result = svc.handle_inbound(_msg("биба"))
    assert result is None
    assert svc.tickets.get_open_for_user("telegram", "42") is None
    pending = svc.registrations.list_by_status("pending")
    assert len(pending) == 1 and pending[0]["external_user_id"] == "42"
    assert svc._adapter.sent == [({"chat_id": 555}, REGISTRATION_SENT_TEXT)]


def test_code_word_twice_stays_pending(svc):
    svc.handle_inbound(_msg("биба"))
    svc._adapter.sent.clear()
    svc.handle_inbound(_msg("биба"))
    assert svc._adapter.sent == [({"chat_id": 555}, REGISTRATION_PENDING_TEXT)]
    assert len(svc.registrations.list_by_status("pending")) == 1


def test_unregistered_user_still_gets_a_ticket(svc):
    ticket = svc.handle_inbound(_msg("не приходит вывод"))
    assert ticket is not None
    assert ticket.first_text == "не приходит вывод"
    assert svc.registrations.list_by_status("pending") == []


def test_new_ticket_gets_bot_auto_ack(svc):
    _approve(svc)
    ticket = svc.handle_inbound(_msg("не приходит вывод"))
    # bot sent the acknowledgement to the user
    assert svc._adapter.sent == [({"chat_id": 555}, AUTO_ACK_TEXT)]
    # and it is logged as a system message; ticket stays "new" (open)
    msgs = svc.tickets.get_messages(ticket.id)
    assert [m.author_type for m in msgs] == ["user", "system"]
    assert ticket.status == "open"


def test_followup_message_does_not_re_ack(svc):
    svc.handle_inbound(_msg("первый вопрос", "42"))
    svc._adapter.sent.clear()
    svc.handle_inbound(_msg("ещё вопрос", "42"))  # appends to same open ticket
    assert svc._adapter.sent == []  # no second auto-ack


def _msg_src(text, *, source, tournament, uid="55"):
    return InboundMessage(
        platform="telegram", external_user_id=uid, display_name="X",
        conversation_ref={"chat_id": -100, "reply_to_message_id": 7}, text=text,
        external_message_id=f"{uid}-{text}", sent_at=datetime(2026, 7, 18, 10, 0, tzinfo=timezone.utc),
        source=source, tournament=tournament,
    )


def test_channel_comment_gets_no_auto_ack(svc):
    # channel comments wait in moderation; no ticket and no reply until a CM accepts them
    ticket = svc.handle_inbound(_msg_src("вопрос в комментах", source="channel_comment", tournament="super_mixer"))
    assert ticket is None
    assert len(svc.comments.list_pending("super_mixer")) == 1
    assert svc._adapter.sent == []


def test_channel_direct_gets_the_auto_ack(svc):
    """Поддержка Super Mixer переехала из лички в сообщения сообщества, и
    подтверждение приёма переехало вместе с ней: иначе человек, написавший
    туда, не получал бы вообще никакого ответа."""
    _approve(svc, "55")  # тот же игрок, что и в _msg_src
    ticket = svc.handle_inbound(_msg_src("директ", source="channel_direct", tournament="super_mixer"))
    assert ticket is not None
    assert any("принят в работу" in text for _ref, text in svc._adapter.sent)


def test_mixer_cup_dm_gets_no_auto_ack(svc):
    # only Super Mixer has bot DMs / auto-ack; Mixer Cup gets none
    ticket = svc.handle_inbound(_msg_src("личка", source="bot_dm", tournament="mixer_cup"))
    assert ticket is not None
    assert svc._adapter.sent == []


def test_registered_user_ticket_and_approved_key(svc):
    svc.handle_inbound(_msg("биба"))
    req = svc.registrations.list_by_status("pending")[0]
    svc.registrations.set_status(req["id"], "approved", cm_id=1)

    ticket = svc.handle_inbound(_msg("вопрос"))
    assert ticket is not None
    assert "telegram:42" in svc.registrations.approved_keys()


def test_rejected_user_can_reapply(svc):
    svc.handle_inbound(_msg("биба"))
    req = svc.registrations.list_by_status("pending")[0]
    svc.registrations.set_status(req["id"], "rejected", cm_id=1)
    assert svc.registrations.list_by_status("pending") == []

    svc.handle_inbound(_msg("биба"))  # re-apply
    assert len(svc.registrations.list_by_status("pending")) == 1
