"""Синтетическое хранилище: собственные обращения, общий срок/cap и SELECT-only."""

from dataclasses import asdict
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, event, func, select, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app import feedback_status
from app.database import Base
from app.models import FeedbackReport, User
from app.my_feedback import personal_feedback_page

NOW = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def local_db():
    engine = create_engine("sqlite://", poolclass=StaticPool)
    event.listen(engine, "connect", lambda connection, _: connection.execute("PRAGMA foreign_keys=ON"))
    Base.metadata.create_all(engine)
    try:
        with Session(engine, autoflush=True, expire_on_commit=False) as db:
            yield db
    finally:
        engine.dispose()


def owner(db, suffix):
    value = User(email=f"my-feedback-{suffix}@example.test", password_salt="synthetic", password_hash="synthetic")
    db.add(value)
    db.flush()
    return value


def report(db, user_id, **changes):
    values = dict(user_id=user_id, created_at=NOW, kind="feedback", comment="Синтетический комментарий",
                  processing_status="new", processing_updated_at=None)
    values.update(changes)
    value = FeedbackReport(**values)
    db.add(value)
    db.flush()
    return value


def test_empty_is_zero_and_has_no_invented_rows(local_db):
    user = owner(local_db, "empty")
    result = personal_feedback_page(local_db, user_id=user.id, now=NOW)
    assert result.items == () and result.total == 0
    assert result.page == 1 and result.page_size == 20 and result.retention_days == 30


def test_owner_filter_precedes_pagination_and_count_and_guest_is_not_reassigned(local_db):
    user, other = owner(local_db, "first"), owner(local_db, "other")
    own = [report(local_db, user.id, comment=f"Своё {i}") for i in range(5)]
    for i in range(7):
        report(local_db, other.id, comment=f"Чужое {i}")
    report(local_db, None, comment="Сообщение гостя")
    local_db.commit()
    result = personal_feedback_page(local_db, user_id=user.id, page=2, page_size=2, now=NOW)
    assert result.total == 5
    assert [row.id for row in result.items] == [own[2].id, own[1].id]
    assert [row.comment for row in result.items] == ["Своё 2", "Своё 1"]
    assert all("Чужое" not in row.comment and "гостя" not in row.comment for row in result.items)
    assert all(set(asdict(row)) == {"id", "kind", "comment", "created_at", "processing_status",
                                   "processing_updated_at", "input_attached"} for row in result.items)
    empty_page = personal_feedback_page(local_db, user_id=user.id, page=100, page_size=2, now=NOW)
    assert empty_page.total == 5 and empty_page.items == ()


def test_combined_filters_precede_count_and_tie_order_is_stable(local_db):
    user, other = owner(local_db, "filters"), owner(local_db, "filter-other")
    first = report(local_db, user.id, kind="problem", processing_status="closed")
    second = report(local_db, user.id, kind="problem", processing_status="closed")
    report(local_db, user.id, kind="feedback", processing_status="closed")
    report(local_db, user.id, kind="problem", processing_status="new")
    report(local_db, other.id, kind="problem", processing_status="closed")
    local_db.commit()
    result = personal_feedback_page(local_db, user_id=user.id, page_size=1, kind="problem",
                                    processing_status="closed", now=NOW)
    assert result.total == 2 and result.items[0].id == second.id
    following = personal_feedback_page(local_db, user_id=user.id, page_size=1, page=2, kind="problem",
                                       processing_status="closed", now=NOW)
    assert following.total == 2 and following.items[0].id == first.id


def test_retention_boundary_is_inclusive_and_dates_are_utc(local_db):
    user = owner(local_db, "retention")
    boundary = report(local_db, user.id, created_at=NOW - timedelta(days=30))
    report(local_db, user.id, created_at=NOW - timedelta(days=30, microseconds=1))
    fresh = report(local_db, user.id, created_at=NOW - timedelta(minutes=1),
                   processing_status="in_progress", processing_updated_at=NOW)
    local_db.commit()
    result = personal_feedback_page(local_db, user_id=user.id,
                                    now=NOW.astimezone(timezone(timedelta(hours=3))))
    assert [row.id for row in result.items] == [fresh.id, boundary.id]
    assert result.items[0].created_at.utcoffset() == timedelta(0)
    assert result.items[0].processing_updated_at.utcoffset() == timedelta(0)
    assert local_db.scalar(select(func.count()).select_from(FeedbackReport)) == 3


def test_global_cap_is_applied_before_owner_and_status_without_prune(local_db, monkeypatch):
    user, other = owner(local_db, "cap"), owner(local_db, "cap-other")
    report(local_db, user.id, created_at=NOW - timedelta(minutes=2), processing_status="closed")
    report(local_db, other.id, created_at=NOW - timedelta(minutes=1))
    report(local_db, None, created_at=NOW)
    local_db.commit()
    monkeypatch.setattr(feedback_status, "MAX_ROWS", 2)
    result = personal_feedback_page(local_db, user_id=user.id, processing_status="closed", now=NOW)
    assert result.total == 0 and result.items == ()
    assert local_db.scalar(select(func.count()).select_from(FeedbackReport)) == 3


def test_query_only_does_not_flush_commit_or_select_attachment_and_identifiers(local_db, monkeypatch):
    user = owner(local_db, "read-only")
    row = report(local_db, user.id, comment="Сохранённый текст", input_json="synthetic-not-json",
                 request_id="synthetic-hidden-request", error_code="RECIPE_REJECTED", http_status=422)
    local_db.commit()
    local_db.execute(text("PRAGMA query_only=ON"))
    row.comment = "Несохранённое изменение"
    pending = FeedbackReport(user_id=user.id, kind="problem", comment="Не должен сохраниться")
    local_db.add(pending)
    projections = []
    def observe(execution):
        if execution.is_select:
            projections.append(set(execution.statement.selected_columns.keys()))
    event.listen(local_db, "do_orm_execute", observe)
    monkeypatch.setattr(local_db, "commit", lambda: pytest.fail("Чтение не коммитится"))
    result = personal_feedback_page(local_db, user_id=user.id, now=NOW)
    assert result.total == 1 and result.items[0].comment == "Сохранённый текст"
    assert result.items[0].input_attached is True and pending.id is None
    assert row in local_db.dirty and pending in local_db.new
    assert projections and all(not keys & {"input_json", "user_id", "request_id", "error_code", "http_status"}
                               for keys in projections)


def test_operator_change_and_deletion_are_visible_without_derived_cache(local_db):
    user, other = owner(local_db, "updates"), owner(local_db, "updates-other")
    row = report(local_db, user.id)
    other_row = report(local_db, other.id)
    local_db.commit()
    assert personal_feedback_page(local_db, user_id=user.id, now=NOW).items[0].processing_status == "new"
    feedback_status.change_feedback_status(local_db, report_id=row.id, status="in_progress", expected_status="new", now=NOW)
    local_db.commit()
    result = personal_feedback_page(local_db, user_id=user.id, now=NOW)
    assert result.items[0].processing_status == "in_progress" and result.items[0].processing_updated_at == NOW
    local_db.delete(user)
    local_db.commit()
    assert personal_feedback_page(local_db, user_id=user.id, now=NOW).total == 0
    assert personal_feedback_page(local_db, user_id=other.id, now=NOW).items[0].id == other_row.id


@pytest.mark.parametrize("values", [
    {"user_id": 0}, {"user_id": True}, {"user_id": "1"}, {"page": 0}, {"page": 5001}, {"page": True},
    {"page_size": 0}, {"page_size": 51}, {"page_size": True}, {"kind": []}, {"kind": "other"},
    {"processing_status": []}, {"processing_status": "received"}, {"now": "synthetic-private-time"},
])
def test_invalid_arguments_are_rejected_before_query(local_db, values):
    with pytest.raises(ValueError):
        personal_feedback_page(local_db, **{**dict(user_id=1, now=NOW), **values})


def test_missing_count_does_not_become_a_successful_zero(local_db, monkeypatch):
    monkeypatch.setattr(local_db, "scalar", lambda _statement: None)
    with pytest.raises(ValueError):
        personal_feedback_page(local_db, user_id=1, now=NOW)
