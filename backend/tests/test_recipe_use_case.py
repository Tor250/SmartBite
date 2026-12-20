import pytest

from app.application import recipes as recipe_application
from app.application.recipes import (
    GenerateRecipeCommand,
    RecipeRequestError,
    RecipeSafetyCheckError,
    generate_recipe,
)
from app.generator import DemoRecipeGenerator, RecipeDraft, RecipeIngredient, RecipeStep


def command(**overrides):
    values = {
        "mode": "from_products",
        "products": ["рис", "томат"],
        "description": None,
        "preferences": ["без жарки"],
        "exclusions": [],
    }
    values.update(overrides)
    return GenerateRecipeCommand(**values)


def test_use_case_passes_user_preferences_to_generator():
    recipe = generate_recipe(command(), DemoRecipeGenerator())

    assert recipe.title
    assert [item.name for item in recipe.ingredients] == ["рис", "томат"]


@pytest.mark.parametrize("mode,products,expected", [
    ("from_products", ["рис", "томат"], []),
    ("preferences", ["рис"], ["томат"]),
    ("preferences", ["риса"], ["томат"]),
    ("preferences", [], []),
])
def test_missing_products_are_derived_from_validated_ingredients(mode, products, expected):
    class Generator:
        def generate(self, *_args):
            return RecipeDraft("Рис", [RecipeIngredient("рис", "100 г"), RecipeIngredient("томат", "1 шт.")],
                               None, [RecipeStep("Смешайте продукты.")], ["кирпич"])

    result = generate_recipe(command(mode=mode, products=products), Generator())
    assert result.missing_products == expected


def test_use_case_rejects_empty_inventory_request():
    with pytest.raises(RecipeRequestError, match="Укажите продукты"):
        generate_recipe(command(products=[]), DemoRecipeGenerator())


def test_use_case_rejects_empty_preferences_request():
    with pytest.raises(RecipeRequestError, match="Опишите пожелания"):
        generate_recipe(command(mode="preferences", description=None, preferences=[]), DemoRecipeGenerator())


def test_use_case_rejects_unknown_request_mode():
    with pytest.raises(RecipeRequestError, match="поддерживаемый тип"):
        generate_recipe(command(mode="unknown"), DemoRecipeGenerator())


def test_use_case_does_not_return_candidate_that_matches_exclusion():
    with pytest.raises(RecipeRequestError, match="исключение"):
        generate_recipe(command(exclusions=["рис"]), DemoRecipeGenerator())


def test_use_case_fails_closed_when_exclusion_check_raises(monkeypatch):
    def failed_check(*_args, **_kwargs):
        raise RuntimeError("internal checker detail")

    monkeypatch.setattr(recipe_application, "check_ingredients", failed_check)
    with pytest.raises(RecipeSafetyCheckError, match="Рецепт не показан") as error:
        generate_recipe(command(), DemoRecipeGenerator())
    assert "internal checker detail" not in str(error.value)


def test_use_case_rejects_incomplete_generator_output():
    class BrokenGenerator:
        def generate(self, mode, products, preferences, description):
            return RecipeDraft("", [], None, [], [])

    with pytest.raises(RecipeRequestError, match="неполный рецепт"):
        generate_recipe(command(), BrokenGenerator())


def test_use_case_rejects_ingredient_that_was_not_in_the_inventory():
    class GeneratorWithExtraIngredient:
        def generate(self, mode, products, preferences, description):
            return RecipeDraft(
                "Рис с молоком",
                [RecipeIngredient("рис", "100 г"), RecipeIngredient("молоко", "100 мл")],
                None,
                [RecipeStep("Смешайте продукты.")],
                [],
            )

    with pytest.raises(RecipeRequestError, match="нет в вашем списке"):
        generate_recipe(command(), GeneratorWithExtraIngredient())


def test_use_case_rejects_exclusion_mentioned_only_in_preparation_steps():
    class GeneratorWithHiddenExclusion:
        def generate(self, mode, products, preferences, description):
            return RecipeDraft(
                "Рис с томатами",
                [RecipeIngredient("рис", "100 г"), RecipeIngredient("томат", "1 шт.")],
                None,
                [RecipeStep("Добавьте молоко и перемешайте.")],
                [],
            )

    with pytest.raises(RecipeRequestError, match="упоминание пищевого исключения"):
        generate_recipe(command(exclusions=["молоко"]), GeneratorWithHiddenExclusion())


def test_use_case_rejects_known_product_mentioned_only_in_preparation_steps():
    class GeneratorWithUnlistedStepIngredient:
        def generate(self, mode, products, preferences, description):
            return RecipeDraft(
                "Рис с томатом",
                [RecipeIngredient("рис", "100 г"), RecipeIngredient("томат", "1 шт.")],
                None,
                [RecipeStep("Добавьте картофель и перемешайте.")],
                [],
            )

    with pytest.raises(RecipeRequestError, match="нет в списке ингредиентов"):
        generate_recipe(command(), GeneratorWithUnlistedStepIngredient())


def test_use_case_allows_water_as_cooking_medium_without_listing_it_as_a_product():
    class GeneratorThatBoilsPotatoes:
        def generate(self, mode, products, preferences, description):
            return RecipeDraft(
                "Варёный картофель",
                [RecipeIngredient("картофель", "2 шт.")],
                25,
                [RecipeStep("Положите картофель в воду и варите до мягкости.")],
                [],
            )

    recipe = generate_recipe(
        command(products=["картофель"], preferences=[]),
        GeneratorThatBoilsPotatoes(),
    )

    assert recipe.ingredients == [RecipeIngredient("картофель", "2 шт.")]


def test_use_case_rejects_non_quantity_text_in_quantity_field():
    class GeneratorWithHiddenIngredient:
        def generate(self, mode, products, preferences, description):
            return RecipeDraft(
                "Рис с томатами",
                [RecipeIngredient("рис", "100 г молока"), RecipeIngredient("томат", "1 шт.")],
                None,
                [RecipeStep("Приготовьте продукты.")],
                [],
            )

    with pytest.raises(RecipeRequestError, match="количество одного из ингредиентов"):
        generate_recipe(command(), GeneratorWithHiddenIngredient())


def test_use_case_keeps_ingredient_quantities_and_allows_missing_cooking_time():
    class GeneratorWithQuantities:
        def generate(self, mode, products, preferences, description):
            return RecipeDraft(
                "Рис с томатом",
                [RecipeIngredient("рис", "100 г"), RecipeIngredient("томат", "1 шт.")],
                None,
                [RecipeStep("Приготовьте продукты.")],
                [],
            )

    recipe = generate_recipe(command(), GeneratorWithQuantities())

    assert recipe.ingredients[0].quantity == "100 г"
    assert recipe.preparation_time_minutes is None


def test_use_case_passes_difficulty_equipment_and_kitchen_context_to_generator():
    class CapturingGenerator:
        description = None

        def generate(self, mode, products, preferences, description):
            self.description = description
            return RecipeDraft(
                "Рис с томатом",
                [RecipeIngredient("рис", "100 г"), RecipeIngredient("томат", "1 шт.")],
                20,
                [RecipeStep("Приготовьте продукты.")],
                [],
            )

    provider = CapturingGenerator()
    recipe = generate_recipe(
        command(
            difficulty=4,
            equipment=["Микроволновка"],
            request_context="Готовлю в общежитии, духовки нет.",
        ),
        provider,
    )

    assert "скорее легко" in provider.description
    assert "(2 из 5, где 1 — легко, 5 — сложно)" in provider.description
    assert "Микроволновка" in provider.description
    assert "использовать все сразу не нужно" in provider.description
    assert "Готовлю в общежитии" in provider.description
    assert recipe.difficulty == 4
    assert recipe.equipment == ["Микроволновка"]
    assert recipe.request_context == "Готовлю в общежитии, духовки нет."


@pytest.mark.parametrize("difficulty", [0, 6, True])
def test_use_case_rejects_difficulty_outside_supported_scale(difficulty):
    with pytest.raises(RecipeRequestError, match="сложности"):
        generate_recipe(command(difficulty=difficulty), DemoRecipeGenerator())


@pytest.mark.parametrize(
    ("total_time", "step_time", "error_text"),
    [
        (0, 5, "время приготовления"),
        (True, 5, "время приготовления"),
        (20, 0, "время шага"),
        (20, True, "время шага"),
    ],
)
def test_use_case_rejects_invalid_recipe_and_step_times(total_time, step_time, error_text):
    class GeneratorWithInvalidTime:
        def generate(self, mode, products, preferences, description):
            return RecipeDraft(
                "Рис с томатом",
                [RecipeIngredient("рис", "100 г"), RecipeIngredient("томат", "1 шт.")],
                total_time,
                [RecipeStep("Приготовьте продукты.", step_time)],
                [],
            )

    with pytest.raises(RecipeRequestError, match=error_text):
        generate_recipe(command(), GeneratorWithInvalidTime())


class _CompoundConsistencyGenerator:
    def __init__(self, ingredients, instruction):
        self.ingredients, self.instruction = ingredients, instruction

    def generate(self, *_args):
        return RecipeDraft("Десерт", self.ingredients, None, [RecipeStep(self.instruction)], [])


def test_use_case_matches_declared_branded_compounds_without_changing_stock_or_quantities():
    ingredients = [
        RecipeIngredient("творог 5% Простоквашино", "200 г"),
        RecipeIngredient("греческий йогурт Teos 2%", "150 г"),
    ]
    recipe = generate_recipe(
        command(mode="preferences", products=["творог"]),
        _CompoundConsistencyGenerator(ingredients, "Смешайте творог с йогуртом."),
    )

    assert recipe.ingredients == ingredients
    assert recipe.input_products == ["творог"]
    # Согласованность шагов не подменяет прежнее точное сопоставление запасов.
    assert recipe.missing_products == [item.name for item in ingredients]


def test_use_case_matches_unbranded_compound_and_known_step_word_form():
    ingredient = RecipeIngredient("греческий йогурт", "150 г")
    recipe = generate_recipe(
        command(mode="preferences", products=[]),
        _CompoundConsistencyGenerator([ingredient], "Перемешайте с йогуртом."),
    )

    assert recipe.ingredients == [ingredient]


@pytest.mark.parametrize("extra", ["молоко", "оливковое масло", "яйцо"])
def test_use_case_compound_does_not_allow_another_unlisted_step_ingredient(extra):
    with pytest.raises(RecipeRequestError, match="нет в списке ингредиентов"):
        generate_recipe(
            command(mode="preferences", products=[]),
            _CompoundConsistencyGenerator(
                [RecipeIngredient("греческий йогурт Teos 2%", "150 г")],
                f"Смешайте йогурт и {extra}.",
            ),
        )


def test_use_case_compound_word_boundary_does_not_treat_raw_as_cheese():
    with pytest.raises(RecipeRequestError, match="нет в списке ингредиентов"):
        generate_recipe(
            command(mode="preferences", products=[]),
            _CompoundConsistencyGenerator(
                [RecipeIngredient("сырой рис", "100 г")],
                "Добавьте сыр к рису.",
            ),
        )


def test_use_case_branded_compound_still_fails_closed_with_active_milk_exclusion():
    # Полный текст теперь распознаёт молочный компонент и отклоняет точнее.
    with pytest.raises(RecipeRequestError, match="найдено пищевое исключение") as failure:
        generate_recipe(
            command(mode="preferences", products=[], exclusions=["молоко"]),
            _CompoundConsistencyGenerator(
                [RecipeIngredient("греческий йогурт Teos 2%", "150 г")],
                "Перемешайте йогурт.",
            ),
        )
    assert failure.value.reason_code == "excluded_ingredient"


def test_use_case_step_consistency_does_not_expand_from_products_inventory():
    with pytest.raises(RecipeRequestError, match="нет в вашем списке"):
        generate_recipe(
            command(products=["йогурт"]),
            _CompoundConsistencyGenerator(
                [RecipeIngredient("греческий йогурт Teos 2%", "150 г")],
                "Перемешайте йогурт.",
            ),
        )
