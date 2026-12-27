"""Региональный импорт, точный выбор и сохранённая этикетка без сети."""

from copy import deepcopy
import json
from pathlib import Path
import runpy

import pytest

from app import nutrition, nutrition_api
from app.models import Recipe
from test_api import auth, register


ROOT = Path(__file__).resolve().parents[2]
IMPORTER = runpy.run_path(str(ROOT / "scripts/import_regional_catalog.py"))
DATA = ROOT / "backend/app/data"
HEADERS = {"X-Nutrition-Catalog": "russian"}
CURD = "ru:vyatushka-curd-9-flowpack-200g"
HELD = "ru:vyatushka-curd-3-200g"
WHEAT = "ru:sormovo-wheat-bread-first-510g"
DARNITSKY = "ru:sormovo-darnitsky-bread-600g"
BUCKWHEAT = "ru:goodwill-buckwheat-bags-400g"
BARLEY = "ru:goodwill-pearl-barley-bags-400g"
EXPECTED = {
    CURD: ("Кировская область", "chilled", 200, (160, 16, 9, 2.3)),
    WHEAT: ("Нижегородская область", "baked", 510, (232, 7.5, 1, 48.5)),
    DARNITSKY: ("Нижегородская область", "baked", 600, (200, 7, 1, 41)),
    BUCKWHEAT: ("Алтайский край", "dry", 400, (346, 12.6, 2.6, 68)),
    BARLEY: ("Алтайский край", "dry", 400, (340, 9, 1, 74)),
}


def build(*rows, legacy=(), previous=()):
    return IMPORTER["build_catalog"]({"schema_version": 1, "entries": list(rows)}, legacy,
                                     nutrition.REFERENCE_IDS, previous)


@pytest.fixture
def sample():
    return {
        "id": "ru:sample-200g", "product": "Тестовая крупа", "brand": "Образец",
        "manufacturer": "Тестовый завод", "region": "Тестовый край", "state": "dry", "category": "grain",
        "package_grams": 200, "region_source_url": "https://example.test/contacts/",
        "search_terms": ["крупа"], "reference_ids": [], "sources": [{
            "url": "https://example.test/rice/", "kind": "manufacturer_product_card", "checked_on": "2026-12-27",
            "basis": "per_100g", "confirmed": True, "facts": {"kcal": 360, "protein": 5, "fat": 0, "carbs": 85},
        }],
    }


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def blocked(*_args, **_kwargs):
        pytest.fail("Региональный каталог не запрашивает внешние данные")
    monkeypatch.setattr(nutrition, "urlopen", blocked)
    monkeypatch.setattr(nutrition_api.labels, "get", blocked)
    monkeypatch.setattr(nutrition_api.labels, "opener", blocked)


def test_committed_snapshot_rebuilds_byte_for_byte_and_preserves_legacy():
    manifest = json.loads(IMPORTER["MANIFEST"].read_bytes())
    snapshot_bytes = (DATA / "russian-regional-nutrition.json").read_bytes()
    snapshot = json.loads(snapshot_bytes)
    legacy = [row for name in IMPORTER["LEGACY_FILES"] for row in json.loads((DATA / name).read_bytes())["products"]]
    before, initial = IMPORTER["build_catalog"](manifest, legacy, nutrition.REFERENCE_IDS, [])
    after, repeated = IMPORTER["build_catalog"](manifest, legacy, nutrition.REFERENCE_IDS, snapshot["products"])
    assert IMPORTER["serialized"](before) == IMPORTER["serialized"](after) == snapshot_bytes
    assert initial["added"] == repeated["matched"] == sorted(EXPECTED)
    assert not initial["conflicts"] and not repeated["blocked"] and not repeated["added"]
    assert initial["unverified"] == repeated["unverified"] == {HELD: "review_pending"}
    ids = [row["id"] for row in legacy] + sorted(EXPECTED)
    assert len(legacy) == 26 and len(nutrition.CATALOG) == 46
    assert [row["id"] for row in nutrition.RUSSIAN_CATALOG] == ids
    assert set(nutrition.RUSSIAN_BY_ID) == set(ids)
    for row in legacy:
        assert all(nutrition.RUSSIAN_BY_ID[row["id"]][key] == value for key, value in row.items())


@pytest.mark.parametrize("item_id", EXPECTED)
def test_verified_origin_and_exact_sku_are_loaded(item_id):
    region, state, grams, facts = EXPECTED[item_id]
    row = nutrition.RUSSIAN_BY_ID[item_id]
    assert (row["region"], row["state"], row["package_grams"]) == (region, state, grams)
    assert tuple(row["per_100g"][key] for key in nutrition.KEYS) == facts
    assert region in row["source"] and row["verified_at"] == "2026-12-27" and row["source_url"].startswith("https://")
    assert row["manufacturer"] and row["region_source_url"].startswith("https://")
    for name in (row["name"], *row["aliases"]):
        match = nutrition.resolve_product(name, prefer_russian=True)
        assert match["match_status"] == "matched" and match["product"]["id"] == item_id


@pytest.mark.parametrize(("change", "state"), [
    ({"basis": "per_100ml"}, "no_confirmed_complete_per_100g"),
    ({"basis": "unknown"}, "no_confirmed_complete_per_100g"),
    ({"confirmed": False}, "no_confirmed_complete_per_100g"),
    ({"facts": {"kcal": 360, "fat": 0, "carbs": 85}}, "no_confirmed_complete_per_100g"),
    ({"facts": {"kcal": 360, "protein": None, "fat": 0, "carbs": 85}}, "no_confirmed_complete_per_100g"),
])
def test_unconfirmed_or_incomplete_facts_are_not_catalog_data(sample, change, state):
    sample["sources"][0].update(change)
    snapshot, report = build(sample)
    assert not snapshot["products"] and report["unverified"] == {sample["id"]: state}


def test_known_zero_and_conflicting_additional_source(sample):
    snapshot, _ = build(sample)
    assert snapshot["products"][0]["fat"] == 0
    other = {**sample["sources"][0], "url": "https://local-shop.test/label/",
             "kind": "retailer_product_card", "facts": {"fat": 1}}
    sample["sources"].append(other)
    rejected, report = build(sample, previous=snapshot["products"])
    assert not rejected["products"]
    assert report["conflicts"] == {sample["id"]: "sources_disagree"}
    assert report["blocked"] == [sample["id"]]


def test_separate_packages_and_source_order_do_not_change_selection(sample):
    original = deepcopy(sample["sources"][0])
    duplicate_source = {**original, "url": "https://local-shop.test/label/", "kind": "retailer_product_card"}
    sample["sources"].insert(0, duplicate_source)
    larger = {**sample, "id": "ru:sample-400g", "package_grams": 400}
    first, _ = build(sample, larger)
    sample["sources"].reverse()
    second, _ = build(larger, sample)
    assert IMPORTER["serialized"](first) == IMPORTER["serialized"](second)
    assert [row["package_grams"] for row in first["products"]] == [200, 400]
    assert all(row["source_url"] == original["url"] for row in first["products"])


def test_different_id_cannot_publish_the_same_sku_or_use_an_existing_exact_name(sample):
    duplicate = {**sample, "id": "ru:other-200g"}
    rejected, report = build(sample, duplicate)
    assert not rejected["products"] and report["conflicts"] == dict.fromkeys(
        (sample["id"], duplicate["id"]), "duplicate_identity")
    snapshot, _ = build(sample)
    prior = {**snapshot["products"][0], "id": "ru:old-200g"}
    rejected, report = build(sample, legacy=[prior])
    assert not rejected["products"] and report["conflicts"] == {sample["id"]: "exact_name_in_use"}


def test_same_legacy_id_does_not_replace_a_prior_card(sample):
    snapshot, _ = build(sample)
    previous = snapshot["products"]
    duplicate, matched = build(sample, legacy=previous)
    assert not duplicate["products"] and matched["matched"] == [sample["id"]]
    sample["sources"][0]["facts"]["kcal"] = 362
    replaced, report = build(sample, legacy=previous)
    assert not replaced["products"] and report["conflicts"] == {sample["id"]: "legacy_id_in_use"}
    replaced, report = build(sample, previous=previous)
    assert not replaced["products"] and report["blocked"] == [sample["id"]]
    assert report["conflicts"] == {sample["id"]: "accepted_values_changed"}
    dropped, report = build(previous=previous)
    assert not dropped["products"] and report["blocked"] == [sample["id"]]
    assert report["conflicts"] == {sample["id"]: "accepted_product_missing"}


@pytest.mark.parametrize(("key", "value"), [
    ("region_source_url", "https://user:pass@example.test/source"),
    ("region_source_url", "https://example.test/source?key=value"),
    ("package_grams", True), ("fat_percent", float("nan")),
])
def test_import_rejects_bad_metadata(sample, key, value):
    sample[key] = value
    with pytest.raises(IMPORTER["InvalidCatalog"]):
        build(sample)


@pytest.mark.parametrize(("query", "choices"), [
    ("творог", {CURD}), ("творог Вятушка", {CURD}), ("творог Вятушка 9% 200 г", {CURD}),
    ("хлеб", {WHEAT, DARNITSKY}), ("гречка", {BUCKWHEAT}), ("перловка", {BARLEY}),
])
def test_generic_queries_offer_choices_and_do_not_pick_a_brand(api_client, query, choices):
    catalog = api_client.get("/api/nutrition/catalog", headers=HEADERS, params={"q": query})
    assert catalog.status_code == 200 and choices <= {row["id"] for row in catalog.json()}
    response = api_client.post("/api/nutrition/estimate", headers=HEADERS,
                               json={"items": [{"name": query, "grams": 100}]})
    assert response.status_code == 200
    row = response.json()["items"][0]
    assert row["match_status"] == "needs_choice" and row["food_id"] is None and row["nutrients"] is None
    assert choices <= set(row["candidate_ids"]) and HELD not in row["candidate_ids"]


def test_reference_and_cooked_grain_do_not_acquire_a_brand(api_client):
    fallback = api_client.get("/api/nutrition/catalog")
    assert fallback.status_code == 200 and len(fallback.json()) == 46
    assert {row["id"] for row in fallback.json()} == nutrition.REFERENCE_IDS
    for query in ("гречка варёная", "творог вятушка 3%", "творог 9% во флоу-паке вятушка 250 г"):
        result = nutrition.resolve_product(query, prefer_russian=True)
        assert result["product"] is None or result["product"]["id"].startswith("usda:")
        assert not set(EXPECTED) & set(result["candidate_ids"])


def test_estimate_uses_entered_grams_and_keeps_unknown_outside_total(api_client):
    first = {"name": "пшеничный хлеб", "food_id": WHEAT, "quantity": "150 г"}
    request = {"items": [first, {"name": "неизвестный продукт", "quantity": "100 г"},
                         {"name": "перловка", "food_id": BARLEY, "quantity": "1 упаковка"}], "servings": 2}
    response = api_client.post("/api/nutrition/estimate", headers=HEADERS, json=request)
    assert response.status_code == 200
    result = response.json()
    assert result["total"] == {"kcal": 348, "protein": 11.2, "fat": 1.5, "carbs": 72.8}
    assert not result["complete"] and result["per_serving"] is None
    assert [(row["grams"], row["nutrients"]) for row in result["items"][1:]] == [(100, None), (None, None)]
    assert "Нижегородская область" in result["items"][0]["product"]["source"]


def test_saved_regional_label_survives_removal_and_can_recalculate(api_client, db_session, monkeypatch):
    owner = register(api_client, "regional-catalog-owner@example.test")
    recipe = Recipe(user_id=owner["user_id"], mode="preferences", title="Синтетический рецепт",
                    ingredients=[{"name": "творог", "quantity": "150 г"}], steps=[{"instruction": "Подать."}])
    db_session.add(recipe)
    db_session.commit()
    url = f"/api/recipes/{recipe.id}/nutrition"
    headers = auth(owner["access_token"]) | HEADERS
    body = {"items": [{"name": "творог", "quantity": "150 г", "grams": 150, "food_id": CURD}], "servings": 2}
    created = api_client.put(url, headers=headers, json=body)
    assert created.status_code == 200
    saved = created.json()["result"]
    assert saved["total"]["kcal"] == 240 and saved["per_serving"]["kcal"] == 120
    monkeypatch.delitem(nutrition.RUSSIAN_BY_ID, CURD)
    reopened = api_client.get(url, headers=headers)
    assert reopened.status_code == 200 and reopened.json()["result"] == saved
    body["items"][0]["grams"] = 75
    edited = api_client.put(url, headers=headers, json=body)
    assert edited.status_code == 200
    assert edited.json()["result"]["total"]["kcal"] == 120
    assert edited.json()["result"]["items"][0]["product"] == saved["items"][0]["product"]
