"""Карточка магазина сохраняет товар, единицы и исходные факты без сетевого поиска."""
from copy import deepcopy
from datetime import date
import hashlib
import json
from math import isfinite
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from app import nutrition, nutrition_api
from app.models import Recipe
from app.nutrition_api import EstimateRequest, NutritionItem
from app.nutrition_store import read_settings, save_settings
from test_api import register


TEOS = "ru:teos-greek-yogurt-2-250g"
SOURCE = "https://5ka.ru/product/yogurt-teos-grecheskiy-2-250g--3697856/"


def block_network(*_args, **_kwargs):
    pytest.fail("Локальные КБЖУ не должны загружать карточку магазина или этикетку")


def test_reviewed_card_identity_units_facts_and_integrity():
    path = Path(nutrition.__file__).parent / "data/russian-retail-nutrition.json"
    data = json.loads(path.read_text())
    assert data["version"] == 1
    assert data["verification_method"] == "reviewed_public_product_card"
    assert len(data["products"]) == 10
    card = next(item for item in data["products"] if item["id"] == TEOS)
    assert card["id"] == TEOS and len(TEOS) <= 40
    assert card["source_kind"] == "retailer_product_card"
    assert card["name"] == "Teos — йогурт «Греческий» 2%, 250 г"
    assert card["package_grams"] == 250 and card["nutrient_basis"] == "100g"
    assert card["source_url"] == SOURCE
    url = urlsplit(card["source_url"])
    assert url.scheme == "https" and url.hostname == "5ka.ru"
    assert not any((url.username, url.password, url.query, url.fragment))
    assert date.fromisoformat(card["verified_at"]) == date(2026, 12, 21)
    assert tuple(card[key] for key in nutrition.KEYS) == (66.8, 8, 2, 4.2)
    assert all(not isinstance(card[key], bool) and isfinite(card[key]) and card[key] >= 0
               for key in nutrition.KEYS)
    facts = {key: card[key] for key in ("id", "name", "source_url", "verified_at", "package_grams",
                                       "nutrient_basis", "kcal", "protein", "fat", "carbs")}
    encoded = json.dumps(facts, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    assert hashlib.sha256(encoded).hexdigest() == card["facts_sha256"]
    assert "page_sha256" not in card
    assert "Пятёрочки" in card["source"] and "21.12.2026" in card["source"]
    assert card["reference_ids"] == []


@pytest.mark.parametrize("name", ["Teos", "Теос", "йогурт Teos", "греческий йогурт Teos",
                                  "греческий йогурт Теос", "греческий йогурт"])
def test_brand_or_general_name_requires_selection_even_with_one_retail_candidate(name):
    resolution = nutrition.resolve_product(name, prefer_russian=True)
    assert resolution["match_status"] == "needs_choice"
    assert resolution["product"] is None and TEOS in resolution["candidate_ids"]
    result = nutrition.estimate([{"name": name, "grams": 100}], 1,
                                nutrition.OpenFoodFactsCatalog(opener=block_network), prefer_russian=True)
    assert not result["complete"] and result["per_serving"] is None
    assert result["items"][0]["food_id"] is None
    assert result["items"][0]["nutrients"] is None


@pytest.mark.parametrize("name", ["Teos натуральный", "греческий йогурт Teos 140 г",
                                  "греческий йогурт Teos 0% 250 г", "йогурт Teos клубничный"])
def test_other_variants_do_not_silently_inherit_the_retail_card(name):
    assert nutrition.resolve_product(name, prefer_russian=True)["product"] is None


def test_exact_packaging_alias_and_public_search_preserve_greek_distinction(api_client):
    for alias in nutrition.RUSSIAN_BY_ID[TEOS]["aliases"]:
        value = nutrition.resolve_product(alias, prefer_russian=True)
        assert value["match_status"] == "matched" and value["product"]["id"] == TEOS
    response = api_client.get("/api/nutrition/catalog", params={"q": "Teos"},
                              headers={"X-Nutrition-Catalog": "russian"})
    assert response.status_code == 200
    assert [row["id"] for row in response.json()] == [TEOS]
    assert response.json()[0]["source_url"] == SOURCE
    assert response.json()[0]["per_100g"] == {"kcal": 66.8, "protein": 8, "fat": 2, "carbs": 4.2}
    greek = nutrition.resolve_product("греческий йогурт", prefer_russian=True)
    assert greek["candidate_ids"] == ["ru:prostokvashino-greek-yogurt-2", TEOS]
    assert "usda:171284" not in greek["candidate_ids"]
    assert TEOS not in {row["id"] for row in api_client.get("/api/nutrition/catalog").json()}


def test_selected_card_calculates_mass_and_servings_without_external_io(api_client, monkeypatch):
    monkeypatch.setattr(nutrition_api.labels, "get", block_network)
    monkeypatch.setattr(nutrition_api.labels, "opener", block_network)
    monkeypatch.setattr(nutrition, "urlopen", block_network)
    response = api_client.post("/api/nutrition/estimate", headers={"X-Nutrition-Catalog": "russian"},
        json={"items": [{"name": "греческий йогурт", "food_id": TEOS, "grams": 125.0}], "servings": 2})
    assert response.status_code == 200
    result = response.json()
    assert result["complete"]
    assert result["items"][0]["nutrients"] == {"kcal": 83.5, "protein": 10, "fat": 2.5, "carbs": 5.25}
    assert result["per_serving"] == {"kcal": 41.8, "protein": 5, "fat": 1.2, "carbs": 2.6}
    assert result["items"][0]["product"]["source_url"] == SOURCE
    assert "Пятёрочки" in result["items"][0]["product"]["source"]


def test_retail_snapshot_survives_catalog_replacement_removal_and_weight_change(
    api_client, db_session, monkeypatch,
):
    user = register(api_client, "retail-nutrition@example.test")
    recipe = Recipe(user_id=user["user_id"], mode="preferences", title="Синтетический йогурт",
                    ingredients=[{"name": "греческий йогурт", "quantity": "100 г"}],
                    steps=[{"instruction": "Подайте йогурт."}])
    db_session.add(recipe)
    db_session.commit()
    request = EstimateRequest(items=[NutritionItem(name="греческий йогурт", quantity="100 г", food_id=TEOS, grams=100.0)],
                              servings=2)
    saved = save_settings(db_session, recipe, request, prefer_russian=True)
    previous = saved.model_dump()
    replacement = deepcopy(nutrition.RUSSIAN_BY_ID[TEOS])
    replacement["per_100g"] = dict(kcal=999, protein=0, fat=0, carbs=0)
    replacement["source_url"] = "https://example.test/changed"
    monkeypatch.setitem(nutrition.RUSSIAN_BY_ID, TEOS, replacement)
    assert read_settings(recipe, prefer_russian=True).model_dump() == previous
    monkeypatch.delitem(nutrition.RUSSIAN_BY_ID, TEOS)
    db_session.expire_all()
    reopened = read_settings(recipe, prefer_russian=True)
    assert reopened.result.items[0].product.source_url == SOURCE
    assert reopened.result.total.kcal == 66.8
    request.items[0].grams = 250.0
    edited = save_settings(db_session, recipe, request, prefer_russian=True)
    assert edited.result.total.kcal == 167
    assert edited.result.per_serving.kcal == 83.5
    assert edited.result.items[0].product.source == saved.result.items[0].product.source
