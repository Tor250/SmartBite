"""Настоящие маршруты и auth с синтетическими аккаунтами; без чужих данных и сети."""

from datetime import timedelta
import json

import pytest
from sqlalchemy import event, select
from sqlalchemy.exc import SQLAlchemyError

from app import feedback_api, feedback_status, my_feedback, my_feedback_api
from app.models import FeedbackReport, LoginSession, Profile, User, utc_now
from test_api import auth, register

ITEM_KEYS = {"id", "kind", "comment", "created_at", "processing_status", "processing_updated_at", "input_attached"}


@pytest.fixture(autouse=True)
def fresh_limiter(monkeypatch):
    monkeypatch.setattr(feedback_api, "_limiter", feedback_api.FeedbackLimiter())


def seed(db, user_id, **changes):
    values = dict(user_id=user_id, kind="problem", comment="Синтетическое сообщение", created_at=utc_now(),
                  processing_status="new", processing_updated_at=None)
    values.update(changes)
    row = FeedbackReport(**values)
    db.add(row)
    db.flush()
    return row


def test_post_receipt_then_my_history_and_operator_status_with_two_owners(api_client, db_session):
    first, second = register(api_client, "my-reports-first@example.test"), register(api_client, "my-reports-second@example.test")
    response = api_client.post("/api/feedback", headers=auth(first["access_token"]), json={
        "kind": "problem", "comment": "Рецепт не открылся\nПосле обновления страницы", "request_id": "synthetic-own-request",
        "input": {"products_text": "рис, томат"},
    })
    assert response.status_code == 201 and set(response.json()) == {"id", "status"}
    assert response.json()["status"] == "received"
    report_id = response.json()["id"]
    foreign = seed(db_session, second["user_id"], comment="synthetic-other-owner-comment")
    guest = seed(db_session, None, comment="synthetic-guest-comment")
    db_session.commit()
    listed = api_client.get("/api/feedback/mine", headers=auth(first["access_token"]))
    assert listed.status_code == 200 and listed.headers["Cache-Control"] == "no-store"
    assert {part.strip().lower() for part in listed.headers["Vary"].split(",")} >= {"authorization"}
    body = listed.json()
    assert set(body) == {"items", "total", "page", "page_size", "retention_days"}
    assert body["total"] == 1 and body["page"] == 1 and body["page_size"] == 20 and body["retention_days"] == 30
    item = body["items"][0]
    assert set(item) == ITEM_KEYS and item["id"] == report_id
    assert item["comment"] == "Рецепт не открылся\nПосле обновления страницы"
    assert item["processing_status"] == "new" and item["processing_updated_at"] is None and item["input_attached"] is True
    assert all(word not in listed.text for word in ["synthetic-own-request", "рис, томат", "synthetic-other-owner", "synthetic-guest", "@example.test"])
    changed = feedback_status.change_feedback_status(db_session, report_id=report_id, status="in_progress", expected_status="new")
    db_session.commit()
    updated = api_client.get("/api/feedback/mine", headers=auth(first["access_token"])).json()["items"][0]
    assert updated["processing_status"] == "in_progress" and updated["processing_updated_at"] is not None
    assert changed.changed is True
    own_second = api_client.get("/api/feedback/mine", headers=auth(second["access_token"])).json()
    assert own_second["total"] == 1 and own_second["items"][0]["id"] == foreign.id
    assert guest.id not in {item["id"] for item in own_second["items"]}


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer synthetic-invalid-private-token"}])
def test_guest_or_invalid_session_cannot_read_and_errors_are_closed(api_client, monkeypatch, headers):
    monkeypatch.setattr(my_feedback_api, "personal_feedback_page", lambda *_args, **_kw: pytest.fail("Чтение без авторизации"))
    response = api_client.get("/api/feedback/mine", headers=headers)
    assert response.status_code == 401 and response.headers["Cache-Control"] == "no-store"
    assert response.json()["detail"]["code"] == "FEEDBACK_AUTH_REQUIRED"
    assert "synthetic-invalid-private-token" not in response.text


def test_unverified_account_cannot_read(api_client, db_session):
    account = register(api_client, "my-reports-unverified@example.test")
    db_session.get(User, account["user_id"]).email_verified_at = None
    db_session.commit()
    response = api_client.get("/api/feedback/mine", headers=auth(account["access_token"]))
    assert response.status_code == 403 and response.headers["Cache-Control"] == "no-store"
    assert response.json()["detail"]["code"] == "FEEDBACK_AUTH_REQUIRED"


def test_auth_storage_failure_is_closed_without_becoming_guest(api_client, monkeypatch):
    from app import main

    def failed(*_args, **_kwargs):
        raise SQLAlchemyError("synthetic-private-auth-storage")

    monkeypatch.setattr(main, "resolve_session", failed)
    response = api_client.get("/api/feedback/mine", headers=auth("synthetic-token"))
    assert response.status_code == 503 and response.headers["Cache-Control"] == "no-store"
    assert response.json()["detail"]["code"] == "FEEDBACK_UNAVAILABLE"
    assert "synthetic-private-auth-storage" not in response.text


def test_expired_session_is_rejected_without_cleanup_or_commit_in_read_only_get(api_client, db_session, monkeypatch):
    account = register(api_client, "my-reports-expired@example.test")
    sessions = db_session.scalars(select(LoginSession).where(LoginSession.user_id == account["user_id"])).all()
    assert sessions
    for session in sessions:
        session.expires_at = utc_now() - timedelta(seconds=1)
    db_session.commit()
    identities = [session.id for session in sessions]
    db_session.connection().exec_driver_sql("PRAGMA query_only=ON")
    try:
        monkeypatch.setattr(db_session, "commit", lambda: pytest.fail("Просмотр не очищает auth-сессию"))
        response = api_client.get("/api/feedback/mine", headers=auth(account["access_token"]))
        assert response.status_code == 401 and response.headers["Cache-Control"] == "no-store"
        assert response.json()["detail"]["code"] == "FEEDBACK_AUTH_REQUIRED"
        assert all(db_session.get(LoginSession, identity) is not None for identity in identities)
    finally:
        db_session.connection().exec_driver_sql("PRAGMA query_only=OFF")


def test_filters_pagination_and_foreign_user_parameter_do_not_change_owner(api_client, db_session):
    owner, other = register(api_client, "my-reports-filter@example.test"), register(api_client, "my-reports-filter-other@example.test")
    now = utc_now()
    expected = [seed(db_session, owner["user_id"], processing_status="closed", created_at=now) for _ in range(4)]
    seed(db_session, owner["user_id"], kind="feedback", processing_status="closed", created_at=now)
    seed(db_session, owner["user_id"], kind="problem", processing_status="new", created_at=now)
    seed(db_session, other["user_id"], processing_status="closed", created_at=now)
    db_session.commit()
    response = api_client.get("/api/feedback/mine", headers=auth(owner["access_token"]), params={
        "kind": "problem", "processing_status": "closed", "page": 2, "page_size": 2, "user_id": other["user_id"],
    })
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 4 and [row["id"] for row in body["items"]] == [expected[1].id, expected[0].id]
    assert all(row["kind"] == "problem" and row["processing_status"] == "closed" for row in body["items"])
    last = api_client.get("/api/feedback/mine", headers=auth(owner["access_token"]), params={"page": 5000}).json()
    assert last["items"] == [] and last["total"] == 6


@pytest.mark.parametrize("params", [
    {"page": 0}, {"page": 5001}, {"page_size": 0}, {"page_size": 51},
    {"kind": "synthetic-private-query"}, {"processing_status": "synthetic-private-status"}, {"page": "synthetic-private-page"},
])
def test_query_validation_does_not_echo_input(api_client, params):
    account = register(api_client, "my-reports-invalid-query@example.test")
    response = api_client.get("/api/feedback/mine", headers=auth(account["access_token"]), params=params)
    assert response.status_code == 422 and response.headers["Cache-Control"] == "no-store"
    assert response.json()["detail"]["code"] == "FEEDBACK_INVALID"
    assert "synthetic-private" not in response.text


def test_retention_and_cap_match_global_policy_and_get_does_not_delete(api_client, db_session, monkeypatch):
    owner, other = register(api_client, "my-reports-cap@example.test"), register(api_client, "my-reports-cap-other@example.test")
    now = utc_now()
    expired = seed(db_session, owner["user_id"], created_at=now - timedelta(days=30, microseconds=1))
    boundary = seed(db_session, owner["user_id"], created_at=now - timedelta(days=30))
    seed(db_session, other["user_id"], created_at=now - timedelta(minutes=1))
    seed(db_session, None, created_at=now)
    db_session.commit()
    monkeypatch.setattr(my_feedback, "utc_now", lambda: now)
    first = api_client.get("/api/feedback/mine", headers=auth(owner["access_token"])).json()
    assert first["total"] == 1 and first["items"][0]["id"] == boundary.id
    monkeypatch.setattr(feedback_status, "MAX_ROWS", 2)
    limited = api_client.get("/api/feedback/mine", headers=auth(owner["access_token"])).json()
    assert limited["total"] == 0 and limited["items"] == []
    assert db_session.get(FeedbackReport, expired.id) is not None and db_session.get(FeedbackReport, boundary.id) is not None


def test_query_only_read_ignores_personalization_and_never_opens_attachment(api_client, db_session, monkeypatch):
    account = register(api_client, "my-reports-readonly@example.test")
    profile = db_session.scalar(select(Profile).where(Profile.user_id == account["user_id"]))
    profile.use_preferences = profile.learn_from_feedback = profile.save_history = False
    row = seed(db_session, account["user_id"], input_json="synthetic-private-invalid-json", comment="Текст владельца")
    db_session.commit()
    db_session.connection().exec_driver_sql("PRAGMA query_only=ON")
    projections = []
    def observe(execution):
        if execution.is_select:
            keys = set(execution.statement.selected_columns.keys())
            if "comment" in keys:
                projections.append(keys)
    event.listen(db_session, "do_orm_execute", observe)
    try:
        monkeypatch.setattr(db_session, "commit", lambda: pytest.fail("GET не коммитится"))
        response = api_client.get("/api/feedback/mine", headers=auth(account["access_token"]))
        assert response.status_code == 200 and response.json()["items"][0]["id"] == row.id
        assert response.json()["items"][0]["input_attached"] is True
        assert "synthetic-private-invalid-json" not in response.text
        assert projections and all("input_json" not in keys and "user_id" not in keys for keys in projections)
    finally:
        db_session.connection().exec_driver_sql("PRAGMA query_only=OFF")
        event.remove(db_session, "do_orm_execute", observe)


@pytest.mark.parametrize("error_type", [SQLAlchemyError, ValueError])
def test_storage_failure_is_not_reported_as_empty_success(api_client, monkeypatch, error_type):
    account = register(api_client, "my-reports-unavailable@example.test")
    def failed(*_args, **_kwargs):
        raise error_type("synthetic-private-storage-value")
    monkeypatch.setattr(my_feedback_api, "personal_feedback_page", failed)
    response = api_client.get("/api/feedback/mine", headers=auth(account["access_token"]))
    assert response.status_code == 503 and response.headers["Cache-Control"] == "no-store"
    assert response.json()["detail"]["code"] == "FEEDBACK_UNAVAILABLE"
    assert "synthetic-private-storage-value" not in response.text


def test_account_deletion_revokes_access_and_own_reports_without_affecting_other(api_client, db_session):
    owner, other = register(api_client, "my-reports-delete@example.test"), register(api_client, "my-reports-delete-other@example.test")
    own = seed(db_session, owner["user_id"])
    remaining = seed(db_session, other["user_id"])
    own_id, remaining_id = own.id, remaining.id
    db_session.commit()
    assert api_client.delete("/api/account", headers=auth(owner["access_token"])).status_code == 204
    assert api_client.get("/api/feedback/mine", headers=auth(owner["access_token"])).status_code == 401
    db_session.expire_all()
    assert db_session.get(FeedbackReport, own_id) is None
    assert api_client.get("/api/feedback/mine", headers=auth(other["access_token"])).json()["items"][0]["id"] == remaining_id


def test_openapi_declares_private_get_without_changing_public_post(api_client):
    schema = api_client.get("/openapi.json").json()
    path = schema["paths"]["/api/feedback/mine"]["get"]
    assert path["security"] and "401" in path["responses"] and "403" in path["responses"]
    assert set(row["name"] for row in path["parameters"]) == {"page", "page_size", "kind", "processing_status"}
    assert "201" in schema["paths"]["/api/feedback"]["post"]["responses"]
    encoded = json.dumps(schema["components"]["schemas"]["PersonalFeedbackItemResponse"])
    assert "input_json" not in encoded and "user_id" not in encoded and "request_id" not in encoded
