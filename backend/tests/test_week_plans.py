"""Синтетический путь личного меню через HTTP и настоящую тестовую БД."""

from datetime import date

import pytest
from sqlalchemy import event, func, select
from sqlalchemy.exc import SQLAlchemyError

from app import main, week_plans, week_plans_api
from app.models import Recipe, User, WeekPlan, WeekPlanEntry
from app.week_plans import InvalidPlan, week_date
from test_api import auth, register

WEEK = "2027-01-04"
PATH = "/api/week-plans/" + WEEK


def entry(identity, **changes):
    return {"slot": 0, "id": identity, "batches": 1, "done": False, **changes}


def payload(identity, version=0, **changes):
    return {"expected_version": version, "entries": [entry(identity, **changes)]}


def make_recipe(db, owner, **changes):
    recipe = Recipe(user_id=owner, mode="from_products", title="PRIVATE_MENU_TITLE", is_saved=True,
        ingredients=[{"name": "молоко", "quantity": "100 мл"}],
        steps=[{"instruction": "PRIVATE_MENU_STEP"}], **changes)
    db.add(recipe)
    db.commit()
    return recipe.id


@pytest.fixture
def context(api_client, db_session, monkeypatch):
    owner = register(api_client, "week-owner@example.test")
    other = register(api_client, "week-other@example.test")
    identity = make_recipe(db_session, owner["user_id"])
    foreign = make_recipe(db_session, other["user_id"])
    monkeypatch.setattr(main, "generator", object())
    return owner, other, auth(owner["access_token"]), auth(other["access_token"]), identity, foreign


def test_account_plan_round_trip_and_foreign_isolation(api_client, context):
    owner, _, headers, other, identity, foreign = context
    empty = api_client.get(PATH, headers=headers)
    assert empty.json() == {"week": WEEK, "version": 0, "entries": []}
    response = api_client.put(PATH, headers=headers, json=payload(identity))
    assert response.status_code == 200 and response.json() == {"week": WEEK, "version": 1, "entries": [entry(identity)]}
    assert response.headers["Cache-Control"] == "no-store" and "authorization" in response.headers["Vary"].lower()
    assert api_client.get(PATH, headers=headers).json() == response.json()
    assert api_client.get(PATH, headers=other).json() == empty.json()
    assert api_client.get("/api/week-plans", headers=other).json() == {"items": [], "next_before": None}
    assert api_client.put(PATH, headers=other, json=payload(identity)).status_code == 422
    assert api_client.put(PATH, headers=headers, json=payload(foreign, version=1)).status_code == 422
    assert api_client.get(PATH, headers=headers).json() == response.json()
    for secret in ["PRIVATE_MENU", "ingredients", "steps", owner["email"], owner["access_token"]]:
        assert secret not in response.text


def test_stale_write_and_clear_cannot_recreate_old_week(api_client, context):
    headers, identity = context[2], context[4]
    first = api_client.put(PATH, headers=headers, json=payload(identity))
    assert first.status_code == 200
    conflict = api_client.put(PATH, headers=headers, json=payload(identity, batches=5))
    assert conflict.status_code == 409 and conflict.json()["detail"]["code"] == "WEEK_CONFLICT"
    assert api_client.get(PATH, headers=headers).json() == first.json()
    cleared = api_client.put(PATH, headers=headers, json={"expected_version": 1, "entries": []})
    assert cleared.status_code == 200 and cleared.json()["version"] == 2
    assert api_client.get("/api/week-plans", headers=headers).json()["items"] == []
    assert api_client.put(PATH, headers=headers, json=payload(identity)).status_code == 409
    assert api_client.put(PATH, headers=headers, json=payload(identity, version=2)).json()["version"] == 3


def test_cursor_pagination_is_owner_scoped_ordered_and_does_not_repeat(api_client, context):
    headers, identity = context[2], context[4]
    dates = ["2027-01-04", "2027-01-11", "2027-01-18", "2027-01-25"]
    for value in dates:
        assert api_client.put("/api/week-plans/" + value, headers=headers, json=payload(identity)).status_code == 200
    first = api_client.get("/api/week-plans?limit=2", headers=headers).json()
    assert [row["week"] for row in first["items"]] == dates[::-1][:2] and first["next_before"] == dates[2]
    second = api_client.get("/api/week-plans?limit=2&before=" + first["next_before"], headers=headers).json()
    assert [row["week"] for row in second["items"]] == dates[::-1][2:] and second["next_before"] is None
    assert all(row["dishes"] == 1 and row["version"] == 1 for row in first["items"] + second["items"])


def test_recipe_deletion_keeps_slot_without_old_content_and_account_deletion_cascades(api_client, db_session, context):
    headers, identity = context[2], context[4]
    assert api_client.put(PATH, headers=headers, json=payload(identity, done=True)).status_code == 200
    assert api_client.delete(f"/api/recipes/{identity}", headers=headers).status_code == 204
    snapshot = api_client.get(PATH, headers=headers).json()
    assert snapshot["entries"] == [entry(None, done=True)]
    assert api_client.put(PATH, headers=headers, json={"expected_version": 1, "entries": snapshot["entries"]}).status_code == 200
    assert api_client.put(PATH, headers=headers, json=payload(identity, version=2)).status_code == 422
    assert api_client.delete("/api/account", headers=headers).status_code == 204
    assert db_session.scalar(select(func.count()).select_from(WeekPlan)) == 0
    assert db_session.scalar(select(func.count()).select_from(WeekPlanEntry)) == 0


def test_profile_change_is_checked_by_recipe_api_not_cached_in_menu(api_client, context):
    headers, identity = context[2], context[4]
    assert api_client.put(PATH, headers=headers, json=payload(identity)).status_code == 200
    assert api_client.put("/api/profile", headers=headers, json={"exclusions": ["молоко"]}).status_code == 200
    response = api_client.get(PATH, headers=headers)
    assert response.status_code == 200 and response.json()["entries"][0]["id"] == identity
    assert "PRIVATE_MENU" not in response.text
    assert api_client.get(f"/api/recipes/{identity}", headers=headers).status_code == 422


@pytest.mark.parametrize("value", ["2027-01-05", "2027-02-29", "20270104", "2027-1-4", "secret@example.test", ""])
def test_invalid_calendar_is_not_echoed(value):
    with pytest.raises(InvalidPlan):
        week_date(value)


@pytest.mark.parametrize("body", [
    {"expected_version": True, "entries": []}, {"expected_version": -1, "entries": []},
    {"expected_version": 0, "entries": [entry(1), entry(1)]},
    {"expected_version": 0, "entries": [entry(1, batches=0)]},
    {"expected_version": 0, "entries": [entry(1, done=1)]},
    {"expected_version": 0, "entries": [entry(1, slot=21)]},
    {"expected_version": 0, "entries": [entry(1, id="PRIVATE_INPUT")]},
    {"expected_version": 0, "entries": [], "owner": "PRIVATE_INPUT"},
])
def test_invalid_body_is_closed(api_client, context, body):
    response = api_client.put(PATH, headers=context[2], json=body)
    assert response.status_code == 422 and response.headers["Cache-Control"] == "no-store"
    assert "PRIVATE_INPUT" not in response.text and "input" not in response.text


def test_auth_required_and_closed_database_error(api_client, context, monkeypatch):
    assert api_client.get(PATH).status_code == 401
    assert api_client.put(PATH, json={"expected_version": 0, "entries": []}).status_code == 401
    def broken(*args, **kwargs):
        raise SQLAlchemyError("PRIVATE_DATABASE_DETAIL")
    monkeypatch.setattr(week_plans_api, "read_plan", broken)
    response = api_client.get(PATH, headers=context[2])
    assert response.status_code == 503 and "PRIVATE_DATABASE" not in response.text
    assert response.headers["Cache-Control"] == "no-store"


def test_unverified_account_and_swagger_contract(api_client, db_session, context):
    owner = db_session.get(User, context[0]["user_id"])
    owner.email_verified_at = None
    db_session.commit()
    response = api_client.get(PATH, headers=context[2])
    assert response.status_code == 403 and response.headers["Cache-Control"] == "no-store"
    schema = api_client.get("/openapi.json").json()
    operation = schema["paths"]["/api/week-plans/{week}"]["put"]
    assert operation["security"] and "409" in operation["responses"]
    assert "expected_version" in schema["components"]["schemas"]["PlanWrite"]["required"]


def test_cap_and_unsaved_recipe_do_not_destroy_existing_plan(api_client, db_session, context, monkeypatch):
    headers, identity = context[2], context[4]
    assert api_client.put(PATH, headers=headers, json=payload(identity)).status_code == 200
    monkeypatch.setattr(week_plans, "MAX_PLANS", 1)
    assert api_client.put("/api/week-plans/2027-01-11", headers=headers, json=payload(identity)).status_code == 422
    assert api_client.put(PATH, headers=headers, json=payload(identity, version=1, batches=2)).status_code == 200
    db_session.get(Recipe, identity).is_saved = False
    db_session.commit()
    assert api_client.put(PATH, headers=headers, json=payload(identity, version=2)).status_code == 422
    assert api_client.get(PATH, headers=headers).json()["entries"][0]["batches"] == 2


def test_domain_rejects_bad_entries_before_writing(db_session):
    with pytest.raises(InvalidPlan):
        week_plans.replace_plan(db_session, 1, date(2027, 1, 4), 0, (week_plans.Entry(0, 1, 0, False),))


def test_unsaved_positions_can_remain_unchanged_while_other_positions_change(api_client, db_session, context):
    owner, _, headers, _, first, foreign = context
    second = make_recipe(db_session, owner["user_id"])
    third = make_recipe(db_session, owner["user_id"])
    rows = [entry(first), entry(second, slot=1), entry(third, slot=2)]
    assert api_client.put(PATH, headers=headers, json={"expected_version": 0, "entries": rows}).status_code == 200
    for identity in [first, second]:
        db_session.get(Recipe, identity).is_saved = False
    db_session.commit()
    changed = [rows[0], rows[1], {**rows[2], "done": True}]
    response = api_client.put(PATH, headers=headers, json={"expected_version": 1, "entries": changed})
    assert response.status_code == 200 and response.json()["entries"] == changed
    remaining = changed[1:]
    response = api_client.put(PATH, headers=headers, json={"expected_version": 2, "entries": remaining})
    assert response.status_code == 200 and response.json()["entries"] == remaining
    for replacement in [entry(second, slot=1, batches=2), entry(second, slot=1, done=True),
        entry(second, slot=4), entry(first), entry(foreign, slot=1)]:
        bad = [replacement, remaining[1]]
        rejected = api_client.put(PATH, headers=headers, json={"expected_version": 3, "entries": bad})
        assert rejected.status_code == 422
        assert api_client.get(PATH, headers=headers).json() == response.json()
    assert api_client.put(PATH, headers=headers, json={"expected_version": 3, "entries": [remaining[1]]}).status_code == 200


def test_unsaved_reference_cannot_be_added_to_a_different_week(api_client, db_session, context):
    headers, identity = context[2], context[4]
    assert api_client.put(PATH, headers=headers, json=payload(identity)).status_code == 200
    db_session.get(Recipe, identity).is_saved = False
    db_session.commit()
    other = "/api/week-plans/2027-01-11"
    assert api_client.put(other, headers=headers, json=payload(identity)).status_code == 422
    assert api_client.get(other, headers=headers).json()["version"] == 0
    assert api_client.get(PATH, headers=headers).json()["entries"] == [entry(identity)]


def test_version_and_positions_are_read_in_one_database_snapshot(api_client, db_session, context):
    assert api_client.put(PATH, headers=context[2], json=payload(context[4])).status_code == 200
    statements = []
    def observe(_connection, _cursor, statement, _parameters, _context, _many):
        statements.append(statement)
    engine = db_session.get_bind()
    event.listen(engine, "before_cursor_execute", observe)
    try:
        result = week_plans.read_plan(db_session, context[0]["user_id"], week_date(WEEK))
    finally:
        event.remove(engine, "before_cursor_execute", observe)
    assert result.version == 1 and len(result.entries) == 1
    assert len(statements) == 1 and "JOIN" in statements[0]


def test_synthetic_user_generates_saves_plans_and_reopens_from_another_session(api_client, monkeypatch):
    monkeypatch.setattr(main, "generator", main.DemoRecipeGenerator())
    monkeypatch.setattr(main, "reviewer", None)
    password = "synthetic-week-login-123"
    account = register(api_client, "week-full-journey@example.test", password=password)
    headers = auth(account["access_token"])
    generated = api_client.post("/api/recipes/generate", headers=headers,
        json={"mode": "from_products", "products": ["картофель", "яйцо"]})
    assert generated.status_code == 200
    identity = generated.json()["id"]
    assert api_client.put(f"/api/recipes/{identity}/save", headers=headers).status_code == 200
    assert api_client.put(PATH, headers=headers, json=payload(identity, batches=2)).status_code == 200
    second = api_client.post("/api/auth/login", json={"email": account["email"], "password": password})
    assert second.status_code == 200
    second_headers = auth(second.json()["access_token"])
    snapshot = api_client.get(PATH, headers=second_headers).json()
    assert snapshot["entries"] == [entry(identity, batches=2)]
    reopened = api_client.get(f"/api/recipes/{identity}", headers=second_headers)
    assert reopened.status_code == 200 and reopened.json()["ingredients"] == generated.json()["ingredients"]
