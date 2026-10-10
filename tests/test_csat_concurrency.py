"""Конкурентность: ответ менеджера против закрытия, восстановление после
сбоя, доставка опросов с поколениями попыток.

Гонки воспроизводятся управляемыми точками (threading.Event внутри
поддельного адаптера), а не sleep.
"""
from __future__ import annotations

import http.client
import io
import threading
import urllib.error
from datetime import timedelta

import pytest

from app.services.csat import classify_send_error, vote_id
from app.services.tickets import CloseRefused, TicketClosedError
from tests.conftest import seed_ticket
from tests.csat_support import (  # noqa: F401 - env — фикстура
    as_superuser, close, discord_ticket, env, events, responses, survey_of,
)


def _ticket_row(client, ticket_id):
    with client.app.state.db.connect() as conn:
        return dict(conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,)).fetchone())


def _out_messages(client, ticket_id):
    return [m for m in client.app.state.service.tickets.get_messages(ticket_id) if m.direction == "out"]


def _start(target, *args):
    errors = []

    def run():
        try:
            target(*args)
        except Exception as exc:  # pragma: no cover - видно в assert ниже
            errors.append(exc)

    thread = threading.Thread(target=run)
    thread.start()
    return thread, errors


SENDERS = {
    "reply": lambda s, t, cm: s.reply(t, cm, "сейчас проверю"),
    "reply_media": lambda s, t, cm: s.reply_media(t, cm, b"img", "pic.png", "image/png", "вот"),
    "reply_script": lambda s, t, cm: s.reply_script(t, cm, "первая часть"),
}


# ------------------------------------------------------- ответ против закрытия
@pytest.mark.parametrize("kind", SENDERS)
def test_close_waits_for_a_reply_in_flight(env, kind):
    client, tg = env["client"], env["tg"]
    service = client.app.state.service
    cm_id = env["cm"]["id"]
    ticket = seed_ticket(client)
    tg.release = threading.Event()

    thread, errors = _start(SENDERS[kind], service, ticket.id, cm_id)
    assert tg.entered.wait(10)

    # Отправка висит в мессенджере — закрыть нельзя, и закрытие не теряется
    # молча: менеджер получает понятный отказ.
    with pytest.raises(CloseRefused) as refused:
        service.close(ticket.id, cm_id)
    assert refused.value.reason == "sending"
    api = close(client, ticket.id)
    assert api.status_code == 409 and "отправляется" in api.json()["detail"]
    assert _ticket_row(client, ticket.id)["status"] != "closed"

    tg.release.set()
    thread.join(10)
    assert errors == []
    assert _ticket_row(client, ticket.id)["status"] == "in_progress"

    closed = service.close(ticket.id, cm_id)
    assert closed.status == "closed"
    first_closed_at = closed.closed_at_utc
    assert service.close(ticket.id, cm_id).closed_at_utc == first_closed_at
    assert len(env["csat"].repo.for_ticket(ticket.id)) == 1


def test_reply_after_close_is_refused_before_anything_is_sent(env):
    client = env["client"]
    service = client.app.state.service
    ticket = seed_ticket(client)
    service.close(ticket.id, env["cm"]["id"])

    for send in SENDERS.values():
        with pytest.raises(TicketClosedError):
            send(service, ticket.id, env["cm"]["id"])
    assert env["tg"].sent == [] and env["tg"].media == []
    assert _ticket_row(client, ticket.id)["status"] == "closed"


def test_failed_send_releases_the_reservation(env):
    client, tg = env["client"], env["tg"]
    service = client.app.state.service
    ticket = seed_ticket(client)
    tg.send_error = urllib.error.URLError("нет сети")

    with pytest.raises(urllib.error.URLError):
        service.reply(ticket.id, env["cm"]["id"], "ответ")
    assert _ticket_row(client, ticket.id)["status"] == "open"
    assert service.close(ticket.id, env["cm"]["id"]).status == "closed"


def test_unconfirmed_send_is_recorded_and_still_releases(env):
    client, tg = env["client"], env["tg"]
    service = client.app.state.service
    ticket = seed_ticket(client)
    tg.send_error = TimeoutError()

    service.reply(ticket.id, env["cm"]["id"], "ответ")
    out = _out_messages(client, ticket.id)
    assert len(out) == 1 and out[0].external_message_id is None  # «не подтверждено»
    assert service.close(ticket.id, env["cm"]["id"]).status == "closed"


def test_reservation_of_a_dead_process_is_released_on_restart(env):
    """Процесс упал посреди отправки. Тикет не должен остаться незакрываемым,
    а поздний итог той отправки (если её поток всё же жив в чужом процессе)
    не должен открыть закрытый тикет."""
    client = env["client"]
    tickets = client.app.state.service.tickets
    cm_id = env["cm"]["id"]
    ticket = seed_ticket(client)
    op = tickets.begin_send(ticket.id, cm_id, owner="old-host:1:dead")

    with pytest.raises(CloseRefused):
        tickets.close(ticket.id, cm_id)
    assert tickets.recover_send_ops() == 1  # так делает web-процесс при старте
    assert tickets.close(ticket.id, cm_id) is True
    closed_at = _ticket_row(client, ticket.id)["closed_at_utc"]

    applied = tickets.finish_send(op, ticket.id, cm_id, text="поздний ответ", attachments=None,
                                  external_message_id="77")
    assert applied is False
    row = _ticket_row(client, ticket.id)
    assert (row["status"], row["closed_at_utc"]) == ("closed", closed_at)
    # Сообщение реально ушло человеку — в переписке оно есть.
    assert [m.text for m in _out_messages(client, ticket.id)] == ["поздний ответ"]


def test_expired_reservation_is_fenced_off(env):
    client = env["client"]
    tickets = client.app.state.service.tickets
    cm_id = env["cm"]["id"]
    ticket = seed_ticket(client)
    op = tickets.begin_send(ticket.id, cm_id)
    with client.app.state.db.connect() as conn:
        conn.execute("UPDATE ticket_send_ops SET lease_until_utc = '2000-01-01T00:00:00+00:00' WHERE id = ?", (op,))

    assert tickets.close(ticket.id, cm_id) is True
    assert tickets.finish_send(op, ticket.id, cm_id, text="x", attachments=None,
                               external_message_id=None) is False
    assert _ticket_row(client, ticket.id)["status"] == "closed"


def test_parallel_closes_create_one_survey_and_one_close_time(env):
    client = env["client"]
    service = client.app.state.service
    ticket = seed_ticket(client)
    barrier = threading.Barrier(5)
    results = []

    def go():
        barrier.wait()
        results.append(service.close(ticket.id, env["cm"]["id"]).closed_at_utc)

    threads = [threading.Thread(target=go) for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(set(results)) == 1
    assert len(env["csat"].repo.for_ticket(ticket.id)) == 1


def test_low_level_transitions_never_reopen_a_final_ticket(env):
    client = env["client"]
    tickets = client.app.state.service.tickets
    cm_id = env["cm"]["id"]
    for final in ("closed", "discarded"):
        ticket = seed_ticket(client, user_id=f"9{len(final)}", msg_id=final)
        tickets.claim(ticket.id, cm_id)
        with client.app.state.db.connect() as conn:
            conn.execute("UPDATE tickets SET status = ? WHERE id = ?", (final, ticket.id))
        tickets.set_status(ticket.id, "in_progress")
        tickets.release(ticket.id, cm_id)
        tickets.claim(ticket.id, cm_id + 1)
        assert _ticket_row(client, ticket.id)["status"] == final
        assert tickets.begin_send(ticket.id, cm_id) is None


# ------------------------------------------------------- доставка опроса
def _claim(env):
    now = env["clock"].now
    return env["csat"].repo.claim_deliveries(now.isoformat(), (now + timedelta(seconds=120)).isoformat())


def test_discord_card_created_before_a_crash_is_found_not_resent(env):
    """Карточка ушла в тред, процесс упал до записи `sent`. После перезапуска
    сверка находит её по кнопкам — второй карточки нет."""
    ticket = discord_ticket(env["client"])
    close(env["client"], ticket.id)
    [survey] = _claim(env)
    env["dc"].send_survey({"channel_id": 9001}, "card", survey["token"])  # «упали» после этого

    env["clock"].advance(minutes=3)
    env["csat"].run_once()

    after = survey_of(env, ticket.id)
    assert after["delivery_state"] == "sent" and after["message_id"] == "d-1"
    assert len(env["dc"].surveys) == 1
    assert {"delivery_unknown", "reconciled"} <= set(events(env, survey["id"]))


def test_discord_card_confirmed_absent_is_sent_once(env):
    ticket = discord_ticket(env["client"])
    close(env["client"], ticket.id)
    _claim(env)  # упали до отправки

    env["clock"].advance(minutes=3)
    env["csat"].run_once()   # unknown → сверка: карточки нет → pending
    env["csat"].run_once()   # отправка
    assert survey_of(env, ticket.id)["delivery_state"] == "sent"
    assert len(env["dc"].surveys) == 1


def test_discord_reconcile_failure_keeps_unknown(env):
    ticket = discord_ticket(env["client"])
    close(env["client"], ticket.id)
    _claim(env)
    env["dc"].find_error = urllib.error.URLError("нет сети")
    for _ in range(5):
        env["clock"].advance(minutes=3)
        env["csat"].run_once()
    after = survey_of(env, ticket.id)
    assert after["delivery_state"] == "unknown" and after["reconcile_attempts"] == 3
    assert env["dc"].surveys == []


def test_telegram_crash_mid_send_is_never_resent_automatically(env):
    ticket = seed_ticket(env["client"])
    close(env["client"], ticket.id)
    _claim(env)
    env["clock"].advance(minutes=3)
    env["csat"].run_once()
    env["clock"].advance(minutes=30)
    env["csat"].run_once()

    after = survey_of(env, ticket.id)
    assert after["delivery_state"] == "unknown" and after["expires_at_utc"]
    assert env["tg"].surveys == []


def test_stale_worker_cannot_overwrite_recovery(env):
    ticket = discord_ticket(env["client"])
    close(env["client"], ticket.id)
    [survey] = _claim(env)
    env["clock"].advance(minutes=3)
    env["csat"].repo.recover_stale_sending(env["clock"].now.isoformat(), lambda p: "2100-01-01T00:00:00+00:00")

    late = env["csat"].repo.mark_sent(survey["id"], survey["delivery_attempt_id"], message_id="zzz",
                                      sent_at="x", expires_at="y", now="z")
    assert late is False
    assert survey_of(env, ticket.id)["delivery_state"] == "unknown"


def test_two_queue_workers_never_take_the_same_survey(env):
    client = env["client"]
    for i in range(6):
        close(client, seed_ticket(client, user_id=str(300 + i), msg_id=f"q{i}").id)
    barrier = threading.Barrier(2)
    taken: list[list[int]] = []

    def worker():
        barrier.wait()
        taken.append([s["id"] for s in _claim(env)])

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not set(taken[0]) & set(taken[1])
    assert len(taken[0]) + len(taken[1]) == 6


def test_vote_before_delivery_is_confirmed_keeps_the_message_id(env):
    ticket = discord_ticket(env["client"])
    close(env["client"], ticket.id)
    [survey] = _claim(env)
    reply = env["csat"].discord_action("mixer_cup", vote_id(survey["token"], 4), "77", "9001", "i1")
    assert reply.kind == "ask_comment"

    assert env["csat"].repo.mark_sent(survey["id"], survey["delivery_attempt_id"], message_id="d-9",
                                      sent_at="2026-10-10T00:00:00+00:00",
                                      expires_at="2026-10-10T02:00:00+00:00", now="now")
    after = survey_of(env, ticket.id)
    assert (after["delivery_state"], after["message_id"], after["vote_state"]) == ("sent", "d-9", "voted")
    assert [r["score"] for r in responses(env)] == [4]


def test_disabling_during_send_lets_the_send_finish(env):
    client = env["client"]
    ticket = seed_ticket(client)
    close(client, ticket.id)
    [survey] = _claim(env)
    as_superuser(client)
    client.patch("/api/csat/settings", json={"enabled": False})

    assert env["csat"].repo.mark_sent(survey["id"], survey["delivery_attempt_id"], message_id="5",
                                      sent_at="2026-10-10T00:00:00+00:00",
                                      expires_at="2100-01-01T00:00:00+00:00", now="now")
    after = survey_of(env, ticket.id)
    assert (after["delivery_state"], after["vote_state"]) == ("sent", "awaiting")


def _http(code, body=b"{}"):
    return urllib.error.HTTPError("u", code, "err", {}, io.BytesIO(body))


@pytest.mark.parametrize("exc, expected", [
    (_http(429), "retry"),
    (urllib.error.URLError(ConnectionRefusedError()), "retry"),
    (urllib.error.URLError(TimeoutError()), "retry"),       # не соединились
    (_http(400), "failed"),
    (_http(403), "failed"),
    (_http(404), "failed"),
    (_http(500), "unknown"),
    (_http(502), "unknown"),
    (TimeoutError(), "unknown"),                             # таймаут чтения ответа
    (http.client.RemoteDisconnected("closed"), "unknown"),   # обрыв после отправки
    (ConnectionResetError(), "unknown"),
    (ValueError("bad json"), "unknown"),                     # ответ не разобрали
])
def test_send_errors_are_classified_by_what_is_known(exc, expected):
    assert classify_send_error(exc) == expected


def test_discord_5xx_after_post_is_resolved_by_reconciliation(env):
    env["dc"].fail_after_post = _http(502)
    ticket = discord_ticket(env["client"])
    close(env["client"], ticket.id)
    env["csat"].run_once()                       # unknown, сверка находит карточку
    after = survey_of(env, ticket.id)
    assert after["delivery_state"] == "sent" and len(env["dc"].surveys) == 1
