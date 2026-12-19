"""Проверки исходной/личной сложности и фильтрации до пагинации."""
import json
from datetime import datetime, timedelta, timezone
import pytest
from sqlalchemy import select
from app import main
from app.generator import RecipeDraft, RecipeIngredient, RecipeStep, StructuredRecipeGenerator, RecipeGenerationError
from app.models import Recipe, RecipeNutritionSettings, User
from test_api import auth, register
from test_generator import FakeRecipeJsonClient, valid_recipe_payload


class ScoredGenerator:
    score = 4
    quantity = "100 г"

    def generate(self, *_):
        return RecipeDraft("Рис", [RecipeIngredient("рис", self.quantity)], 20,
                           [RecipeStep("Промойте рис и сварите в кастрюле на плите 20 минут.", 20)], [],
                           estimated_difficulty=self.score)


@pytest.fixture
def scored(api_client, monkeypatch):
    model = ScoredGenerator()
    monkeypatch.setattr(main, "generator", model)
    headers = auth(register(api_client)["access_token"])
    response = api_client.post("/api/recipes/generate", headers=headers,
                               json={"mode": "from_products", "products": ["рис"], "difficulty": 5})
    assert response.status_code == 200
    return headers, response.json(), model


@pytest.mark.parametrize("value", [None, 1, 5])
def test_estimated_score_is_parsed_independently(value):
    payload = valid_recipe_payload()
    payload["estimated_difficulty"] = value
    recipe = StructuredRecipeGenerator(FakeRecipeJsonClient(json.dumps(payload))).generate("from_products", ["рис", "томат"], [], None)
    assert recipe.estimated_difficulty == value


@pytest.mark.parametrize("value", [True, False, 0, 6, 1.5, "2", []])
def test_invalid_model_score_is_rejected(value):
    payload = valid_recipe_payload()
    payload["estimated_difficulty"] = value
    with pytest.raises(RecipeGenerationError):
        StructuredRecipeGenerator(FakeRecipeJsonClient(json.dumps(payload))).generate("from_products", ["рис", "томат"], [], None)


def test_old_adapter_without_score_remains_unknown():
    payload = valid_recipe_payload()
    payload.pop("estimated_difficulty", None)
    result = StructuredRecipeGenerator(FakeRecipeJsonClient(json.dumps(payload))).generate("from_products", ["рис", "томат"], [], None)
    assert result.estimated_difficulty is None


def test_requested_estimated_and_personal_scores_remain_separate(api_client, scored, db_session):
    headers, recipe, _ = scored
    assert (recipe["difficulty"], recipe["estimated_difficulty"], recipe["effective_difficulty"]) == (5, 4, 4)
    url = f"/api/recipes/{recipe['id']}"
    updated = api_client.put(url + "/difficulty", headers=headers, json={"personal_difficulty": 1})
    assert updated.status_code == 200
    db_session.expire_all()
    reopened = api_client.get(url, headers=headers).json()
    assert (reopened["difficulty"], reopened["estimated_difficulty"], reopened["personal_difficulty"], reopened["effective_difficulty"]) == (5, 4, 1, 1)
    shared = api_client.post(url + "/share", headers=headers)
    public = api_client.get(shared.json()["share_url"]).json()
    assert public["estimated_difficulty"] == 4
    assert "personal_difficulty" not in public and "effective_difficulty" not in public
    reset = api_client.put(url + "/difficulty", headers=headers, json={"personal_difficulty": None})
    assert reset.json()["effective_difficulty"] == 4 and reset.json()["personal_difficulty"] is None


@pytest.mark.parametrize("body", [{}, {"personal_difficulty": 0}, {"personal_difficulty": 6},
                                {"personal_difficulty": True}, {"personal_difficulty": "2"},
                                {"personal_difficulty": 2.5}, {"personal_difficulty": 2, "estimated_difficulty": 1}])
def test_invalid_personal_score_preserves_original(api_client, scored, body):
    headers, recipe, _ = scored
    url = f"/api/recipes/{recipe['id']}"
    assert api_client.put(url + "/difficulty", headers=headers, json=body).status_code == 422
    assert api_client.get(url, headers=headers).json()["effective_difficulty"] == 4


def test_personal_score_requires_owner(api_client, scored):
    headers, recipe, _ = scored
    other = auth(register(api_client, email="other@example.test")["access_token"])
    url = f"/api/recipes/{recipe['id']}/difficulty"
    assert api_client.put(url, json={"personal_difficulty": 2}).status_code == 401
    assert api_client.put(url, headers=other, json={"personal_difficulty": 2}).status_code == 404
    assert api_client.put("/api/recipes/99999/difficulty", headers=headers, json={"personal_difficulty": 2}).status_code == 404


def test_refinement_does_not_inherit_personal_score(api_client, scored):
    headers, recipe, model = scored
    api_client.put(f"/api/recipes/{recipe['id']}/difficulty", headers=headers, json={"personal_difficulty": 1})
    model.score = 3
    refined = api_client.post(f"/api/recipes/{recipe['id']}/refine", headers=headers, json={"scope": "clarify", "instruction": "Объясни подробнее"})
    assert refined.status_code == 200
    assert refined.json()["estimated_difficulty"] == refined.json()["effective_difficulty"] == 3
    assert refined.json()["personal_difficulty"] is None
    assert api_client.get(f"/api/recipes/{recipe['id']}", headers=headers).json()["personal_difficulty"] == 1


def test_anonymous_and_imported_recipe_keep_estimate(api_client, monkeypatch):
    monkeypatch.setattr(main, "generator", ScoredGenerator())
    source = {"mode": "from_products", "products": ["рис"], "difficulty": 5}
    response = api_client.post("/api/v1/recipes/generate", json=source)
    assert response.status_code == 200 and response.json()["estimated_difficulty"] == 4
    recipe = response.json()
    fields = {key: recipe[key] for key in ("title", "ingredients", "steps", "missing_products", "preparation_time_minutes", "estimated_difficulty")}
    headers = auth(register(api_client)["access_token"])
    imported = api_client.post("/api/recipes/import", headers=headers, json={"source": source, "recipe": fields})
    assert imported.status_code == 201
    assert imported.json()["difficulty"] == 5 and imported.json()["effective_difficulty"] == 4


@pytest.fixture
def library(api_client, db_session):
    account = register(api_client)
    user = db_session.scalar(select(User).where(User.email == account["email"]))
    other = User(email="foreign@example.test", password_salt="s", password_hash="h")
    db_session.add(other)
    db_session.flush()
    records = []
    # Личная оценка перекрывает исходную. Последний рецепт без сохранённого расчёта.
    for index, (estimated, personal, kcal, saved, minutes) in enumerate([
        (4, 2, 300.0, True, 20), (2, None, 300.0, True, 20),
        (2, None, 0.0, False, 10), (None, None, None, True, None),
        (5, None, None, False, 50),
    ]):
        recipe = Recipe(user_id=user.id, mode="from_products", title=f"Рис {index}",
            requested_difficulty=5, estimated_difficulty=estimated, personal_difficulty=personal,
            ingredients=[{"name": "рис", "quantity": "100 г"}], steps=[{"instruction": "Сварите рис", "duration_minutes": 20}],
            preparation_time_minutes=minutes, is_saved=saved)
        if kcal is not None:
            recipe.nutrition_settings = RecipeNutritionSettings(servings=2, kcal_per_serving=kcal)
        records.append(recipe)
        db_session.add(recipe)
    db_session.add(Recipe(user_id=other.id, mode="from_products", title="Рис чужой",
                          estimated_difficulty=2, preparation_time_minutes=20, is_saved=True))
    db_session.commit()
    return auth(account["access_token"]), records


def test_combined_filters_apply_before_total_and_page(api_client, library):
    headers, records = library
    query = "/api/recipes/page?kind=saved&q=Рис&difficulty_min=2&difficulty_max=2&kcal_min=300&kcal_max=300&time_min=20&time_max=20&page_size=1"
    first = api_client.get(query, headers=headers).json()
    second = api_client.get(query + "&page=2", headers=headers).json()
    assert first["total"] == second["total"] == first["pages"] == 2
    assert [first["items"][0]["id"], second["items"][0]["id"]] == [records[1].id, records[0].id]
    assert first["items"][0]["kcal_per_serving"] == 300 and first["items"][0]["nutrition_servings"] == 2


def test_unknown_values_are_distinct_from_zero_and_original_request(api_client, library):
    headers, records = library
    def ids(query):
        response = api_client.get("/api/recipes/page?" + query, headers=headers)
        assert response.status_code == 200
        return {item["id"] for item in response.json()["items"]}
    assert ids("difficulty_state=unknown") == {records[3].id}
    assert ids("difficulty_min=5") == {records[4].id}
    assert ids("difficulty_state=rated") == {r.id for r in records} - {records[3].id}
    assert ids("kcal_state=unknown") == {records[3].id, records[4].id}
    assert ids("kcal_max=0") == {records[2].id}
    assert ids("kcal_state=complete") == {r.id for r in records[:3]}
    assert ids("time_max=10") == {records[2].id}


@pytest.mark.parametrize("query", [
    "difficulty_min=0", "difficulty_max=6", "difficulty_min=4&difficulty_max=2",
    "difficulty_state=unknown&difficulty_min=1", "difficulty_state=other",
    "kcal_min=-1", "kcal_min=400&kcal_max=100", "kcal_min=nan", "kcal_max=inf",
    "kcal_state=unknown&kcal_max=500", "kcal_state=other",
    "time_min=30&time_max=10", "time_min=0", "time_max=1441",
    "mode=other", "created_from=2026-12-20&created_to=2026-12-19",
    "created_from=2026-02-30", "created_to=not-a-date", "created_to=9999-12-31",
    "timezone=Unknown/Nowhere", "timezone=../etc/passwd", "timezone=",
])
def test_invalid_ranges_are_reported(api_client, library, query):
    assert api_client.get("/api/recipes/page?" + query, headers=library[0]).status_code == 422


def test_saved_nutrition_changes_calorie_filter_and_incomplete_is_unknown(api_client, scored):
    headers, _, model = scored
    model.quantity = None
    recipe = api_client.post("/api/recipes/generate", headers=headers,
                             json={"mode": "from_products", "products": ["рис"]}).json()
    url = f"/api/recipes/{recipe['id']}/nutrition"
    body = {"items": [dict(item, grams=100.0) for item in recipe["ingredients"]], "servings": 2}
    saved = api_client.put(url, headers=headers, json=body)
    assert saved.status_code == 200
    kcal = saved.json()["result"]["per_serving"]["kcal"]
    found = api_client.get(f"/api/recipes/page?kcal_min={kcal}&kcal_max={kcal}", headers=headers).json()
    assert found["total"] == 1
    body["servings"] = 4
    newer = api_client.put(url, headers=headers, json=body).json()
    assert newer["result"]["per_serving"]["kcal"] < kcal
    assert api_client.get(f"/api/recipes/page?kcal_min={kcal}", headers=headers).json()["total"] == 0
    body["items"][0].pop("grams")
    assert api_client.put(url, headers=headers, json=body).json()["result"]["complete"] is False
    assert api_client.get("/api/recipes/page?kcal_state=unknown", headers=headers).json()["total"] == 2
    assert api_client.get("/api/recipes/page?kcal_max=100000", headers=headers).json()["total"] == 0


@pytest.mark.parametrize("score", [True, "2", 2.5, 0, 6])
def test_application_rejects_bad_score_from_custom_generator(score):
    from app.application.recipes import GenerateRecipeCommand, RecipeRequestError, generate_recipe
    generator = ScoredGenerator()
    generator.score = score
    with pytest.raises(RecipeRequestError, match="оценку сложности"):
        generate_recipe(GenerateRecipeCommand(mode="from_products", products=["рис"], description=None,
                                              preferences=[], exclusions=[]), generator)


def test_difficulty_update_keeps_current_safety_check(api_client, scored, db_session):
    headers, recipe, _ = scored
    user = db_session.scalar(select(User).where(User.email == "cook@example.org"))
    user.profile.exclusions = ["рис"]
    db_session.commit()
    assert api_client.put(f"/api/recipes/{recipe['id']}/difficulty", headers=headers,
                          json={"personal_difficulty": 1}).status_code == 422
    assert db_session.get(Recipe, recipe["id"]).personal_difficulty is None


@pytest.fixture
def dated_library(api_client, library, db_session):
    headers, records = library
    timestamps = [
        datetime(2026, 12, 18, 20, 59, 59, 999999, tzinfo=timezone.utc),
        datetime(2026, 12, 18, 21, tzinfo=timezone.utc),
        datetime(2026, 12, 19, 20, 59, 59, 999999, tzinfo=timezone.utc),
        datetime(2026, 12, 19, 21, tzinfo=timezone.utc),
        datetime(2026, 12, 20, 12, tzinfo=timezone.utc),
    ]
    for recipe, created_at in zip(records, timestamps):
        recipe.created_at = created_at
    records[2].mode = "preferences"
    account = register(api_client, email="date-other@example.test")
    other_user = db_session.scalar(select(User).where(User.email == account["email"]))
    other_recipe = Recipe(user_id=other_user.id, mode="from_products", title="Рис другого владельца",
        created_at=timestamps[1], is_saved=True, estimated_difficulty=2, preparation_time_minutes=20,
        ingredients=[{"name": "рис", "quantity": "100 г"}],
        steps=[{"instruction": "Сварите рис", "duration_minutes": 20}])
    db_session.add(other_recipe)
    db_session.commit()
    return headers, records, auth(account["access_token"]), other_recipe


@pytest.mark.parametrize("zone, indices", [("Europe/Moscow", [2, 1]), ("UTC", [3, 2])])
def test_creation_dates_include_local_first_and_last_instant(api_client, dated_library, zone, indices):
    headers, records, _, _ = dated_library
    response = api_client.get("/api/recipes/page", headers=headers, params={
        "created_from": "2026-12-19", "created_to": "2026-12-19", "timezone": zone,
    })
    assert response.status_code == 200
    assert [item["id"] for item in response.json()["items"]] == [records[index].id for index in indices]
    assert response.json()["total"] == 2


@pytest.mark.parametrize("bound, expected", [("created_from", [4, 3, 2, 1]), ("created_to", [2, 1, 0])])
def test_single_creation_bound_uses_moscow_when_timezone_omitted(api_client, dated_library, bound, expected):
    headers, records, _, _ = dated_library
    response = api_client.get("/api/recipes/page", headers=headers, params={bound: "2026-12-19"})
    assert response.status_code == 200
    assert [item["id"] for item in response.json()["items"]] == [records[index].id for index in expected]


@pytest.mark.parametrize("day, start, end", [
    ("2026-03-08", datetime(2026, 3, 8, 5, tzinfo=timezone.utc), datetime(2026, 3, 9, 4, tzinfo=timezone.utc)),
    ("2026-11-01", datetime(2026, 11, 1, 4, tzinfo=timezone.utc), datetime(2026, 11, 2, 5, tzinfo=timezone.utc)),
])
def test_date_window_follows_23_and_25_hour_days(api_client, dated_library, db_session, day, start, end):
    headers, records, _, _ = dated_library
    for recipe, created_at in zip(records, [start - timedelta(microseconds=1), start,
                                           end - timedelta(microseconds=1), end, end + timedelta(days=1)]):
        recipe.created_at = created_at
    db_session.commit()
    response = api_client.get("/api/recipes/page", headers=headers, params={
        "created_from": day, "created_to": day, "timezone": "America/New_York",
    })
    assert response.status_code == 200
    assert [item["id"] for item in response.json()["items"]] == [records[2].id, records[1].id]


def test_mode_dates_and_existing_filters_apply_before_count_and_pagination(api_client, dated_library, db_session):
    headers, records, _, _ = dated_library
    records[2].mode = "from_products"
    db_session.commit()
    query = dict(mode="from_products", created_from="2026-12-19", created_to="2026-12-19",
                 timezone="Europe/Moscow", q="Рис", difficulty_min=2, difficulty_max=2,
                 kcal_min=0, kcal_max=300, time_max=20, page_size=1)
    first = api_client.get("/api/recipes/page", headers=headers, params=query)
    second = api_client.get("/api/recipes/page", headers=headers, params={**query, "page": 2})
    assert first.status_code == second.status_code == 200
    assert first.json()["total"] == second.json()["total"] == first.json()["pages"] == 2
    assert [first.json()["items"][0]["id"], second.json()["items"][0]["id"]] == [records[2].id, records[1].id]
    saved = api_client.get("/api/recipes/page", headers=headers, params={**query, "kind": "saved"})
    assert saved.status_code == 200 and saved.json()["total"] == 1
    assert saved.json()["items"][0]["id"] == records[1].id


def test_mode_and_date_filters_do_not_cross_accounts(api_client, dated_library):
    headers, records, other_headers, other_recipe = dated_library
    query = dict(mode="from_products", created_from="2026-12-19", created_to="2026-12-19")
    own = api_client.get("/api/recipes/page", headers=headers, params=query)
    other = api_client.get("/api/recipes/page", headers=other_headers, params=query)
    assert own.status_code == other.status_code == 200
    assert [item["id"] for item in own.json()["items"]] == [records[1].id]
    assert [item["id"] for item in other.json()["items"]] == [other_recipe.id]
    assert api_client.get("/api/recipes/page", params=query).status_code == 401
    preferences = api_client.get("/api/recipes/page", headers=headers, params={**query, "mode": "preferences"})
    assert preferences.status_code == 200
    assert [item["id"] for item in preferences.json()["items"]] == [records[2].id]
