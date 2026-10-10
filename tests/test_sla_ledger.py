"""Журнал SLA и гибкие срезы статистики."""
from datetime import datetime, timedelta, timezone

from app.services.sla_analytics import breakdown, compare, heatmap, histogram, previous_window, totals
from tests.conftest import SUPERUSER, SUPERUSER_PASSWORD, login, seed_ticket, use_recording_adapter

CM_PASSWORD = "cm-password-123"
NOW = datetime.now(timezone.utc)


def _make_cm(client, username, name):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    res = client.post("/api/cms", json={"username": username, "password": CM_PASSWORD, "display_name": name})
    client.post("/api/auth/logout")
    return res.json()["id"]


def _ticket(client, user_id, *, reaction=60, follow_up=200, answer=True,
            topic="finance", tournament="mixer_cup", platform="telegram"):
    """Обращение с заданными таймингами и разрезами.

    Разрезы проставляются ПОСЛЕ ответов: подмена платформы до отправки увела бы
    ответ в несуществующий адаптер Discord, и сообщений бы просто не было.
    """
    ticket = seed_ticket(client, user_id=user_id, msg_id=f"m{user_id}")
    client.post(f"/api/tickets/{ticket.id}/claim")
    if answer:
        assert client.post(f"/api/tickets/{ticket.id}/reply", json={"text": "первый"}).status_code == 200
        assert client.post(f"/api/tickets/{ticket.id}/reply", json={"text": "второй"}).status_code == 200

    started = NOW - timedelta(minutes=40)
    first = started + timedelta(seconds=reaction)
    second = started + timedelta(seconds=follow_up)
    with client.app.state.db.connect() as conn:
        conn.execute(
            "UPDATE tickets SET created_at_utc = ?, escalated_at_utc = NULL, claimed_at_utc = ?,"
            " topic = ?, tournament = ?, platform = ?,"
            " first_response_at_utc = CASE WHEN ? THEN ? ELSE NULL END WHERE id = ?",
            (started.isoformat(), started.isoformat(), topic, tournament, platform,
             1 if answer else 0, first.isoformat(), ticket.id),
        )
        if answer:
            ids = [r["id"] for r in conn.execute(
                "SELECT id FROM ticket_messages WHERE ticket_id = ? AND direction = 'out' ORDER BY id",
                (ticket.id,)).fetchall()]
            for message_id, at in zip(ids, (first, second)):
                conn.execute("UPDATE ticket_messages SET created_at_utc = ? WHERE id = ?",
                             (at.isoformat(), message_id))
    return ticket


def _shift(client, build):
    client.post("/api/shift/open")
    with client.app.state.db.connect() as conn:
        conn.execute("UPDATE cm_shifts SET opened_at_utc = ? WHERE closed_at_utc IS NULL",
                     ((NOW - timedelta(hours=3)).isoformat(),))
    build()
    return client.post("/api/shift/close").json()["shift"]


def test_ledger_records_every_verdict(client):
    _make_cm(client, "anna", "Анна")
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD, shift=False)

    _shift(client, lambda: (
        _ticket(client, "1", reaction=60, follow_up=200),      # в SLA
        _ticket(client, "2", reaction=200, follow_up=300),      # провал только реакции
        _ticket(client, "3", reaction=60, follow_up=900),      # провал решения
        _ticket(client, "4", reaction=400, follow_up=900),     # провал обоих
        _ticket(client, "5", answer=False),                    # взяли и не ответили
    ))

    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    rows = client.get("/api/stats/sla/tickets?period=week").json()["tickets"]
    verdicts = {row["verdict"] for row in rows}
    assert verdicts == {"passed", "failed_first", "failed_resolution", "failed_both", "unanswered"}
    assert len(rows) == 5


def test_unanswered_stays_out_of_kpi_but_visible(client):
    """Взял и бросил не должно улучшать KPI — но и портить его молча тоже."""
    _make_cm(client, "anna", "Анна")
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD, shift=False)

    shift = _shift(client, lambda: (
        _ticket(client, "1", reaction=60, follow_up=200),
        _ticket(client, "2", answer=False),
    ))
    assert shift["report"]["kpi"]["total"] == 1
    assert shift["report"]["kpi"]["percent"] == 100.0

    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    data = client.get("/api/stats/sla?period=week").json()
    assert data["totals"]["tickets"] == 2
    assert data["totals"]["answered"] == 1
    assert data["totals"]["unanswered"] == 1
    assert data["totals"]["kpi_percent"] == 100.0


def test_borderline_marks_tickets_that_barely_made_it(client):
    _make_cm(client, "anna", "Анна")
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD, shift=False)
    _shift(client, lambda: (
        _ticket(client, "1", reaction=170, follow_up=200),   # впритык по реакции
        _ticket(client, "2", reaction=20, follow_up=100),    # с запасом
    ))

    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    assert client.get("/api/stats/sla?period=week").json()["totals"]["borderline"] == 1
    tight = client.get("/api/stats/sla/tickets?period=week&borderline=1").json()["tickets"]
    assert [t["reaction_seconds"] for t in tight] == [170]


def test_filters_narrow_the_slice(client):
    _make_cm(client, "anna", "Анна")
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD, shift=False)
    _shift(client, lambda: (
        _ticket(client, "1", topic="finance", tournament="mixer_cup", platform="telegram"),
        _ticket(client, "2", topic="gameplay", tournament="super_mixer", platform="discord"),
        _ticket(client, "3", topic="finance", tournament="super_mixer", platform="discord"),
    ))

    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    by_topic = client.get("/api/stats/sla/tickets?period=week&topics=finance").json()["tickets"]
    assert len(by_topic) == 2
    both = client.get(
        "/api/stats/sla/tickets?period=week&topics=finance&tournaments=super_mixer"
    ).json()["tickets"]
    assert len(both) == 1
    assert client.get("/api/stats/sla?period=week&verdicts=passed").json()["totals"]["tickets"] == 3


def test_grouping_switches_the_breakdown(client):
    _make_cm(client, "anna", "Анна")
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD, shift=False)
    _shift(client, lambda: (
        _ticket(client, "1", topic="finance", platform="telegram"),
        _ticket(client, "2", topic="finance", platform="discord"),
        _ticket(client, "3", topic="gameplay", platform="discord"),
    ))

    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    topics = client.get("/api/stats/sla?period=week&group=topic").json()["breakdown"]
    assert {row["key"]: row["count"] for row in topics} == {"finance": 2, "gameplay": 1}
    platforms = client.get("/api/stats/sla?period=week&group=platform").json()["breakdown"]
    assert {row["key"]: row["count"] for row in platforms} == {"telegram": 1, "discord": 2}
    assert client.get("/api/stats/sla?period=week&group=nonsense").status_code == 400


def test_the_journal_is_closed_to_managers(client):
    """Журнал SLA — раздел супервайзера: в нём видны чужие оценки и выплаты."""
    anna = _make_cm(client, "anna", "Анна")
    _make_cm(client, "boris", "Борис")
    use_recording_adapter(client)

    login(client, "anna", CM_PASSWORD, shift=False)
    _shift(client, lambda: _ticket(client, "1"))

    login(client, "boris", CM_PASSWORD, shift=False)
    assert client.get(f"/api/stats/sla?period=week&cm_ids={anna}").status_code == 403


def test_csv_export_carries_the_filtered_rows(client):
    _make_cm(client, "anna", "Анна")
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD, shift=False)
    _shift(client, lambda: (
        _ticket(client, "1", reaction=60, topic="finance"),
        _ticket(client, "2", reaction=200, follow_up=300, topic="gameplay"),
    ))

    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    res = client.get("/api/stats/sla/export?period=week&verdicts=failed_first")
    assert res.status_code == 200
    assert "text/csv" in res.headers["content-type"]
    body = res.text
    assert body.startswith("﻿")  # BOM, иначе Excel покажет кракозябры
    lines = [line for line in body.strip().splitlines() if line]
    assert len(lines) == 2  # заголовок и одна строка
    assert "Провал первой реакции" in lines[1]


def test_custom_period_and_bad_dates(client):
    _make_cm(client, "anna", "Анна")
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD, shift=False)
    _shift(client, lambda: _ticket(client, "1"))

    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    # Берём диапазон с запасом в сутки: смена закрывается «сейчас», и на
    # границе суток узкий диапазон зависел бы от времени прогона.
    since = (NOW - timedelta(days=1)).strftime("%Y-%m-%d")
    until = (NOW + timedelta(days=1)).strftime("%Y-%m-%d")
    ok = client.get(f"/api/stats/sla?period=custom&since={since}&until={until}")
    assert ok.status_code == 200
    assert ok.json()["totals"]["tickets"] == 1

    assert client.get("/api/stats/sla?period=custom&since=2026-01-01").status_code == 400
    assert client.get("/api/stats/sla?period=custom&since=вчера&until=сегодня").status_code == 400
    assert client.get(
        "/api/stats/sla?period=custom&since=2026-05-05&until=2026-05-01"
    ).status_code == 400


def test_rebuild_fills_the_ledger_for_older_shifts(client):
    """Смены, закрытые до появления журнала, не должны выпасть из статистики."""
    _make_cm(client, "anna", "Анна")
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD, shift=False)
    _shift(client, lambda: _ticket(client, "1"))

    with client.app.state.db.connect() as conn:
        conn.execute("DELETE FROM ticket_sla")

    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    assert client.get("/api/stats/sla?period=week").json()["totals"]["tickets"] == 0
    assert client.post("/api/stats/sla/rebuild").json()["rows"] == 1
    assert client.get("/api/stats/sla?period=week").json()["totals"]["tickets"] == 1


def test_rebuild_is_idempotent(client):
    _make_cm(client, "anna", "Анна")
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD, shift=False)
    _shift(client, lambda: _ticket(client, "1"))

    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    client.post("/api/stats/sla/rebuild")
    client.post("/api/stats/sla/rebuild")
    assert client.get("/api/stats/sla?period=week").json()["totals"]["tickets"] == 1


def test_rebuild_is_superuser_only(client):
    _make_cm(client, "anna", "Анна")
    login(client, "anna", CM_PASSWORD, shift=False)
    assert client.post("/api/stats/sla/rebuild").status_code == 403


# --- чистые функции агрегатов -------------------------------------------

def _row(**over):
    row = {
        "cm_id": 1, "verdict": "passed", "borderline": 0, "reaction_seconds": 60,
        "resolution_seconds": 200, "topic": "finance", "tournament": "mixer_cup",
        "first_response_at_utc": "2026-08-17T09:30:00+00:00",
        "started_at_utc": "2026-08-17T09:29:00+00:00",
    }
    row.update(over)
    return row


def test_totals_use_median_alongside_average():
    rows = [_row(reaction_seconds=10), _row(reaction_seconds=20), _row(reaction_seconds=3000)]
    result = totals(rows)
    assert result["avg_reaction_seconds"] == 1010   # среднее уводит один выброс
    assert result["median_reaction_seconds"] == 20  # медиана держится за типичный случай


def test_breakdown_reports_kpi_inside_each_slice():
    rows = [
        _row(topic="finance", verdict="passed"),
        _row(topic="finance", verdict="failed_first"),
        _row(topic="gameplay", verdict="passed"),
    ]
    result = {item["key"]: item for item in breakdown(rows, "topic")}
    assert result["finance"]["count"] == 2
    assert result["finance"]["kpi_percent"] == 50.0
    assert result["gameplay"]["kpi_percent"] == 100.0


def test_histogram_marks_buckets_beyond_the_sla():
    bars = histogram([_row(reaction_seconds=10), _row(reaction_seconds=1200)])
    assert sum(bar["count"] for bar in bars) == 2
    assert bars[0]["over_sla"] is False
    assert bars[-1]["over_sla"] is True


def test_heatmap_uses_the_report_timezone():
    """09:30 UTC — это 12 часов по московскому времени, а не 9."""
    cells = heatmap([_row()], tz_offset=3)
    assert cells[0]["hour"] == 12
    assert cells[0]["weekday_label"] == "Пн"


def test_previous_window_mirrors_the_selected_span():
    since, until = previous_window("2026-08-11T00:00:00+00:00", "2026-08-18T00:00:00+00:00")
    assert since.startswith("2026-08-04")
    assert until.startswith("2026-08-11")


def test_comparison_reports_deltas_in_points():
    delta = compare({"kpi_percent": 88.0, "tickets": 10}, {"kpi_percent": 83.8, "tickets": 12})
    assert delta["kpi_percent"]["delta"] == 4.2
    assert delta["tickets"]["delta"] == -2


def test_statistics_counts_the_shift_in_progress(client):
    """Смена ещё идёт — статистика уже должна показывать её работу.

    Строки журнала пишутся при закрытии смены, и раздел статистики оставался
    пустым всю смену: со стороны это выглядит как «ничего не считается».
    """
    _make_cm(client, "anna", "Анна")
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD, shift=False)

    client.post("/api/shift/open")
    with client.app.state.db.connect() as conn:
        conn.execute("UPDATE cm_shifts SET opened_at_utc = ? WHERE closed_at_utc IS NULL",
                     ((NOW - timedelta(hours=3)).isoformat(),))
    _ticket(client, "1", reaction=60, follow_up=200)
    _ticket(client, "2", reaction=400, follow_up=900)
    # Смену НЕ закрываем.

    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    data = client.get("/api/stats/sla?period=week").json()
    assert data["totals"]["tickets"] == 2, "идущая смена обязана попадать в сводку"
    assert data["totals"]["kpi_percent"] == 50.0

    rows = client.get("/api/stats/sla/tickets?period=week").json()["tickets"]
    assert {row["verdict"] for row in rows} == {"passed", "failed_both"}


def test_the_shift_in_progress_is_not_counted_twice(client):
    """Пересчёт идёт на каждый показ — повторный запрос не должен удваивать."""
    _make_cm(client, "anna", "Анна")
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD, shift=False)

    client.post("/api/shift/open")
    with client.app.state.db.connect() as conn:
        conn.execute("UPDATE cm_shifts SET opened_at_utc = ? WHERE closed_at_utc IS NULL",
                     ((NOW - timedelta(hours=3)).isoformat(),))
    _ticket(client, "1", reaction=60, follow_up=200)

    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    first = client.get("/api/stats/sla?period=week").json()["totals"]["tickets"]
    second = client.get("/api/stats/sla?period=week").json()["totals"]["tickets"]
    assert first == second == 1


# --- смена нормативов не должна переписывать историю ----------------------

def test_changing_thresholds_reprices_without_losing_tickets(client):
    """Норматив меняет вердикт, а не состав отчёта.

    Раньше правка порога звала пересборку, а та собирала журнал заново из
    сегодняшнего состояния тикетов. Обращения, успевшие стать перенесёнными,
    из выборки выпадали и исчезали из закрытых смен вместе с вердиктами. Один
    такой прогон стёр 25 обращений и сдвинул KPI, по которому платят деньги.
    """
    _make_cm(client, "anna", "Анна")
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD, shift=False)

    _shift(client, lambda: (
        _ticket(client, "1", reaction=60, follow_up=200),
        _ticket(client, "2", reaction=120, follow_up=300),
    ))

    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    before = client.get("/api/stats/sla/tickets?period=week").json()["tickets"]
    assert [row["verdict"] for row in before] == ["passed", "passed"]

    # Пока строки лежат в журнале, обращения уезжают на другую смену — ровно то,
    # из-за чего они выпадали из пересборки.
    with client.app.state.db.connect() as conn:
        conn.execute("UPDATE tickets SET carried_over_at_utc = ?", (NOW.isoformat(),))

    res = client.patch("/api/stats/payroll-settings", json={"first_response_seconds": 90})
    assert res.status_code == 200

    after = client.get("/api/stats/sla/tickets?period=week").json()["tickets"]
    assert len(after) == 2, "обращения обязаны остаться в отчёте"
    # 60 с укладывается в новый порог, 120 — уже нет.
    assert sorted(row["verdict"] for row in after) == ["failed_first", "passed"]
    assert sorted(row["reaction_seconds"] for row in after) == [60, 120], "секунды — факт, их не пересчитывают"


def test_rebuild_only_adds_missing_shifts(client):
    """Пересборка дополняет журнал, но не переписывает уже записанные смены."""
    from app.services.sla_ledger import rebuild

    _make_cm(client, "anna", "Анна")
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD, shift=False)
    _shift(client, lambda: _ticket(client, "1", reaction=60, follow_up=200))

    ledger = client.app.state.ticket_sla
    before = ledger.scored_rows()
    assert len(before) == 1

    with client.app.state.db.connect() as conn:
        conn.execute("UPDATE tickets SET carried_over_at_utc = ?", (NOW.isoformat(),))

    written = rebuild(ledger, client.app.state.service.tickets, client.app.state.cm_shifts)
    assert written == 0, "смена уже в журнале — трогать её нечем"
    assert len(ledger.scored_rows()) == 1, "строка на месте"
