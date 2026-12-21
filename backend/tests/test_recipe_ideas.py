"""Вкусовые сигналы проверяются на синтетических блюдах, без модели и БД."""

from dataclasses import asdict

import pytest

from app.recipe_ideas import RecipeFeedback, feedback_preferences


def positive(title="Рис с томатом", ingredients=("рис", "томат"), **values):
    return RecipeFeedback(title, ingredients, liked=True, **values)


def negative(title, ingredients=("рис", "томат")):
    return RecipeFeedback(title, ingredients, liked=False, taste_score=2)


def signal(values, prefix):
    return next((value for value in values if value.startswith(prefix)), None)


def test_cold_start_does_not_invent_signals():
    assert feedback_preferences([]) == []


def test_known_positive_ingredients_are_bounded_and_do_not_include_everyday_additions():
    value = feedback_preferences([positive(ingredients=("рис", "рис", "томат", "соль", "вода", "неизвестный продукт"))])
    assert "Ранее пользователю понравились рецепты: Рис с томатом." in value
    ingredients = signal(value, "В составе положительно")
    assert ingredients is not None and "рис, томат" in ingredients
    assert "необязательный" in ingredients and "текущие пожелания важнее" in ingredients
    assert all(word not in ingredients for word in ("соль", "вода", "неизвестный"))


@pytest.mark.parametrize("values", [dict(liked=False), dict(taste_score=1), dict(suitable=False)])
def test_negative_or_unsuitable_signal_does_not_become_a_positive_preference(values):
    record = RecipeFeedback("Противоречивая оценка", ("рис", "томат"),
                            **{**dict(liked=True, taste_score=5, suitable=True), **values})
    value = feedback_preferences([record])
    assert signal(value, "Ранее пользователю понравились") is None
    assert signal(value, "В составе положительно") is None


def test_single_bad_dish_and_duplicate_titles_do_not_invent_disliked_combinations():
    for records in ([negative("Первый")], [negative("Первый"), negative(" ПЕРВЫЙ ")]):
        assert signal(feedback_preferences(records), "В нескольких низко") is None


def test_repeated_bad_combination_is_a_soft_signal_only():
    value = feedback_preferences([negative("Первый"), negative("Второй", ("томат", "рис", "вода"))])
    combination = signal(value, "В нескольких низко")
    assert combination is not None and "рис + томат" in combination
    assert "Причина оценки неизвестна" in combination and "не запрет" in combination


def test_mixed_feedback_does_not_claim_disliked_combination():
    value = feedback_preferences([negative("Первый"), negative("Второй"), positive("Третий")])
    assert signal(value, "В нескольких низко") is None
    assert signal(value, "В составе положительно") is not None


def test_suitable_and_clarity_are_separate_from_taste():
    records = [RecipeFeedback("Не подошёл", ("рис", "томат"), suitable=False),
               RecipeFeedback("Непонятный", ("рис", "томат"), clarity_score=1)]
    value = feedback_preferences(records)
    assert any("неподходящие рецепты: Не подошёл" in item for item in value)
    assert any("непонятны инструкции" in item for item in value)
    assert signal(value, "В нескольких низко") is None
    assert signal(value, "В составе положительно") is None


def test_feedback_limit_and_title_dedup_are_deterministic():
    records = [positive("Один"), positive(" ОДИН "), *[positive(f"Блюдо {i}") for i in range(8)], positive("За пределом", ("сыр",))]
    value = feedback_preferences(records)
    assert "Ранее пользователю понравились рецепты: Один, Блюдо 0, Блюдо 1." in value
    assert "За пределом" not in str(value) and "сыр" not in str(value)
    assert feedback_preferences(records) == value


def test_recent_titles_use_only_bounded_history_and_do_not_claim_cooking():
    recent = ["Ёлка", " елка ", *[f"Недавний {i}" for i in range(24)]]
    value = feedback_preferences([], recent_titles=recent)
    assert len(value) == 1 and "Ёлка, Недавний 0, Недавний 1, Недавний 2, Недавний 3" in value[0]
    assert all(word not in value[0] for word in ("Недавний 4", "Недавний 24", "готовили", "приготовили"))
    assert "если это не противоречит текущему запросу" in value[0]


def test_unknown_ingredients_and_basics_are_not_inferred_as_preferences():
    value = feedback_preferences([positive(ingredients=("вода", "соль", "оливковое масло", "неизвестный"))])
    assert len(value) == 1
    assert signal(value, "В составе положительно") is None


def test_inputs_are_immutable_and_long_titles_are_limited():
    records = [positive("а" * 500)]
    original = [asdict(item) for item in records]
    value = feedback_preferences(records)
    assert "а" * 181 not in str(value)
    assert [asdict(item) for item in records] == original


def test_greek_yogurt_is_not_collapsed_to_plain_yogurt():
    value = feedback_preferences([positive("Йогурты", ("греческий йогурт", "йогурт"))])
    assert "встречались: греческий йогурт, йогурт." in signal(value, "В составе положительно")


@pytest.mark.parametrize("name", [
    " ГРЕЧЕСКИЙ  ЙОГУРТ ", "йогурт греческий", "греческого йогурта", "греческим йогуртом",
])
def test_greek_yogurt_exact_forms_preserve_identity_without_duplicate_weight(name):
    value = feedback_preferences([positive("Йогурты", (name, "греческий йогурт", "йогурт"))])
    assert "встречались: греческий йогурт, йогурт." in signal(value, "В составе положительно")


def test_unknown_yogurt_composition_is_not_guessed_from_a_known_substring():
    value = feedback_preferences([positive("Неизвестный состав", (
        "греческий йогурт с неизвестными добавками", "йогурт с неизвестными добавками",
    ))])
    assert signal(value, "В составе положительно") is None


def test_positive_frequency_ignores_copies_and_limits_to_four_ingredients():
    value = feedback_preferences([
        positive("Один"), positive(" ОДИН "), positive("Один"),
        positive("Второй", ("курица", "йогурт")),
        positive("Третий", ("курица", "творог", "огурец")),
    ])
    ingredients = signal(value, "В составе положительно")
    names = ingredients.split("встречались: ", 1)[1].split(". Это", 1)[0].split(", ")
    assert len(names) == 4 and names[0] == "курица"


def test_negative_combinations_and_recent_source_have_explicit_caps():
    records = [negative(f"Блюдо {i}-{copy}", ingredients)
               for i, ingredients in enumerate((("рис", "томат"), ("рис", "курица"), ("томат", "курица")))
               for copy in range(2)]
    value = signal(feedback_preferences(records), "В нескольких низко")
    assert "рис + томат" in value and "курица + рис" in value
    assert "курица + томат" not in value
    assert feedback_preferences([], recent_titles=[""] * 20 + ["За пределом"]) == []
