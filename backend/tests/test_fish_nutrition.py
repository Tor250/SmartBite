"""Карточки мороженого филе: источник, явный выбор, масса и собственный снимок."""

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

POLLOCK = "ru:agama-pollock-fillet-400g"
COD = "ru:agama-cod-fillet-400g"
SALMON = "ru:agama-salmon-fillet-375g"
HEADERS = {"X-Nutrition-Catalog": "russian"}
EXPECTED = {
    POLLOCK: ((72, 15.9, 0.9, 0), 400, "минтай", "https://agamabrand.com/product/file-mintaya/", ["usda:173725"]),
    COD: ((86, 20, 0.9, 0), 400, "треска", "https://agamabrand.com/product/file-treski/", ["usda:171955"]),
    SALMON: ((196, 22, 12, 0), 375, "сёмга", "https://agamabrand.com/product/file-semgi/", []),
}


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def blocked(*_args, **_kwargs):
        pytest.fail("Локальные карточки рыбы не обращаются к производителю или модели")
    monkeypatch.setattr(nutrition_api.labels, "get", blocked)
    monkeypatch.setattr(nutrition_api.labels, "opener", blocked)
    monkeypatch.setattr(nutrition, "urlopen", blocked)
    monkeypatch.setattr(urllib.request, "urlopen", blocked)
    monkeypatch.setattr(socket, "create_connection", blocked)


def test_catalog_addition_has_exact_ids_without_duplicates_or_replacing_reference_data():
    root = Path(nutrition.__file__).parent / "data"
    prior = []
    for filename in ("russian-nutrition.json", "russian-retail-nutrition.json",
                     "russian-manufacturer-nutrition.json", "russian-vegetable-nutrition.json"):
        prior.extend(json.loads((root / filename).read_text())["products"])
    assert len(prior) == 23 and len(nutrition.RUSSIAN_CATALOG) == 31 and len(nutrition.CATALOG) == 46
    assert {row["id"] for row in nutrition.RUSSIAN_CATALOG[:26]} == {row["id"] for row in prior} | set(EXPECTED)
    assert len({row["id"] for row in nutrition.RUSSIAN_CATALOG}) == len(nutrition.RUSSIAN_CATALOG)
    for row in prior:
        assert all(nutrition.RUSSIAN_BY_ID[row["id"]][key] == value for key, value in row.items())


@pytest.mark.parametrize("food_id", EXPECTED)
def test_source_facts_include_glazed_package_weight_without_reinterpreting_energy(food_id):
    data = json.loads((Path(nutrition.__file__).parent / "data/russian-fish-nutrition.json").read_text())
    assert data["version"] == 1 and data["verification_method"] == "reviewed_manufacturer_product_card"
    assert [row["id"] for row in data["products"]] == list(EXPECTED)
    card = next(row for row in data["products"] if row["id"] == food_id)
    facts, grams, _, source, reference_ids = EXPECTED[food_id]
    assert tuple(card[key] for key in nutrition.KEYS) == facts
    assert card["source_url"] == source and card["source_kind"] == "manufacturer_product_card"
    assert card["package_grams"] == grams and card["package_mass_basis"] == "with_glaze"
    assert f"{grams} г с глазурью" in card["name"] and "мороженое" in card["name"]
    assert card["product_state"] == "frozen" and card["nutrient_basis"] == "100g"
    assert card["verified_at"] == "2026-12-22" and "22.12.2026" in card["source"]
    assert card["reference_ids"] == reference_ids and len(food_id) <= 40
    assert len(card["page_sha256"]) == 64 and int(card["page_sha256"], 16) >= 0
    fields = ("id", "name", "source_url", "verified_at", "package_grams", "nutrient_basis",
              "kcal", "protein", "fat", "carbs")
    canonical = json.dumps({key: card[key] for key in fields}, ensure_ascii=False,
                           sort_keys=True, separators=(",", ":")).encode()
    assert hashlib.sha256(canonical).hexdigest() == card["facts_sha256"]
    for alias in card["aliases"]:
        resolved = nutrition.resolve_product(alias, prefer_russian=True)
        assert resolved["match_status"] == "matched" and resolved["product"]["id"] == food_id


@pytest.mark.parametrize("query,wanted", [
    ("рыба", set(EXPECTED)), ("рыбы", set(EXPECTED)), ("рыбу", set(EXPECTED)),
    ("филе рыбы", set(EXPECTED)), ("рыбного филе", set(EXPECTED)),
    ("минтай", {POLLOCK}), ("минтая", {POLLOCK}), ("филе минтая", {POLLOCK}),
    ("треска", {COD}), ("трески", {COD}), ("филе трески", {COD}),
    ("сёмга", {SALMON}), ("семги", {SALMON}), ("лосося", {SALMON}),
    ("AGAMA", set(EXPECTED)), ("Агама", set(EXPECTED)),
])
def test_general_names_require_choice_and_russian_options_come_before_reference(api_client, query, wanted):
    response = api_client.post("/api/nutrition/estimate", headers=HEADERS,
                              json={"items": [{"name": query, "grams": 100.0}], "servings": 1})
    assert response.status_code == 200
    report = response.json()
    row = report["items"][0]
    assert not report["complete"] and report["per_serving"] is None
    assert row["food_id"] is None and row["nutrients"] is None and row["match_status"] == "needs_choice"
    assert set(row["candidate_ids"]) & set(EXPECTED) == wanted
    assert row["candidate_ids"] == [value for value in row["candidate_ids"] if value.startswith("ru:")] + [
        value for value in row["candidate_ids"] if not value.startswith("ru:")]
    catalog = api_client.get("/api/nutrition/catalog", headers=HEADERS, params={"q": query})
    assert catalog.status_code == 200
    assert wanted <= {item["id"] for item in catalog.json()}
    assert all("запасной" in item["source"] for item in catalog.json() if item["id"].startswith("usda:"))


@pytest.mark.parametrize("food_id", EXPECTED)
def test_user_selects_label_and_mass_while_packaging_is_not_a_gram_estimate(api_client, food_id):
    facts, _, name, source, _ = EXPECTED[food_id]
    body = {"items": [{"name": name, "food_id": food_id, "quantity": "0,2 кг"}], "servings": 2}
    response = api_client.post("/api/nutrition/estimate", headers=HEADERS, json=body)
    assert response.status_code == 200
    report = response.json()
    assert report["complete"] and report["items"][0]["match_status"] == "selected"
    assert report["items"][0]["grams"] == 200
    assert tuple(report["total"][key] for key in nutrition.KEYS) == tuple(2 * value for value in facts)
    assert tuple(report["per_serving"][key] for key in nutrition.KEYS) == facts
    assert report["items"][0]["product"]["source_url"] == source and report["total"]["carbs"] == 0
    for quantity in ("1 упаковка", "1 пакет", "2 куска", "400 мл"):
        body["items"][0]["quantity"] = quantity
        incomplete = api_client.post("/api/nutrition/estimate", headers=HEADERS, json=body).json()
        assert not incomplete["complete"] and incomplete["per_serving"] is None
        assert incomplete["items"][0]["grams"] is None and incomplete["items"][0]["nutrients"] is None


def test_different_fish_keep_their_own_energy_and_known_zero_carbohydrates(api_client):
    response = api_client.post("/api/nutrition/estimate", headers=HEADERS, json={
        "items": [{"name": name, "food_id": identity, "grams": 100.0}
                  for identity, (_, _, name, _, _) in EXPECTED.items()], "servings": 3,
    })
    assert response.status_code == 200
    report = response.json()
    assert report["complete"]
    assert report["total"] == {"kcal": 354, "protein": 57.9, "fat": 13.8, "carbs": 0}
    assert report["per_serving"] == {"kcal": 118, "protein": 19.3, "fat": 4.6, "carbs": 0}


@pytest.mark.parametrize("query", [
    "AGAMA филе минтая мороженое 600 г", "AGAMA филе трески мороженое 375 г",
    "AGAMA филе сёмги мороженое 400 г", "Агама филе минтая в панировке 400 г",
    "минтай варёный", "минтай жареный", "треска запечённая", "треска тихоокеанская",
    "сёмга слабосолёная", "лосось копчёный", "филе сёмги готовое",
])
def test_other_weight_species_or_prepared_state_does_not_inherit_the_cards(query):
    result = nutrition.resolve_product(query, prefer_russian=True)
    assert result["product"] is None and not set(result["candidate_ids"]) & set(EXPECTED)


@pytest.mark.parametrize("query,energy", [("минтай", 76), ("треска", 82), ("лосось", 208), ("яйцо", 143)])
def test_api_without_russian_header_preserves_the_previous_reference_result(api_client, query, energy):
    response = api_client.post("/api/nutrition/estimate",
                              json={"items": [{"name": query, "grams": 100.0}], "servings": 1})
    assert response.status_code == 200
    report = response.json()
    assert report["complete"] and report["total"]["kcal"] == energy
    assert report["items"][0]["food_id"].startswith("usda:")
    assert report["items"][0]["product"]["kind"] == "generic"


def test_farming_method_is_not_inferred_for_a_salmon_reference():
    query = nutrition.BY_ID["usda:175167"]["name"]
    result = nutrition.resolve_product(query, prefer_russian=True)
    assert result["product"]["id"] == "usda:175167"
    assert result["candidate_ids"] == [] and nutrition.RUSSIAN_BY_ID[SALMON]["reference_ids"] == []


@pytest.mark.parametrize("food_id", EXPECTED)
def test_owner_reopens_and_recalculates_original_snapshot_after_catalog_change(api_client, db_session, monkeypatch, food_id):
    owner = register(api_client, "fish-owner@example.test")
    other = register(api_client, "fish-other@example.test")
    facts, _, name, source, _ = EXPECTED[food_id]
    recipe = Recipe(user_id=owner["user_id"], mode="preferences", title="Синтетическое блюдо",
                    ingredients=[{"name": name, "quantity": "200 г"}],
                    steps=[{"instruction": "Приготовьте по тестовым условиям."}])
    db_session.add(recipe)
    db_session.commit()
    url = f"/api/recipes/{recipe.id}/nutrition"
    headers = {**HEADERS, **auth(owner["access_token"])}
    body = {"items": [{"name": name, "quantity": "200 г", "grams": 200.0, "food_id": food_id}], "servings": 2}
    saved = api_client.put(url, headers=headers, json=body)
    assert saved.status_code == 200
    original = saved.json()
    changed = deepcopy(nutrition.RUSSIAN_BY_ID[food_id])
    changed["per_100g"] = dict(kcal=999, protein=0, fat=0, carbs=0)
    monkeypatch.setitem(nutrition.RUSSIAN_BY_ID, food_id, changed)
    db_session.expire_all()
    assert api_client.get(url, headers=headers).json() == original
    monkeypatch.delitem(nutrition.RUSSIAN_BY_ID, food_id)
    db_session.expire_all()
    assert api_client.get(url, headers=headers).json() == original
    body["items"][0]["grams"] = 100.0
    body["servings"] = 1
    updated = api_client.put(url, headers=headers, json=body)
    assert updated.status_code == 200
    assert tuple(updated.json()["result"]["total"][key] for key in nutrition.KEYS) == facts
    assert updated.json()["result"]["items"][0]["product"]["source_url"] == source
    assert updated.json()["result"]["items"][0]["product"] == original["result"]["items"][0]["product"]
    stranger = {**HEADERS, **auth(other["access_token"])}
    assert api_client.get(url, headers=stranger).status_code == 404
    assert api_client.put(url, headers=stranger, json=body).status_code == 404
    assert recipe.ingredients == [{"name": name, "quantity": "200 г"}]


@pytest.mark.skipif(engine.dialect.name != "postgresql", reason="Нужна изолированная PostgreSQL")
@pytest.mark.parametrize("food_id", EXPECTED)
def test_postgres_snapshot_survives_catalog_removal_and_new_session(food_id, monkeypatch):
    facts, _, name, source, _ = EXPECTED[food_id]
    user_id = None
    try:
        with Session(engine, expire_on_commit=False) as setup:
            user = User(email=f"fish-{uuid4().hex}@example.test", password_salt="synthetic", password_hash="synthetic")
            setup.add(user)
            setup.flush()
            user_id = user.id
            recipe = Recipe(user_id=user_id, mode="preferences", title="Синтетическое блюдо",
                            ingredients=[{"name": name, "quantity": "200 г"}],
                            steps=[{"instruction": "Приготовьте по тестовым условиям."}])
            setup.add(recipe)
            setup.commit()
            recipe_id = recipe.id
            request = EstimateRequest(items=[NutritionItem(name=name, quantity="200 г", food_id=food_id, grams=200.0)], servings=2)
            original = save_settings(setup, recipe, request, prefer_russian=True).model_dump()
            setup.commit()
        monkeypatch.delitem(nutrition.RUSSIAN_BY_ID, food_id)
        with Session(engine) as reader:
            recipe = reader.get(Recipe, recipe_id)
            assert read_settings(recipe, prefer_russian=True).model_dump() == original
            request.items[0].grams = 100.0
            request.servings = 1
            result = save_settings(reader, recipe, request, prefer_russian=True).result
            assert tuple(getattr(result.total, key) for key in nutrition.KEYS) == facts
            assert result.items[0].product.source_url == source and result.total.carbs == 0
    finally:
        if user_id is not None:
            with Session(engine) as cleanup:
                user = cleanup.get(User, user_id)
                if user is not None:
                    cleanup.delete(user)
                    cleanup.commit()
