"""Старый рецепт повторно проверяется до выдачи состава в библиотеке."""
import json
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import event, select

from app import main
from app.models import Recipe, RecipeNutritionSettings, RecipeRating
from app.safety import CheckResult
from test_api import auth, register


def make_recipe(db, user_id, *, product="молоко", title="Синтетическое блюдо с молоком", **values):
    recipe = Recipe(
        user_id=user_id, mode="from_products", title=title, is_saved=True,
        ingredients=[{"name": product, "quantity": "100 г"}],
        steps=[{"instruction": "Синтетический скрываемый шаг", "duration_minutes": 1}],
        input_products=[product], description="Синтетическое скрываемое пожелание",
        request_context="Синтетический скрываемый контекст", **values,
    )
    recipe.nutrition_settings = RecipeNutritionSettings(
        servings=1, kcal_per_serving=100, protein_per_serving=3, fat_per_serving=2, carbs_per_serving=4,
    )
    db.add(recipe)
    db.commit()
    return recipe


@pytest.fixture
def library(api_client, db_session, monkeypatch):
    owner = register(api_client, "availability-owner@example.test")
    headers = auth(owner["access_token"])
    assert api_client.put("/api/profile", headers=headers, json={"exclusions": ["молоко"]}).status_code == 200
    old = datetime(2026, 12, 20, tzinfo=timezone.utc)
    blocked = make_recipe(db_session, owner["user_id"], created_at=old)
    ready = make_recipe(db_session, owner["user_id"], product="рис", title="Синтетический рис", created_at=old + timedelta(hours=1))
    db_session.add(RecipeRating(user_id=owner["user_id"], recipe_id=blocked.id,
                               liked=True, review="Синтетический скрываемый отзыв", taste_score=5))
    db_session.commit()
    # Чтение и управление библиотекой не должно становиться новой генерацией.
    monkeypatch.setattr(main, "generator", object())
    monkeypatch.setattr(main, "reviewer", None)
    return api_client, db_session, headers, owner, blocked, ready


def assert_redacted(item, recipe_id, state="blocked"):
    assert item["id"] == recipe_id and item["availability"] == state
    assert item["ingredients"] == item["steps"] == item["missing_products"] == []
    assert item["input_products"] == item["request_preferences"] == item["request_exclusions"] == []
    for key in ("description", "request_context", "review", "preparation_time_minutes", "parent_recipe_id",
                "kcal_per_serving", "protein_per_serving", "fat_per_serving", "carbs_per_serving",
                "personal_difficulty", "estimated_difficulty", "taste_score", "clarity_score", "presentation_receipt"):
        assert item[key] is None
    raw = json.dumps(item, ensure_ascii=False)
    for value in ("блюдо с молоком", "скрываем", "100 г"):
        assert value not in raw


@pytest.mark.parametrize("path,params", [
    ("/api/recipes/page", {"kind": "saved"}), ("/api/recipes/page", {"kind": "history"}),
    ("/api/recipes", {}), ("/api/recipes/history", {}),
])
def test_every_library_list_hides_blocked_content_without_dropping_rows(library, path, params):
    client, db, headers, _, blocked, ready = library
    response = client.get(path, headers=headers, params=params)
    assert response.status_code == 200 and response.headers["Cache-Control"] == "no-store"
    payload = response.json()
    items = payload["items"] if isinstance(payload, dict) else payload
    assert {item["id"] for item in items} == {blocked.id, ready.id}
    by_id = {item["id"]: item for item in items}
    assert_redacted(by_id[blocked.id], blocked.id)
    assert by_id[ready.id]["availability"] == "available"
    assert by_id[ready.id]["ingredients"] == ready.ingredients
    assert client.get(f"/api/recipes/{blocked.id}", headers=headers).status_code == 422
    db.expire_all()
    assert db.get(Recipe, blocked.id).ingredients == [{"name": "молоко", "quantity": "100 г"}]


def test_search_counts_and_pagination_keep_original_sql_semantics(library):
    client, _, headers, _, blocked, ready = library
    first = client.get("/api/recipes/page", headers=headers,
                       params={"page_size": 1, "sort": "oldest"}).json()
    assert (first["total"], first["pages"]) == (2, 2)
    assert_redacted(first["items"][0], blocked.id)
    second = client.get("/api/recipes/page", headers=headers,
                        params={"page_size": 1, "sort": "oldest", "page": 2}).json()
    assert second["items"][0]["id"] == ready.id
    found = client.get("/api/recipes/page", headers=headers,
                       params={"q": "молоко", "kcal_min": 100, "taste": "high"}).json()
    assert found["total"] == 1
    assert_redacted(found["items"][0], blocked.id)


def test_changed_profile_is_applied_immediately_without_rewriting_recipe(library):
    client, db, headers, _, blocked, _ = library
    before = (blocked.title, blocked.ingredients, blocked.steps, blocked.description)
    assert client.put("/api/profile", headers=headers, json={"exclusions": []}).status_code == 200
    response = client.get("/api/recipes/page", headers=headers).json()
    reopened = next(item for item in response["items"] if item["id"] == blocked.id)
    assert reopened["availability"] == "available" and reopened["title"] == blocked.title
    assert reopened["ingredients"] == blocked.ingredients and reopened["review"] == "Синтетический скрываемый отзыв"
    assert client.get(f"/api/recipes/{blocked.id}", headers=headers).status_code == 200
    db.expire_all()
    stored = db.get(Recipe, blocked.id)
    assert (stored.title, stored.ingredients, stored.steps, stored.description) == before


@pytest.mark.parametrize("field", ["allergies", "exclusions"])
def test_exclusions_apply_even_when_all_personalization_sources_are_off(library, field):
    client, _, headers, _, blocked, _ = library
    patch = {"exclusions": [], "allergies": [], "use_preferences": False,
             "learn_from_feedback": False, "save_history": False, field: ["молоко"]}
    assert client.put("/api/profile", headers=headers, json=patch).status_code == 200
    data = client.get("/api/recipes/page", headers=headers).json()
    assert_redacted(next(item for item in data["items"] if item["id"] == blocked.id), blocked.id)


def test_original_request_exclusions_remain_in_force_after_profile_changes(library):
    client, db, headers, _, blocked, _ = library
    blocked.request_exclusions = ["молоко"]
    db.commit()
    assert client.put("/api/profile", headers=headers, json={"exclusions": []}).status_code == 200
    data = client.get("/api/recipes/page", headers=headers).json()
    assert_redacted(next(item for item in data["items"] if item["id"] == blocked.id), blocked.id)


def test_unknown_ingredient_does_not_pass_an_active_exclusion(library):
    client, db, headers, owner, _, _ = library
    unknown = make_recipe(db, owner["user_id"], product="синтетический неизвестный продукт")
    data = client.get("/api/recipes/page", headers=headers).json()
    assert_redacted(next(item for item in data["items"] if item["id"] == unknown.id), unknown.id)


@pytest.mark.parametrize("broken_result", ["exception", "not_boolean"])
def test_checker_failure_is_closed_without_disclosing_error_or_content(library, monkeypatch, broken_result):
    client, _, headers, _, blocked, _ = library
    def broken(*_):
        if broken_result == "exception":
            raise RuntimeError("synthetic-sensitive-checker-detail")
        return CheckResult(allowed=1)
    monkeypatch.setattr(main, "check_ingredients", broken)
    response = client.get("/api/recipes/page", headers=headers)
    assert response.status_code == 200 and "synthetic-sensitive" not in response.text
    for item in response.json()["items"]:
        assert_redacted(item, item["id"], "check_unavailable")
    # Недоступная проверка не блокирует адресное удаление собственной записи.
    assert client.delete(f"/api/recipes/{blocked.id}", headers=headers).status_code == 204


def test_reading_does_not_write_or_call_external_services(library, monkeypatch):
    client, db, headers, _, _, _ = library
    def deny_write(_connection, _cursor, statement, _parameters, _context, _many):
        assert statement.split(None, 1)[0].upper() not in {"INSERT", "UPDATE", "DELETE"}
    import socket
    monkeypatch.setattr(socket, "create_connection", lambda *_a, **_kw: pytest.fail("Запрещён внешний вызов"))
    with db.no_autoflush:
        event.listen(db.bind, "before_cursor_execute", deny_write)
        try:
            assert client.get("/api/recipes/page", headers=headers).status_code == 200
            assert client.get("/api/recipes/history", headers=headers).status_code == 200
        finally:
            event.remove(db.bind, "before_cursor_execute", deny_write)


def test_owner_can_delete_blocked_record_without_opening_it_and_foreign_owner_cannot(library):
    client, db, headers, _, blocked, ready = library
    other = auth(register(client, "availability-other@example.test")["access_token"])
    assert client.get("/api/recipes/page", headers=other).json()["items"] == []
    assert client.delete(f"/api/recipes/{blocked.id}", headers=other).status_code == 404
    blocked.share_token = "synthetic-availability-share"
    db.commit()
    assert client.delete(f"/api/recipes/{blocked.id}", headers=headers).status_code == 204
    assert db.get(Recipe, blocked.id) is None
    assert db.scalar(select(RecipeRating).where(RecipeRating.recipe_id == blocked.id)) is None
    assert db.scalar(select(RecipeNutritionSettings).where(RecipeNutritionSettings.recipe_id == blocked.id)) is None
    assert client.get("/api/shared/recipes/synthetic-availability-share").status_code == 404
    assert [item["id"] for item in client.get("/api/recipes/page", headers=headers).json()["items"]] == [ready.id]


@pytest.mark.parametrize("operation", ["rating", "unsave"])
def test_late_metadata_action_does_not_bypass_hidden_content(library, operation):
    client, db, headers, _, blocked, _ = library
    if operation == "rating":
        response = client.put(f"/api/recipes/{blocked.id}/rating", headers=headers, json={"taste_score": 4})
    else:
        response = client.delete(f"/api/recipes/{blocked.id}/save", headers=headers)
    assert response.status_code == 200
    assert_redacted(response.json(), blocked.id)
    db.expire_all()
    stored = db.get(Recipe, blocked.id)
    assert stored.ingredients == [{"name": "молоко", "quantity": "100 г"}]
    if operation == "rating":
        assert stored.rating.taste_score == 4
    else:
        assert stored.is_saved is False
