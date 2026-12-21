"""Разные известные составы уточняют только выбор между равными баллами."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from itertools import permutations

import pytest

from app.book_recommendations import BookCandidate, rank_saved_recipes


NOW = datetime(2026, 12, 21, 12, tzinfo=timezone.utc)


def sample(recipe_id, names=("рис",), **changes):
    return replace(BookCandidate(recipe_id, f"Вариант {recipe_id}", tuple(names), NOW), **changes)


def rank(items, **changes):
    options = dict(preferences=(), use_preferences=True, learn_from_feedback=True, recent_titles=(), limit=3)
    return rank_saved_recipes(items, **(options | changes))


def ids(values):
    return [value.recipe_id for value in values]


def test_cold_book_prefers_a_different_composition_among_equal_scores():
    result = rank([sample(4), sample(3), sample(2), sample(1, ("томат",))])
    assert ids(result) == [4, 1, 3]
    assert result[0].reasons == ("saved",)
    assert result[1].reasons == ("saved", "variety")
    assert result[2].reasons == ("saved",)
    assert all("not_recent" not in item.reasons for item in result)


def test_overlap_is_compared_to_all_previously_chosen_recipes():
    result = rank([
        sample(4, ("рис", "томат")), sample(3, ("рис", "томат")),
        sample(2, ("рис", "морковь")), sample(1, ("гречка",)),
    ])
    assert ids(result) == [4, 1, 2]
    assert result[1].reasons[-1] == result[2].reasons[-1] == "variety"


def test_equal_composition_falls_back_to_creation_date_then_id():
    result = rank([sample(9), sample(3, created_at=NOW + timedelta(days=1)), sample(8)])
    assert ids(result) == [3, 9, 8]
    assert all(item.reasons == ("saved",) for item in result)


def test_diversity_cannot_promote_a_lower_scoring_recipe_over_likes():
    result = rank([sample(4, liked=True), sample(3, liked=True), sample(2, liked=True),
                   sample(1, ("томат",))])
    assert ids(result) == [4, 3, 2]
    assert all("liked" in item.reasons and "variety" not in item.reasons for item in result)


def test_literal_preferences_also_keep_their_higher_score_priority():
    result = rank([sample(4), sample(3), sample(2), sample(1, ("томат",))],
                  preferences=("рис",), learn_from_feedback=False)
    assert ids(result) == [4, 3, 2]
    assert all(item.reasons == ("preference_match",) for item in result)


def test_date_order_that_is_already_varied_does_not_invent_a_variety_reason():
    result = rank([sample(3), sample(2, ("томат",)), sample(1, ("морковь",))])
    assert ids(result) == [3, 2, 1]
    assert all(item.reasons == ("saved",) for item in result)


@pytest.mark.parametrize("names", [("вода", "соль"), ("неизвестный состав",), (),
                                    ("оливковое масло", "подсолнечное масло")])
def test_unknown_and_pantry_only_compositions_do_not_claim_variety(names):
    result = rank([sample(3), sample(2, names), sample(1, ("томат",))])
    assert ids(result) == [3, 1, 2]
    assert result[1].reasons == ("saved", "variety")
    assert result[2].reasons == ("saved",)


def test_all_unknown_compositions_keep_the_chronological_fallback():
    result = rank([sample(3, ("неизвестный A",)), sample(2, ("неизвестный B",)),
                   sample(1, ("вода", "соль"))])
    assert ids(result) == [3, 2, 1]
    assert all(item.reasons == ("saved",) for item in result)


def test_exact_known_aliases_are_not_treated_as_different_ingredients():
    result = rank([sample(3, ("курица",)), sample(2, ("куриной грудки",)), sample(1, ("томат",))])
    assert ids(result) == [3, 1, 2]
    assert result[1].reasons == ("saved", "variety")


def test_missing_alternatives_do_not_reduce_the_number_of_cards():
    result = rank([sample(i) for i in range(1, 7)], limit=6)
    assert ids(result) == [6, 5, 4, 3, 2, 1]
    assert all(item.reasons == ("saved",) for item in result)


def test_exact_duplicates_and_repeated_ids_are_removed_before_variety_selection():
    result = rank([sample(4, title="РИС"), sample(3, title="рис"), sample(2),
                   sample(1, ("томат",)), sample(4, title="Ещё одно название")])
    assert ids(result) == [4, 1, 2]
    assert len(set(ids(result))) == 3


def test_feedback_rejections_cannot_be_used_as_diverse_alternatives():
    result = rank([sample(4), sample(3), sample(2), sample(1, ("томат",), liked=False)])
    assert ids(result) == [4, 3, 2]
    assert all(item.reasons == ("saved",) for item in result)


class UnreadableSignals:
    def __iter__(self):
        raise AssertionError("Отключённый источник не должен читаться")


def test_both_optouts_keep_chronology_without_reading_disabled_sources():
    result = rank([sample(4), sample(3), sample(2), sample(1, ("томат",))],
                  use_preferences=False, learn_from_feedback=False,
                  preferences=UnreadableSignals(), recent_titles=UnreadableSignals())
    assert ids(result) == [4, 3, 2]
    assert all(item.reasons == ("saved",) for item in result)


class UnreadableFeedback:
    created_at = NOW

    def __init__(self, recipe_id, names):
        self.recipe_id, self.title, self.ingredients = recipe_id, f"Вариант {recipe_id}", names

    @property
    def liked(self):
        raise AssertionError("Отключённые оценки не должны читаться")

    suitable = taste_score = liked


def test_enabled_variety_does_not_read_disabled_feedback_even_during_selection():
    result = rank([UnreadableFeedback(3, ("рис",)), UnreadableFeedback(2, ("рис",)),
                   UnreadableFeedback(1, ("томат",))], learn_from_feedback=False,
                  recent_titles=UnreadableSignals())
    assert ids(result) == [3, 1, 2]
    assert result[1].reasons == ("saved", "variety")


def test_selection_is_deterministic_for_all_input_orders_and_does_not_change_candidates():
    items = [sample(4, ("рис", "томат")), sample(3, ("рис", "томат")),
             sample(2, ("рис", "морковь")), sample(1, ("гречка",))]
    before = [replace(item) for item in items]
    outputs = [rank(order) for order in permutations(items)]
    assert all(output == outputs[0] for output in outputs)
    assert items == before
    assert ids(outputs[0]) == [4, 1, 2]
    assert set(vars(outputs[0][1])) == {"recipe_id", "reasons"}


def test_single_card_and_empty_book_do_not_add_a_variety_reason():
    assert rank([]) == []
    result = rank([sample(2), sample(1, ("томат",))], limit=1)
    assert ids(result) == [2] and result[0].reasons == ("saved",)
    assert rank(UnreadableSignals(), limit=0) == []


def test_no_selection_state_leaks_between_two_books():
    first = rank([sample(3), sample(2), sample(1, ("томат",))])
    second = rank([sample(6, ("морковь",)), sample(5, ("гречка",))])
    assert ids(first) == [3, 1, 2]
    assert ids(second) == [6, 5]
    assert all(item.reasons == ("saved",) for item in second)
