from datetime import datetime, timezone

import pytest

from app.models import InboundMessage, OutboundResult
from app.services.codes import build_ticket_code
from app.services.sheets import HEADER, SheetsService
from app.services.tickets import TicketService
from app.storage.db import Database
from app.storage.tickets import TicketRepository
from app.storage.users import UserRepository


# --- ticket code ---

def test_build_ticket_code_day_shift():
    dt = datetime(2026, 4, 21, 15, 0, tzinfo=timezone.utc)  # 18:00 local (+3) → day
    assert build_ticket_code(dt, 1, tz_offset=3, day_start=8, night_start=20) == "D2104-01"


def test_build_ticket_code_night_shift():
    dt = datetime(2026, 4, 21, 22, 0, tzinfo=timezone.utc)  # 01:00 local next day → night
    code = build_ticket_code(dt, 7, tz_offset=3, day_start=8, night_start=20)
    assert code.startswith("N") and code.endswith("-07")


# --- sheets sync ---

class FakeSheetsClient:
    def __init__(self):
        self.appended = []
        self.updated = []
        self.colored = []
        self._next_row = 2

    def append_row(self, values):
        self.appended.append(values)
        row = self._next_row
        self._next_row += 1
        return row

    def update_row(self, row, values):
        self.updated.append((row, values))

    def color_source(self, row, platform):
        self.colored.append((row, platform))


class FakeAdapter:
    platform = "telegram"

    def send(self, conversation_ref, text, attachments=None):
        return OutboundResult(external_message_id="x")

    def parse_inbound(self, raw):  # pragma: no cover
        return None


@pytest.fixture()
def env(tmp_path):
    db = Database(tmp_path / "app.db")
    db.initialize()
    tickets = TicketRepository(db)
    users = UserRepository(db)
    cm = users.create(username="anna", password_hash="x", role="cm", display_name="Анна")
    client = FakeSheetsClient()
    sheets = SheetsService(client, tickets, users, tz_offset=3)
    service = TicketService(
        tickets, {"telegram": FakeAdapter()}, sheets=sheets,
        tz_offset=3, day_start_hour=8, night_start_hour=20,
    )
    return service, tickets, client, cm.id


def _inbound(text="вопрос"):
    return InboundMessage(
        platform="telegram", external_user_id="42", display_name="U",
        conversation_ref={"chat_id": 555}, text=text, external_message_id="1",
        sent_at=datetime(2026, 4, 21, 15, 30, tzinfo=timezone.utc),
    )


def test_create_appends_row_and_stores_row_number(env):
    service, tickets, client, _cm = env
    ticket = service.ingest_inbound(_inbound("не приходит вывод"))

    assert len(client.appended) == 1
    row = client.appended[0]
    # [КМ, код, Telegram, Discord, обращение, реакция, закрытие, сообщение]
    assert row[0] == ""            # no CM yet
    assert row[1] == ticket.ticket_code
    assert row[2] == 1 and row[3] == 0
    assert row[4] == "18:30"       # 15:30 UTC + 3
    assert row[5] == "" and row[6] == ""
    assert row[7] == "не приходит вывод"
    assert tickets.get_by_id(ticket.id).sheets_row == 2
    assert client.colored == [(2, "telegram")]  # source cell coloured on create


def test_reply_and_close_update_same_row(env):
    service, tickets, client, cm = env
    ticket = service.ingest_inbound(_inbound())

    service.reply(ticket.id, cm, "ответ")
    service.close(ticket.id, cm, "Финансы")

    assert [r for r, _ in client.updated] == [2, 2]      # same row updated twice
    reply_row = client.updated[0][1]
    assert reply_row[0] == "Анна"                        # CM filled
    assert reply_row[5] != ""                            # reaction time set
    close_row = client.updated[1][1]
    assert close_row[6] != ""                            # close time set
    assert close_row[8] == "Финансы"                     # category written to sheet


def test_daily_sequence_increments(env):
    service, _tickets, _client, _cm = env
    t1 = service.ingest_inbound(_inbound())
    # second ticket same day, different user
    m2 = InboundMessage(
        platform="discord", external_user_id="99", display_name="U2",
        conversation_ref={"channel_id": 7}, text="hi", external_message_id="2",
        sent_at=datetime(2026, 4, 21, 16, 0, tzinfo=timezone.utc),
    )
    t2 = service.ingest_inbound(m2)
    assert t1.ticket_code.endswith("-01")
    assert t2.ticket_code.endswith("-02")


def test_header_shape():
    assert HEADER == [
        "КМ", "Код заявки", "Telegram", "Discord",
        "Время обращения", "Реакция", "Время закрытия", "Сообщение", "Категория",
    ]
