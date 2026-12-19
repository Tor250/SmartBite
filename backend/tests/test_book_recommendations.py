"""Чистые правила личной книги: сигналы, согласия и честные объяснения."""

from dataclasses import FrozenInstanceError, replace
from datetime import datetime, timedelta, timezone
from itertools import permutations

import pytest

from app.book_recommendations import BookCandidate, BookSuggestion, rank_saved_recipes


NOW = datetime(2026, 12, 19, 12, tzinfo=timezone.utc)


def candidate(recipe_id: int, **changes) -> BookCandidate:
    base = BookCandidate(recipe_id, f"Блюдо {recipe_id}", ("рис",), NOW)
    return replace(base, **changes)


def rank(items, **changes):
    options = {
        "preferences": (),
        "use_preferences": True,
        "learn_from_feedback": True,
        "recent_titles": (),
    }
    options.update(changes)
    return rank_saved_recipes(items, **options)


def ids(suggestions):
    return [suggestion.recipe_id for suggestion in suggestions]


def test_cold_start_uses_creation_time_then_id_and_only_saved_reason():
    items = [candidate(8), candidate(4, created_at=NOW + timedelta(days=1)), candidate(9)]
    result = rank(items)
    assert ids(result) == [4, 9, 8]
    assert all(item.reasons == ("saved",) for item in result)


def test_creation_time_compares_naive_and_aware_values_as_utc():
    moscow = timezone(timedelta(hours=3))
    items = [
        candidate(1, created_at=NOW.replace(tzinfo=None)),
        candidate(2, created_at=NOW.astimezone(moscow)),
        candidate(3, created_at=NOW - timedelta(seconds=1)),
    ]
    assert ids(rank(items)) == [2, 1, 3]


@pytest.mark.parametrize("limit", [0, -1, -20])
def test_nonpositive_limit_returns_no_suggestions(limit):
    assert rank([candidate(1)], limit=limit) == []


def test_empty_book_and_limit():
    assert rank([]) == []
    assert ids(rank([candidate(i) for i in range(1, 7)])) == [6, 5, 4]
    assert ids(rank([candidate(i) for i in range(1, 7)], limit=1)) == [6]


def test_positive_signals_have_simple_documented_weights():
    items = [
        candidate(1, liked=True, taste_score=4, title="Рис с овощами"),
        candidate(2, liked=True, ingredients=("томат",)),
        candidate(3, taste_score=5, ingredients=("томат",)),
        candidate(4, title="Рис с грибами"),
        candidate(5, ingredients=("томат",)),
    ]
    result = rank(items, preferences=("рис",), limit=5)
    assert ids(result) == [1, 2, 3, 4, 5]
    assert result[0].reasons == ("liked", "high_taste", "preference_match")
    assert result[1].reasons == ("liked", "similar_to_liked")
    assert result[2].reasons == ("high_taste", "similar_to_liked")
    assert result[3].reasons == ("preference_match", "similar_to_liked")
    assert result[4].reasons == ("similar_to_liked",)


@pytest.mark.parametrize("taste", [4, 5])
def test_high_taste_without_like_is_a_positive_signal(taste):
    assert ids(rank([candidate(1, taste_score=taste), candidate(2)])) == [1, 2]


def test_suitable_true_or_average_taste_alone_does_not_invent_positive_reason():
    assert rank([candidate(1, suitable=True, taste_score=3)]) == [BookSuggestion(1, ("saved",))]


@pytest.mark.parametrize("changes", [
    {"liked": False, "taste_score": 5, "suitable": True},
    {"liked": True, "suitable": False, "taste_score": 5},
    {"liked": True, "taste_score": 1},
    {"liked": True, "taste_score": 2},
])
def test_negative_feedback_wins_even_with_positive_feedback_and_preferences(changes):
    items = [candidate(1, title="Любимый рис", **changes), candidate(2)]
    assert ids(rank(items, preferences=("рис",))) == [2]


def test_all_rejected_candidates_can_return_an_empty_list():
    assert rank([candidate(1, suitable=False), candidate(2, liked=False)]) == []


def test_feedback_optout_ignores_ratings_rejections_and_recent_titles():
    items = [candidate(1, liked=True, taste_score=5), candidate(2, liked=False, suitable=False, taste_score=1)]
    result = rank(items, learn_from_feedback=False, recent_titles=("Блюдо 2",))
    assert result == [BookSuggestion(2, ("saved",)), BookSuggestion(1, ("saved",))]


def test_preferences_optout_does_not_add_match_or_change_order():
    result = rank([candidate(1, title="Паста"), candidate(2)], preferences=("паста",), use_preferences=False)
    assert result == [BookSuggestion(2, ("saved",)), BookSuggestion(1, ("saved",))]


def test_independent_optouts_keep_only_the_enabled_signal():
    items = [candidate(1, title="Паста"), candidate(2, liked=True, taste_score=5)]
    assert ids(rank(items, preferences=("паста",), learn_from_feedback=False)) == [1, 2]
    assert ids(rank(items, preferences=("паста",), use_preferences=False)) == [2, 1]


class UnreadableSignals:
    def __iter__(self):
        raise AssertionError("Отключённый источник сигналов не должен читаться")


def test_disabled_sources_are_not_even_iterated():
    assert rank(
        [candidate(1)], preferences=UnreadableSignals(), recent_titles=UnreadableSignals(),
        use_preferences=False, learn_from_feedback=False,
    ) == [BookSuggestion(1, ("saved",))]


@pytest.mark.parametrize("preference", [
    "не люблю рис", "БЕЗ риса", "исключить рис", "исключаю рис", "нельзя рис",
    "нежелательно рис", "ненавижу рис", "нелюбимый рис", "избегаю рис",
    "not rice", "without rice", "exclude rice", "", "  !!!  ",
])
def test_negative_or_empty_preferences_never_boost_a_candidate(preference):
    items = [candidate(1, title=preference, ingredients=(preference,)), candidate(2)]
    result = rank(items, preferences=(preference,))
    assert ids(result) == [2, 1]
    assert all(item.reasons == ("saved",) for item in result)


@pytest.mark.parametrize("preference,title,ingredients", [
    ("рис", "Рис с овощами", ("томат",)),
    ("бурый рис", "Обед", ("Отварной бурый рис",)),
    ("ёж", "ЁЖ", ("томат",)),
    ("кабачок цукини", "Кабачок-цукини", ("томат",)),
    ("ＰＡＳＴＡ", "pasta", ("томат",)),
])
def test_literal_phrase_matching_normalizes_case_punctuation_and_unicode(preference, title, ingredients):
    result = rank([candidate(1, title=title, ingredients=ingredients)], preferences=(preference,))
    assert result == [BookSuggestion(1, ("preference_match",))]


@pytest.mark.parametrize("preference,title,ingredients", [
    ("рис", "Ирис", ("ириска",)),
    ("лук", "Лукум", ("луковица",)),
    ("бурый рис", "Бурый гриб", ("белый рис",)),
    ("рис курица", "Обед", ("рис", "курица")),
    ("итальянская кухня", "Итальянская паста", ("томат",)),
    ("курица", "Индейка", ("куриная грудка",)),
])
def test_no_substrings_cross_field_matches_morphology_or_semantic_guesses(preference, title, ingredients):
    result = rank([candidate(1, title=title, ingredients=ingredients)], preferences=(preference,))
    assert result == [BookSuggestion(1, ("saved",))]


def test_repeated_preferences_or_ingredient_occurrences_do_not_inflate_score():
    items = [
        candidate(1, title="Рис рис", ingredients=("рис", "рис")),
        candidate(2, liked=True),
    ]
    result = rank(items, preferences=("рис", "РИС", "рис", "рис рис"))
    assert ids(result) == [2, 1]
    assert result[1].reasons == ("preference_match", "similar_to_liked")


def test_recent_title_penalty_and_not_recent_reason_use_normalized_exact_titles():
    items = [candidate(2, title="Рис с овощами"), candidate(1, title="Суп")]
    result = rank(items, recent_titles=("  РИС-с-овощами  ",))
    assert result == [BookSuggestion(1, ("not_recent",)), BookSuggestion(2, ("saved",))]


def test_recent_penalty_does_not_erase_truthful_positive_reason():
    result = rank([candidate(1, title="Суп", liked=True)], recent_titles=("Суп",))
    assert result == [BookSuggestion(1, ("liked",))]


def test_empty_recent_titles_do_not_claim_non_repetition():
    assert rank([candidate(1)], recent_titles=("", " !!! ")) == [BookSuggestion(1, ("saved",))]


def test_dedup_normalizes_title_ingredient_order_and_repeated_ingredients():
    items = [
        candidate(1, title="РИС, с овощами", ingredients=("морковь", "Рис"), liked=True),
        candidate(2, title="рис с овощами", ingredients=("рис", "морковь", "рис")),
        candidate(3, title="Суп", ingredients=("морковь", "рис")),
        candidate(4, title="Рис с овощами", ingredients=("рис", "томат")),
    ]
    assert ids(rank(items, limit=10)) == [1, 4, 3]


def test_cold_start_dedup_keeps_the_newest_copy_and_does_not_underfill_limit():
    items = [candidate(1, title="Суп"), candidate(4, title="СУП"), candidate(2), candidate(3)]
    assert ids(rank(items)) == [4, 3, 2]


def test_same_recipe_id_is_never_returned_twice():
    items = [candidate(1, title="Суп", liked=True), candidate(1, title="Паста"), candidate(2)]
    assert ids(rank(items)) == [1, 2]


def test_order_is_independent_of_input_order_for_unique_ids():
    items = (candidate(1), candidate(2), candidate(3, liked=True))
    outputs = [rank(order) for order in permutations(items)]
    assert all(output == outputs[0] for output in outputs)
    assert ids(outputs[0]) == [3, 2, 1]


def test_candidates_are_not_changed_and_dataclasses_are_frozen():
    item = candidate(1, liked=True)
    before = replace(item)
    result = rank((item,))
    assert item == before
    with pytest.raises(FrozenInstanceError):
        item.title = "Изменено"
    with pytest.raises(FrozenInstanceError):
        result[0].recipe_id = 9


def test_only_closed_reason_codes_are_returned_without_preference_text_or_score():
    result = rank([candidate(1, title="Рис", liked=True, taste_score=5)], preferences=("рис",), recent_titles=("Суп",))
    assert result == [BookSuggestion(1, ("liked", "high_taste", "preference_match", "not_recent"))]
    assert set(result[0].reasons) <= {"liked", "high_taste", "preference_match", "similar_to_liked", "not_recent", "saved"}
    assert not hasattr(result[0], "score")



@pytest.mark.parametrize("positive", [{"liked": True}, {"taste_score": 4}, {"taste_score": 5}])
def test_other_recipe_with_known_shared_ingredient_gets_small_explained_boost(positive):
    source = candidate(1, ingredients=("куриной грудки",), **positive)
    similar = candidate(2, ingredients=("КУРИЦА", "томат"), created_at=NOW - timedelta(days=1))
    unrelated = candidate(3, ingredients=("рис",))
    result = rank([unrelated, similar, source], use_preferences=False)
    assert ids(result) == [1, 2, 3]
    assert result[1].reasons == ("similar_to_liked",)
    assert "similar_to_liked" not in result[0].reasons
    assert result[2].reasons == ("saved",)


@pytest.mark.parametrize("common", [
    "соль", "вода", "подсолнечное масло", "оливкового масла", "сливочное масло",
])
def test_pantry_additions_do_not_explain_similarity(common):
    result = rank([
        candidate(1, ingredients=("рис", common), liked=True),
        candidate(2, ingredients=("томат", common)),
        candidate(3, ingredients=("курица",)),
    ])
    assert ids(result) == [1, 3, 2]
    assert all("similar_to_liked" not in item.reasons for item in result)


@pytest.mark.parametrize("source_names,target_names", [
    (("секретный неизвестный продукт",), ("секретный неизвестный продукт",)),
    (("рис",), ("рисовый соус",)),
    (("ириска",), ("рис",)),
])
def test_unknown_names_and_substrings_do_not_create_similarity(source_names, target_names):
    result = rank([
        candidate(1, ingredients=source_names, liked=True),
        candidate(2, ingredients=target_names),
        candidate(3, ingredients=("томат",)),
    ])
    assert ids(result) == [1, 3, 2]
    assert all("similar_to_liked" not in item.reasons for item in result)


@pytest.mark.parametrize("negative", [
    {"suitable": False}, {"liked": False}, {"taste_score": 1}, {"taste_score": 2},
])
def test_rejected_recipe_is_neither_a_source_nor_a_similar_candidate(negative):
    rejected = candidate(1, liked=True, taste_score=5)
    rejected = replace(rejected, **negative)
    result = rank([rejected, candidate(2), candidate(3, ingredients=("томат",))])
    assert ids(result) == [3, 2]
    assert all(item.reasons == ("saved",) for item in result)
    result = rank([candidate(4, liked=True), candidate(2, liked=False)])
    assert ids(result) == [4]


def test_same_recipe_and_exact_copy_do_not_bootstrap_similarity():
    source = candidate(1, title="Рис", liked=True)
    copy = candidate(2, title="РИС", ingredients=("рис", "рис"))
    assert rank([copy, source], limit=6) == [BookSuggestion(1, ("liked",))]


def test_similarity_is_one_point_not_a_count_of_likes_or_repeated_ingredients():
    result = rank([
        candidate(1, liked=True, ingredients=("рис", "рис")),
        candidate(2, taste_score=5, ingredients=("рис",)),
        candidate(3, ingredients=("рис", "рис", "рис")),
        candidate(4, ingredients=("томат",)),
    ], preferences=("томат",), limit=6)
    assert ids(result) == [1, 2, 4, 3]
    assert result[-1].reasons == ("similar_to_liked",)
    assert result[2].reasons == ("preference_match",)


def test_similarity_and_ties_are_independent_of_source_iteration_order():
    items = [
        candidate(1, liked=True), candidate(2),
        candidate(3, ingredients=("томат",)), candidate(4),
    ]
    outputs = [rank(order, limit=6) for order in permutations(items)]
    assert all(output == outputs[0] for output in outputs)
    assert ids(outputs[0]) == [1, 4, 2, 3]


class UnreadableFeedback:
    recipe_id = 1
    title = "Рис"
    ingredients = ("рис",)
    created_at = NOW

    @property
    def liked(self):
        raise AssertionError("Отключённые оценки не должны читаться")

    @property
    def suitable(self):
        raise AssertionError("Отключённые оценки не должны читаться")

    @property
    def taste_score(self):
        raise AssertionError("Отключённые оценки не должны читаться")


def test_feedback_optout_does_not_read_candidate_rating_attributes():
    assert rank(
        [UnreadableFeedback()], learn_from_feedback=False,
        use_preferences=False, recent_titles=UnreadableSignals(),
    ) == [BookSuggestion(1, ("saved",))]


def test_similarity_reason_contains_no_source_title_or_identifier():
    result = rank([
        candidate(41, title="Синтетическое личное название", liked=True),
        candidate(42),
    ])
    assert result[1] == BookSuggestion(42, ("similar_to_liked",))
    assert set(vars(result[1])) == {"recipe_id", "reasons"}
    assert "Синтетическое личное название" not in str(result[1])
