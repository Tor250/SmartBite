"""Регрессии буквального запаса и явных вариантов названия курицы."""
import json

import pytest

from app.application.recipes import GenerateRecipeCommand, RecipeRequestError, generate_recipe
from app.generator import StructuredRecipeGenerator


SOURCE_PRODUCTS = ["картофель", "мясо курица", "рыба"]


class InventoryProvider:
    """Возвращает синтетический JSON без сети и внешней модели."""

    def __init__(self, source_products, ingredients, instruction):
        self.calls = []
        self.response = {
            "status": "recipe",
            "title": "Ужин",
            "source_products": source_products,
            "ingredients": [{"name": name, "quantity": "100 г"} for name in ingredients],
            "preparation_time_minutes": 25,
            "estimated_difficulty": 2,
            "steps": [{"instruction": instruction, "duration_minutes": 25}],
            "missing_products": [],
        }

    def request_json(self, _instruction, input_json):
        self.calls.append(json.loads(input_json))
        return json.dumps(self.response, ensure_ascii=False)


def generate_from_inventory(source_products, ingredients, *, exclusions=None, instruction=None):
    raw = ", ".join(source_products)
    provider = InventoryProvider(
        source_products,
        ingredients,
        instruction or "Приготовьте указанные продукты в кастрюле на плите 25 минут.",
    )
    command = GenerateRecipeCommand(
        mode="from_products",
        products=[],
        products_text=raw,
        description="Ужин",
        preferences=[],
        exclusions=exclusions or [],
    )
    result = generate_recipe(command, StructuredRecipeGenerator(provider))
    assert len(provider.calls) == 1
    assert provider.calls[0]["products_text"] == raw
    return result


@pytest.mark.parametrize("chicken", ["курица", "мясо курица"])
def test_literal_chicken_meat_variant_keeps_the_complete_raw_inventory(chicken):
    result = generate_from_inventory(
        SOURCE_PRODUCTS,
        ["картофель", chicken],
        exclusions=["молоко"],
        instruction="Нарежьте курицу и картофель. Приготовьте в кастрюле на плите 25 минут.",
    )
    assert result.input_products == SOURCE_PRODUCTS
    assert [item.name for item in result.ingredients] == ["картофель", chicken]
    assert result.missing_products == []


@pytest.mark.parametrize("chicken", ["курица", "мясо курица"])
def test_literal_chicken_meat_variant_cannot_bypass_chicken_exclusion(chicken):
    with pytest.raises(RecipeRequestError, match="пищевое исключение"):
        generate_from_inventory(
            SOURCE_PRODUCTS,
            ["картофель", chicken],
            exclusions=["курица"],
        )


@pytest.mark.parametrize("extra", ["оливковое масло", "рыба"])
def test_chicken_variant_does_not_add_an_absent_product_to_inventory(extra):
    with pytest.raises(RecipeRequestError, match="нет в вашем списке"):
        generate_from_inventory(
            ["картофель", "мясо курица"],
            ["картофель", "курица", extra],
        )


@pytest.mark.parametrize("hidden", ["молоко", "яйцо", "оливковое масло"])
def test_chicken_variant_does_not_allow_hidden_step_ingredients(hidden):
    with pytest.raises(RecipeRequestError, match="нет в списке ингредиентов"):
        generate_from_inventory(
            SOURCE_PRODUCTS,
            ["картофель", "курица"],
            instruction=f"Добавьте {hidden}.",
        )


@pytest.mark.parametrize("stock,ingredient", [
    ("йогурт", "греческий йогурт"),
    ("греческий йогурт", "йогурт"),
])
def test_plain_and_greek_yogurt_remain_distinct_inventory_products(stock, ingredient):
    with pytest.raises(RecipeRequestError, match="нет в вашем списке"):
        generate_from_inventory(
            [stock],
            [ingredient],
            instruction="Перемешайте йогурт.",
        )


def test_literal_variant_does_not_strip_other_chicken_product_qualifiers():
    with pytest.raises(RecipeRequestError, match="нет в вашем списке"):
        generate_from_inventory(["копчёная курица"], ["курица"])
