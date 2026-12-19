import json
from copy import deepcopy
import pytest
from app import nutrition_api
from app.nutrition import BY_ID, CATALOG, NutritionUnavailable, OpenFoodFactsCatalog, ProductNotFound, estimate, find_product, quantity_grams


@pytest.mark.parametrize("value,expected", [("200 г", 200), ("0,25 кг", 250), ("1.5 kg", 1500), ("2 шт.", None), ("100 мл", None), ("по вкусу", None), ("100–200 г", None), (None, None), ("0 г", None), ("11000 г", None)])
def test_quantity_requires_mass_not_guessed_volume_or_piece(value, expected):
    assert quantity_grams(value) == expected


def test_catalog_source_and_raw_cooked_distinction():
    assert len(CATALOG) == 46
    assert find_product("РИС")["id"] != find_product("рис варёный")["id"]
    assert all(product["source_url"].startswith("https://fdc.nal.usda.gov/") for product in CATALOG)
    assert all(set(product["per_100g"]) == {"kcal", "protein", "fat", "carbs"} for product in CATALOG)
    assert find_product("редкий неизвестный ингредиент") is None


def test_calculation_is_weighted_and_incomplete_data_is_visible():
    labels = OpenFoodFactsCatalog(opener=lambda *_a, **_kw: pytest.fail("Лишний сетевой запрос"))
    items = [dict(name="рис", quantity="200 г"), dict(name="томат", quantity="100 г")]
    result = estimate(items, 2, labels)
    expected = round(find_product("рис")["per_100g"]["kcal"] * 2 + find_product("томат")["per_100g"]["kcal"], 1)
    assert result["complete"] is True and result["total"]["kcal"] == expected
    assert result["per_serving"]["kcal"] == expected / 2
    partial = estimate(items + [dict(name="новый продукт", quantity="1 шт.")], 2, labels)
    assert partial["complete"] is False and partial["missing"] == ["новый продукт"] and partial["per_serving"] is None
    manual = estimate([dict(name="хлеб", grams=50, label=dict(name="Своя этикетка", kcal=200, protein=5, fat=2, carbs=40))], 1, labels)
    assert manual["total"]["kcal"] == 100 and manual["items"][0]["product"]["source_url"] is None
    assert estimate([dict(name="продукт", grams=10, food_id="unknown")], 1, labels)["complete"] is False


class Response:
    def __init__(self, value): self.value = value
    def __enter__(self): return self
    def __exit__(self, *_a): pass
    def read(self, _limit): return json.dumps(self.value).encode()


def product():
    return {"status": 1, "product": {"product_name": "Тестовая этикетка", "nutrition_data_per": "100g", "nutriments": {"energy-kcal_100g": 250, "proteins_100g": 5, "fat_100g": 3, "carbohydrates_100g": 50}}}


def test_label_adapter_cache_ttl_and_limits():
    now, calls = [0], []
    def opener(request, timeout):
        calls.append(request.full_url)
        assert timeout == 5 and "SmartBite" in request.get_header("User-agent")
        return Response(product())
    labels = OpenFoodFactsCatalog(opener=opener, clock=lambda: now[0])
    assert labels.get("12345678")["kind"] == "label"
    labels.get("12345678"); assert len(calls) == 1
    assert labels.cached("12345678")["id"] == "off:12345678"
    with pytest.raises(ProductNotFound): labels.cached("88888888")
    now[0] = 86401; labels.get("12345678"); assert len(calls) == 2
    for i in range(29): labels.get(str(20000000 + i))
    with pytest.raises(NutritionUnavailable, match="занят"):
        labels.get("99999999")
    now[0] += 61
    labels.get("99999999")


@pytest.mark.parametrize("value", [{"status": 0}, {"status": 1, "product": {}}, {"status": 1, "product": {"nutriments": {}}}])
def test_label_errors_do_not_become_zero_calorie_foods(value):
    labels = OpenFoodFactsCatalog(opener=lambda *_a, **_kw: Response(value))
    with pytest.raises((ProductNotFound, NutritionUnavailable)):
        labels.get("12345678")
    with pytest.raises(ProductNotFound): labels.get("https://localhost/")


def test_label_rejects_non_finite_out_of_range_and_liquid_basis():
    value = product(); value["product"]["nutriments"]["fat_100g"] = 101
    with pytest.raises(NutritionUnavailable): OpenFoodFactsCatalog(opener=lambda *_a, **_kw: Response(value)).get("12345678")
    value = product(); value["product"]["nutrition_data_per"] = "100ml"
    with pytest.raises(ProductNotFound): OpenFoodFactsCatalog(opener=lambda *_a, **_kw: Response(value)).get("12345678")
    class Huge(Response):
        def read(self, _limit): return b"x" * 128001
    with pytest.raises(NutritionUnavailable): OpenFoodFactsCatalog(opener=lambda *_a, **_kw: Huge(None)).get("12345678")


def test_nutrition_api_is_public_and_validated(api_client, monkeypatch):
    assert api_client.get("/api/nutrition/catalog?q=РИС").status_code == 200
    result = api_client.post("/api/nutrition/estimate", json={"items": [{"name": "рис", "quantity": "100 г"}], "servings": 2})
    assert result.status_code == 200 and result.json()["complete"] is True
    assert api_client.post("/api/nutrition/estimate", json={"items": [], "servings": 0}).status_code == 422
    assert api_client.post("/api/nutrition/estimate", json={"items": [{"name": "рис", "grams": -1}]}).status_code == 422
    class Missing:
        def get(self, _code): raise ProductNotFound("Нет товара")
    Missing.cached = Missing.get
    monkeypatch.setattr(nutrition_api, "labels", Missing())
    assert api_client.get("/api/nutrition/product/12345678").status_code == 410
    assert api_client.post("/api/nutrition/estimate", json={"items": [{"name": "хлеб", "food_id": "off:12345678", "grams": 100}]}).status_code == 422
    class Unavailable:
        def get(self, _code): raise NutritionUnavailable("Временно недоступно")
    Unavailable.cached = Unavailable.get
    monkeypatch.setattr(nutrition_api, "labels", Unavailable())
    assert api_client.get("/api/nutrition/product/12345678").status_code == 410
    assert api_client.post("/api/nutrition/estimate", json={"items": [{"name": "хлеб", "food_id": "off:12345678", "grams": 100}]}).status_code == 503
