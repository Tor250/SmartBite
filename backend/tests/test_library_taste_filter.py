"""Оценка вкуса в личной библиотеке: границы, страницы, владелец и реальные действия API."""

from datetime import datetime, timezone

import pytest
from sqlalchemy import select

from app import main
from app.models import Profile, Recipe, RecipeNutritionSettings, RecipeRating
from app.recipe_library import taste_conditions
from test_api import auth, register

NOW = datetime(2026, 12, 20, 12, tzinfo=timezone.utc)


@pytest.fixture
def tasted_library(api_client, db_session, monkeypatch):
    account = register(api_client, "taste-filter-owner@example.test")
    other = register(api_client, "taste-filter-other@example.test")
    records = []
    # None — отзыв с другими полями; absent — вообще без отзыва.
    for index, score in enumerate([1, 2, 3, 4, 5, None, "absent", 5]):
        record = Recipe(user_id=account["user_id"], mode="preferences" if index == 7 else "from_products",
                        title=f"Рис {index}", created_at=NOW, is_saved=index not in {1, 6},
                        ingredients=[{"name": "рис", "quantity": "100 г"}],
                        steps=[{"instruction": "Сварите рис", "duration_minutes": 20}],
                        preparation_time_minutes=40 if index == 7 else 20, estimated_difficulty=2)
        record.nutrition_settings = RecipeNutritionSettings(servings=2, kcal_per_serving=300)
        db_session.add(record)
        db_session.flush()
        if score != "absent":
            db_session.add(RecipeRating(user_id=account["user_id"], recipe_id=record.id,
                                       taste_score=score, clarity_score=5, liked=score == 1,
                                       review="Синтетический отзыв"))
        records.append(record)
    foreign = Recipe(user_id=other["user_id"], mode="from_products", title="Рис другого владельца", is_saved=True)
    db_session.add(foreign)
    db_session.flush()
    db_session.add(RecipeRating(user_id=other["user_id"], recipe_id=foreign.id, taste_score=5))
    db_session.commit()
    monkeypatch.setattr(main, "generator", type("NoGeneration", (), {
        "generate": lambda *_args, **_kw: pytest.fail("Просмотр не запускает генерацию"),
    })())
    return auth(account["access_token"]), records, auth(other["access_token"]), foreign


@pytest.mark.parametrize("taste,indices", [
    ("any", range(8)), ("high", [3, 4, 7]), ("medium", [2]), ("low", [0, 1]), ("unrated", [5, 6]),
])
def test_score_boundaries_and_partial_review_are_distinct(api_client, tasted_library, taste, indices):
    headers, records, _, foreign = tasted_library
    response = api_client.get("/api/recipes/page", headers=headers, params={"taste": taste})
    assert response.status_code == 200
    page = response.json()
    expected = [records[index].id for index in reversed(list(indices))]
    assert [row["id"] for row in page["items"]] == expected
    assert page["total"] == len(expected) and foreign.id not in expected
    if taste == "unrated":
        assert all(row["taste_score"] is None for row in page["items"])


def test_combined_filters_precede_count_and_each_page(api_client, tasted_library):
    headers, records, _, _ = tasted_library
    params = dict(kind="saved", q="Рис", taste="high", difficulty_min=2, difficulty_max=2,
                  kcal_min=300, kcal_max=300, time_max=20, mode="from_products",
                  created_from="2026-12-20", created_to="2026-12-20", timezone="UTC", page_size=1)
    first = api_client.get("/api/recipes/page", headers=headers, params=params).json()
    second = api_client.get("/api/recipes/page", headers=headers, params={**params, "page": 2}).json()
    after = api_client.get("/api/recipes/page", headers=headers, params={**params, "page": 3}).json()
    assert first["total"] == second["total"] == after["total"] == 2
    assert first["pages"] == second["pages"] == 2
    assert [first["items"][0]["id"], second["items"][0]["id"]] == [records[4].id, records[3].id]
    assert after["items"] == []


def test_saved_and_history_and_second_owner_remain_separate(api_client, tasted_library):
    headers, records, other, foreign = tasted_library
    saved = api_client.get("/api/recipes/page?kind=saved&taste=low", headers=headers).json()
    history = api_client.get("/api/recipes/page?kind=history&taste=low", headers=headers).json()
    assert [row["id"] for row in saved["items"]] == [records[0].id]
    assert [row["id"] for row in history["items"]] == [records[1].id, records[0].id]
    second = api_client.get("/api/recipes/page?taste=high", headers=other).json()
    assert second["total"] == 1 and second["items"][0]["id"] == foreign.id
    assert api_client.get("/api/recipes/page?taste=high").status_code == 401
    assert api_client.put(f"/api/recipes/{records[4].id}/rating", headers=other,
                          json={"taste_score": 1}).status_code == 404


def test_rating_edit_and_clear_immediately_change_filter_even_with_learning_off(api_client, tasted_library, db_session):
    headers, records, _, _ = tasted_library
    # Настройки автоматического обучения не блокируют явный просмотр своих оценок.
    profile = db_session.scalar(select(Profile).where(Profile.user_id == records[4].user_id))
    profile.learn_from_feedback = profile.use_preferences = profile.save_history = False
    db_session.commit()
    recipe_id = records[4].id
    url = f"/api/recipes/{recipe_id}/rating"
    assert api_client.put(url, headers=headers, json={"taste_score": 3}).status_code == 200
    middle = api_client.get("/api/recipes/page?taste=medium", headers=headers).json()
    assert recipe_id in {row["id"] for row in middle["items"]}
    high = api_client.get("/api/recipes/page?taste=high", headers=headers).json()
    assert recipe_id not in {row["id"] for row in high["items"]}
    cleared = api_client.put(url, headers=headers, json={"taste_score": None, "review": "Оценю после повторного приготовления"})
    assert cleared.status_code == 200 and cleared.json()["taste_score"] is None
    unknown = api_client.get("/api/recipes/page?taste=unrated", headers=headers).json()
    assert recipe_id in {row["id"] for row in unknown["items"]}
    assert api_client.delete(f"/api/recipes/{recipe_id}", headers=headers).status_code == 204
    updated = api_client.get("/api/recipes/page?taste=unrated", headers=headers).json()
    assert updated["total"] == unknown["total"] - 1
    assert recipe_id not in {row["id"] for row in updated["items"]}


@pytest.mark.parametrize("taste", ["unknown", "HIGH", "liked", "5", "", "synthetic-invalid"])
def test_unknown_query_enum_is_rejected(api_client, taste):
    account = register(api_client, "taste-filter-invalid@example.test")
    response = api_client.get("/api/recipes/page", headers=auth(account["access_token"]), params={"taste": taste})
    assert response.status_code == 422


@pytest.mark.parametrize("values", [
    {"taste": []}, {"taste": True}, {"taste": "other"}, {"taste": "high"},
    {"taste": "unrated", "user_id": 0}, {"taste": "low", "user_id": True}, {"taste": "medium", "user_id": "1"},
])
def test_sql_filter_requires_closed_type_and_real_owner(values):
    with pytest.raises(ValueError):
        taste_conditions(**values)


def test_filter_openapi_does_not_expose_rating_owner(api_client):
    parameters = api_client.get("/openapi.json").json()["paths"]["/api/recipes/page"]["get"]["parameters"]
    taste = next(item for item in parameters if item["name"] == "taste")
    assert set(taste["schema"]["enum"]) == {"any", "high", "medium", "low", "unrated"}
    assert taste["schema"]["default"] == "any"
    assert not {"user_id", "rating_user_id"} & {item["name"] for item in parameters}
