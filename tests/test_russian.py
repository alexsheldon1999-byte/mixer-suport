"""Морфология для поиска: без неё «паузу» не находит «паузы».

Замер на 110 размеченных вопросах — в докстринге `app/services/ai/russian.py`.
Здесь фиксируются свойства, на которые опирается индекс.
"""
import pytest

from app.services.ai.russian import STOPWORDS, fts_query, stem, stem_text


@pytest.mark.parametrize("first,second", [
    ("паузу", "паузы"),
    ("замена", "замены"),
    ("игрока", "игроков"),
    ("выплаты", "выплату"),
    ("капитанов", "капитаны"),
    ("регистрации", "регистрация"),
])
def test_word_forms_collapse_to_one_stem(first, second):
    assert stem(first) == stem(second)


@pytest.mark.parametrize("word", ["ммр", "бан", "топ", "чит"])
def test_short_words_are_left_alone(word):
    """Обрубок короткого слова — мусор в индексе, а не основа."""
    assert stem(word) == word


def test_stemming_is_deterministic():
    """Индекс и запрос стеммятся независимо друг от друга, и совпасть они могут
    только если на одно слово всегда получается одна основа."""
    for word in ("выплаты", "регистрации", "зарегистрироваться", "капитанов"):
        assert stem(word) == stem(word.upper().lower())


def test_stopwords_are_dropped_from_the_query():
    query = fts_query("как мне принять участие в турнире")
    assert "как" not in query.split(" OR ")
    assert stem("участие") in query and stem("турнире") in query


def test_query_of_only_stopwords_is_not_emptied():
    """Пустой запрос хуже неточного: искать всё равно надо."""
    assert fts_query("как что где") != ""


def test_query_terms_are_deduplicated():
    assert fts_query("выплаты выплатам выплату").count("OR") == 0


def test_stem_text_keeps_word_order():
    assert stem_text("Выплаты проверяет менеджер") == f"{stem('выплаты')} {stem('проверяет')} {stem('менеджер')}"


def test_stopwords_cover_question_words():
    assert {"как", "что", "когда", "почему", "можно"} <= STOPWORDS
