"""Проверки сохранения расчёта, прав владельца и снимков этикеток."""
from copy import deepcopy
import pytest
from sqlalchemy import func, select
from app import main, nutrition_api
from app.generator import DemoRecipeGenerator
from app.models import RecipeNutritionItem, RecipeNutritionSettings
from app.nutrition import OpenFoodFactsCatalog
from test_api import auth, register


@pytest.fixture
def own_recipe(api_client, monkeypatch):
    monkeypatch.setattr(main, "generator", DemoRecipeGenerator())
    account = register(api_client)
    headers = auth(account["access_token"])
    response = api_client.post("/api/recipes/generate", headers=headers,
                               json={"mode": "from_products", "products": ["рис", "томат"]})
    assert response.status_code == 200
    return headers, response.json()


def inputs(recipe, servings=2):
    return {"items": [dict(item, grams=100.0) for item in recipe["ingredients"]], "servings": servings}


def test_mass_product_servings_and_manual_label_survive_reopening(api_client, own_recipe, db_session):
    headers, recipe = own_recipe
    url = f"/api/recipes/{recipe['id']}/nutrition"
    initial = api_client.get(url, headers=headers)
    assert initial.status_code == 200 and initial.json()["saved"] is False
    body = inputs(recipe)
    body["items"][1]["food_id"] = "manual"
    body["items"][1]["label"] = dict(name="Синтетическая этикетка", kcal=60.0, protein=2.0, fat=1.0, carbs=10.0)
    saved = api_client.put(url, headers=headers, json=body)
    assert saved.status_code == 200
    assert saved.json()["saved"] is True
    db_session.expire_all()
    reopened = api_client.get(url, headers=headers)
    assert reopened.json() == saved.json()
    assert reopened.json()["servings"] == 2
    assert reopened.json()["items"][1]["label"] == body["items"][1]["label"]
    assert reopened.json()["result"]["complete"] is True
    assert api_client.get(f"/api/recipes/{recipe['id']}", headers=headers).json()["ingredients"] == recipe["ingredients"]
    assert db_session.scalar(select(func.count()).select_from(RecipeNutritionItem)) == 2
    body["servings"] = 3
    body["items"][0]["grams"] = 250.0
    assert api_client.put(url, headers=headers, json=body).status_code == 200
    assert api_client.get(url, headers=headers).json()["items"][0]["grams"] == 250
    assert db_session.scalar(select(func.count()).select_from(RecipeNutritionItem)) == 2


def test_other_account_anonymous_and_missing_recipe_have_no_access(api_client, own_recipe):
    headers, recipe = own_recipe
    other = auth(register(api_client, email="other@example.test")["access_token"])
    url = f"/api/recipes/{recipe['id']}/nutrition"
    for credentials, expected in [({}, 401), (other, 404)]:
        assert api_client.get(url, headers=credentials).status_code == expected
        assert api_client.put(url, headers=credentials, json=inputs(recipe)).status_code == expected
    assert api_client.get("/api/recipes/999999/nutrition", headers=headers).status_code == 404
    assert api_client.put("/api/recipes/999999/nutrition", headers=headers, json=inputs(recipe)).status_code == 404


@pytest.mark.parametrize("change", [
    lambda body: body.update(servings=0),
    lambda body: body.update(servings=True),
    lambda body: body["items"][0].update(grams=-1),
    lambda body: body["items"][0].update(name="другой продукт"),
    lambda body: body["items"].pop(),
    lambda body: body["items"][0].update(quantity="100 г"),
])
def test_invalid_update_preserves_previous_calculation(api_client, own_recipe, change):
    headers, recipe = own_recipe
    url = f"/api/recipes/{recipe['id']}/nutrition"
    body = inputs(recipe)
    previous = api_client.put(url, headers=headers, json=body)
    assert previous.status_code == 200
    changed = deepcopy(body)
    change(changed)
    assert api_client.put(url, headers=headers, json=changed).status_code == 422
    assert api_client.get(url, headers=headers).json() == previous.json()


def test_off_snapshot_survives_cache_expiry_without_network(api_client, own_recipe, monkeypatch, db_session):
    headers, recipe = own_recipe
    now = [0.0]
    class Response:
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def read(self, limit):
            import json
            return json.dumps({"status": 1, "product": {"product_name": "Синтетический товар", "nutrition_data_per": "100g", "nutriments": {"energy-kcal_100g": 200, "proteins_100g": 5, "fat_100g": 4, "carbohydrates_100g": 30}}}).encode()
    catalog = OpenFoodFactsCatalog(opener=lambda *args, **kwargs: Response(), clock=lambda: now[0])
    catalog.get("12345678")
    monkeypatch.setattr(nutrition_api, "labels", catalog)
    body = inputs(recipe)
    body["items"][0]["food_id"] = "off:12345678"
    url = f"/api/recipes/{recipe['id']}/nutrition"
    saved = api_client.put(url, headers=headers, json=body)
    assert saved.status_code == 200
    now[0] = 90000
    catalog.opener = lambda *args, **kwargs: pytest.fail("Лишний внешний запрос")
    db_session.expire_all()
    assert api_client.get(url, headers=headers).json() == saved.json()
    body["servings"] = 4
    assert api_client.put(url, headers=headers, json=body).status_code == 200
    reopened = api_client.get(url, headers=headers).json()
    assert reopened["result"]["items"][0]["product"]["source"] == "Open Food Facts (ODbL)"
    assert reopened["result"]["items"][0]["product"]["source_url"].endswith("/12345678")


def test_deleting_recipe_removes_nutrition_rows(api_client, own_recipe, db_session):
    headers, recipe = own_recipe
    assert api_client.put(f"/api/recipes/{recipe['id']}/nutrition", headers=headers, json=inputs(recipe)).status_code == 200
    assert api_client.delete(f"/api/recipes/{recipe['id']}", headers=headers).status_code == 204
    assert db_session.scalar(select(func.count()).select_from(RecipeNutritionItem)) == 0
    assert db_session.scalar(select(func.count()).select_from(RecipeNutritionSettings)) == 0
