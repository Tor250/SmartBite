"""Российские этикетки: явный выбор, происхождение и устойчивые снимки без сети."""
from copy import deepcopy
import re
from urllib.parse import urlsplit

import pytest

from app import nutrition, nutrition_api
from app.models import Recipe
from app.nutrition import OpenFoodFactsCatalog, ProductNotFound
from app.nutrition_api import EstimateRequest, Label, NutritionItem
from app.nutrition_store import read_settings, save_settings
from test_api import register


EXPECTED = {
    "ru:uvelka-rice-round-dry": (340, 7, 1, 75),
    "ru:uvelka-buckwheat-extra-dry": (340, 13, 2.5, 61),
    "ru:uvelka-oat-flakes-15min-dry": (370, 12, 6, 64),
    "ru:uvelka-lentils-green-dry": (330, 20, 1, 55),
    "ru:prostokvashino-greek-yogurt-2": (63, 8.7, 2, 2.5),
    "ru:prostokvashino-kefir-2-5": (51, 3, 2.5, 4),
    "ru:prostokvashino-milk-pasteurized-2-5": (53, 3, 2.5, 4.7),
    "ru:teos-greek-yogurt-2-250g": (66.8, 8, 2, 4.2),
    "ru:prostokvashino-curd-5-200g": (117, 15, 5, 3),
    "ru:prostokvashino-soft-curd-5-170g": (95, 8.6, 5, 4),
    "ru:prostokvashino-curd-5-290g": (121, 16, 5, 3),
    "ru:petelinka-breast-650g": (110, 21, 2.5, 0),
    "ru:petelinka-thigh-800g": (160, 18, 9, 0),
    "ru:prostokvashino-sour-15-300g": (160, 2.5, 15, 3.6),
    "ru:ekoniva-butter-82-5-180g": (748, 0.6, 82.5, 0.8),
    "ru:brest-russian-cheese-200g": (340, 21, 28.5, 0),
    "ru:makfa-spaghetti-450g": (342, 12, 1.3, 70.5),
    "ru:uvelka-wheat-flour-1000g": (330, 10, 1, 71),
    "ru:uvelka-rye-flour-2000g": (270, 9, 1.5, 51),
    "ru:uvelka-pearl-barley-800g": (310, 10, 1, 61),
    "ru:uvelka-semolina-700g": (320, 10, 1, 67),
    "ru:bonduelle-corn-340g": (80, 2.6, 1, 15.2),
    "ru:bonduelle-tender-peas-200g": (35, 3.52, 0.19, 4.64),
    "ru:agama-pollock-fillet-400g": (72, 15.9, 0.9, 0),
    "ru:agama-cod-fillet-400g": (86, 20, 0.9, 0),
    "ru:agama-salmon-fillet-375g": (196, 22, 12, 0),
}
RICE = "ru:uvelka-rice-round-dry"


def no_network():
    def failed(*_args, **_kwargs):
        pytest.fail("Расчёт не должен обращаться к внешним источникам")
    return OpenFoodFactsCatalog(opener=failed)


def test_russian_sources_values_and_reference_catalog_are_preserved():
    assert len(nutrition.CATALOG) == 46
    legacy = nutrition.RUSSIAN_CATALOG[:len(EXPECTED)]
    assert {item["id"] for item in legacy} == set(EXPECTED)
    for product in legacy:
        assert product["kind"] == "label"
        assert tuple(product["per_100g"][key] for key in nutrition.KEYS) == EXPECTED[product["id"]]
        source = urlsplit(product["source_url"])
        assert source.scheme == "https"
        if product.get("source_kind") == "retailer_product_card":
            assert source.hostname == "5ka.ru"
            assert re.fullmatch(r"[a-f0-9]{64}", product["facts_sha256"])
            assert "21.12.2026" in product["source"]
        elif product.get("source_kind") == "manufacturer_product_card":
            assert re.fullmatch(r"[a-f0-9]{64}", product["page_sha256"])
            assert re.fullmatch(r"[a-f0-9]{64}", product["facts_sha256"])
            if product["id"] in {"ru:bonduelle-corn-340g", "ru:bonduelle-tender-peas-200g"}:
                assert source.hostname == "bonduelle.ru"
                assert product["verified_at"] == "2026-12-22"
                assert "22.12.2026" in product["source"]
            elif product["id"] in {"ru:agama-pollock-fillet-400g", "ru:agama-cod-fillet-400g",
                                   "ru:agama-salmon-fillet-375g"}:
                assert source.hostname == "agamabrand.com"
                assert product["verified_at"] == "2026-12-22"
                assert "22.12.2026" in product["source"]
            else:
                assert source.hostname == "uvelka.ru"
                assert product["verified_at"] == "2026-12-21"
                assert "21.12.2026" in product["source"]
        else:
            assert source.hostname in {"www.uvelka.ru", "prostokvashino.ru"}
            assert re.fullmatch(r"[a-f0-9]{64}", product["page_sha256"])
            assert "19.12.2026" in product["source"]
    old = deepcopy(nutrition.CATALOG)
    values = nutrition.search_catalog("", include_russian=True)
    count = len(EXPECTED)
    assert [item["id"] for item in values[:count]] == list(EXPECTED)
    reference = values[len(nutrition.RUSSIAN_CATALOG):]
    assert [item["id"] for item in reference] == [item["id"] for item in old]
    assert all("запасной" in item["source"] for item in reference)
    assert nutrition.CATALOG == old


@pytest.mark.parametrize("name", ["рис", "греческий йогурт", "йогурт", "кефир"])
def test_generic_names_require_explicit_choice_without_silent_brand_or_usda(name):
    result = nutrition.resolve_product(name, prefer_russian=True)
    assert result["product"] is None and result["match_status"] == "needs_choice"
    assert result["candidate_ids"][0].startswith("ru:")
    ids = result["candidate_ids"]
    assert ids == [item for item in ids if item.startswith("ru:")] + [
        item for item in ids if not item.startswith("ru:")
    ]
    calculated = nutrition.estimate([{"name": name, "quantity": "100 г"}], 1, no_network(), prefer_russian=True)
    assert calculated["complete"] is False and calculated["per_serving"] is None
    assert calculated["items"][0]["food_id"] is None
    assert calculated["items"][0]["nutrients"] is None


def test_branded_aliases_match_exactly_and_greek_has_no_plain_yogurt_equivalent():
    for item in nutrition.RUSSIAN_CATALOG:
        result = nutrition.resolve_product(item["aliases"][0], prefer_russian=True)
        assert result["product"]["id"] == item["id"]
        assert result["match_status"] == "matched"
    greek = nutrition.resolve_product("греческий йогурт", prefer_russian=True)
    assert greek["candidate_ids"] == ["ru:prostokvashino-greek-yogurt-2",
                                      "ru:teos-greek-yogurt-2-250g"]
    generic = {item["id"] for item in nutrition.search_catalog("йогурт", include_russian=True)}
    assert {"ru:prostokvashino-greek-yogurt-2", "usda:171284"} <= generic
    assert nutrition.resolve_product("рис")["product"]["id"] == "usda:168877"


def test_explicit_mass_units_and_raw_cooked_states_are_not_guessed():
    result = nutrition.estimate([{"name": "рис", "quantity": "0,25 кг", "food_id": RICE}],
                                2, no_network(), prefer_russian=True)
    assert result["items"][0]["grams"] == 250
    assert result["total"]["kcal"] == 850 and result["per_serving"]["kcal"] == 425
    liquid = nutrition.estimate([{"name": "рис", "quantity": "250 мл", "food_id": RICE}],
                                1, no_network(), prefer_russian=True)
    assert liquid["complete"] is False and liquid["items"][0]["grams"] is None
    cooked = nutrition.resolve_product("рис варёный")
    assert cooked["product"] is not None and cooked["product"]["id"] != "usda:168877"
    assert nutrition.resolve_product("рис варёный", prefer_russian=True) == cooked


def test_rice_search_keeps_raw_and_cooked_without_false_clarification_group():
    cooked = nutrition.resolve_product("рис варёный")["product"]
    products = nutrition.search_catalog("рис", include_russian=True)
    by_id = {product["id"]: product for product in products}
    assert {RICE, "usda:168877", cooked["id"]} <= set(by_id)
    assert all("рис" not in map(nutrition.normalized, product["clarification_terms"])
               for product in products)
    assert "рис" in map(nutrition.normalized, by_id[RICE]["search_terms"])
    assert "рис" in map(nutrition.normalized, by_id["usda:168877"]["search_terms"])
    assert nutrition.resolve_product("рис варёный", prefer_russian=True)["product"] == cooked


def test_unknown_name_and_unrelated_reference_keep_legacy_resolution():
    for name in ["несуществующий продукт", "томат"]:
        assert nutrition.resolve_product(name, prefer_russian=True) == nutrition.resolve_product(name)
    result = nutrition.estimate([{"name": "томат", "quantity": "100 г"}],
                                1, no_network(), prefer_russian=True)
    assert result["complete"] is True
    assert result["items"][0]["food_id"].startswith("usda:")
    assert "запасной" in result["items"][0]["product"]["source"]


def test_public_api_catalog_header_is_optional_validated_and_controls_resolution(api_client):
    assert len(api_client.get("/api/nutrition/catalog").json()) == 46
    headers = {"X-Nutrition-Catalog": "russian"}
    values = api_client.get("/api/nutrition/catalog", headers=headers)
    assert values.status_code == 200 and len(values.json()) == 77
    assert values.json()[0]["id"] == RICE
    payload = {"items": [{"name": "рис", "grams": 100.0}], "servings": 1}
    selected = api_client.post("/api/nutrition/estimate", headers=headers, json=payload)
    assert selected.status_code == 200 and selected.json()["items"][0]["food_id"] is None
    reference = api_client.post("/api/nutrition/estimate", json=payload)
    assert reference.status_code == 200 and reference.json()["items"][0]["food_id"] == "usda:168877"
    invalid = {"X-Nutrition-Catalog": "auto"}
    assert api_client.get("/api/nutrition/catalog", headers=invalid).status_code == 422
    assert api_client.post("/api/nutrition/estimate", headers=invalid, json=payload).status_code == 422


def test_catalog_header_is_allowed_by_cors_preflight(api_client):
    response = api_client.request(
        "OPTIONS", "/api/nutrition/catalog",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "X-Nutrition-Catalog",
        },
    )
    assert response.status_code == 200
    assert "x-nutrition-catalog" in response.headers["access-control-allow-headers"].lower()


@pytest.fixture
def nutrition_recipe(api_client, db_session):
    user = register(api_client, "russian-nutrition@example.test")
    recipe = Recipe(user_id=user["user_id"], mode="from_products", title="Синтетический рис",
                    ingredients=[{"name": "рис", "quantity": "100 г"}],
                    steps=[{"instruction": "Сварите рис."}])
    db_session.add(recipe)
    db_session.commit()
    return recipe


def request(food_id=None, label=None, grams=100.0):
    return EstimateRequest(items=[NutritionItem(name="рис", quantity="100 г",
        food_id=food_id, label=label, grams=grams)], servings=2)


def test_russian_snapshot_survives_catalog_changes_removal_and_weight_edit(
    nutrition_recipe, db_session, monkeypatch,
):
    saved = save_settings(db_session, nutrition_recipe, request(RICE), prefer_russian=True)
    snapshot = saved.model_dump()
    changed = deepcopy(nutrition.RUSSIAN_BY_ID[RICE])
    changed["per_100g"]["kcal"] = 999
    changed["source"] = "Изменённый текущий каталог"
    monkeypatch.setitem(nutrition.RUSSIAN_BY_ID, RICE, changed)
    assert read_settings(nutrition_recipe, prefer_russian=True).model_dump() == snapshot
    monkeypatch.delitem(nutrition.RUSSIAN_BY_ID, RICE)
    assert read_settings(nutrition_recipe, prefer_russian=True).model_dump() == snapshot
    assert read_settings(nutrition_recipe).items[0].food_id == RICE
    edited = save_settings(db_session, nutrition_recipe, request(RICE, grams=150.0), prefer_russian=True)
    assert edited.result.total.kcal == 510
    assert edited.result.items[0].product.source == saved.result.items[0].product.source


def test_unselected_russian_generic_stays_unselected_when_saved_and_reopened(nutrition_recipe, db_session):
    saved = save_settings(db_session, nutrition_recipe, request(), prefer_russian=True)
    assert saved.result.complete is False and saved.items[0].food_id is None
    reopened = read_settings(nutrition_recipe, prefer_russian=True)
    assert reopened.items[0].food_id is None
    assert reopened.result.items[0].candidate_ids[0] == RICE


@pytest.mark.parametrize("kind", ["reference", "manual", "off"])
def test_legacy_explicit_selections_remain_selected_in_russian_mode(
    nutrition_recipe, db_session, monkeypatch, kind,
):
    if kind == "manual":
        selection = request("manual", label=Label(name="Своя этикетка", kcal=100.0,
                            protein=1.0, fat=1.0, carbs=1.0))
    elif kind == "off":
        class SnapshotLabel:
            available = True

            def cached(self, _barcode):
                if not self.available:
                    raise ProductNotFound("Синтетическое истечение кеша")
                return dict(id="off:12345678", name="Синтетическая этикетка", kind="label",
                    source="Open Food Facts (ODbL)", source_url="https://world.openfoodfacts.org/product/12345678",
                    per_100g=dict(kcal=100, protein=1, fat=1, carbs=1))
        labels = SnapshotLabel()
        monkeypatch.setattr(nutrition_api, "labels", labels)
        selection = request("off:12345678")
    else:
        selection = request("usda:168877")
    saved = save_settings(db_session, nutrition_recipe, selection, prefer_russian=True)
    if kind == "off":
        labels.available = False
    reopened = read_settings(nutrition_recipe, prefer_russian=True)
    assert reopened.items[0].food_id == selection.items[0].food_id
    assert reopened.result.total == saved.result.total
    assert reopened.result.items[0].product.source == saved.result.items[0].product.source
