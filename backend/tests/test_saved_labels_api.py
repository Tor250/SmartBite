"""Синтетический пользователь копирует собственную этикетку между рецептами через настоящий API."""

from datetime import datetime, timedelta, timezone
import socket
import urllib.request

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from app import main, nutrition, nutrition_api, saved_labels_api
from app.models import LoginSession, Profile, Recipe, RecipeNutritionItem, RecipeNutritionSettings, User, utc_now
from app.saved_labels_api import create_router
from test_api import auth, register

LABEL = dict(name="Синтетический греческий йогурт", kcal=250.0, protein=10.0, fat=20.0, carbs=5.0)
NOW = datetime(2026, 12, 22, 12, tzinfo=timezone.utc)
ITEM_KEYS = {"key", "name", "kcal", "protein", "fat", "carbs", "recipe_created_at"}


@pytest.fixture(autouse=True)
def no_external_catalog(monkeypatch):
    def forbidden(*_args, **_kwargs):
        pytest.fail("Свои этикетки и ручной расчёт не используют внешнюю сеть")
    monkeypatch.setattr(nutrition_api.labels, "get", forbidden)
    monkeypatch.setattr(nutrition_api.labels, "cached", forbidden)
    monkeypatch.setattr(nutrition_api.labels, "opener", forbidden)
    monkeypatch.setattr(nutrition, "urlopen", forbidden)
    monkeypatch.setattr(urllib.request, "urlopen", forbidden)
    monkeypatch.setattr(socket, "create_connection", forbidden)


def recipe(db, user_id, *, when=NOW):
    row = Recipe(user_id=user_id, mode="from_products", title="PRIVATE_SOURCE_TITLE", created_at=when,
                 ingredients=[{"name": "греческий йогурт", "quantity": "100 г"}],
                 steps=[{"instruction": "Подайте йогурт", "duration_minutes": 1}], preparation_time_minutes=1)
    db.add(row)
    db.flush()
    return row


def request_body(label=LABEL, *, grams=100.0, servings=1):
    return dict(items=[dict(name="греческий йогурт", quantity="100 г", food_id="manual",
                           grams=grams, label=dict(label))], servings=servings)


@pytest.fixture
def context(api_client, db_session):
    owner = register(api_client, "saved-labels-owner@example.test")
    other = register(api_client, "saved-labels-other@example.test")
    source = recipe(db_session, owner["user_id"])
    target = recipe(db_session, owner["user_id"], when=NOW + timedelta(minutes=1))
    foreign = recipe(db_session, other["user_id"], when=NOW + timedelta(days=1))
    ids = source.id, target.id, foreign.id
    db_session.commit()
    owner_headers, other_headers = auth(owner["access_token"]), auth(other["access_token"])
    saved = api_client.put(f"/api/recipes/{source.id}/nutrition", headers=owner_headers, json=request_body())
    assert saved.status_code == 200 and saved.json()["result"]["complete"] is True
    foreign_saved = api_client.put(f"/api/recipes/{foreign.id}/nutrition", headers=other_headers,
                                  json=request_body({**LABEL, "name": "PRIVATE_OTHER_LABEL"}))
    assert foreign_saved.status_code == 200
    return owner, other, owner_headers, other_headers, ids, saved.json()


def test_list_is_private_projection_with_explicit_100g_basis(api_client, context):
    owner, _, headers, other, ids, _ = context
    before = api_client.get("/api/nutrition/catalog", headers={"X-Nutrition-Catalog": "russian"}).json()
    response = api_client.get("/api/nutrition/saved-labels", headers=headers)
    assert response.status_code == 200 and response.headers["Cache-Control"] == "no-store"
    assert "authorization" in {part.strip().lower() for part in response.headers["Vary"].split(",")}
    body = response.json()
    assert set(body) == {"items", "recipe_limit", "item_limit", "limited", "has_sources", "nutrient_basis"}
    assert body["nutrient_basis"] == "100g" and body["recipe_limit"] == 200 and body["item_limit"] == 20
    assert body["limited"] is False and body["has_sources"] is True and len(body["items"]) == 1
    item = body["items"][0]
    assert set(item) == ITEM_KEYS and item["key"] == f"{ids[0]}:0"
    assert {key: item[key] for key in LABEL} == LABEL
    assert all(value not in response.text for value in ["PRIVATE_OTHER_LABEL", "PRIVATE_SOURCE_TITLE", owner["email"],
                                                       owner["access_token"], "grams", "servings", "source_url"])
    foreign = api_client.get("/api/nutrition/saved-labels", headers=other).json()
    assert foreign["items"][0]["name"] == "PRIVATE_OTHER_LABEL"
    after = api_client.get("/api/nutrition/catalog", headers={"X-Nutrition-Catalog": "russian"}).json()
    assert after == before and not any(row["name"] == LABEL["name"] for row in after)


def test_explicit_copy_keeps_target_mass_portions_source_and_survives_source_deletion(api_client, context):
    _, _, headers, other, ids, original = context
    selected = api_client.get("/api/nutrition/saved-labels", headers=headers).json()["items"][0]
    manual = {key: selected[key] for key in LABEL}
    body = request_body(manual, grams=150.0, servings=3)
    response = api_client.put(f"/api/recipes/{ids[1]}/nutrition", headers=headers, json=body)
    assert response.status_code == 200
    saved = response.json()
    assert saved["items"][0]["grams"] == 150 and saved["servings"] == 3
    assert saved["result"]["total"]["kcal"] == 375 and saved["result"]["per_serving"]["kcal"] == 125
    assert saved["items"][0]["name"] == "греческий йогурт" and saved["items"][0]["quantity"] == "100 г"
    assert saved["items"][0]["label"] == manual
    assert api_client.get(f"/api/recipes/{ids[0]}/nutrition", headers=headers).json() == original
    assert api_client.put(f"/api/recipes/{ids[1]}/nutrition", headers=other, json=body).status_code == 404
    assert api_client.delete(f"/api/recipes/{ids[0]}", headers=headers).status_code == 204
    assert api_client.get(f"/api/recipes/{ids[1]}/nutrition", headers=headers).json() == saved
    remaining = api_client.get("/api/nutrition/saved-labels", headers=headers).json()["items"]
    assert len(remaining) == 1 and remaining[0]["key"] == f"{ids[1]}:0" and remaining[0]["kcal"] == 250


def test_explicit_read_is_independent_of_learning_preferences_and_history(api_client, db_session, context):
    owner, _, headers, _, _, _ = context
    profile = db_session.scalar(select(Profile).where(Profile.user_id == owner["user_id"]))
    profile.learn_from_feedback = profile.use_preferences = profile.save_history = False
    db_session.commit()
    response = api_client.get("/api/nutrition/saved-labels", headers=headers)
    assert response.status_code == 200 and len(response.json()["items"]) == 1


def test_search_is_literal_and_not_a_foreign_owner_lookup(api_client, context):
    headers = context[2]
    matching = api_client.get("/api/nutrition/saved-labels", headers=headers, params={"q": "  ГРЕЧЕСКИЙ  "})
    assert matching.status_code == 200 and matching.json()["items"][0]["name"] == LABEL["name"]
    for query in ["%", "_", "PRIVATE_OTHER_LABEL"]:
        response = api_client.get("/api/nutrition/saved-labels", headers=headers, params={"q": query})
        assert response.status_code == 200 and response.json()["items"] == []
        assert response.json()["has_sources"] is True


def test_invalid_search_is_closed_without_echo(api_client):
    account = register(api_client, "saved-labels-query@example.test")
    response = api_client.get("/api/nutrition/saved-labels", headers=auth(account["access_token"]),
                              params={"q": "PRIVATE_QUERY" * 20})
    assert response.status_code == 422 and response.headers["Cache-Control"] == "no-store"
    assert response.json()["detail"]["code"] == "SAVED_LABELS_INVALID" and "PRIVATE_QUERY" not in response.text


def test_query_only_get_never_commits(api_client, db_session, monkeypatch, context):
    headers = context[2]
    db_session.connection().exec_driver_sql("PRAGMA query_only=ON")
    monkeypatch.setattr(db_session, "commit", lambda: pytest.fail("GET не коммитится"))
    try:
        response = api_client.get("/api/nutrition/saved-labels", headers=headers)
        assert response.status_code == 200 and response.json()["items"][0]["name"] == LABEL["name"]
    finally:
        db_session.connection().exec_driver_sql("PRAGMA query_only=OFF")


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer PRIVATE_INVALID_TOKEN"}])
def test_guest_and_invalid_token_are_not_a_successful_empty_list(api_client, monkeypatch, headers):
    monkeypatch.setattr(saved_labels_api, "saved_label_list", lambda *_a, **_kw: pytest.fail("Чтение без аккаунта"))
    response = api_client.get("/api/nutrition/saved-labels", headers=headers)
    assert response.status_code == 401 and response.headers["Cache-Control"] == "no-store"
    assert response.json()["detail"]["code"] == "SAVED_LABELS_AUTH_REQUIRED"
    assert "PRIVATE_INVALID_TOKEN" not in response.text


def test_unverified_and_expired_sessions_are_rejected_without_cleanup(api_client, db_session, monkeypatch):
    account = register(api_client, "saved-labels-expired@example.test")
    user = db_session.get(User, account["user_id"])
    verified = user.email_verified_at
    user.email_verified_at = None
    db_session.commit()
    assert api_client.get("/api/nutrition/saved-labels", headers=auth(account["access_token"])).status_code == 403
    user.email_verified_at = verified
    sessions = db_session.scalars(select(LoginSession).where(LoginSession.user_id == user.id)).all()
    assert sessions
    for session in sessions:
        session.expires_at = utc_now() - timedelta(seconds=1)
    db_session.commit()
    identities = [session.id for session in sessions]
    db_session.connection().exec_driver_sql("PRAGMA query_only=ON")
    monkeypatch.setattr(db_session, "commit", lambda: pytest.fail("Истёкшая сессия не удаляется при чтении"))
    try:
        response = api_client.get("/api/nutrition/saved-labels", headers=auth(account["access_token"]))
        assert response.status_code == 401 and response.json()["detail"]["code"] == "SAVED_LABELS_AUTH_REQUIRED"
        assert all(db_session.get(LoginSession, identity) is not None for identity in identities)
    finally:
        db_session.connection().exec_driver_sql("PRAGMA query_only=OFF")


@pytest.mark.parametrize("error_type", [SQLAlchemyError, ValueError])
def test_storage_failure_is_closed_and_not_zero(api_client, monkeypatch, error_type):
    account = register(api_client, "saved-labels-storage@example.test")
    def failed(*_a, **_kw):
        raise error_type("PRIVATE_STORAGE_VALUE")
    monkeypatch.setattr(saved_labels_api, "saved_label_list", failed)
    response = api_client.get("/api/nutrition/saved-labels", headers=auth(account["access_token"]))
    assert response.status_code == 503 and response.headers["Cache-Control"] == "no-store"
    assert response.json()["detail"]["code"] == "SAVED_LABELS_UNAVAILABLE" and "PRIVATE_STORAGE_VALUE" not in response.text


def test_auth_storage_failure_is_closed(api_client, monkeypatch):
    def failed(*_a, **_kw):
        raise SQLAlchemyError("PRIVATE_AUTH_DATABASE")
    monkeypatch.setattr(main, "resolve_session", failed)
    response = api_client.get("/api/nutrition/saved-labels", headers=auth("synthetic-token"))
    assert response.status_code == 503 and response.json()["detail"]["code"] == "SAVED_LABELS_UNAVAILABLE"
    assert "PRIVATE_AUTH_DATABASE" not in response.text


def test_legacy_off_snapshot_is_not_offered_as_a_manual_label(api_client, db_session, context):
    row = db_session.scalar(select(RecipeNutritionItem).where(RecipeNutritionItem.recipe_id == context[4][0]))
    row.food_id = "off:12345678"
    row.product_name = "PRIVATE_OFF_SNAPSHOT"
    db_session.commit()
    response = api_client.get("/api/nutrition/saved-labels", headers=context[2])
    assert response.status_code == 200 and response.json()["items"] == []
    assert "PRIVATE_OFF_SNAPSHOT" not in response.text


def test_account_deletion_removes_sources_and_preserves_other_owner(api_client, db_session, context):
    owner, other, headers, other_headers, ids, _ = context
    assert api_client.delete("/api/account", headers=headers).status_code == 204
    assert api_client.get("/api/nutrition/saved-labels", headers=headers).status_code == 401
    db_session.expire_all()
    for table in (RecipeNutritionItem, RecipeNutritionSettings):
        own_rows = db_session.scalar(select(func.count()).select_from(table).where(table.recipe_id.in_(ids[:2])))
        assert own_rows == 0
    remaining = api_client.get("/api/nutrition/saved-labels", headers=other_headers)
    assert remaining.status_code == 200 and remaining.json()["items"][0]["name"] == "PRIVATE_OTHER_LABEL"
    assert other["user_id"] != owner["user_id"]


def test_openapi_and_factory_require_auth_and_no_owner_query(api_client):
    with pytest.raises(ValueError):
        create_router(None)
    path = api_client.get("/openapi.json").json()["paths"]["/api/nutrition/saved-labels"]["get"]
    assert path["security"] and {"401", "403", "503"} <= set(path["responses"])
    assert [item["name"] for item in path["parameters"]] == ["q"]
