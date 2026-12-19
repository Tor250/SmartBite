"""Проверки границ ввода; данные и модель синтетические."""
import pytest

from app.product_input import ProductInputError, parse_products


@pytest.mark.parametrize("text,expected,method", [
    ("", [], "empty"),
    ("  мясо  ", ["мясо"], "single"),
    ("куриная грудка", ["куриная грудка"], "single"),
    ("сливочное масло", ["сливочное масло"], "single"),
    ("мясо рис", ["мясо", "рис"], "dictionary"),
    ("Мясо   РИС", ["Мясо", "РИС"], "dictionary"),
    ("куриная грудка рис сливочное масло", ["куриная грудка", "рис", "сливочное масло"], "dictionary"),
    ("мясо и рис", ["мясо", "рис"], "dictionary"),
    ("яблоки бананы", ["яблоки", "бананы"], "dictionary"),
    ("кокосовое молоко рис", ["кокосовое молоко", "рис"], "dictionary"),
    ("чёрный перец рис", ["чёрный перец", "рис"], "dictionary"),
    ("картофель, яйца\nзелень; творог", ["картофель", "яйца", "зелень", "творог"], "separators"),
    ("  соус неизвестной марки, рис", ["соус неизвестной марки", "рис"], "separators"),
    ('"куриная грудка", рис', ["куриная грудка", "рис"], "separators"),
    ("«куриная грудка»", ["куриная грудка"], "single"),
    ("овощи\r\n,; ,", ["овощи"], "separators"),
    ("суперпродукт", ["суперпродукт"], "single"),
])
def test_product_boundaries(text, expected, method):
    result = parse_products(text)
    assert result.products == expected
    assert result.method == method


@pytest.mark.parametrize("text", ["неизвестный соус рис", "кукурузные хлопья йогурт", "и рис", "рис и", "рис " * 81])
def test_ambiguous_or_unknown_input_asks_for_separators(text):
    with pytest.raises(ProductInputError, match="запятые|запятыми"):
        parse_products(text)


def test_two_possible_boundaries_are_not_guessed(monkeypatch):
    from app import product_input
    monkeypatch.setattr(product_input, "_NAMES", {"а", "б", "в", "а б", "б в"})
    monkeypatch.setattr(product_input, "_MAX_WORDS", 2)
    with pytest.raises(ProductInputError, match="однозначно"):
        parse_products("а б в")


@pytest.mark.parametrize("text", ["x" * 101, ",".join(["рис"] * 41), "x" * 4001])
def test_input_limits(text):
    with pytest.raises(ProductInputError):
        parse_products(text)


def test_parse_api_does_not_call_generator_or_save_recipes(api_client, monkeypatch):
    from app import main
    def forbidden(*args, **kwargs):
        raise AssertionError("Разбор не должен вызывать генерацию.")
    monkeypatch.setattr(main.generation_runner, "run", forbidden)
    result = api_client.post("/api/products/parse", json={"text": "мясо рис"})
    assert result.status_code == 200
    assert result.json() == {"products": ["мясо", "рис"], "method": "dictionary"}
    assert api_client.post("/api/products/parse", json={"text": "неизвестный соус рис"}).status_code == 422
    assert api_client.post("/api/products/parse", json={"text": "x" * 4001}).status_code == 422
    assert api_client.post("/api/products/parse", json={"text": ""}).json()["products"] == []


def test_parsed_products_still_use_server_inventory_and_exclusions(api_client):
    parsed = api_client.post("/api/products/parse", json={"text": "рис томат"}).json()["products"]
    allowed = api_client.post("/api/v1/recipes/generate", json={"mode": "from_products", "products": parsed, "exclusions": ["молоко"]})
    assert allowed.status_code == 200
    assert [item["name"] for item in allowed.json()["ingredients"]] == ["рис", "томат"]
    blocked = api_client.post("/api/v1/recipes/generate", json={"mode": "from_products", "products": parsed, "exclusions": ["рис"]})
    assert blocked.status_code == 422
    assert blocked.json()["code"] == "RECIPE_REJECTED"
