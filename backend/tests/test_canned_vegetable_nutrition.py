"""Конкретные консервы: происхождение, масса, порции и сохранённый снимок."""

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

CORN = "ru:bonduelle-corn-340g"
PEAS = "ru:bonduelle-tender-peas-200g"
HEADERS = {"X-Nutrition-Catalog": "russian"}
EXPECTED = {
    CORN: ((80, 2.6, 1, 15.2), 340, "кукуруза", "https://bonduelle.ru/products/bonduelle/canned/corn/corn-340g.html"),
    PEAS: ((35, 3.52, 0.19, 4.64), 200, "зелёный горошек", "https://bonduelle.ru/products/bonduelle/canned/peas/zelenyi-gorosek-neznyi-200g.html"),
}
BASELINE_HASHES = {
    "nutrition.json": "7dd9072840be7fddbd1b233081b7f89bb288a1f43120e6611f8f8a4033a95f61",
    "russian-nutrition.json": "b89145db2c88a90370df965264623dcb4170d76a05c3b0e7dbf528666b31da41",
    "russian-retail-nutrition.json": "7a9a7019de5451bd2f15f2af12c541c415b389ac7ef7157f7ce5c771a0d6db2d",
    "russian-manufacturer-nutrition.json": "01ffb1058062b460caff864c9cfcd94b628c6a38e0d997150ac4c621e0333671",
    "nutrition-choices.json": "db51acf5af0816f46088efc5635aa9506ce68f62154caada86b5e22df3c800ea",
}


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def blocked(*_args, **_kwargs):
        pytest.fail("Локальные консервы не требуют внешнего источника или модели")
    monkeypatch.setattr(nutrition_api.labels, "get", blocked)
    monkeypatch.setattr(nutrition_api.labels, "opener", blocked)
    monkeypatch.setattr(nutrition, "urlopen", blocked)
    monkeypatch.setattr(urllib.request, "urlopen", blocked)
    monkeypatch.setattr(socket, "create_connection", blocked)


def test_previous_catalogs_choices_and_order_are_preserved():
    root = Path(nutrition.__file__).parent / "data"
    for name, checksum in BASELINE_HASHES.items():
        assert hashlib.sha256((root / name).read_bytes()).hexdigest() == checksum
    assert len(nutrition.CATALOG) == 46 and len(nutrition.RUSSIAN_CATALOG) == 26
    assert [row["id"] for row in nutrition.RUSSIAN_CATALOG[21:23]] == [CORN, PEAS]
    assert len({row["id"] for row in nutrition.RUSSIAN_CATALOG}) == 26


@pytest.mark.parametrize("food_id", EXPECTED)
def test_card_preserves_exact_source_facts_fractional_values_and_packaging(food_id):
    path = Path(nutrition.__file__).parent / "data/russian-vegetable-nutrition.json"
    data = json.loads(path.read_text())
    assert data["version"] == 1 and data["verification_method"] == "reviewed_manufacturer_product_card"
    assert [row["id"] for row in data["products"]] == list(EXPECTED)
    card = next(row for row in data["products"] if row["id"] == food_id)
    values, grams, _, source = EXPECTED[food_id]
    assert tuple(card[key] for key in nutrition.KEYS) == values
    assert card["source_url"] == source and card["source_kind"] == "manufacturer_product_card"
    assert card["verified_at"] == "2026-12-22" and "22.12.2026" in card["source"]
    assert card["nutrient_basis"] == "100g" and card["package_grams"] == grams
    assert f"{grams} г" in card["name"] and card["reference_ids"] == []
    assert len(card["page_sha256"]) == 64 and int(card["page_sha256"], 16) >= 0
    facts = {key: card[key] for key in ("id", "name", "source_url", "verified_at", "package_grams",
                                      "nutrient_basis", "kcal", "protein", "fat", "carbs")}
    encoded = json.dumps(facts, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    assert hashlib.sha256(encoded).hexdigest() == card["facts_sha256"]
    for alias in card["aliases"]:
        result = nutrition.resolve_product(alias, prefer_russian=True)
        assert result["match_status"] == "matched" and result["product"]["id"] == food_id


@pytest.mark.parametrize("query,food_id", [
    ("кукуруза", CORN), ("консервированной кукурузы", CORN),
    ("зелёный горошек", PEAS), ("зеленого горошка", PEAS), ("горошек", PEAS),
])
def test_generic_ingredient_requires_explicit_product_choice(api_client, query, food_id):
    response = api_client.post("/api/nutrition/estimate", headers=HEADERS,
                              json={"items": [{"name": query, "grams": 100.0}], "servings": 1})
    assert response.status_code == 200
    result = response.json()
    assert not result["complete"] and result["per_serving"] is None
    row = result["items"][0]
    assert row["match_status"] == "needs_choice" and row["food_id"] is None and row["nutrients"] is None
    assert row["candidate_ids"][0] == food_id
    products = api_client.get("/api/nutrition/catalog", headers=HEADERS, params={"q": query}).json()
    assert food_id in {item["id"] for item in products}
    assert all("запасной" in item["source"] for item in products if item["id"].startswith("usda:"))


@pytest.mark.parametrize("food_id,grams,servings,total,per_serving", [
    (CORN, 150.0, 3, {"kcal": 120, "protein": 3.9, "fat": 1.5, "carbs": 22.8},
     {"kcal": 40, "protein": 1.3, "fat": 0.5, "carbs": 7.6}),
    (PEAS, 100.0, 2, {"kcal": 35, "protein": 3.5, "fat": 0.2, "carbs": 4.6},
     {"kcal": 17.5, "protein": 1.8, "fat": 0.1, "carbs": 2.3}),
])
def test_selection_uses_entered_mass_and_existing_rounding(api_client, food_id, grams, servings, total, per_serving):
    facts, _, name, source = EXPECTED[food_id]
    response = api_client.post("/api/nutrition/estimate", headers=HEADERS, json={
        "items": [{"name": name, "food_id": food_id, "grams": grams}], "servings": servings,
    })
    assert response.status_code == 200
    report = response.json()
    assert report["complete"] and report["total"] == total and report["per_serving"] == per_serving
    row = report["items"][0]
    assert row["match_status"] == "selected" and row["grams"] == grams
    assert row["product"]["source_url"] == source
    assert tuple(row["product"]["per_100g"][key] for key in nutrition.KEYS) == facts


def test_mixed_products_keep_their_own_values_and_servings(api_client):
    response = api_client.post("/api/nutrition/estimate", headers=HEADERS, json={
        "items": [{"name": "кукуруза", "food_id": CORN, "grams": 150.0},
                  {"name": "горошек", "food_id": PEAS, "grams": 100.0}], "servings": 2,
    })
    assert response.status_code == 200
    report = response.json()
    assert report["complete"]
    assert report["total"] == {"kcal": 155, "protein": 7.4, "fat": 1.7, "carbs": 27.4}
    assert report["per_serving"] == {"kcal": 77.5, "protein": 3.7, "fat": 0.8, "carbs": 13.7}


@pytest.mark.parametrize("food_id", EXPECTED)
@pytest.mark.parametrize("quantity", [None, "1 банка", "200 мл", "2 столовые ложки"])
def test_package_weight_or_volume_does_not_supply_missing_mass(api_client, food_id, quantity):
    response = api_client.post("/api/nutrition/estimate", headers=HEADERS, json={
        "items": [{"name": EXPECTED[food_id][2], "food_id": food_id, "quantity": quantity}], "servings": 1,
    })
    assert response.status_code == 200
    report = response.json()
    assert not report["complete"] and report["per_serving"] is None
    assert report["items"][0]["grams"] is None and report["items"][0]["nutrients"] is None


@pytest.mark.parametrize("name", [
    "Бондюэль кукуруза консервированная 170 г", "Бондюэль кукуруза молодая 340 г",
    "Бондюэль кукуруза органик 340 г", "кукуруза свежая", "горошек замороженный",
    "Бондюэль зелёный горошек Нежный 400 г", "Бондюэль горошек молодой 200 г",
])
def test_other_state_variety_or_package_does_not_inherit_this_card(name):
    resolution = nutrition.resolve_product(name, prefer_russian=True)
    assert resolution["product"] is None or resolution["product"]["id"] not in EXPECTED
    assert not set(resolution["candidate_ids"]) & set(EXPECTED)


def test_legacy_catalog_api_still_returns_only_46_reference_products(api_client):
    response = api_client.get("/api/nutrition/catalog")
    assert response.status_code == 200
    assert {row["id"] for row in response.json()} == {row["id"] for row in nutrition.CATALOG}


@pytest.mark.parametrize("food_id", EXPECTED)
def test_owner_snapshot_survives_catalog_update_removal_and_mass_change(api_client, db_session, monkeypatch, food_id):
    owner = register(api_client, "canned-owner@example.test")
    other = register(api_client, "canned-other@example.test")
    facts, _, name, source = EXPECTED[food_id]
    recipe = Recipe(user_id=owner["user_id"], mode="preferences", title="Синтетическое блюдо",
                    ingredients=[{"name": name, "quantity": "200 г"}],
                    steps=[{"instruction": "Смешайте по тестовым условиям."}])
    db_session.add(recipe)
    db_session.commit()
    url = f"/api/recipes/{recipe.id}/nutrition"
    headers = {**HEADERS, **auth(owner["access_token"])}
    request = {"items": [{"name": name, "quantity": "200 г", "grams": 200.0, "food_id": food_id}], "servings": 2}
    response = api_client.put(url, headers=headers, json=request)
    assert response.status_code == 200
    original = response.json()
    assert original["result"]["items"][0]["product"]["source_url"] == source
    changed = deepcopy(nutrition.RUSSIAN_BY_ID[food_id])
    changed["per_100g"] = dict(kcal=999, protein=0, fat=0, carbs=0)
    monkeypatch.setitem(nutrition.RUSSIAN_BY_ID, food_id, changed)
    db_session.expire_all()
    assert api_client.get(url, headers=headers).json() == original
    monkeypatch.delitem(nutrition.RUSSIAN_BY_ID, food_id)
    db_session.expire_all()
    assert api_client.get(url, headers=headers).json() == original
    request["items"][0]["grams"] = 100.0
    request["servings"] = 1
    edited = api_client.put(url, headers=headers, json=request)
    assert edited.status_code == 200
    values = edited.json()["result"]["items"][0]["product"]["per_100g"]
    assert tuple(values[key] for key in nutrition.KEYS) == facts
    assert edited.json()["result"]["items"][0]["product"] == original["result"]["items"][0]["product"]
    stranger = {**HEADERS, **auth(other["access_token"])}
    assert api_client.get(url, headers=stranger).status_code == 404
    assert api_client.put(url, headers=stranger, json=request).status_code == 404
    assert recipe.ingredients == [{"name": name, "quantity": "200 г"}]


@pytest.mark.skipif(engine.dialect.name != "postgresql", reason="Требуется отдельная тестовая PostgreSQL")
@pytest.mark.parametrize("food_id", EXPECTED)
def test_postgres_reopened_snapshot_uses_original_facts(food_id, monkeypatch):
    facts, _, name, source = EXPECTED[food_id]
    with Session(engine, expire_on_commit=False) as db:
        user = User(email=f"canned-{uuid4().hex}@example.test", password_salt="synthetic", password_hash="synthetic")
        db.add(user)
        db.flush()
        user_id = user.id
        try:
            recipe = Recipe(user_id=user_id, mode="preferences", title="Синтетическое блюдо",
                            ingredients=[{"name": name, "quantity": "200 г"}],
                            steps=[{"instruction": "Смешайте по тестовым условиям."}])
            db.add(recipe)
            db.commit()
            request = EstimateRequest(items=[NutritionItem(name=name, quantity="200 г", food_id=food_id, grams=200.0)], servings=2)
            before = save_settings(db, recipe, request, prefer_russian=True).model_dump()
            db.commit()
            monkeypatch.delitem(nutrition.RUSSIAN_BY_ID, food_id)
            db.expire_all()
            assert read_settings(recipe, prefer_russian=True).model_dump() == before
            request.items[0].grams = 100.0
            request.servings = 1
            result = save_settings(db, recipe, request, prefer_russian=True).result
            assert tuple(getattr(result.items[0].product.per_100g, key) for key in nutrition.KEYS) == facts
            assert result.items[0].product.source_url == source
        finally:
            db.rollback()
            existing = db.get(User, user_id)
            if existing is not None:
                db.delete(existing)
                db.commit()
