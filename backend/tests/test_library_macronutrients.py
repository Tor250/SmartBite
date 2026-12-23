"""Пользовательские действия с БЖУ: сохранение, поиск, порции и неполные данные."""
from datetime import datetime, timezone

import pytest
from sqlalchemy import select

from app import main, nutrition_api
from app.models import Recipe, RecipeNutritionSettings, RecipeRating, User
from app.recipe_library import library_conditions
from test_api import auth, register

MACROS = ("protein", "fat", "carbs")


@pytest.fixture
def macro_library(api_client, db_session, monkeypatch):
    def forbidden(*_args, **_kwargs):
        pytest.fail("Просмотр библиотеки не должен вызывать генератор или внешний поиск")
    monkeypatch.setattr(nutrition_api.labels, "get", forbidden)
    monkeypatch.setattr(main.generator, "generate", forbidden)
    own = register(api_client)
    other = register(api_client, email="macro-other@example.test")
    users = [db_session.scalar(select(User).where(User.email == account["email"])) for account in (own, other)]
    headers = [auth(account["access_token"]) for account in (own, other)]
    records = []
    for index in range(8):
        recipe = Recipe(user_id=users[index == 7].id, mode="from_products", title=f"Синтетический рис {index}",
            created_at=datetime(2026, 12, 21, 12, tzinfo=timezone.utc), is_saved=index != 2,
            estimated_difficulty=2, preparation_time_minutes=20,
            ingredients=[{"name": "рис", "quantity": None}],
            steps=[{"instruction": "Сварите рис", "duration_minutes": 20}])
        db_session.add(recipe)
        records.append(recipe)
    db_session.commit()
    for index, recipe in enumerate(records):
        if index in (4, 5):
            continue
        values = {"kcal": 240.0, "protein": 40.0, "fat": 0.0, "carbs": 20.0}
        if index == 2:
            values = {"kcal": 240.0, "protein": 20.0, "fat": 10.0, "carbs": 40.0}
        if index == 6:
            values = dict.fromkeys(values, 0.0)
        body = {"servings": 2, "items": [{"name": "рис", "quantity": None,
            "grams": None if index == 3 else 100.0, "label": {"name": "Своя этикетка", **values}}]}
        response = api_client.put(f"/api/recipes/{recipe.id}/nutrition", headers=headers[index == 7], json=body)
        assert response.status_code == 200
    records[4].nutrition_settings = RecipeNutritionSettings(servings=2, kcal_per_serving=120.0)
    db_session.add_all([RecipeRating(user_id=users[0].id, recipe_id=row.id, taste_score=5) for row in records[:2]])
    db_session.commit()
    return headers, records


def page(client, headers, **params):
    response = client.get("/api/recipes/page", headers=headers, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def test_macro_ranges_count_and_page_include_bounds_and_preserve_existing_filters(api_client, macro_library):
    headers, recipes = macro_library
    conditions = dict(kind="saved", q="Синтетический рис", difficulty_min=2, time_max=20,
        kcal_min=120, kcal_max=120, taste="high", mode="from_products", created_from="2026-12-21",
        protein_min=20, protein_max=20, fat_min=0, fat_max=0, carbs_min=10, carbs_max=10, page_size=1)
    first = page(api_client, headers[0], **conditions)
    second = page(api_client, headers[0], **conditions, page=2)
    assert first["total"] == second["total"] == first["pages"] == 2
    assert [first["items"][0]["id"], second["items"][0]["id"]] == [recipes[1].id, recipes[0].id]
    for result in (first, second):
        assert [result["items"][0][key + "_per_serving"] for key in MACROS] == [20.0, 0.0, 10.0]
        assert result["items"][0]["nutrition_servings"] == 2
    assert page(api_client, headers[0], **conditions, page=3)["items"] == []


@pytest.mark.parametrize("key,bound,value,indices", [
    ("protein", "min", 20, [1, 0]), ("protein", "max", 10, [6, 2]),
    ("fat", "max", 0, [6, 1, 0]), ("fat", "min", 5, [2]),
    ("carbs", "min", 10, [2, 1, 0]), ("carbs", "max", 0, [6]),
])
def test_single_macro_bound_is_inclusive_and_unknown_is_not_zero(api_client, macro_library, key, bound, value, indices):
    headers, recipes = macro_library
    found = page(api_client, headers[0], **{key + "_" + bound: value})
    assert [item["id"] for item in found["items"]] == [recipes[index].id for index in indices]
    assert found["total"] == len(indices)
    assert page(api_client, headers[0])["total"] == 7


def test_unknown_saved_calories_and_foreign_owner_do_not_match_macro_ranges(api_client, macro_library):
    headers, recipes = macro_library
    assert page(api_client, headers[0], kcal_state="unknown")["total"] == 2
    own = page(api_client, headers[0], protein_min=20)
    foreign = page(api_client, headers[1], protein_min=20)
    assert {item["id"] for item in own["items"]} == {recipes[0].id, recipes[1].id}
    assert [item["id"] for item in foreign["items"]] == [recipes[7].id]
    assert api_client.get("/api/recipes/page?protein_min=0").status_code == 401
    legacy = api_client.get(f"/api/recipes/{recipes[4].id}", headers=headers[0]).json()
    assert legacy["kcal_per_serving"] == 120.0
    assert all(legacy[key + "_per_serving"] is None for key in MACROS)


def test_resaving_portions_mass_and_incomplete_data_updates_all_macro_filters(api_client, macro_library):
    headers, recipes = macro_library
    target = f"/api/recipes/{recipes[0].id}/nutrition"
    body = {"servings": 4, "items": [{"name": "рис", "quantity": None, "grams": 100.0,
        "label": {"name": "Этикетка с дробями", "kcal": 200.0, "protein": 21.35, "fat": 4.12, "carbs": 30.07}}]}
    saved = api_client.put(target, headers=headers[0], json=body)
    assert saved.status_code == 200
    facts = saved.json()["result"]["per_serving"]
    reopened = api_client.get(f"/api/recipes/{recipes[0].id}", headers=headers[0]).json()
    assert all(reopened[key + "_per_serving"] == facts[key] for key in MACROS)
    found = page(api_client, headers[0], protein_min=facts["protein"], protein_max=facts["protein"])
    assert [item["id"] for item in found["items"]] == [recipes[0].id]
    body["items"][0]["grams"] = 200.0
    assert api_client.put(target, headers=headers[0], json=body).status_code == 200
    assert page(api_client, headers[0], protein_min=facts["protein"], protein_max=facts["protein"])["total"] == 0
    body["items"][0]["grams"] = None
    partial = api_client.put(target, headers=headers[0], json=body)
    assert partial.status_code == 200 and partial.json()["result"]["complete"] is False
    reopened = api_client.get(f"/api/recipes/{recipes[0].id}", headers=headers[0]).json()
    assert all(reopened[key + "_per_serving"] is None for key in ("kcal", *MACROS))
    assert recipes[0].id not in {item["id"] for item in page(api_client, headers[0], protein_min=0)["items"]}


@pytest.mark.parametrize("key", MACROS)
@pytest.mark.parametrize("query", ["{key}_min=-0.1", "{key}_max=400001", "{key}_min=nan", "{key}_max=inf",
                                  "{key}_min=2&{key}_max=1", "{key}_max=0&kcal_state=unknown"])
def test_invalid_macro_parameters_are_rejected(api_client, macro_library, key, query):
    assert api_client.get("/api/recipes/page?" + query.format(key=key), headers=macro_library[0][0]).status_code == 422


@pytest.mark.parametrize("key", MACROS)
@pytest.mark.parametrize("value", [True, -1, 400001, float("nan"), float("inf"), "20"])
def test_domain_conditions_reject_nonfinite_negative_or_non_numeric_bounds(key, value):
    with pytest.raises(ValueError):
        library_conditions(**{key + "_min": value})


def test_macro_filters_do_not_bypass_delete_or_owner_rights(api_client, macro_library):
    headers, recipes = macro_library
    url = f"/api/recipes/{recipes[0].id}"
    assert api_client.delete(url, headers=headers[1]).status_code == 404
    assert api_client.delete(url, headers=headers[0]).status_code == 204
    assert [item["id"] for item in page(api_client, headers[0], protein_min=20)["items"]] == [recipes[1].id]
