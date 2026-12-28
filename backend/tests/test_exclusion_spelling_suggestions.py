"""Подсказка написания помогает исправить ввод, но не разрешает исходный запрет."""
import copy

import pytest

from app.exclusion_suggestions import _distance, exclusion_spelling_suggestions
from app.safety import ALIASES, _ALIAS_TO_CANONICAL, canonical_name, check_exclusions, check_ingredients


@pytest.mark.parametrize("value,expected", [
    ("молокко", ("молоко",)), ("МОЛОККО", ("молоко",)), ("молокo", ("молоко",)),
    ("арахисс", ("арахис",)), ("араихс", ("арахис",)), ("йогутр", ("йогурт",)),
    ("сахор", ("сахар",)), ("картофел", ("картофель",)), ("гречак", ("гречка",)),
    ("сливочное масол", ("сливочное масло",)),
])
def test_closest_known_spelling_is_suggested_without_becoming_a_valid_exclusion(value, expected):
    assert canonical_name(value) is None
    assert exclusion_spelling_suggestions(value, _ALIAS_TO_CANONICAL) == expected
    result = check_exclusions([value])
    assert not result.allowed and "Похожие по написанию" in result.reason
    assert "«" + value + "»" in result.reason
    assert all("«" + name + "»" in result.reason for name in expected)
    assert "вручную" in result.reason and "Что не добавлять в этот рецепт" in result.reason
    assert canonical_name(value) is None
    assert not check_ingredients(["рис"], [value]).allowed


@pytest.mark.parametrize("value", [
    "молоко", "молока", "  МОЛОКО  ", "овёс", "сёмга", "пшеничной муки",
])
def test_supported_names_keep_the_previous_acceptance_without_suggestions(value):
    assert exclusion_spelling_suggestions(value, _ALIAS_TO_CANONICAL) == ()
    result = check_exclusions([value])
    assert result.allowed and result.reason is None


@pytest.mark.parametrize("value", [
    "", "  ", "р", "со", "абсолютнонеизвестныйпродукт", "диабет", "варфарин", "гипертония",
    "без молокка", "немолоко", "не молоко", "кроме молока", "молоко или соя", "соя и соль",
    "молокко (соя)", "молокко/соя", "молокко 2%", "<молокко>", "молокко\x00", "а" * 101,
    None, 123, True,
])
def test_qualifiers_alternatives_clinical_terms_and_unrelated_input_are_not_guessed(value):
    assert exclusion_spelling_suggestions(value, _ALIAS_TO_CANONICAL) == ()


def test_only_nearest_canonical_names_are_returned_once_in_stable_order_with_a_cap():
    known = {"абва": "Вариант В", "абга": "Вариант Г", "абда": "Вариант Д",
             "абжа": "Вариант Ж", "аббаа": "Вариант В", "аввб": "Далёкий вариант"}
    first = exclusion_spelling_suggestions("абба", known)
    second = exclusion_spelling_suggestions("абба", dict(reversed(list(known.items()))))
    assert first == second == ("Вариант В", "Вариант Г", "Вариант Д")
    assert "Далёкий вариант" not in first


@pytest.mark.parametrize("left,right,maximum,expected", [
    ("", "", 1, 0), ("", "аб", 2, 2), ("аб", "", 2, 2),
    ("а", "абвг", 1, 2), ("аб", "ба", 1, 1), ("абв", "авб", 1, 1),
    ("арахис", "арахисс", 1, 1), ("молокко", "молоко", 2, 1),
    ("абвг", "авгд", 2, 2), ("абвг", "жзик", 2, 3),
])
def test_bounded_distance_counts_insertion_deletion_replacement_and_adjacent_transposition(left, right, maximum, expected):
    assert _distance(left, right, maximum) == expected
    assert _distance(right, left, maximum) == expected


def test_message_binds_each_hint_to_its_original_value_and_caps_work_to_visible_errors():
    values = ["арахисс", "молокко", "йогутр", "сахор", "арахисс"]
    result = check_exclusions(values)
    assert not result.allowed
    for wrong, right in [("арахисс", "арахис"), ("молокко", "молоко"), ("йогутр", "йогурт")]:
        assert "для «" + wrong + "» — «" + right + "»" in result.reason
    assert "сахор" not in result.reason
    assert result.reason.count("для «арахисс»") == 1
    assert len(result.reason) < 1200
    assert values == ["арахисс", "молокко", "йогутр", "сахор", "арахисс"]


def test_suggestions_do_not_mutate_aliases_or_change_group_and_unknown_ingredient_checks():
    original_aliases = copy.deepcopy(ALIASES)
    original_index = dict(_ALIAS_TO_CANONICAL)
    check_exclusions(["молокко", "арахисс"])
    assert ALIASES == original_aliases and _ALIAS_TO_CANONICAL == original_index
    assert not check_ingredients(["йогурт"], ["молоко"]).allowed
    assert not check_ingredients(["лосось"], ["рыба"]).allowed
    assert not check_ingredients(["неизвестный состав"], ["арахис"]).allowed
    assert check_ingredients(["рис"], ["арахис"]).allowed
