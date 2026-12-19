"""Отключённый внешний поиск не делает I/O; локальные расчёты и старые снимки сохранены."""

import socket
import urllib.request

import pytest

from app import main, nutrition, nutrition_api
from app.generator import DemoRecipeGenerator
from app.nutrition import OpenFoodFactsCatalog
from test_api import auth, register

MESSAGE = "Поиск товаров по штрихкоду отключён. Выберите продукт из справочника или введите значения с этикетки."


@pytest.fixture
def offline_catalog(monkeypatch):
    def forbidden(*_args, **_kwargs):
        pytest.fail("Внешнее чтение OFF запрещено.")

    catalog = OpenFoodFactsCatalog(opener=forbidden)
    monkeypatch.setattr(catalog, "get", forbidden)
    monkeypatch.setattr(nutrition_api, "labels", catalog)
    monkeypatch.setattr(nutrition, "urlopen", forbidden)
    monkeypatch.setattr(urllib.request, "urlopen", forbidden)
    monkeypatch.setattr(socket, "create_connection", forbidden)
    return catalog


@pytest.mark.parametrize("barcode", [
    "12345678", "12345678901234", "1", "1" * 40,
    "not-a-barcode", "private-value-should-not-echo",
])
def test_retired_lookup_always_returns_closed_410_without_io(api_client, offline_catalog, barcode):
    response = api_client.get("/api/nutrition/product/" + barcode)
    assert response.status_code == 410
    assert response.json() == {"detail": MESSAGE}
    assert barcode not in response.text
    assert not offline_catalog.cache and not offline_catalog.calls


def test_retired_lookup_is_absent_from_openapi_local_routes_remain(api_client, offline_catalog):
    response = api_client.get("/openapi.json")
    assert response.status_code == 200
    paths = response.json()["paths"]
    assert "/api/nutrition/product/{barcode}" not in paths
    assert "/api/nutrition/catalog" in paths and "/api/nutrition/estimate" in paths


def test_catalog_and_manual_calculation_work_without_external_io(api_client, offline_catalog):
    catalog = api_client.get("/api/nutrition/catalog?q=рис")
    assert catalog.status_code == 200 and catalog.json()
    response = api_client.post("/api/nutrition/estimate", json={
        "items": [{
            "name": "Синтетическая этикетка", "food_id": "manual", "grams": 250.0,
            "label": {"name": "Синтетическая этикетка", "kcal": 200.0,
                      "protein": 10.0, "fat": 4.0, "carbs": 20.0},
        }],
        "servings": 2,
    })
    assert response.status_code == 200
    result = response.json()
    assert result["complete"] is True
    assert result["total"] == {"kcal": 500.0, "protein": 25.0, "fat": 10.0, "carbs": 50.0}
    assert result["per_serving"] == {"kcal": 250.0, "protein": 12.5, "fat": 5.0, "carbs": 25.0}
    assert result["items"][0]["product"]["source_url"] is None
    assert not offline_catalog.cache and not offline_catalog.calls


def test_unknown_product_remains_unknown_not_zero_calorie_success(api_client, offline_catalog):
    response = api_client.post("/api/nutrition/estimate", json={
        "items": [{"name": "Синтетический неизвестный продукт", "quantity": "1 шт."}],
        "servings": 1,
    })
    assert response.status_code == 200
    result = response.json()
    assert result["complete"] is False
    assert result["missing"] == ["Синтетический неизвестный продукт"]
    assert result["items"][0]["nutrients"] is None
    assert result["per_serving"] is None


def test_old_off_snapshot_reopens_and_recalculates_after_cache_loss_without_io(
    api_client, offline_catalog, monkeypatch, db_session,
):
    monkeypatch.setattr(main, "generator", DemoRecipeGenerator())
    headers = auth(register(api_client)["access_token"])
    generated = api_client.post("/api/recipes/generate", headers=headers, json={
        "mode": "from_products", "products": ["рис", "томат"],
    })
    assert generated.status_code == 200
    recipe = generated.json()
    product = {
        "id": "off:12345678", "name": "Старая синтетическая этикетка", "kind": "label",
        "source": "Open Food Facts (ODbL)",
        "source_url": "https://world.openfoodfacts.org/product/12345678",
        "per_100g": {"kcal": 200.0, "protein": 5.0, "fat": 4.0, "carbs": 30.0},
    }
    # Воспроизводим уже имеющийся локальный кеш, не вызывая старый загрузчик.
    offline_catalog.cache["12345678"] = (offline_catalog.clock(), product)
    body = {"items": [dict(item, grams=100.0) for item in recipe["ingredients"]], "servings": 2}
    body["items"][0]["food_id"] = product["id"]
    url = f"/api/recipes/{recipe['id']}/nutrition"
    saved = api_client.put(url, headers=headers, json=body)
    assert saved.status_code == 200 and saved.json()["saved"] is True
    assert api_client.get("/api/nutrition/product/12345678").status_code == 410

    offline_catalog.cache.clear()
    db_session.expire_all()
    reopened = api_client.get(url, headers=headers)
    assert reopened.status_code == 200 and reopened.json() == saved.json()

    body["items"][0]["grams"] = 200.0
    body["servings"] = 4
    updated = api_client.put(url, headers=headers, json=body)
    assert updated.status_code == 200
    result = updated.json()["result"]
    assert result["complete"] is True
    row = result["items"][0]
    assert row["nutrients"]["kcal"] == 400.0
    assert row["product"]["id"] == product["id"]
    assert row["product"]["source"] == product["source"]
    assert row["product"]["source_url"] == product["source_url"]
    assert row["product"]["per_100g"] == product["per_100g"]
    assert api_client.get(url, headers=headers).json() == updated.json()
    assert api_client.get(f"/api/recipes/{recipe['id']}", headers=headers).json()["ingredients"] == recipe["ingredients"]
    assert not offline_catalog.cache and not offline_catalog.calls
