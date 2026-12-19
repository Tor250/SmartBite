"""Проверки новых действий, согласия и подтверждения показа без реальной модели."""
from datetime import datetime, timedelta, timezone
import hashlib
import secrets
import pytest
from sqlalchemy import select, func
from sqlalchemy.exc import SQLAlchemyError
from app import product_activity, operation_metrics
from app.models import OperationMetric, ProductActivity, Recipe, RecipeRating, utc_now
from app.operation_report import operation_report
from test_api import auth, register
from test_operation_metrics import vendor, generate, metric


def activities(db):
    return db.scalars(select(ProductActivity).order_by(ProductActivity.id)).all()


def account_recipe(client):
    account = register(client)
    headers = auth(account["access_token"])
    response = generate(client, headers)
    assert response.status_code == 200
    return account, headers, response.json()


def acknowledge(client, recipe, headers=None):
    return client.post("/api/analytics/recipe-presented", headers=headers or {},
                       json={"receipt": recipe["presentation_receipt"]})


def test_response_is_not_a_presentation_and_receipt_is_hashed_once(api_client, db_session, vendor):
    recipe = generate(api_client).json()
    assert len(recipe["presentation_receipt"]) == 43
    row = db_session.scalar(select(OperationMetric))
    assert row.presented_at is None
    assert row.presentation_hash == hashlib.sha256(recipe["presentation_receipt"].encode()).hexdigest()
    assert acknowledge(api_client, recipe).status_code == 204
    first = row.presented_at
    assert first is not None
    assert acknowledge(api_client, recipe).status_code == 204
    assert row.presented_at == first
    report = operation_report(db_session, "today", "UTC")
    assert report.totals.requests == report.product_activity.presented == 1
    assert recipe["presentation_receipt"] not in report.model_dump_json()


def test_account_receipt_requires_its_owner(api_client, db_session, vendor):
    account, headers, recipe = account_recipe(api_client)
    other = register(api_client, "other-activity@example.test")
    assert acknowledge(api_client, recipe).status_code == 204
    assert acknowledge(api_client, recipe, auth(other["access_token"])).status_code == 204
    assert operation_report(db_session, "today", "UTC").product_activity.presented == 0
    assert acknowledge(api_client, recipe, headers).status_code == 204
    assert operation_report(db_session, "today", "UTC").product_activity.presented == 1


@pytest.mark.parametrize("age,expected", [(3599,1), (3601,0)])
def test_receipt_expires_without_creating_another_event(api_client, db_session, vendor, age, expected):
    recipe = generate(api_client).json()
    row = db_session.scalar(select(OperationMetric))
    now = utc_now()
    row.occurred_at = now - timedelta(seconds=age)
    db_session.commit()
    product_activity.acknowledge_presentation(db_session, None, recipe["presentation_receipt"], now=now)
    assert int(row.presented_at is not None) == expected
    assert not activities(db_session)


def test_unknown_receipt_is_ignored_and_invalid_body_is_rejected(api_client, db_session):
    assert api_client.post("/api/analytics/recipe-presented", json={"receipt": secrets.token_urlsafe(32)}).status_code == 204
    assert api_client.post("/api/analytics/recipe-presented", json={"receipt": "x", "text": "private"}).status_code == 422
    assert db_session.scalar(select(func.count(OperationMetric.id))) == 0


def test_history_disabled_does_not_disable_presentation(api_client, db_session, vendor):
    account = register(api_client)
    headers = auth(account["access_token"])
    api_client.put("/api/profile", headers=headers, json={"save_history": False})
    recipe = generate(api_client, headers).json()
    assert recipe["id"] is None
    assert acknowledge(api_client, recipe, headers).status_code == 204
    report = operation_report(db_session, "today", "UTC")
    assert report.product_activity.presented == 1 and report.product_activity.saved == 0
    assert db_session.scalar(select(func.count(Recipe.id))) == 0


def test_legacy_statistics_flag_does_not_purge_actions_receipts_or_future_ratings(api_client, db_session, vendor):
    from app.models import User
    account, headers, recipe = account_recipe(api_client)
    acknowledge(api_client, recipe, headers)
    api_client.put(f"/api/recipes/{recipe['id']}/save", headers=headers)
    api_client.put(f"/api/recipes/{recipe['id']}/rating", headers=headers, json={"taste_score": 4})
    assert len(activities(db_session)) == 2
    db_session.get(User, account["user_id"]).profile.collect_statistics = False
    db_session.commit()
    api_client.put("/api/profile", headers=headers, json={"collect_statistics": False})
    assert len(activities(db_session)) == 2
    assert db_session.scalar(select(OperationMetric)) is not None
    assert generate(api_client, headers).json()["presentation_receipt"] is not None
    api_client.put(f"/api/recipes/{recipe['id']}/rating", headers=headers, json={"taste_score": 5})
    api_client.put("/api/profile", headers=headers, json={"collect_statistics": True})
    assert acknowledge(api_client, recipe, headers).status_code == 204
    report = operation_report(db_session, "today", "UTC")
    assert report.totals.requests == 2
    assert report.product_activity.presented == 1
    assert report.product_activity.saved == 1 and report.product_activity.rated == 2
    assert report.product_activity.taste.mean == 4.5
    api_client.put(f"/api/recipes/{recipe['id']}/rating", headers=headers, json={"taste_score": 5, "review": "Новая заметка"})
    assert len(activities(db_session)) == 3


def test_save_rating_and_share_repeats_are_not_extra_actions(api_client, db_session, vendor):
    account, headers, recipe = account_recipe(api_client)
    root = f"/api/recipes/{recipe['id']}"
    for _ in range(2):
        assert api_client.put(root+"/save", headers=headers).status_code == 200
        assert api_client.put(root+"/rating", headers=headers, json={"taste_score": 4, "liked": True}).status_code == 200
        link = api_client.post(root+"/share", headers=headers)
        assert link.status_code == 200
    assert api_client.get(link.json()["share_url"].replace("http://test", "")).status_code == 200
    assert api_client.put(root+"/rating", headers=headers, json={"review": "Текст не попадает в аналитику"}).status_code == 200
    summary = operation_report(db_session, "today", "UTC").product_activity
    assert (summary.saved, summary.rated, summary.share_created) == (1,1,1)
    assert summary.taste.mean == 4 and summary.taste.count == 1 and summary.taste.distribution["4"] == 1
    assert summary.clarity.mean is None and summary.clarity.count == 0
    api_client.delete(root+"/save", headers=headers)
    api_client.put(root+"/save", headers=headers)
    api_client.delete(root+"/share", headers=headers)
    api_client.post(root+"/share", headers=headers)
    api_client.put(root+"/rating", headers=headers, json={"clarity_score": 3})
    api_client.put(root+"/rating", headers=headers, json={"taste_score": 2})
    summary = operation_report(db_session, "today", "UTC").product_activity
    assert (summary.saved, summary.rated, summary.share_created) == (2,3,2)
    assert summary.taste.mean == 3 and summary.taste.count == 2
    assert summary.clarity.mean == 3 and summary.clarity.count == 1
    assert [row.taste_score for row in activities(db_session) if row.event_type == "rated"] == [4,None,2]
    assert "Текст не попадает" not in summary.model_dump_json()


def test_only_new_numeric_feedback_fields_are_captured(api_client, db_session, vendor):
    _, headers, recipe = account_recipe(api_client)
    url = f"/api/recipes/{recipe['id']}/rating"
    assert api_client.put(url, headers=headers, json={"review": "Только текст", "taste_score": None}).status_code == 200
    assert not activities(db_session)
    assert api_client.put(url, headers=headers, json={"suitable": False}).status_code == 200
    assert activities(db_session)[0].suitable is False


def test_activity_failure_does_not_undo_saved_recipe(api_client, db_session, vendor, monkeypatch):
    _, headers, recipe = account_recipe(api_client)
    original = db_session.add
    def fail_event(value, *args, **kwargs):
        if isinstance(value, ProductActivity):
            # Реальное нарушение CHECK проверяет откат savepoint, а не только Python-ошибку.
            value.event_type = "invalid"
        return original(value, *args, **kwargs)
    monkeypatch.setattr(db_session, "add", fail_event)
    assert api_client.put(f"/api/recipes/{recipe['id']}/save", headers=headers).status_code == 200
    assert db_session.get(Recipe, recipe["id"]).is_saved is True
    assert not activities(db_session)


def test_account_delete_clears_all_new_statistics(api_client, db_session, vendor):
    _, headers, recipe = account_recipe(api_client)
    api_client.put(f"/api/recipes/{recipe['id']}/save", headers=headers)
    assert api_client.delete("/api/account", headers=headers).status_code == 204
    assert not activities(db_session)
    assert db_session.scalar(select(OperationMetric)) is None


def test_events_use_their_own_half_open_period(api_client, db_session, vendor):
    account, headers, recipe = account_recipe(api_client)
    lower = datetime(2026,12,3,0,tzinfo=timezone.utc)
    upper = lower + timedelta(days=1)
    for moment,score in [(lower-timedelta(microseconds=1),1),(lower,2),(upper-timedelta(microseconds=1),4),(upper,5)]:
        db_session.add(ProductActivity(user_id=account["user_id"],recipe_id=recipe["id"],event_type="rated",occurred_at=moment,taste_score=score))
    db_session.commit()
    report=operation_report(db_session,"custom","UTC",lower.date(),lower.date(),now=upper)
    assert report.product_activity.rated == 2 and report.product_activity.taste.mean == 3
    assert report.product_activity.taste.distribution == {"1":0,"2":1,"3":0,"4":1,"5":0}


def test_no_backfill_from_old_recipes_ratings_or_legacy_events(api_client, db_session, vendor, monkeypatch):
    from app.models import UsageEvent
    account,headers,recipe=account_recipe(api_client)
    db_session.add(RecipeRating(user_id=account["user_id"],recipe_id=recipe["id"],taste_score=5,liked=True))
    db_session.add(UsageEvent(user_id=account["user_id"],event_type="recipe_shown_first"))
    db_session.commit()
    assert operation_report(db_session,"today","UTC").product_activity.rated == 0
    monkeypatch.setenv("SMARTBITE_ADMIN_EMAILS",account["email"])
    legacy=api_client.get("/api/admin/analytics",headers=headers).json()
    assert legacy["ratings_total"] == legacy["likes_total"] == 0
    assert legacy["popular_recipes"] == []


def test_activity_retention_caps_count_and_age(api_client, db_session, vendor, monkeypatch):
    account,headers,recipe=account_recipe(api_client)
    now=utc_now()
    for offset in (91,3,2,1):
        db_session.add(ProductActivity(user_id=account["user_id"],recipe_id=recipe["id"],event_type="saved",occurred_at=now-timedelta(days=offset)))
    db_session.commit()
    monkeypatch.setattr(operation_metrics,"MAX_ROWS",2)
    operation_metrics.prune_metrics(db_session,now)
    db_session.commit()
    assert len(activities(db_session)) == 2
    assert all(row.occurred_at.replace(tzinfo=timezone.utc) >= now-timedelta(days=2) for row in activities(db_session))
