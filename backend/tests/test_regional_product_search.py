"""Сверка поиска с размеченными запросами и контрактом расчёта."""

import json
from pathlib import Path

import pytest

from app import nutrition, nutrition_api


CASES = json.loads((Path(__file__).parent / "fixtures/regional_product_queries.json").read_bytes())
HEADERS = {"X-Nutrition-Catalog": "russian"}
CURD = "ru:vyatushka-curd-9-flowpack-200g"
BUCKWHEAT = "ru:goodwill-buckwheat-bags-400g"
BARLEY = "ru:goodwill-pearl-barley-bags-400g"


@pytest.mark.parametrize("case", CASES, ids=[case["query"] for case in CASES])
def test_catalog_resolution_matches_reviewed_sample(case):
    result = nutrition.resolve_product(case["query"], prefer_russian=True)
    pilot_ids = {row["id"] for row in nutrition.REGIONAL_CATALOG}
    assert result["match_status"] == case["status"]
    assert (result["product"]["id"] if result["product"] else None) == case.get("product")
    assert [item for item in result["candidate_ids"] if item in pilot_ids] == case.get("regional", [])
    if case["status"] == "unknown":
        assert not result["candidate_ids"]
    if case["status"] == "needs_choice":
        catalog = nutrition.search_catalog(case["query"], include_russian=True)
        ids = [row["id"] for row in catalog]
        assert set(case["regional"]) <= set(ids) and len(ids) == len(set(ids))


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def blocked(*_args, **_kwargs):
        pytest.fail("Локальный поиск не обращается к внешним источникам")
    monkeypatch.setattr(nutrition, "urlopen", blocked)
    monkeypatch.setattr(nutrition_api.labels, "get", blocked)
    monkeypatch.setattr(nutrition_api.labels, "opener", blocked)


def test_suggested_package_never_becomes_ingredient_weight(api_client):
    query = "Вятушка 9 %, 0,2 кг"
    catalog = api_client.get("/api/nutrition/catalog", headers=HEADERS, params={"q": query})
    assert catalog.status_code == 200 and [product["id"] for product in catalog.json()] == [CURD]
    body = {"items": [{"name": query}], "servings": 2}
    response = api_client.post("/api/nutrition/estimate", headers=HEADERS, json=body)
    assert response.status_code == 200
    result = response.json()
    row = result["items"][0]
    assert (row["match_status"], row["candidate_ids"]) == ("needs_choice", [CURD])
    assert row["grams"] is row["food_id"] is row["nutrients"] is result["per_serving"] is None
    assert not result["complete"]

    body["items"][0]["food_id"] = CURD
    result = api_client.post("/api/nutrition/estimate", headers=HEADERS, json=body).json()
    assert result["items"][0]["match_status"] == "selected" and not result["complete"]
    assert result["items"][0]["grams"] is result["per_serving"] is None
    body["items"][0]["grams"] = 150
    result = api_client.post("/api/nutrition/estimate", headers=HEADERS, json=body).json()
    assert result["complete"] and result["per_serving"]["kcal"] == 120


def test_catalog_and_estimate_agree_on_multiple_options_only_in_russian_mode(api_client):
    query = "Алтайский край Гудвилл 400 г"
    catalog = api_client.get("/api/nutrition/catalog", headers=HEADERS, params={"q": query})
    assert catalog.status_code == 200 and [product["id"] for product in catalog.json()] == [BUCKWHEAT, BARLEY]
    body = {"items": [{"name": query, "grams": 100}]}
    with_header = api_client.post("/api/nutrition/estimate", headers=HEADERS, json=body).json()
    with_default = api_client.post("/api/nutrition/estimate", json=body).json()
    assert with_header["items"][0]["candidate_ids"] == [BUCKWHEAT, BARLEY]
    assert with_header["items"][0]["match_status"] == "needs_choice"
    assert with_default["items"][0]["match_status"] == "unknown" and not with_default["items"][0]["candidate_ids"]
    assert api_client.get("/api/nutrition/catalog", params={"q": query}).json() == []


@pytest.mark.parametrize("query", ["Гудвилл гречка 800 г", "Гудвилл гречка варёная 400 г",
                                   "Творог Вятушка 3%, 200 г", "Вятушка 200 мл"])
def test_wrong_product_details_do_not_offer_another_sku(api_client, query):
    catalog = api_client.get("/api/nutrition/catalog", headers=HEADERS, params={"q": query})
    assert catalog.status_code == 200 and not {product["id"] for product in catalog.json()} & {
        product["id"] for product in nutrition.REGIONAL_CATALOG
    }
    response = api_client.post("/api/nutrition/estimate", headers=HEADERS, json={"items": [{"name": query}]})
    assert response.status_code == 200 and response.json()["items"][0]["match_status"] == "unknown"
