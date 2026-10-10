"""KPI и выплаты по регламенту §8.

Проверяем именно границы: цена ошибки здесь — деньги менеджера.
"""
from datetime import datetime, timedelta, timezone

import pytest

from app.services.kpi import evaluate, evaluate_ticket, payout, payout_share, warning_level
from app.services.payroll import summarize

START = datetime(2026, 8, 17, 10, 0, tzinfo=timezone.utc)


def _row(reaction_sec, follow_up_sec=None, closed_sec=None, ticket_id=1):
    def at(sec):
        return (START + timedelta(seconds=sec)).isoformat() if sec is not None else None

    return {
        "id": ticket_id,
        "ticket_code": f"D1708-{ticket_id:02d}",
        "started_at": START.isoformat(),
        "first_response_at_utc": at(reaction_sec),
        "follow_up_at": at(follow_up_sec),
        "closed_at_utc": at(closed_sec),
    }


def test_ticket_passes_when_both_deadlines_are_met():
    result = evaluate_ticket(_row(reaction_sec=120, follow_up_sec=300))
    assert result["passed"] is True
    assert result["reaction_seconds"] == 120
    assert result["resolution_seconds"] == 300


@pytest.mark.parametrize("reaction", [180, 179])
def test_three_minutes_exactly_still_counts(reaction):
    assert evaluate_ticket(_row(reaction_sec=reaction, follow_up_sec=300))["first_response_ok"]


def test_first_response_a_second_late_fails():
    result = evaluate_ticket(_row(reaction_sec=181, follow_up_sec=300))
    assert result["first_response_ok"] is False
    assert result["passed"] is False


@pytest.mark.parametrize("follow_up", [360, 359])
def test_six_minutes_exactly_still_counts(follow_up):
    assert evaluate_ticket(_row(reaction_sec=60, follow_up_sec=follow_up))["resolution_ok"]


def test_second_answer_a_second_late_fails():
    result = evaluate_ticket(_row(reaction_sec=60, follow_up_sec=361))
    assert result["resolution_ok"] is False
    assert result["passed"] is False


def test_closing_the_ticket_counts_as_the_final_answer():
    """Вопрос решён первым же ответом — второго сообщения не будет."""
    result = evaluate_ticket(_row(reaction_sec=60, follow_up_sec=None, closed_sec=200))
    assert result["passed"] is True
    assert result["resolution_seconds"] == 200


def test_single_answer_without_closing_fails_the_second_condition():
    result = evaluate_ticket(_row(reaction_sec=60))
    assert result["first_response_ok"] is True
    assert result["resolution_ok"] is False


def test_kpi_counts_percentage_and_reasons():
    rows = [
        _row(60, 300, ticket_id=1),    # ок
        _row(60, 300, ticket_id=2),    # ок
        _row(400, 500, ticket_id=3),   # провал первой реакции
        _row(60, 900, ticket_id=4),    # первая вовремя, решение опоздало
    ]
    kpi = evaluate(rows)
    assert kpi["total"] == 4
    assert kpi["passed"] == 2
    assert kpi["percent"] == 50.0
    assert kpi["failed_first_response"] == 1
    assert kpi["failed_resolution"] == 1
    assert [f["ticket_id"] for f in kpi["failures"]] == [3, 4]


def test_shift_without_tickets_has_no_kpi():
    """Ноль здесь означал бы провал, хотя вопросов просто не было."""
    assert evaluate([])["percent"] is None


@pytest.mark.parametrize(
    "percent,share",
    [(100.0, 1.0), (92.0, 1.0), (91.9, 0.75), (88.0, 0.75), (87.9, 0.5), (80.0, 0.5), (79.9, 0.0)],
)
def test_payout_tiers_follow_the_regulation(percent, share):
    assert payout_share(percent, below_share=0.0) == share


def test_shift_without_tickets_is_paid_in_full():
    assert payout_share(None, below_share=0.0) == 1.0


def test_high_load_bonus_is_added_on_top():
    money = payout(95.0, claimed=20, rate_rub=2000, below_share=0.0)
    assert money["high_load"] is True
    assert money["base_rub"] == 2000
    assert money["bonus_rub"] == 1000
    assert money["total_rub"] == 3000


def test_high_load_bonus_survives_a_failed_kpi():
    """Регламент называет доплату обязательной, а низкий KPI наказывается
    отдельно — предупреждениями, а не снятием доплаты."""
    money = payout(50.0, claimed=25, rate_rub=2000, below_share=0.0)
    assert money["sla_breach"] is True
    assert money["base_rub"] == 0
    assert money["bonus_rub"] == 1000
    assert money["total_rub"] == 1000


def test_nineteen_tickets_is_not_a_high_load_shift():
    assert payout(95.0, claimed=19, rate_rub=2000, below_share=0.0)["high_load"] is False


@pytest.mark.parametrize(
    "streak,level",
    [(0, None), (1, "warning"), (2, "final_warning"), (3, "termination"), (5, "termination")],
)
def test_warning_levels_follow_consecutive_breaches(streak, level):
    assert warning_level(streak) == level


def _shift(shift_id, cm_id, closed_at, percent, claimed=5, name="Анна"):
    return {
        "id": shift_id, "cm_id": cm_id, "display_name": name, "username": "anna",
        "opened_at_utc": closed_at, "closed_at_utc": closed_at, "auto_closed": False,
        "report": {
            "duration_seconds": 3600, "claimed": claimed, "answered": claimed, "closed": claimed,
            "avg_reaction_seconds": 100, "worst_reaction_seconds": 200,
            "kpi": {
                "total": 10, "passed": int(percent / 10), "percent": percent,
                "failed_first_response": 0, "failed_resolution": 0, "failures": [],
            },
        },
    }


def test_summary_counts_a_breach_streak_in_chronological_order():
    settings = {"rate_rub": 2000, "bonus_rub": 1000, "high_load_tickets": 20, "below_share": 0.0}
    # История приходит от новых к старым — серия должна считаться по времени.
    shifts = [
        _shift(3, 1, "2026-08-17T20:00:00+00:00", 70.0),
        _shift(2, 1, "2026-08-16T20:00:00+00:00", 75.0),
        _shift(1, 1, "2026-08-15T20:00:00+00:00", 95.0),
    ]
    cm = summarize(shifts, settings)["by_cm"][0]
    assert cm["consecutive_breaches"] == 2
    assert cm["warning"] == "final_warning"
    assert cm["payout_rub"] == 2000  # только первая смена оплачена полностью


def test_summary_streak_resets_after_a_good_shift():
    settings = {"rate_rub": 2000, "bonus_rub": 1000, "high_load_tickets": 20, "below_share": 0.0}
    shifts = [
        _shift(3, 1, "2026-08-17T20:00:00+00:00", 95.0),
        _shift(2, 1, "2026-08-16T20:00:00+00:00", 70.0),
        _shift(1, 1, "2026-08-15T20:00:00+00:00", 70.0),
    ]
    cm = summarize(shifts, settings)["by_cm"][0]
    assert cm["breaches"] == 2
    assert cm["consecutive_breaches"] == 0
    assert cm["warning"] is None


def test_summary_totals_add_up_across_managers():
    settings = {"rate_rub": 2000, "bonus_rub": 1000, "high_load_tickets": 20, "below_share": 0.0}
    result = summarize(
        [
            _shift(1, 1, "2026-08-17T20:00:00+00:00", 100.0, claimed=25),
            _shift(2, 2, "2026-08-17T20:00:00+00:00", 90.0, claimed=4, name="Борис"),
        ],
        settings,
    )
    assert result["totals"]["shifts"] == 2
    assert result["totals"]["cms"] == 2
    assert result["totals"]["high_load_shifts"] == 1
    # 2000 + 1000 за нагрузку, плюс 75% от 2000 у второго.
    assert result["totals"]["payout_rub"] == 4500
    assert result["totals"]["kpi_percent"] == 95.0
