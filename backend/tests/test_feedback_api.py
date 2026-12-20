"""Форма обратной связи: синтетический HTTP, изолированная БД и закрытые ошибки."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import create_engine, event, func, select, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app import feedback_api as feedback
from app.database import Base, get_db
from app.models import FeedbackReport, Profile, User

NOW = datetime(2026, 12, 20, 2, 0, tzinfo=timezone.utc)


@pytest.fixture
def feedback_db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    event.listen(engine, "connect", lambda connection, _: connection.execute("PRAGMA foreign_keys=ON"))
    Base.metadata.create_all(engine)
    try:
        with Session(engine, autoflush=False, expire_on_commit=False) as db:
            yield db
    finally:
        engine.dispose()


@pytest.fixture
def client(feedback_db):
    app = FastAPI()
    app.include_router(feedback.router)
    account = [None]
    limiter = feedback.FeedbackLimiter()
    async def session():
        yield feedback_db
    app.dependency_overrides[get_db] = session
    app.dependency_overrides[feedback.get_feedback_user] = lambda: account[0]
    app.dependency_overrides[feedback.get_feedback_limiter] = lambda: limiter
    class Client:
        db = feedback_db
        user = account
        limits = limiter
        def post(self, payload=None, **options):
            async def send():
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as api:
                    return await api.post("/api/feedback", json=payload, **options)
            return asyncio.run(send())
    yield Client()


def count(db):
    return db.scalar(select(func.count()).select_from(FeedbackReport))


def owner(db, suffix="one"):
    user = User(email="feedback-" + suffix + "@example.test", password_salt="synthetic",
                password_hash="synthetic", profile=Profile())
    db.add(user)
    db.commit()
    return user


def report(db, **changes):
    values = dict(user_id=None, created_at=NOW, kind="feedback", comment="Синтетическое замечание")
    values.update(changes)
    row = FeedbackReport(**values)
    db.add(row)
    db.flush()
    return row


def test_guest_report_is_received_without_silent_input_or_private_response(client):
    response = client.post({"kind": "feedback", "comment": "  Удобная форма  "})
    assert response.status_code == 201
    assert response.headers["Cache-Control"] == "no-store"
    assert set(response.json()) == {"id", "status"}
    assert response.json()["status"] == "received"
    row = client.db.get(FeedbackReport, response.json()["id"])
    assert row.comment == "Удобная форма"
    assert row.user_id is None and row.input_json is None
    assert count(client.db) == 1


def test_attached_input_is_explicit_allowlisted_and_has_no_profile_or_response_join(client):
    response = client.post({
        "kind": "problem", "comment": "Генерация не завершилась", "request_id": "synthetic-request",
        "error_code": "GENERATOR_UNAVAILABLE", "http_status": 503,
        "occurred_at": "2026-12-19T23:30:00+03:00",
        "input": {"products_text": "мясо рис", "equipment": ["Без нагрева"], "instruction": "Уточни шаг",
                  "profile": {"conditions": ["private-condition"]}, "headers": {"token": "private-token"},
                  "health_context": ["private-health"], "model_response": "private-response"},
    })
    assert response.status_code == 201
    row = client.db.get(FeedbackReport, response.json()["id"])
    attached = json.loads(row.input_json)
    assert attached["products_text"] == "мясо рис" and attached["instruction"] == "Уточни шаг"
    assert "private" not in row.input_json
    assert row.request_id == "synthetic-request" and row.error_code == "GENERATOR_UNAVAILABLE"
    assert row.http_status == 503
    assert row.client_occurred_at.replace(tzinfo=timezone.utc) != row.created_at.replace(tzinfo=timezone.utc)
    assert "Генерация" not in response.text and "мясо" not in response.text


@pytest.mark.parametrize("payload", [
    {"kind": "feedback", "comment": ""},
    {"kind": "feedback", "comment": " \n\t "},
    {"kind": "feedback", "comment": "private-" + "x" * 2000},
    {"kind": "other", "comment": "private-content"},
    {"kind": "feedback", "comment": "private-content", "http_status": True},
    {"kind": "problem", "comment": "private-content", "request_id": "private\nid"},
    {"kind": "problem", "comment": "private-content", "occurred_at": "2026-12-20T01:00:00"},
    {"kind": "feedback", "comment": "private-content", "password": "private-password"},
    {"kind": "feedback", "comment": "private-content", "input": ["private-input"]},
])
def test_bad_request_is_closed_422_without_echoing_input_or_writing(client, payload):
    response = client.post(payload)
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "FEEDBACK_INVALID"
    assert "private" not in response.text
    assert count(client.db) == 0


def test_input_byte_limit_is_checked_before_allowlist_can_hide_huge_unknown_fields(client):
    response = client.post({"kind": "problem", "comment": "Ошибка", "input": {"unknown": "Ю" * 9000}})
    assert response.status_code == 422
    assert count(client.db) == 0
    assert "unknown" not in response.text


def test_comment_is_not_silently_truncated_and_unknown_error_code_becomes_closed_unknown(client):
    comment = "я" * 2000
    response = client.post({"kind": "feedback", "comment": comment, "error_code": "PRIVATE_UNRECOGNIZED"})
    assert response.status_code == 201
    row = client.db.get(FeedbackReport, response.json()["id"])
    assert row.comment == comment and row.error_code == "unknown"


def test_authenticated_owner_guard_locks_profile_then_user_key_share(client, monkeypatch):
    user = owner(client.db)
    client.user[0] = user
    statements = []
    original = client.db.execute
    original_scalar = client.db.scalar
    def execute(statement, *args, **kwargs):
        statements.append(str(statement.compile(dialect=postgresql.dialect())))
        return original(statement, *args, **kwargs)
    def scalar(statement, *args, **kwargs):
        statements.append(str(statement.compile(dialect=postgresql.dialect())))
        return original_scalar(statement, *args, **kwargs)
    monkeypatch.setattr(client.db, "execute", execute)
    monkeypatch.setattr(client.db, "scalar", scalar)
    response = client.post({"kind": "problem", "comment": "Проверка владельца"})
    assert response.status_code == 201
    assert "profiles" in statements[0] and "FOR UPDATE" in statements[0]
    assert "users" in statements[1] and "FOR KEY SHARE" in statements[1]
    row = client.db.get(FeedbackReport, response.json()["id"])
    assert row.user_id == user.id


def test_deleted_account_is_not_resurrected_or_silently_relabelled_guest(client):
    user = owner(client.db)
    client.db.delete(user)
    client.db.commit()
    client.user[0] = user
    response = client.post({"kind": "problem", "comment": "Поздняя отправка"})
    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "FEEDBACK_AUTH_REQUIRED"
    assert count(client.db) == 0


def test_database_failure_returns_closed_503_and_rolls_back(client, monkeypatch):
    def fail():
        raise SQLAlchemyError("private database connection and password")
    monkeypatch.setattr(client.db, "commit", fail)
    response = client.post({"kind": "problem", "comment": "private-comment"})
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "FEEDBACK_UNAVAILABLE"
    assert "private" not in response.text
    assert count(client.db) == 0


def test_account_rate_limit_has_retry_after_and_does_not_store_eleventh_report(client):
    client.user[0] = owner(client.db)
    for _ in range(10):
        assert client.post({"kind": "feedback", "comment": "Замечание"}).status_code == 201
    response = client.post({"kind": "feedback", "comment": "Повтор"})
    assert response.status_code == 429
    assert response.json()["detail"]["code"] == "FEEDBACK_RATE_LIMITED"
    assert 1 <= int(response.headers["Retry-After"]) <= 60
    assert count(client.db) == 10


def test_global_guest_rate_limit_has_retry_after_without_ip_or_cookies(client):
    for _ in range(100):
        assert client.limits.admit(None) is None
    response = client.post({"kind": "feedback", "comment": "Замечание"})
    assert response.status_code == 429
    assert 1 <= int(response.headers["Retry-After"]) <= 600
    assert "Set-Cookie" not in response.headers
    assert count(client.db) == 0


def test_sliding_limits_recover_on_exact_boundary_and_accounts_are_independent():
    limiter = feedback.FeedbackLimiter()
    for _ in range(10):
        assert limiter.admit(17, now=0) is None
    assert limiter.admit(17, now=1) == 59
    assert limiter.admit(18, now=1) is None
    assert limiter.admit(17, now=60) is None
    global_only = feedback.FeedbackLimiter()
    for _ in range(100):
        assert global_only.admit(None, now=0) is None
    assert global_only.admit(None, now=1) == 599
    assert global_only.admit(None, now=600) is None


def test_parallel_limiter_never_overbooks_account_window():
    limiter = feedback.FeedbackLimiter()
    with ThreadPoolExecutor(max_workers=8) as executor:
        results = list(executor.map(lambda _: limiter.admit(17, now=0), range(50)))
    assert results.count(None) == 10
    assert all(value is None or value == 60 for value in results)


def test_summary_hides_comment_owner_and_input_detail_is_explicit_by_id(feedback_db):
    user = owner(feedback_db)
    row = report(feedback_db, user_id=user.id, input_json='{"products_text":"рис"}')
    feedback_db.commit()
    summary = feedback.list_feedback(feedback_db, now=NOW)[0]
    assert summary["registered_user"] and summary["input_attached"]
    assert not {"comment", "input", "input_json", "user_id"} & set(summary)
    detail = feedback.list_feedback(feedback_db, report_id=row.id, now=NOW)[0]
    assert detail["comment"] == "Синтетическое замечание" and detail["user_id"] == user.id
    assert detail["input"]["products_text"] == "рис"
    assert user.email not in json.dumps(detail)


def test_readonly_summary_under_query_only_and_pending_state_does_not_autoflush(feedback_db):
    report(feedback_db)
    feedback_db.commit()
    pending = User(email="pending-feedback@example.test", password_salt="synthetic", password_hash="synthetic")
    feedback_db.add(pending)
    feedback_db.autoflush = True
    # Включение query_only не должно само flush pending ORM-объект.
    with feedback_db.no_autoflush:
        feedback_db.execute(text("PRAGMA query_only=ON"))
    assert pending.id is None and pending in feedback_db.new
    try:
        assert feedback.list_feedback(feedback_db, now=NOW)
        assert pending.id is None and pending in feedback_db.new
    finally:
        feedback_db.rollback()
        feedback_db.execute(text("PRAGMA query_only=OFF"))
        feedback_db.rollback()


def test_kind_filter_is_before_pagination_but_after_global_retained_cap(feedback_db, monkeypatch):
    old_problem = report(feedback_db, kind="problem", created_at=NOW - timedelta(minutes=3))
    newer = report(feedback_db, kind="problem", created_at=NOW - timedelta(minutes=2))
    report(feedback_db, kind="feedback", created_at=NOW - timedelta(minutes=1))
    latest = report(feedback_db, kind="problem", created_at=NOW)
    feedback_db.commit()
    monkeypatch.setattr(feedback, "MAX_ROWS", 3)
    assert [row["id"] for row in feedback.list_feedback(feedback_db, kind="problem", limit=1, offset=1, now=NOW)] == [newer.id]
    assert feedback.list_feedback(feedback_db, report_id=old_problem.id, kind="problem", now=NOW) == []
    assert [row["id"] for row in feedback.list_feedback(feedback_db, kind="problem", now=NOW)] == [latest.id, newer.id]
    with pytest.raises(ValueError):
        feedback.list_feedback(feedback_db, kind="other", now=NOW)


def test_retention_uses_server_created_at_not_untrusted_client_time_and_prune_has_no_commit(feedback_db):
    stale = report(feedback_db, created_at=NOW - timedelta(days=30, microseconds=1), client_occurred_at=NOW)
    cutoff = report(feedback_db, created_at=NOW - timedelta(days=30), client_occurred_at=NOW - timedelta(days=1000))
    feedback_db.commit()
    before = feedback.list_feedback(feedback_db, now=NOW)
    assert [row["id"] for row in before] == [cutoff.id]
    feedback.prune_feedback(feedback_db, now=NOW)
    assert count(feedback_db) == 1
    assert feedback.list_feedback(feedback_db, now=NOW) == before
    feedback_db.rollback()
    assert count(feedback_db) == 2
    assert stale.id != cutoff.id


def test_account_cascade_and_explicit_forget_preserve_other_owner_and_guest(feedback_db):
    first, second = owner(feedback_db, "first"), owner(feedback_db, "second")
    report(feedback_db, user_id=first.id)
    report(feedback_db, user_id=second.id)
    guest = report(feedback_db)
    feedback_db.commit()
    feedback_db.delete(first)
    feedback_db.commit()
    assert count(feedback_db) == 2
    feedback.forget_feedback(feedback_db, second.id)
    assert count(feedback_db) == 1
    assert feedback.list_feedback(feedback_db, now=NOW)[0]["id"] == guest.id
    feedback_db.rollback()
    assert count(feedback_db) == 2


def test_router_factory_keeps_auth_dependency_when_unrelated_overrides_are_cleared(feedback_db):
    from fastapi import HTTPException
    async def require_session():
        raise HTTPException(status_code=401, detail={"code": "AUTH_REQUIRED", "message": "Требуется вход."})
    app = FastAPI()
    app.include_router(feedback.create_router(require_session))
    app.dependency_overrides.clear()
    async def session():
        yield feedback_db
    app.dependency_overrides[get_db] = session
    async def send():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as api:
            return await api.post("/api/feedback", json={"kind": "feedback", "comment": "Замечание"})
    response = asyncio.run(send())
    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "AUTH_REQUIRED"
    assert count(feedback_db) == 0
