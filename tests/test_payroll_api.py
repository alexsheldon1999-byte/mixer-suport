"""Раздел статистики: KPI и выплаты по закрытым сменам через API."""
from datetime import datetime, timedelta, timezone

from tests.conftest import SUPERUSER, SUPERUSER_PASSWORD, login, seed_ticket, use_recording_adapter

CM_PASSWORD = "cm-password-123"
NOW = datetime.now(timezone.utc)


def _make_cm(client, username, name):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    res = client.post("/api/cms", json={"username": username, "password": CM_PASSWORD, "display_name": name})
    client.post("/api/auth/logout")
    return res.json()["id"]


def _set_payroll(client, **over):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    payload = {"rate_rub": 2000, "bonus_rub": 1000, "high_load_tickets": 20, "below_share": 0.0}
    payload.update(over)
    assert client.patch("/api/stats/payroll-settings", json=payload).status_code == 200
    client.post("/api/auth/logout")


def _work(client, user_id, msg_id, *, reaction_seconds, follow_up_seconds):
    """Провести обращение и выставить ему нужные тайминги.

    Расставляем время руками: KPI держится на секундах, и ждать их в тесте
    было бы и медленно, и ненадёжно.
    """
    ticket = seed_ticket(client, user_id=user_id, msg_id=msg_id)
    client.post(f"/api/tickets/{ticket.id}/claim")
    client.post(f"/api/tickets/{ticket.id}/reply", json={"text": "первый ответ"})
    client.post(f"/api/tickets/{ticket.id}/reply", json={"text": "второй ответ"})

    started = NOW - timedelta(minutes=30)
    first = started + timedelta(seconds=reaction_seconds)
    follow = started + timedelta(seconds=follow_up_seconds)
    with client.app.state.db.connect() as conn:
        conn.execute(
            "UPDATE tickets SET created_at_utc = ?, escalated_at_utc = NULL, first_response_at_utc = ? "
            "WHERE id = ?",
            (started.isoformat(), first.isoformat(), ticket.id),
        )
        ids = [
            row["id"] for row in conn.execute(
                "SELECT id FROM ticket_messages WHERE ticket_id = ? AND direction = 'out' ORDER BY id",
                (ticket.id,),
            ).fetchall()
        ]
        conn.execute("UPDATE ticket_messages SET created_at_utc = ? WHERE id = ?", (first.isoformat(), ids[0]))
        conn.execute("UPDATE ticket_messages SET created_at_utc = ? WHERE id = ?", (follow.isoformat(), ids[1]))
    return ticket


def _shift_with(client, tickets):
    """Открыть смену, провести обращения, закрыть — вернуть отчёт."""
    client.post("/api/shift/open")
    with client.app.state.db.connect() as conn:
        conn.execute("UPDATE cm_shifts SET opened_at_utc = ? WHERE closed_at_utc IS NULL",
                     ((NOW - timedelta(hours=2)).isoformat(),))
    for kwargs in tickets:
        _work(client, **kwargs)
    return client.post("/api/shift/close").json()["shift"]["report"]


def test_kpi_lands_in_the_shift_report(client):
    _make_cm(client, "anna", "Анна")
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD, shift=False)

    report = _shift_with(client, [
        dict(user_id="1", msg_id="m1", reaction_seconds=60, follow_up_seconds=300),   # в SLA
        dict(user_id="2", msg_id="m2", reaction_seconds=400, follow_up_seconds=500),  # провал реакции
    ])

    assert report["kpi"]["total"] == 2
    assert report["kpi"]["passed"] == 1
    assert report["kpi"]["percent"] == 50.0
    assert report["kpi"]["failed_first_response"] == 1
    # Провалы названы поимённо — иначе разбор смены превращается в поиск вслепую.
    assert len(report["kpi"]["failures"]) == 1


def test_stats_show_kpi_and_payout(client):
    _make_cm(client, "anna", "Анна")
    _set_payroll(client)
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD, shift=False)
    _shift_with(client, [
        dict(user_id="1", msg_id="m1", reaction_seconds=60, follow_up_seconds=300),
        dict(user_id="2", msg_id="m2", reaction_seconds=400, follow_up_seconds=500),
    ])

    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    data = client.get("/api/stats/shifts?period=week").json()

    assert data["totals"]["shifts"] == 1
    assert data["totals"]["kpi_percent"] == 50.0
    # KPI ниже 80% — смена не оплачивается и считается нарушением SLA.
    assert data["totals"]["payout_rub"] == 0
    assert data["totals"]["breach_shifts"] == 1
    row = data["shifts"][0]
    assert row["display_name"] == "Анна"
    assert row["payout"]["sla_breach"] is True
    assert data["by_cm"][0]["warning"] == "warning"


def test_full_kpi_shift_is_paid_in_full(client):
    _make_cm(client, "anna", "Анна")
    _set_payroll(client)
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD, shift=False)
    _shift_with(client, [
        dict(user_id="1", msg_id="m1", reaction_seconds=60, follow_up_seconds=120),
        dict(user_id="2", msg_id="m2", reaction_seconds=90, follow_up_seconds=200),
    ])

    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    data = client.get("/api/stats/shifts?period=week").json()
    assert data["totals"]["kpi_percent"] == 100.0
    assert data["totals"]["payout_rub"] == 2000
    assert data["by_cm"][0]["warning"] is None


def test_the_section_is_closed_to_managers(client):
    """Раздел показывает KPI и выплаты по всем — это дело супервайзера.

    Свою работу менеджер видит в отчёте при сдаче смены, а не здесь.
    """
    _make_cm(client, "anna", "Анна")
    _set_payroll(client)
    use_recording_adapter(client)

    login(client, "anna", CM_PASSWORD, shift=False)
    _shift_with(client, [dict(user_id="1", msg_id="m1", reaction_seconds=60, follow_up_seconds=120)])

    for path in (
        "/api/stats/shifts?period=week",
        "/api/stats/sla?period=week",
        "/api/stats/sla/tickets?period=week",
        "/api/stats/sla/export?period=week",
        "/api/stats/sla/options",
        "/api/stats/engagement?period=week",
        "/api/stats/payroll-settings",
    ):
        assert client.get(path).status_code == 403, path

    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    assert client.get("/api/stats/shifts?period=week").json()["totals"]["shifts"] == 1


def test_payroll_settings_are_superuser_only(client):
    _make_cm(client, "anna", "Анна")
    login(client, "anna", CM_PASSWORD, shift=False)
    denied = client.patch("/api/stats/payroll-settings", json={
        "rate_rub": 999, "bonus_rub": 0, "high_load_tickets": 20, "below_share": 0,
    })
    assert denied.status_code == 403
    # И читать тоже: правила живут в разделе статистики, а он у супервайзера.
    assert client.get("/api/stats/payroll-settings").status_code == 403


def test_unknown_period_is_rejected(client):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    assert client.get("/api/stats/shifts?period=century").status_code == 400


# ------------------------------------------------ настраиваемые пороги SLA/KPI
def test_sla_thresholds_change_the_verdict(client):
    """Обращение с реакцией в 240 секунд — провал по регламенту и норма, если
    супервайзер поднял порог до пяти минут. Иначе настройка ничего не решает."""
    _make_cm(client, "anna", "Анна")
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD, shift=False)

    report = _shift_with(client, [
        dict(user_id="1", msg_id="m1", reaction_seconds=240, follow_up_seconds=300),
    ])
    assert report["kpi"]["percent"] == 0.0, "по регламенту три минуты — это провал"

    # Ту же работу повторяет второй менеджер, но уже по новым порогам: вход тем
    # же человеком заново отобрал бы у него сессию (одно устройство на аккаунт).
    _make_cm(client, "boris", "Борис")
    _set_payroll(client, first_response_seconds=300, resolution_seconds=600)
    login(client, "boris", CM_PASSWORD, shift=False)
    report = _shift_with(client, [
        dict(user_id="2", msg_id="m2", reaction_seconds=240, follow_up_seconds=300),
    ])
    assert report["kpi"]["percent"] == 100.0, "с порогом в пять минут это норма"


def test_changing_thresholds_rebuilds_the_journal(client):
    """Старые вердикты в журнале обязаны пересчитаться: иначе рядом с новыми
    правилами висела бы оценка по старым, и цифры бы не сходились."""
    _make_cm(client, "anna", "Анна")
    use_recording_adapter(client)
    login(client, "anna", CM_PASSWORD, shift=False)
    _shift_with(client, [
        dict(user_id="1", msg_id="m1", reaction_seconds=240, follow_up_seconds=300),
    ])

    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    before = client.get("/api/stats/sla/tickets?period=week").json()["tickets"]
    assert [t["verdict"] for t in before] == ["failed_first"]

    res = client.patch("/api/stats/payroll-settings", json={"first_response_seconds": 300})
    assert res.status_code == 200
    assert res.json()["rebuilt_rows"] == 1, "журнал должен пересобраться сам"

    after = client.get("/api/stats/sla/tickets?period=week").json()["tickets"]
    assert [t["verdict"] for t in after] == ["passed"]


def test_payout_scale_is_configurable(client):
    """Шкала выплаты берётся из настроек: KPI 90% при поднятой планке должен
    оплачиваться иначе, чем по регламенту."""
    _make_cm(client, "anna", "Анна")
    use_recording_adapter(client)
    _set_payroll(client, rate_rub=1000, payout_tiers=[{"percent": 95, "share": 1.0}])

    login(client, "anna", CM_PASSWORD, shift=False)
    _shift_with(client, [
        dict(user_id="1", msg_id="m1", reaction_seconds=60, follow_up_seconds=300),
        dict(user_id="2", msg_id="m2", reaction_seconds=400, follow_up_seconds=500),
    ])  # KPI = 50%

    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    row = client.get("/api/stats/shifts?period=week").json()["shifts"][0]
    assert row["kpi_percent"] == 50.0
    assert row["payout"]["share"] == 0.0, "ниже единственной ступени — доля по below_share"


def test_borderline_margin_cannot_swallow_the_whole_threshold(client):
    """Запас «впритык» больше самого порога сделал бы пограничным вообще всё."""
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    res = client.patch(
        "/api/stats/payroll-settings",
        json={"first_response_seconds": 180, "borderline_seconds": 200},
    )
    assert res.status_code == 400


def test_partial_update_keeps_the_rest(client):
    """Панель старой сборки шлёт только ставку — пороги SLA обязаны выжить."""
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    client.patch("/api/stats/payroll-settings", json={"first_response_seconds": 240})
    client.patch("/api/stats/payroll-settings", json={"rate_rub": 3000})

    settings = client.get("/api/stats/payroll-settings").json()
    assert settings["first_response_seconds"] == 240
    assert settings["rate_rub"] == 3000


def test_engagement_benchmark_is_configurable(client):
    """Эталон отклика на проверку вовлечённости — тоже оценка работы человека,
    и три минуты в нём не догма."""
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    assert client.get("/api/stats/engagement?period=week").json()["totals"]["target_seconds"] == 180

    client.patch("/api/stats/payroll-settings", json={"engagement_target_seconds": 120})
    assert client.get("/api/stats/engagement?period=week").json()["totals"]["target_seconds"] == 120


def test_payout_scale_keeps_its_shape_through_the_api(client):
    """Шкала отдаётся полями «порог — доля», а не парой чисел.

    Безымянный массив панель показывала как «от undefined% — NaN% смены», а при
    сохранении сервер отвергал запрос целиком — вместе со ступенями не
    применялись и пороги SLA.
    """
    login(client, SUPERUSER, SUPERUSER_PASSWORD)

    settings = client.get("/api/stats/payroll-settings").json()
    assert settings["payout_tiers"][0] == {"percent": 92.0, "share": 1.0}

    res = client.patch("/api/stats/payroll-settings", json={
        "first_response_seconds": 240,
        "payout_tiers": [{"percent": 95, "share": 1.0}, {"percent": 90, "share": 0.5}],
    })
    assert res.status_code == 200

    saved = client.get("/api/stats/payroll-settings").json()
    assert saved["payout_tiers"] == [
        {"percent": 95.0, "share": 1.0},
        {"percent": 90.0, "share": 0.5},
    ]
    assert saved["first_response_seconds"] == 240, "пороги обязаны сохраниться вместе со шкалой"
