"""Регрессии на синтетических рецептах: вода, состав и доработка."""

from dataclasses import replace
import json

import pytest

from app.application.recipes import (
    GenerateRecipeCommand, RecipeRequestError, RecipeSafetyCheckError, generate_recipe,
)
from app.application.refinement import RefineRecipeCommand, refine_recipe
from app.generator import RecipeDraft, RecipeIngredient, RecipeStep, StructuredRecipeGenerator


def request(mode="preferences", **overrides):
    return replace(GenerateRecipeCommand(
        mode=mode, products=["рис"], description="Простой обед", preferences=[], exclusions=[],
    ), **overrides)


def draft(*instructions, title="Рис", ingredients=None):
    return RecipeDraft(
        title, ingredients or [RecipeIngredient("рис", "100 г")], 20,
        [RecipeStep(value) for value in instructions], [],
    )


class FixedGenerator:
    def __init__(self, value):
        self.value = value
        self.calls = 0

    def generate(self, *_args):
        self.calls += 1
        return self.value


@pytest.mark.parametrize("mode", ["preferences", "from_products"])
@pytest.mark.parametrize("instructions", [
    ["Промойте рис водой."],
    ["Рис промойте холодной водой, затем приготовьте в кастрюле."],
    ["Промывайте рис под проточной водой."],
    ["Отварите рис в воде 15 минут.", "Слейте воду."],
    ["Варите рис в кипящей воде; слейте воду."],
    ["ПРОМОЙТЕ РИС ВОДОЙ. СЛЕЙТЕ ВОДУ."],
    ["Промойте рис водой и слейте воду."],
    ["Положите рис в воду и варите до мягкости."],
    ["Опустите рис в кипящую воду, затем отварите 15 минут."],
])
def test_cooking_medium_does_not_depend_on_generation_mode(mode, instructions):
    value = draft(*instructions)
    generator = FixedGenerator(value)
    result = generate_recipe(request(mode), generator)
    assert result.ingredients == value.ingredients
    assert result.steps == value.steps
    assert result.missing_products == []
    assert generator.calls == 1


@pytest.mark.parametrize("mode", ["preferences", "from_products"])
@pytest.mark.parametrize("instruction", [
    "Добавьте воду и перемешайте.",
    "Разведите рис водой.",
    "Смешайте рис с водой.",
    "Влейте воду в соус.",
    "Растворите рис в воде.",
    "Пейте воду.",
    "Используйте воду.",
    "Положите рис в воду и подайте.",
    "Положите рис в воду и варите. Смешайте с водой.",
    "Промойте рис водой и добавьте воду.",
    "Промойте рис водой. Влейте воду.",
    "Промойте рис водой, смешайте с водой.",
    "Промойте рис водой; воду добавьте в соус.",
    "Промойте водой рис с добавлением воды.",
])
def test_consumed_or_ambiguous_water_still_requires_an_ingredient(mode, instruction):
    with pytest.raises(RecipeRequestError) as caught:
        generate_recipe(request(mode), FixedGenerator(draft(instruction)))
    assert caught.value.reason_code == "ingredient_consistency"
    assert "вода" in str(caught.value)


@pytest.mark.parametrize("mode", ["preferences", "from_products"])
def test_water_in_title_cannot_be_hidden_by_a_rinsing_step(mode):
    with pytest.raises(RecipeRequestError) as caught:
        generate_recipe(request(mode), FixedGenerator(draft(
            "Промойте рис водой.", title="Рис с добавлением воды",
        )))
    assert caught.value.reason_code == "ingredient_consistency"


@pytest.mark.parametrize("mode", ["preferences", "from_products"])
def test_other_missing_ingredients_are_not_treated_as_cooking_water(mode):
    with pytest.raises(RecipeRequestError) as caught:
        generate_recipe(request(mode), FixedGenerator(draft(
            "Промойте рис водой и добавьте молоко.",
        )))
    assert caught.value.reason_code == "ingredient_consistency"
    assert "молоко" in str(caught.value)


@pytest.mark.parametrize("mode", ["preferences", "from_products"])
def test_exclusion_check_precedes_the_cooking_medium_exception(mode):
    with pytest.raises(RecipeRequestError) as caught:
        generate_recipe(request(mode, exclusions=["вода"]), FixedGenerator(draft("Промойте рис водой.")))
    assert caught.value.reason_code == "excluded_ingredient"


def test_water_as_ingredient_preserves_quantity_without_buying_it():
    value = draft("Добавьте воду.", ingredients=[
        RecipeIngredient("рис", "100 г"), RecipeIngredient("вода", "200 мл"),
    ])
    result = generate_recipe(request(), FixedGenerator(value))
    assert result.ingredients == value.ingredients
    assert result.missing_products == []
    assert generate_recipe(request("from_products"), FixedGenerator(value)).ingredients == value.ingredients
    assert generate_recipe(request("from_products", products=["рис", "вода"]),
                           FixedGenerator(value)).ingredients == value.ingredients


@pytest.mark.parametrize("mode", ["preferences", "from_products"])
@pytest.mark.parametrize("step", ["Залейте водой.", "Залейте рис кипятком, затем готовьте под крышкой."])
def test_plain_water_missing_from_plov_is_restored_without_guessing_quantity(mode, step):
    ingredients = [RecipeIngredient(name, "100 г") for name in ("рис", "морковь", "лук", "куриное филе")]
    value = draft("Промойте рис водой.", step, title="Плов с курицей", ingredients=ingredients)
    command = request(mode, products=[item.name for item in ingredients], exclusions=["молоко"])
    generator = FixedGenerator(value)
    result = generate_recipe(command, generator)
    assert result.ingredients == [*ingredients, RecipeIngredient("вода", None)]
    assert result.missing_products == []
    assert "вода" not in result.input_products
    assert generator.calls == 1
    assert value.ingredients == ingredients


def test_water_repair_does_not_allow_excluded_water_or_another_missing_product():
    for step, exclusions, reason in [
        ("Залейте кипятком.", ["вода"], "excluded_ingredient"),
        ("Залейте водой и добавьте молоко.", [], "ingredient_consistency"),
        ("Залейте кокосовой водой.", [], "ingredient_consistency"),
    ]:
        with pytest.raises(RecipeRequestError) as caught:
            generate_recipe(request("from_products", exclusions=exclusions), FixedGenerator(draft(step)))
        assert caught.value.reason_code == reason


@pytest.mark.parametrize("scope", ["replace", "adjust", "clarify"])
def test_refinement_preserves_the_composition_contract_when_water_is_needed(scope):
    source = draft("Приготовьте рис.")
    command = RefineRecipeCommand(source, request("from_products"), scope, "Готовить в кастрюле")
    if scope == "clarify":
        with pytest.raises(RecipeRequestError, match="изменился состав"):
            refine_recipe(command, FixedGenerator(draft("Залейте кипятком.")))
    else:
        result = refine_recipe(command, FixedGenerator(draft("Залейте кипятком.")))
        assert result.ingredients == [*source.ingredients, RecipeIngredient("вода", None)]


@pytest.mark.parametrize("scope", ["replace", "adjust", "clarify"])
@pytest.mark.parametrize("mode", ["preferences", "from_products"])
def test_refinement_uses_the_same_water_contract_without_changing_composition(scope, mode):
    source = draft("Приготовьте рис.")
    candidate = draft("Промойте рис водой, затем приготовьте в кастрюле.")
    result = refine_recipe(RefineRecipeCommand(source, request(mode), scope, "Объясните шаг"),
                           FixedGenerator(candidate))
    assert result.ingredients == source.ingredients
    assert source.steps == [RecipeStep("Приготовьте рис.")]


def test_water_exception_does_not_skip_the_optional_review():
    class FailedReview:
        def check(self, *_args, **_kwargs):
            raise RuntimeError("synthetic review failure")

    with pytest.raises(RecipeSafetyCheckError):
        generate_recipe(request(ai_review_enabled=True), FixedGenerator(draft("Промойте рис водой.")), FailedReview())


@pytest.mark.parametrize("mode", ["preferences", "from_products"])
def test_structured_adapter_explains_the_same_exception_to_the_provider(mode):
    class JsonClient:
        instruction = None

        def request_json(self, system_instruction, _input_json):
            self.instruction = system_instruction
            return json.dumps({
                "status": "recipe", "title": "Рис", "ingredients": [{"name": "рис", "quantity": "100 г"}],
                "steps": [{"instruction": "Промойте рис водой."}],
            }, ensure_ascii=False)

    client = JsonClient()
    result = generate_recipe(request(mode), StructuredRecipeGenerator(client))
    assert result.title == "Рис"
    assert "В обоих режимах" in client.instruction
    assert "готовое блюдо" in client.instruction
    assert "Каждый продукт" in client.instruction
