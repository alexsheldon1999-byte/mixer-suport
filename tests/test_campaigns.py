"""Кампания как второй уровень оси контуров.

Турниров стало три, и над ними появилась кампания — компания, под эгидой
которой турнир идёт. У PARI их два, у Winline один. Выбор кампании в шапке
означает выбор сразу всех её турниров, поэтому фильтр по контуру перестал быть
одним значением и стал набором — это и проверяется.
"""
import pytest

from app.services.tournaments import (
    ALL_TOURNAMENTS, CAMPAIGNS, CAMPAIGN_TOURNAMENTS, TOURNAMENTS,
    campaign_of, normalize_scope,
)
from app.storage.db import scope_sql
from tests.conftest import SUPERUSER, SUPERUSER_PASSWORD, login, seed_ticket


# --- сама ось ------------------------------------------------------------

def test_every_tournament_belongs_to_exactly_one_campaign():
    """Иначе выбор кампании либо потеряет турнир, либо покажет его дважды."""
    owners = [c for ids in CAMPAIGN_TOURNAMENTS.values() for c in ids]
    assert sorted(owners) == sorted(TOURNAMENTS), "турниры и разбивка разошлись"
    assert len(owners) == len(set(owners)), "турнир числится в двух кампаниях"
    assert set(CAMPAIGN_TOURNAMENTS) == set(CAMPAIGNS), "кампания без названия"


def test_a_campaign_selects_all_of_its_tournaments():
    assert normalize_scope("pari", allow_all=False) == ("mixer_cup", "pari_super_mixer")
    assert normalize_scope("winline", allow_all=False) == ("super_mixer",)


def test_a_tournament_narrows_to_itself():
    assert normalize_scope("mixer_cup", allow_all=False) == ("mixer_cup",)
    assert normalize_scope("pari_super_mixer", allow_all=False) == ("pari_super_mixer",)


def test_the_combined_view_stays_superuser_only():
    assert normalize_scope(ALL_TOURNAMENTS, allow_all=True) is None
    with pytest.raises(ValueError):
        normalize_scope(ALL_TOURNAMENTS, allow_all=False)


def test_an_unknown_value_is_refused():
    """Опечатка в параметре не должна молча превращаться в «показать всё»."""
    with pytest.raises(ValueError):
        normalize_scope("pari_mixer", allow_all=True)


def test_two_super_mixers_are_told_apart_by_brand():
    """Названия без бренда совпадают, и в уведомлении их было бы не различить."""
    assert campaign_of("super_mixer") == "winline"
    assert campaign_of("pari_super_mixer") == "pari"
    assert TOURNAMENTS["super_mixer"] != TOURNAMENTS["pari_super_mixer"]


# --- перевод набора в SQL ------------------------------------------------

def test_one_contour_is_still_compared_by_equality():
    assert scope_sql("t.tournament", ("mixer_cup",)) == ("t.tournament = ?", ["mixer_cup"])


def test_several_contours_become_an_in_clause():
    clause, params = scope_sql("tournament", ("mixer_cup", "pari_super_mixer"))
    assert clause == "tournament IN (?,?)"
    assert params == ["mixer_cup", "pari_super_mixer"]


def test_a_bare_string_is_not_torn_into_characters():
    """Строка — тоже последовательность: без этой ветки «super_mixer» уходил бы
    в запрос одиннадцатью параметрами по букве."""
    assert scope_sql("tournament", "super_mixer") == ("tournament = ?", ["super_mixer"])


# --- сквозная проверка через API -----------------------------------------

def test_a_campaign_shows_both_of_its_tournaments_and_only_them(client):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    seed_ticket(client, user_id="1", msg_id="m1", tournament="mixer_cup")
    seed_ticket(client, user_id="2", msg_id="m2", tournament="pari_super_mixer")
    seed_ticket(client, user_id="3", msg_id="m3", tournament="super_mixer")

    def contours(scope):
        rows = client.get("/api/tickets", params={"tournament": scope}).json()["tickets"]
        return sorted({row["tournament"] for row in rows})

    assert contours("pari") == ["mixer_cup", "pari_super_mixer"]
    assert contours("winline") == ["super_mixer"]
    assert contours("pari_super_mixer") == ["pari_super_mixer"]
    assert contours(ALL_TOURNAMENTS) == ["mixer_cup", "pari_super_mixer", "super_mixer"]
