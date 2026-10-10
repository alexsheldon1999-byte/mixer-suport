"""Сверка с Didit — страховка от потерянных уведомлений.

Это не второстепенная деталь: у платформы всего две попытки доставки, а адрес
панели временный. Именно отсутствие такой сверки сделало так, что вебхук Sumsub
молчал десять дней, и никто этого не заметил.
"""
from __future__ import annotations

import pytest

from app.services.didit import DiditError
from app.services.didit_sync import reconcile
from app.storage.db import Database
from app.storage.didit_sessions import DiditSessionRepository


class FakeDidit:
    """Отдаёт заданные строки. Ходить в сеть тесту незачем."""

    def __init__(self, rows, *, fail_after: int | None = None):
        self.rows = rows
        self.fail_after = fail_after
        self.calls: list[dict] = []

    def sessions(self, **filters):
        self.calls.append(filters)
        for i, row in enumerate(self.rows):
            if self.fail_after is not None and i >= self.fail_after:
                raise DiditError("список подвис")
            yield row


@pytest.fixture()
def sessions(tmp_path) -> DiditSessionRepository:
    db = Database(tmp_path / "didit.db")
    db.initialize()
    return DiditSessionRepository(db)


def row(session_id, status="Approved", vendor="76561199000000001"):
    return {"session_id": session_id, "status": status, "vendor_data": vendor,
            "workflow_id": "wf-1", "created_at": "2026-09-30T10:00:00"}


def test_unseen_sessions_are_picked_up(sessions):
    """То, чего не донёс вебхук, добирается сверкой."""
    got = reconcile(FakeDidit([row("a"), row("b")]), sessions)

    assert got == {"seen": 2, "added": 2, "linked": 0, "failed": 0}
    assert sessions.get("a")["source"] == "reconcile"
    assert sessions.get("b")["vendor_data"] == "76561199000000001"


def test_already_known_sessions_are_not_counted_as_new(sessions):
    """`added` — это сигнал «вебхук не доходит». Он обязан быть честным."""
    sessions.upsert("a", vendor_data="76561199000000001", status="In Review",
                    source="webhook")

    got = reconcile(FakeDidit([row("a", status="Approved")]), sessions)

    assert got["seen"] == 1
    assert got["added"] == 0, "известная сессия не новая, даже если статус сменился"
    assert sessions.get("a")["status"] == "Approved", "но статус обязан обновиться"


def test_a_broken_listing_keeps_what_it_managed_to_read(sessions):
    """Список у Didit подвисает вразнобой.

    Оборвались на середине — записанное остаётся: половина окна лучше, чем
    ничего, а остальное доберётся следующим запуском.
    """
    got = reconcile(FakeDidit([row("a"), row("b"), row("c")], fail_after=2), sessions)

    assert got["failed"] == 1
    assert got["seen"] == 2
    assert sessions.get("a") is not None and sessions.get("b") is not None
    assert sessions.get("c") is None


def test_the_window_is_passed_as_a_date_filter(sessions):
    """Обход идёт по окну, а не по всему аккаунту: полный перебор дорогой.

    И `status` в фильтры попасть не должен — он вешает выдачу строк.
    """
    fake = FakeDidit([])
    reconcile(fake, sessions)

    assert fake.calls, "сверка обязана сходить в платформу"
    filters = fake.calls[0]
    assert "date_from" in filters
    assert "status" not in filters


def test_a_session_without_an_id_is_skipped(sessions):
    """Мусорная строка не должна ронять весь обход."""
    got = reconcile(FakeDidit([{"status": "Approved"}, row("ok")]), sessions)

    assert got["seen"] == 1
    assert sessions.get("ok") is not None


def test_a_session_without_vendor_data_gets_linked_from_the_questionnaire(sessions):
    """Связка восстанавливается из анкеты.

    `vendor_data` ставится только при создании, и у проверок, заведённых мимо
    панели, он пуст. SteamID64 при этом лежит в анкете — ровно как лежал в
    Sumsub. Без этого такие проверки навсегда остались бы ничьими.
    """
    steam = "76561198986445529"
    decision = {"questionnaire_responses": [{"sections": [{"items": [
        {"title": "SteamID64", "answer": {"value": steam}},
        {"title": "PayCash кошелёк", "answer": {"value": "koffem.pcash"}},
    ]}]}]}

    class WithQuestionnaire(FakeDidit):
        def decision(self, session_id):
            return decision

    got = reconcile(WithQuestionnaire([row("a", vendor=None)]), sessions)

    assert got["linked"] == 1
    stored = sessions.get("a")
    assert stored["vendor_data"] == steam
    assert stored["source"] == "questionnaire"


def test_an_account_id_in_the_questionnaire_is_normalised(sessions):
    """Игрок вписывает идентификатор как придётся, а MIXER отдаёт его в разном
    виде по контурам. Сходятся они только после приведения к SteamID64."""
    class WithAccountId(FakeDidit):
        def decision(self, session_id):
            return {"questionnaire_responses": [{"sections": [{"items": [
                {"title": "SteamID64", "answer": {"value": "153962250"}},
            ]}]}]}

    reconcile(WithAccountId([row("a", vendor=None)]), sessions)

    assert sessions.get("a")["vendor_data"] == "76561198114227978"


def test_an_unfilled_questionnaire_costs_no_request(sessions):
    """У «Not Started» анкеты ещё нет. Лишний запрос к подвисающему API не нужен."""
    class Counting(FakeDidit):
        asked = 0

        def decision(self, session_id):
            Counting.asked += 1
            return None

    reconcile(Counting([row("a", status="Not Started", vendor=None)]), sessions)

    assert Counting.asked == 0, "за решением незаполненной анкеты ходить незачем"
