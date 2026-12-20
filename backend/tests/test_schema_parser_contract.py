"""Схема и промпт сверяются с настоящим парсером без сети и новых зависимостей."""
from copy import deepcopy
import json

import pytest

from app.generator import RecipeGenerationError, RecipeRefusedError, StructuredRecipeGenerator
from app.recipe_schema import (
    QUANTITY_EXAMPLES,
    QUANTITY_FORMAT_INSTRUCTION,
    RECIPE_ARRAY_LIMITS,
    RECIPE_OUTPUT_INSTRUCTION,
    RECIPE_RESPONSE_SCHEMA,
    RECIPE_STRING_LIMITS,
)


def payload():
    return {
        "status": "recipe", "title": "Рис", "preparation_time_minutes": 10,
        "estimated_difficulty": 2, "source_products": ["рис"],
        "ingredients": [{"name": "рис", "quantity": "100 г"}],
        "steps": [{"instruction": "Отварите рис.", "duration_minutes": 10}],
        "missing_products": [],
    }


def set_value(value, path, replacement):
    current = value
    for component in path[:-1]:
        current = current[component]
    current[path[-1]] = replacement


class CapturingClient:
    def __init__(self, value):
        self.response = json.dumps(value, ensure_ascii=False)
        self.calls = []

    def request_json(self, instruction, source):
        self.calls.append((instruction, source))
        return self.response


@pytest.mark.parametrize("quantity", QUANTITY_EXAMPLES)
def test_advertised_quantity_examples_pass_real_parser_and_share_schema_prompt(quantity):
    data = payload()
    data["ingredients"][0]["quantity"] = quantity
    client = CapturingClient(data)

    result = StructuredRecipeGenerator(client).generate("from_products", ["рис"], [], None)

    assert result.ingredients[0].quantity == quantity
    assert len(client.calls) == 1
    instruction = client.calls[0][0]
    assert RECIPE_OUTPUT_INSTRUCTION in instruction
    assert QUANTITY_FORMAT_INSTRUCTION in instruction
    schema = RECIPE_RESPONSE_SCHEMA["properties"]["ingredients"]["items"]["properties"]["quantity"]
    assert schema["description"] == QUANTITY_FORMAT_INSTRUCTION
    assert "pattern" not in schema
    assert quantity in schema["description"]


@pytest.mark.parametrize("quantity", ["100 гр.", "1 пакет", "100 г молока", "100"])
def test_unsupported_quantity_is_still_rejected_without_autofix_or_second_call(quantity):
    data = payload()
    data["ingredients"][0]["quantity"] = quantity
    client = CapturingClient(data)

    with pytest.raises(RecipeGenerationError) as caught:
        StructuredRecipeGenerator(client).generate("from_products", ["рис"], [], None)

    assert isinstance(caught.value.__cause__, ValueError)
    assert len(client.calls) == 1
    assert json.loads(client.response)["ingredients"][0]["quantity"] == quantity


TIME_FIELDS = [
    (
        ("preparation_time_minutes",),
        RECIPE_RESPONSE_SCHEMA["properties"]["preparation_time_minutes"],
    ),
    (
        ("steps", 0, "duration_minutes"),
        RECIPE_RESPONSE_SCHEMA["properties"]["steps"]["items"]["properties"]["duration_minutes"],
    ),
]


@pytest.mark.parametrize("path,schema", TIME_FIELDS)
def test_native_minutes_bounds_match_real_parser_at_both_boundaries(path, schema):
    assert schema["type"] == ["integer", "null"]
    assert (schema["minimum"], schema["maximum"]) == (1, 1440)
    for value in (None, schema["minimum"], schema["maximum"]):
        data = payload()
        set_value(data, path, value)
        result = StructuredRecipeGenerator._parse_recipe(data)
        actual = result.preparation_time_minutes if path[0] == "preparation_time_minutes" else result.steps[0].duration_minutes
        assert actual == value


@pytest.mark.parametrize("path,schema", TIME_FIELDS)
def test_values_outside_native_minutes_bounds_are_rejected_by_real_parser(path, schema):
    for value in (schema["minimum"] - 1, schema["maximum"] + 1, -1, True, 1.5):
        data = payload()
        set_value(data, path, value)
        with pytest.raises(ValueError):
            StructuredRecipeGenerator._parse_recipe(data)


@pytest.mark.parametrize("field,expected_limit", [
    ("ingredients", 40), ("steps", 12), ("source_products", 40), ("missing_products", 40),
])
def test_native_array_bound_matches_actual_parser_limit(field, expected_limit):
    schema = RECIPE_RESPONSE_SCHEMA["properties"][field]
    assert schema["maxItems"] == RECIPE_ARRAY_LIMITS[field] == expected_limit
    data = payload()
    template = data[field][0] if data[field] else "рис"
    data[field] = [deepcopy(template) for _ in range(schema["maxItems"])]
    result = StructuredRecipeGenerator._parse_recipe(data)
    assert len(getattr(result, field)) == schema["maxItems"]

    data[field].append(deepcopy(template))
    with pytest.raises(ValueError):
        StructuredRecipeGenerator._parse_recipe(data)


STRING_FIELDS = [
    (("title",), "title", RECIPE_RESPONSE_SCHEMA["properties"]["title"], 200),
    (("ingredients", 0, "name"), "ingredient_name",
     RECIPE_RESPONSE_SCHEMA["properties"]["ingredients"]["items"]["properties"]["name"], 100),
    (("ingredients", 0, "quantity"), "quantity",
     RECIPE_RESPONSE_SCHEMA["properties"]["ingredients"]["items"]["properties"]["quantity"], 40),
    (("steps", 0, "instruction"), "instruction",
     RECIPE_RESPONSE_SCHEMA["properties"]["steps"]["items"]["properties"]["instruction"], 500),
    (("source_products", 0), "product_name",
     RECIPE_RESPONSE_SCHEMA["properties"]["source_products"]["items"], 100),
    (("missing_products", 0), "product_name",
     RECIPE_RESPONSE_SCHEMA["properties"]["missing_products"]["items"], 100),
]


@pytest.mark.parametrize("path,limit_name,schema,expected_limit", STRING_FIELDS)
def test_described_string_bound_is_enforced_by_real_parser(path, limit_name, schema, expected_limit):
    limit = RECIPE_STRING_LIMITS[limit_name]
    assert limit == expected_limit
    assert f"до {limit} символов" in schema["description"]
    assert f"до {limit} символов" in RECIPE_OUTPUT_INSTRUCTION
    assert "minLength" not in schema and "maxLength" not in schema
    data = payload()
    if path[0] == "missing_products":
        data["missing_products"] = ["рис"]

    def text(size):
        return "1" + " " * (size - 2) + "г" if limit_name == "quantity" else "я" * size

    set_value(data, path, text(limit))
    StructuredRecipeGenerator._parse_recipe(data)
    set_value(data, path, text(limit + 1))
    with pytest.raises(ValueError):
        StructuredRecipeGenerator._parse_recipe(data)


@pytest.mark.parametrize("field", ["ingredients", "steps"])
def test_recipe_still_requires_nonempty_ingredients_and_steps(field):
    data = payload()
    data[field] = []
    with pytest.raises(ValueError):
        StructuredRecipeGenerator._parse_recipe(data)


def test_refusal_keeps_empty_fields_and_is_not_reported_as_provider_failure():
    schema = RECIPE_RESPONSE_SCHEMA["properties"]
    assert "rejected" in schema["status"]["enum"]
    assert schema["ingredients"].get("minItems", 0) == 0
    assert schema["steps"].get("minItems", 0) == 0
    data = {
        "status": "rejected", "title": "", "preparation_time_minutes": None,
        "estimated_difficulty": None, "source_products": [],
        "ingredients": [], "steps": [], "missing_products": [],
    }
    client = CapturingClient(data)
    with pytest.raises(RecipeRefusedError):
        StructuredRecipeGenerator(client).generate("from_products", ["рис"], [], None)
    assert len(client.calls) == 1
