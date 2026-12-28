"""Полный текст исключений: пояснения не скрывают продукты от серверной проверки."""
import json

import pytest

from app import main
from app.generator import StructuredRecipeGenerator
from app.safety import (
    canonical_name,
    check_ingredients,
    contains_excluded_name,
    mentioned_known_ingredients,
    normalize_ingredient_name,
)


ANNOTATIONS = [
    "(на молоке)",
    "((на молоке))",
    "(«молоко»)",
    "(молоко′)",
    "(молоко\u0301)",
]
ENDPOINTS = ["/api/v1/recipes/generate", "/api/v1/mvp/recipes/generate"]


@pytest.mark.parametrize("annotation", ANNOTATIONS)
def test_full_text_exclusion_is_not_removed_with_parentheses_or_marks(annotation):
    text = "рис " + annotation
    assert contains_excluded_name(text, ["молоко"])
    result = check_ingredients([text], ["молоко"])
    assert result.allowed is False
    assert "пищевое исключение" in result.reason


@pytest.mark.parametrize("text,exclusion", [
    ("рис (с натуральным йогуртом)", "молоко"),
    ("рис ((со сливочным маслом))", "молоко"),
    ("гарнир (лосось)", "рыба"),
])
def test_full_text_keeps_existing_exclusion_groups(text, exclusion):
    assert contains_excluded_name(text, [exclusion])
    assert check_ingredients([text], [exclusion]).allowed is False


@pytest.mark.parametrize("text", [
    "Рис (сухой)",
    "Рис ((подготовленный))",
    "Рис («молоковоз» — название записки)",
])
def test_full_text_does_not_match_an_exclusion_inside_an_unrelated_word(text):
    assert contains_excluded_name(text, ["молоко"]) is False


def test_canonical_normalization_and_specific_known_names_are_unchanged():
    assert normalize_ingredient_name("  РИС (сухой),  ") == "рис"
    assert canonical_name("РИС (сухой)") == "рис"
    assert canonical_name("ржаной хлеб (подсушенный)") == "ржаной хлеб"
    assert canonical_name("хлеб") == "хлеб"
    assert canonical_name("натуральный йогурт") == "йогурт"
    assert canonical_name("греческий йогурт") == "греческий йогурт"
    assert canonical_name("греческий йогурт") != canonical_name("йогурт")
    assert canonical_name("рисовая бумага") is None
    assert mentioned_known_ingredients("Возьмите ржаной хлеб и рис (сухой).") == {"ржаной хлеб", "рис"}


def test_state_annotation_does_not_block_known_product_or_weaken_unknown_checks():
    assert check_ingredients(["рис (сухой)"], ["молоко"]).allowed is True
    assert check_ingredients(["киноа (сухая)"], ["молоко"]).allowed is True
    assert check_ingredients(["особый соус (сухой)"], ["молоко"]).allowed is False
    assert check_ingredients(["рис (сухой)"], ["неподдержанное исключение"]).allowed is False


class SyntheticProvider:
    def __init__(self, ingredient="рис", title="Ужин",
                 instruction="Приготовьте указанный продукт.", source=None):
        self.calls = []
        self.response = {
            "status": "recipe",
            "title": title,
            "preparation_time_minutes": 10,
            "estimated_difficulty": 2,
            "source_products": ["рис", "молоко"] if source is None else source,
            "ingredients": [{"name": ingredient, "quantity": "100 г"}],
            "steps": [{"instruction": instruction, "duration_minutes": 10}],
            "missing_products": [],
        }

    def request_json(self, instruction, source):
        self.calls.append(json.loads(source))
        return json.dumps(self.response, ensure_ascii=False)


@pytest.mark.parametrize("endpoint", ENDPOINTS)
@pytest.mark.parametrize("annotation", ANNOTATIONS)
@pytest.mark.parametrize("placement", ["ingredient", "title", "step"])
def test_raw_generation_rejects_milk_in_full_text_without_returning_recipe(
    api_client, monkeypatch, endpoint, annotation, placement,
):
    values = {
        "ingredient": "рис", "title": "Ужин",
        "instruction": "Приготовьте указанный продукт.",
    }
    field = "instruction" if placement == "step" else placement
    values[field] += " " + annotation
    provider = SyntheticProvider(**values)
    monkeypatch.setattr(main, "generator", StructuredRecipeGenerator(provider))

    response = api_client.post(endpoint, json={
        "products_text": "рис, молоко", "exclusions": ["молоко"],
    })

    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "RECIPE_REJECTED"
    assert "исключени" in body["message"]
    assert "title" not in body and "ingredients" not in body and "steps" not in body
    assert len(provider.calls) == 1
    assert provider.calls[0]["products_text"] == "рис, молоко"


@pytest.mark.parametrize("endpoint", ENDPOINTS)
def test_raw_generation_accepts_dry_rice_annotation_and_preserves_input(
    api_client, monkeypatch, endpoint,
):
    provider = SyntheticProvider(ingredient="рис (сухой)", title="Рис",
                                 instruction="Отварите рис в воде 10 минут.", source=["рис"])
    monkeypatch.setattr(main, "generator", StructuredRecipeGenerator(provider))

    response = api_client.post(endpoint, json={
        "products_text": "рис", "exclusions": ["молоко"],
    })

    assert response.status_code == 200
    assert response.json()["input_products"] == ["рис"]
    assert response.json()["ingredients"] == [{"name": "рис (сухой)", "quantity": "100 г"}]
    assert len(provider.calls) == 1
