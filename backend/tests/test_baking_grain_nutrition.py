"""Мука и крупы: проверенные сухие продукты, явный выбор и сохранённая этикетка."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import socket
import urllib.request
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app import nutrition, nutrition_api
from app.database import engine
from app.models import Recipe, User
from app.nutrition_api import EstimateRequest, NutritionItem
from app.nutrition_store import read_settings, save_settings
from test_api import auth, register

WHEAT = "ru:uvelka-wheat-flour-1000g"
RYE = "ru:uvelka-rye-flour-2000g"
BARLEY = "ru:uvelka-pearl-barley-800g"
SEMOLINA = "ru:uvelka-semolina-700g"
HEADERS = {"X-Nutrition-Catalog": "russian"}
EXPECTED = {
    WHEAT: ((330, 10, 1, 71), 1000, "мука пшеничная", "https://uvelka.ru/products/muka/muka-pshenichnaya-khlebopekarnaya-vysshego-sorta-1-kg/"),
    RYE: ((270, 9, 1.5, 51), 2000, "мука ржаная", "https://uvelka.ru/products/muka/muka-rzhanaya-khlebopekarnaya-obdirnaya-2-kg/"),
    BARLEY: ((310, 10, 1, 61), 800, "перловая крупа", "https://uvelka.ru/products/krupy-v-myagkoy-upakovke/krupa-perlovaya/"),
    SEMOLINA: ((320, 10, 1, 67), 700, "манная крупа", "https://uvelka.ru/products/krupy-v-myagkoy-upakovke/krupa-mannaya/"),
}
BASELINE_HASHES = {
    "nutrition.json": "7dd9072840be7fddbd1b233081b7f89bb288a1f43120e6611f8f8a4033a95f61",
    "russian-nutrition.json": "b89145db2c88a90370df965264623dcb4170d76a05c3b0e7dbf528666b31da41",
    "russian-retail-nutrition.json": "7a9a7019de5451bd2f15f2af12c541c415b389ac7ef7157f7ce5c771a0d6db2d",
    "nutrition-choices.json": "db51acf5af0816f46088efc5635aa9506ce68f62154caada86b5e22df3c800ea",
}


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def blocked(*_args, **_kwargs):
        pytest.fail("Локальные мука и крупы не требуют внешнего источника или модели")
    monkeypatch.setattr(nutrition_api.labels, "get", blocked)
    monkeypatch.setattr(nutrition_api.labels, "opener", blocked)
    monkeypatch.setattr(nutrition, "urlopen", blocked)
    monkeypatch.setattr(urllib.request, "urlopen", blocked)
    monkeypatch.setattr(socket, "create_connection", blocked)


def test_previous_catalogs_and_choices_are_byte_identical():
    root = Path(nutrition.__file__).parent / "data"
    for name, checksum in BASELINE_HASHES.items():
        assert hashlib.sha256((root / name).read_bytes()).hexdigest() == checksum
    assert len(nutrition.CATALOG) == 46 and len(nutrition.RUSSIAN_CATALOG) == 21


@pytest.mark.parametrize("food_id", EXPECTED)
def test_manufacturer_card_preserves_source_facts_packaging_and_both_hashes(food_id):
    root = Path(nutrition.__file__).parent / "data"
    data = json.loads((root / "russian-manufacturer-nutrition.json").read_text())
    assert data["version"] == 1 and data["verification_method"] == "reviewed_manufacturer_product_card"
    assert [row["id"] for row in data["products"]] == list(EXPECTED)
    card = next(row for row in data["products"] if row["id"] == food_id)
    values, grams, _, source = EXPECTED[food_id]
    assert tuple(card[key] for key in nutrition.KEYS) == values
    assert card["source_url"] == source and card["source_kind"] == "manufacturer_product_card"
    assert card["verified_at"] == "2026-12-21" and "21.12.2026" in card["source"]
    assert card["package_grams"] == grams and f"{grams} г" in card["name"]
    assert card["nutrient_basis"] == "100g" and card["reference_ids"] == []
    assert "сух" in card["name"] and len(food_id) <= 40
    assert len(card["page_sha256"]) == 64 and int(card["page_sha256"], 16) >= 0
    facts = {key: card[key] for key in ("id", "name", "source_url", "verified_at", "package_grams",
                                      "nutrient_basis", "kcal", "protein", "fat", "carbs")}
    encoded = json.dumps(facts, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    assert hashlib.sha256(encoded).hexdigest() == card["facts_sha256"]
    for alias in card["aliases"]:
        result = nutrition.resolve_product(alias, prefer_russian=True)
        assert result["match_status"] == "matched" and result["product"]["id"] == food_id


@pytest.mark.parametrize("query,wanted", [
    ("мука", {WHEAT, RYE}), ("муки", {WHEAT, RYE}),
    ("пшеничная мука", {WHEAT}), ("ржаная мука", {RYE}),
    ("перловка", {BARLEY}), ("манка", {SEMOLINA}),
    ("перловой крупы", {BARLEY}), ("манной крупы", {SEMOLINA}),
])
def test_generic_ingredient_requires_choice_with_russian_candidates_first(api_client, query, wanted):
    response = api_client.post("/api/nutrition/estimate", headers=HEADERS,
                              json={"items": [{"name": query, "grams": 200.0}], "servings": 2})
    assert response.status_code == 200
    report = response.json()
    assert report["complete"] is False and report["per_serving"] is None
    row = report["items"][0]
    assert row["match_status"] == "needs_choice" and row["food_id"] is None and row["nutrients"] is None
    assert set(row["candidate_ids"]) & set(EXPECTED) == wanted
    assert row["candidate_ids"] == [v for v in row["candidate_ids"] if v.startswith("ru:")] + [
        v for v in row["candidate_ids"] if not v.startswith("ru:")]
    products = api_client.get("/api/nutrition/catalog", headers=HEADERS, params={"q": query}).json()
    assert wanted <= {row["id"] for row in products}
    assert all("запасной" in row["source"] for row in products if row["id"].startswith("usda:"))


@pytest.mark.parametrize("food_id", EXPECTED)
def test_explicit_selection_uses_entered_mass_and_preserves_label_energy(api_client, food_id):
    facts, _, name, source = EXPECTED[food_id]
    request = {"items": [{"name": name, "food_id": food_id, "quantity": "0,2 кг"}], "servings": 2}
    response = api_client.post("/api/nutrition/estimate", headers=HEADERS, json=request)
    assert response.status_code == 200
    report = response.json()
    assert report["complete"] and report["items"][0]["match_status"] == "selected"
    assert report["items"][0]["grams"] == 200
    assert tuple(report["total"][key] for key in nutrition.KEYS) == tuple(2 * value for value in facts)
    assert tuple(report["per_serving"][key] for key in nutrition.KEYS) == facts
    assert report["items"][0]["product"]["source_url"] == source
    for quantity in ("1 упаковка", "200 мл", "2 столовые ложки"):
        request["items"][0]["quantity"] = quantity
        incomplete = api_client.post("/api/nutrition/estimate", headers=HEADERS, json=request).json()
        assert not incomplete["complete"] and incomplete["per_serving"] is None
        assert incomplete["items"][0]["grams"] is None


def test_mixed_flours_sum_their_own_facts_and_divide_only_after_total(api_client):
    response = api_client.post("/api/nutrition/estimate", headers=HEADERS, json={
        "items": [{"name": "пшеничная мука", "food_id": WHEAT, "grams": 200.0},
                  {"name": "ржаная мука", "food_id": RYE, "grams": 100.0}], "servings": 3,
    })
    assert response.status_code == 200
    report = response.json()
    assert report["complete"]
    assert report["total"] == {"kcal": 930, "protein": 29, "fat": 3.5, "carbs": 193}
    assert report["per_serving"] == {"kcal": 310, "protein": 9.7, "fat": 1.2, "carbs": 64.3}


@pytest.mark.parametrize("query", [
    "Увелка мука пшеничная хлебопекарная высшего сорта 500 г",
    "Увелка мука пшеничная цельнозерновая 2 кг", "Увелка мука ржаная обойная 2 кг",
    "манная каша готовая", "перловка варёная", "Увелка крупа манная 800 г",
    "Увелка крупа перловая 700 г",
])
def test_other_grade_package_or_cooked_state_does_not_inherit_dry_values(query):
    result = nutrition.resolve_product(query, prefer_russian=True)
    assert result["product"] is None and not set(result["candidate_ids"]) & set(EXPECTED)


@pytest.mark.parametrize("food_id", EXPECTED)
def test_saved_snapshot_survives_removal_and_weight_change_for_only_its_owner(api_client, db_session, monkeypatch, food_id):
    user = register(api_client, "baking-owner@example.test")
    other = register(api_client, "baking-other@example.test")
    facts, _, name, source = EXPECTED[food_id]
    recipe = Recipe(user_id=user["user_id"], mode="preferences", title="Синтетическое блюдо",
                    ingredients=[{"name": name, "quantity": "200 г"}],
                    steps=[{"instruction": "Приготовьте по тестовым условиям."}])
    db_session.add(recipe)
    db_session.commit()
    url = f"/api/recipes/{recipe.id}/nutrition"
    owner_headers = {**HEADERS, **auth(user["access_token"])}
    request = {"items": [{"name": name, "quantity": "200 г", "grams": 200.0, "food_id": food_id}], "servings": 2}
    response = api_client.put(url, headers=owner_headers, json=request)
    assert response.status_code == 200
    original = response.json()
    assert original["result"]["items"][0]["product"]["source_url"] == source
    changed = deepcopy(nutrition.RUSSIAN_BY_ID[food_id])
    changed["per_100g"] = dict(kcal=999, protein=0, fat=0, carbs=0)
    monkeypatch.setitem(nutrition.RUSSIAN_BY_ID, food_id, changed)
    db_session.expire_all()
    assert api_client.get(url, headers=owner_headers).json() == original
    monkeypatch.delitem(nutrition.RUSSIAN_BY_ID, food_id)
    db_session.expire_all()
    assert api_client.get(url, headers=owner_headers).json() == original
    request["items"][0]["grams"] = 100.0
    request["servings"] = 1
    edited = api_client.put(url, headers=owner_headers, json=request)
    assert edited.status_code == 200
    assert tuple(edited.json()["result"]["total"][key] for key in nutrition.KEYS) == facts
    assert edited.json()["result"]["items"][0]["product"] == original["result"]["items"][0]["product"]
    stranger_headers = {**HEADERS, **auth(other["access_token"])}
    assert api_client.get(url, headers=stranger_headers).status_code == 404
    assert api_client.put(url, headers=stranger_headers, json=request).status_code == 404
    assert recipe.ingredients == [{"name": name, "quantity": "200 г"}]


@pytest.mark.skipif(engine.dialect.name != "postgresql", reason="Требуется отдельная тестовая PostgreSQL")
@pytest.mark.parametrize("food_id", EXPECTED)
def test_postgres_reopened_snapshot_uses_original_facts_after_catalog_removal(food_id, monkeypatch):
    facts, _, name, source = EXPECTED[food_id]
    with Session(engine, expire_on_commit=False) as db:
        user = User(email=f"baking-{uuid4().hex}@example.test", password_salt="synthetic", password_hash="synthetic")
        db.add(user)
        db.flush()
        user_id = user.id
        try:
            recipe = Recipe(user_id=user_id, mode="preferences", title="Синтетическое блюдо",
                            ingredients=[{"name": name, "quantity": "200 г"}],
                            steps=[{"instruction": "Приготовьте по тестовым условиям."}])
            db.add(recipe)
            db.commit()
            request = EstimateRequest(items=[NutritionItem(name=name, quantity="200 \u0433", food_id=food_id, grams=200.0)], servings=2)
            before = save_settings(db, recipe, request, prefer_russian=True).model_dump()
            db.commit()
            monkeypatch.delitem(nutrition.RUSSIAN_BY_ID, food_id)
            db.expire_all()
            assert read_settings(recipe, prefer_russian=True).model_dump() == before
            request.items[0].grams = 100.0
            request.servings = 1
            result = save_settings(db, recipe, request, prefer_russian=True).result
            assert tuple(getattr(result.total, key) for key in nutrition.KEYS) == facts
            assert result.items[0].product.source_url == source
            assert recipe.ingredients == [{"name": name, "quantity": "200 г"}]
        finally:
            db.rollback()
            existing = db.get(User, user_id)
            if existing is not None:
                db.delete(existing)
                db.commit()
