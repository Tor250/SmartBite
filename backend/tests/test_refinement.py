from dataclasses import replace

import pytest

from app.application.recipes import GenerateRecipeCommand, RecipeRequestError
from app.application.refinement import RefineRecipeCommand, refine_recipe
from app.generator import RecipeDraft, RecipeIngredient, RecipeStep


def draft(*, quantity="100 г", extra=False):
    ingredients = [RecipeIngredient("рис", quantity)]
    if extra:
        ingredients.append(RecipeIngredient("томат", "1 шт."))
    return RecipeDraft("Рис", ingredients, 20, [RecipeStep("Сварите рис в кастрюле.", 20)], [])


class CapturingGenerator:
    def __init__(self, result=None):
        self.result = result or draft()
        self.calls = []

    def generate(self, mode, products, preferences, description):
        self.calls.append((mode, products, preferences, description))
        return self.result


def command(scope="adjust", instruction="Подробнее объясни приготовление"):
    return RefineRecipeCommand(
        source=draft(),
        request=GenerateRecipeCommand("from_products", ["рис", "томат"], "быстрый обед", ["без жарки"], [], equipment=["Плита"]),
        scope=scope, instruction=instruction,
    )


def test_refinement_preserves_mode_inventory_and_passes_full_recipe_context():
    generator = CapturingGenerator()
    result = refine_recipe(command(), generator)

    mode, products, preferences, description = generator.calls[0]
    assert mode == "from_products"
    assert products == ["рис", "томат"]
    assert preferences == ["без жарки"]
    assert '"quantity": "100 г"' in description
    assert '"duration_minutes": 20' in description
    assert "Сварите рис в кастрюле." in description
    assert "быстрый обед" in description
    assert "Подробнее объясни приготовление" in description
    assert result.equipment == ["Плита"]


@pytest.mark.parametrize("scope", ["clarify", "adjust", "replace"])
def test_each_supported_scope_uses_common_recipe_checks(scope):
    assert refine_recipe(command(scope), CapturingGenerator()).title == "Рис"


@pytest.mark.parametrize("scope,instruction", [("unknown", "Измени"), ("adjust", "   ")])
def test_invalid_refinement_does_not_call_generator(scope, instruction):
    generator = CapturingGenerator()
    with pytest.raises(RecipeRequestError):
        refine_recipe(command(scope, instruction), generator)
    assert not generator.calls


@pytest.mark.parametrize("result", [draft(extra=True), draft(quantity="200 г")])
def test_clarification_cannot_change_composition_or_quantities(result):
    with pytest.raises(RecipeRequestError, match="состав или количество"):
        refine_recipe(command("clarify"), CapturingGenerator(result))


def test_clarification_allows_equivalent_quantity_spacing():
    assert refine_recipe(command("clarify"), CapturingGenerator(draft(quantity="100г"))).ingredients[0].quantity == "100г"


def test_refinement_keeps_exclusions_in_server_checks():
    original = command()
    forbidden = replace(original, request=replace(original.request, exclusions=["рис"]))
    with pytest.raises(RecipeRequestError):
        refine_recipe(forbidden, CapturingGenerator())


def test_refinement_does_not_allow_products_outside_inventory():
    original = command()
    restricted = replace(original, request=replace(original.request, products=["рис"]))
    with pytest.raises(RecipeRequestError, match="нет в вашем списке"):
        refine_recipe(restricted, CapturingGenerator(draft(extra=True)))
