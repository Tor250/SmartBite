"""Синтетические проверки буквального источника без модели, HTTP и базы."""
import pytest

from app.product_source import ProductSourceError, interpreted_products


def test_free_prefix_quantities_and_subset_are_allowed_in_source_order():
    raw = "У меня 200 г куриная грудка, а ещё рис на полке. Хочу ужин."
    assert interpreted_products(raw, ["рис", "куриная грудка"]) == ["куриная грудка", "рис"]


def test_not_every_word_of_the_input_has_to_be_a_product():
    assert interpreted_products("морковь, картофель; на двоих без жарки", ["картофель"]) == ["картофель"]


@pytest.mark.parametrize("raw", [
    "рис, куриная грудка",
    "рис; куриная грудка",
    "рис\nкуриная грудка",
    "рис\r\nкуриная грудка",
    "рис \t  куриная   грудка",
    "рис / куриная-грудка",
    "«рис» — «куриная грудка»",
    "рис_куриная_грудка",
])
def test_separators_spaces_and_punctuation_keep_whole_word_matches(raw):
    assert interpreted_products(raw, ["куриная грудка", "рис"]) == ["рис", "куриная грудка"]


def test_case_yo_and_decomposed_unicode_are_normalized():
    assert interpreted_products("  РИС ; ОВЕ\u0308С\n КУРИНОЕ ФИЛЕ", ["овес", "куриное филе", "рис"]) == [
        "рис", "овес", "куриное филе",
    ]


def test_nfkc_fullwidth_letters_match_without_transliteration():
    assert interpreted_products("ＲＩＣＥ, рис", ["рис", "rice"]) == ["rice", "рис"]


@pytest.mark.parametrize("raw", ["ирис", "рисовый", "рис2", "сюрприз", "ИРИС рисовый"])
def test_a_substring_inside_a_word_is_not_a_source_fragment(raw):
    with pytest.raises(ProductSourceError):
        interpreted_products(raw, ["рис"])


def test_model_cannot_add_oil_absent_from_raw_input():
    with pytest.raises(ValueError):
        interpreted_products("куриная грудка, рис", ["куриная грудка", "рис", "масло"])


def test_synonym_or_word_reordering_is_not_a_literal_fragment():
    with pytest.raises(ProductSourceError):
        interpreted_products("куриная грудка", ["куриное филе"])
    with pytest.raises(ProductSourceError):
        interpreted_products("куриная грудка", ["грудка куриная"])


def test_partial_word_in_multitoken_product_is_rejected():
    with pytest.raises(ProductSourceError):
        interpreted_products("красный рисовый соус", ["красный рис"])


def test_unknown_food_names_are_not_semantically_classified():
    assert interpreted_products("топинамбур, странный соус", ["странный соус", "топинамбур"]) == [
        "топинамбур", "странный соус",
    ]


def test_overlapping_names_need_independent_occurrences():
    with pytest.raises(ProductSourceError):
        interpreted_products("куриная грудка", ["куриная грудка", "грудка"])


@pytest.mark.parametrize("raw,expected", [
    ("куриная грудка, грудка", ["куриная грудка", "грудка"]),
    ("грудка, куриная грудка", ["грудка", "куриная грудка"]),
])
def test_a_second_independent_occurrence_can_resolve_an_overlap(raw, expected):
    assert interpreted_products(raw, ["куриная грудка", "грудка"]) == expected


def test_earliest_fragment_is_not_chosen_if_it_prevents_other_product():
    raw = "красный лук репчатый, красный лук"
    assert interpreted_products(raw, ["красный лук", "лук репчатый"]) == ["лук репчатый", "красный лук"]


def test_two_different_overlaps_cannot_share_one_source_word():
    with pytest.raises(ProductSourceError):
        interpreted_products("красный лук репчатый", ["красный лук", "лук репчатый"])


def test_duplicate_candidates_are_deduplicated_after_normalization():
    assert interpreted_products("РИС", ["рис", "РИС", " рис "]) == ["рис"]


def test_duplicate_raw_occurrences_do_not_duplicate_inventory():
    assert interpreted_products("сыр, рис, сыр", ["РИС", "сыр", "СЫР"]) == ["сыр", "РИС"]


def test_model_order_does_not_replace_raw_order():
    assert interpreted_products("лук, рис, морковь", ["морковь", "лук", "рис"]) == ["лук", "рис", "морковь"]


@pytest.mark.parametrize("candidates", [
    None, "рис", ("рис",), {"рис"}, {"products": ["рис"]}, 1, 1.5, True,
])
def test_candidates_must_be_a_json_array(candidates):
    with pytest.raises(ProductSourceError):
        interpreted_products("рис", candidates)


@pytest.mark.parametrize("item", [None, 1, 1.5, True, {}, [], b"rice"])
def test_each_candidate_must_be_a_string(item):
    with pytest.raises(ProductSourceError):
        interpreted_products("рис", [item])


@pytest.mark.parametrize("raw", [None, True, 1, ["рис"]])
def test_raw_must_be_a_string(raw):
    with pytest.raises(ProductSourceError):
        interpreted_products(raw, ["рис"])


@pytest.mark.parametrize("candidates", [[], ["рис"] * 41, [""], ["  "], ["!!!"], ["x" * 101]])
def test_array_and_name_limits_are_checked_before_deduplication(candidates):
    with pytest.raises(ProductSourceError):
        interpreted_products("рис " + "x" * 101, candidates)


def test_exact_name_limit_is_allowed():
    name = "a" * 100
    assert interpreted_products(name, [name]) == [name]


def test_forty_different_names_are_allowed_in_raw_order():
    names = [f"продукт{index}" for index in range(40)]
    assert interpreted_products(", ".join(names), list(reversed(names))) == names


def test_exact_raw_limit_is_allowed():
    raw = " " * 3997 + "рис"
    assert len(raw) == 4000
    assert interpreted_products(raw, ["рис"]) == ["рис"]


def test_oversized_raw_is_rejected_before_source_matching():
    with pytest.raises(ProductSourceError):
        interpreted_products(" " * 3998 + "рис", ["рис"])


@pytest.mark.parametrize("raw", ["", "  \n  ", "!!!"])
def test_no_fragment_exists_in_an_empty_or_punctuation_only_source(raw):
    with pytest.raises(ProductSourceError):
        interpreted_products(raw, ["рис"])


def test_unicode_homoglyphs_are_not_silently_transliterated():
    with pytest.raises(ProductSourceError):
        interpreted_products("мaсло", ["масло"])


def test_invisible_format_character_does_not_create_a_new_word_boundary():
    with pytest.raises(ProductSourceError):
        interpreted_products("рис\u200dовый", ["рис"])


def test_combining_stress_mark_stays_inside_word():
    assert interpreted_products("кафе\u0301", ["кафе\u0301"]) == ["кафе\u0301"]
    with pytest.raises(ProductSourceError):
        interpreted_products("кафе\u0301", ["кафе"])


def test_literal_validation_does_not_import_food_or_medical_knowledge():
    assert interpreted_products("кокосовое молоко, рис", ["кокосовое молоко", "рис"]) == [
        "кокосовое молоко", "рис",
    ]
