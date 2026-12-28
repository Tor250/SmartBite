"""Неизвестное исключение объясняется до вызова модели, запреты не ослабляются."""
import pytest
from app import main
from app.application.recipes import GenerateRecipeCommand, RecipeRequestError, generate_recipe
from app.generator import RecipeDraft, RecipeIngredient, RecipeStep
from app.safety import check_exclusions, check_ingredients
from app.models import GenerationDiagnostic
from sqlalchemy import select


class RecordingGenerator:
    def __init__(self):
        self.calls = []
    def generate(self, mode, products, preferences, description):
        self.calls.append(description)
        return RecipeDraft("Рис", [RecipeIngredient("рис", "100 г")], 15,
                           [RecipeStep("Сварите рис.")], [])


def command(**extra):
    return GenerateRecipeCommand(mode="from_products", products=["рис"], description=None,
        preferences=[], exclusions=extra.pop("exclusions", []), **extra)


def test_unknown_name_and_location_are_explicit():
    result = check_exclusions(["непонятный-продукт"])
    assert not result.allowed
    assert "«непонятный-продукт»" in result.reason
    assert "Что не добавлять в этот рецепт" in result.reason and "профил" in result.reason
    assert not check_ingredients(["рис"], ["непонятный-продукт"]).allowed


def test_unknown_exclusion_does_not_spend_a_model_call():
    generator = RecordingGenerator()
    with pytest.raises(RecipeRequestError) as failure:
        generate_recipe(command(exclusions=["непонятный-продукт"]), generator)
    assert failure.value.reason_code == "unsupported_exclusion"
    assert generator.calls == []


def test_valid_food_exclusions_reach_generator_as_explicit_requirements():
    generator = RecordingGenerator()
    result = generate_recipe(command(exclusions=["молоко"]), generator)
    assert result.title == "Рис" and len(generator.calls) == 1
    assert "молоко" in generator.calls[0] and "Пищевые исключения" in generator.calls[0]


@pytest.mark.parametrize("value", ["сахор", "!!!", "неизвестное"])
def test_error_keeps_unknown_exclusion_blocked(value):
    assert not check_exclusions([value]).allowed


def test_empty_exclusion_and_known_synonym_are_handled_explicitly():
    assert check_exclusions([" ", "молоко"]).allowed
    assert not check_ingredients(["рис (на молоке)"], ["молоко"]).allowed


def test_unknown_exclusion_api_is_actionable_without_provider_call(api_client, db_session, monkeypatch):
    generator = RecordingGenerator()
    monkeypatch.setattr(main, "generator", generator)
    response = api_client.post("/api/v1/recipes/generate",
        json={"products": ["рис"], "exclusions": ["непонятный-продукт"]})
    assert response.status_code == 422 and generator.calls == []
    assert "непонятный-продукт" in response.json()["message"]
    row, = db_session.scalars(select(GenerationDiagnostic)).all()
    assert row.stage == "input" and row.reason_code == "unsupported_exclusion"
