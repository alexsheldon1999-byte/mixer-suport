"""Сведение игрока из анкеты Sumsub к SteamID64.

Единственный мост между KYC и игровой базой — Steam ID, и вписывает его игрок
руками в свободное поле. Всё, что здесь проверяется, — про цену ошибки: лучше
не найти человека, чем найти не того.
"""
from app.services.steam import to_steam64
from app.services.sumsub import steam_id_from_applicant, wallet_from_applicant

# Реальный игрок из /v1/mixer/tournaments/{id}/participants.
STEAM64 = "76561198364917154"
ACCOUNT_ID = 404651426  # = STEAM64 - 76561197960265728


def applicant(*values: str) -> dict:
    """Аппликант с анкетой в том виде, в каком его отдаёт API: внутренние имена
    полей, без подписей."""
    items = {f"field{i}": {"value": value} for i, value in enumerate(values)}
    return {
        "id": "6a96e1aa7357ae95ae93bb3c",
        "questionnaires": [
            {"id": "KYB_2", "sections": {"personalInformation": {"items": items}}},
        ],
    }


def test_a_ready_steam_id_passes_through():
    assert to_steam64(STEAM64) == STEAM64


def test_a_profile_link_gives_up_the_id():
    assert to_steam64(f"https://steamcommunity.com/profiles/{STEAM64}") == STEAM64
    assert to_steam64(f"  steamcommunity.com/profiles/{STEAM64}/  ") == STEAM64


def test_the_old_formats_convert():
    assert to_steam64(f"STEAM_0:0:{ACCOUNT_ID // 2}") == STEAM64
    assert to_steam64(f"[U:1:{ACCOUNT_ID}]") == STEAM64
    assert to_steam64(f"U:1:{ACCOUNT_ID}") == STEAM64


def test_a_bare_account_id_converts():
    assert to_steam64(str(ACCOUNT_ID)) == STEAM64


def test_an_id_prefix_is_dropped():
    assert to_steam64(f"id{STEAM64}") == STEAM64
    assert to_steam64(f"ID{ACCOUNT_ID}") == STEAM64


def test_made_up_numbers_are_refused():
    """Длина сама по себе ничего не доказывает: проверяем диапазон accountId."""
    # Ровно то, что лежит в единственной заполненной анкете на проде.
    assert to_steam64("id148814881488") is None
    # Семнадцать цифр, но accountId выходит за uint32.
    assert to_steam64("99999999999999999") is None
    assert to_steam64("0") is None


def test_a_vanity_name_is_not_guessed():
    """Развернуть vanity можно только через Steam Web API. Догадка недопустима."""
    assert to_steam64("https://steamcommunity.com/id/honeyb") is None
    assert to_steam64("honeyb") is None


def test_junk_input_is_survived():
    assert to_steam64(None) is None
    assert to_steam64("") is None
    assert to_steam64("   ") is None
    assert to_steam64("не помню") is None


def test_steam_id_is_found_whichever_field_holds_it():
    """Главная защита: подписей полей API не отдаёт, а их внутренние имена в
    боевой анкете перевёрнуты по смыслу. Опознавать надо по значению."""
    assert steam_id_from_applicant(applicant("honeyb.pcash", STEAM64)) == STEAM64
    assert steam_id_from_applicant(applicant(STEAM64, "honeyb.pcash")) == STEAM64


def test_the_wallet_is_never_taken_for_a_steam_id():
    assert steam_id_from_applicant(applicant("honeyb.pcash")) is None
    assert steam_id_from_applicant(applicant("honeyb.tbplus", "user@mail.ru")) is None


def test_two_different_steam_ids_refuse_to_resolve():
    """Неоднозначность — это отказ, а не выбор первого попавшегося."""
    other = "76561198288341788"
    assert steam_id_from_applicant(applicant(STEAM64, other)) is None
    # А один и тот же id, записанный по-разному, неоднозначностью не является.
    assert steam_id_from_applicant(applicant(STEAM64, f"[U:1:{ACCOUNT_ID}]")) == STEAM64


def test_the_wallet_is_found_whichever_field_holds_it():
    """Зеркало проверки по Steam ID: имена полей в анкете перевёрнуты, поэтому
    кошелёк тоже опознаётся по значению, а не по тому, где он лежит."""
    assert wallet_from_applicant(applicant("honeyb.pcash", STEAM64)) == "honeyb.pcash"
    assert wallet_from_applicant(applicant(STEAM64, "honeyb.pcash")) == "honeyb.pcash"


def test_the_wallet_survives_a_space_instead_of_a_dot():
    """В боевых анкетах разделитель гуляет. Значение отдаётся как введено:
    подставить точку значило бы выдумать чужой адрес."""
    assert wallet_from_applicant(applicant("honeyb pcash", STEAM64)) == "honeyb pcash"


def test_the_wallet_is_found_even_when_the_steam_id_is_junk():
    """Опечатка в Steam ID не должна лишать нас кошелька: по нему платят."""
    assert wallet_from_applicant(applicant("honeyb.pcash", "kkk")) == "honeyb.pcash"


def test_the_steam_id_is_never_taken_for_a_wallet():
    assert wallet_from_applicant(applicant(STEAM64)) is None
    assert wallet_from_applicant({"id": "6a96ca73414cdc065efd313f"}) is None


def test_an_applicant_without_a_questionnaire_yields_nothing():
    """Уровень id-and-liveness анкету не собирает — по такому игроку связки нет."""
    assert steam_id_from_applicant({"id": "6a96ca73414cdc065efd313f"}) is None
    assert steam_id_from_applicant({"questionnaires": []}) is None


def test_the_only_real_filled_questionnaire_gives_nothing_today():
    """Фиксируем фактическое состояние прода: единственная заполненная анкета
    содержит выдуманный Steam ID, и связка по ней не строится. Тест должен
    сломаться, когда данные починят, — это будет хорошей новостью."""
    real = applicant("honeyb.pcash", "id148814881488")
    assert steam_id_from_applicant(real) is None


def test_a_trailing_slash_is_forgiven():
    """Копируют из адресной строки — и вместе с косой чертой."""
    assert to_steam64("76561198985533598/") == "76561198985533598"


def test_a_lookup_site_link_gives_up_the_id():
    """steamid.io, steamid.xyz и подобные — номер в них узнаваем сам по себе."""
    assert to_steam64("https://steamid.io/lookup/76561197974368982") == "76561197974368982"
    assert to_steam64("steamid.xyz/76561197974368982") == "76561197974368982"


def test_two_ids_in_one_answer_are_not_guessed():
    assert to_steam64("76561198985533598 или 76561198131662856") is None


def test_a_longer_number_is_not_cut_into_a_steam_id():
    """17 цифр из середины числа подлиннее — не SteamID64."""
    assert to_steam64("x9765611989855335981") is None
