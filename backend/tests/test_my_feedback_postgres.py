"""Настоящая PostgreSQL: READ ONLY, изоляция и изменение статуса в другой сессии."""

from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import delete, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app import feedback_status
from app.database import engine
from app.models import FeedbackReport, User, utc_now
from app.my_feedback import personal_feedback_page

pytestmark = pytest.mark.skipif(engine.dialect.name != "postgresql", reason="Требуется отдельная тестовая PostgreSQL")


def make_owner(db):
    user = User(email=f"my-feedback-pg-{uuid4().hex}@example.test", password_salt="synthetic", password_hash="synthetic")
    db.add(user)
    db.flush()
    return user.id


def make_report(db, user_id, now, **changes):
    values = dict(user_id=user_id, kind="problem", comment="Синтетическое обращение", created_at=now,
                  processing_status="new", processing_updated_at=None)
    values.update(changes)
    row = FeedbackReport(**values)
    db.add(row)
    db.flush()
    return row.id


def cleanup(db, user_ids, guest_ids=()):
    db.rollback()
    db.execute(delete(FeedbackReport).where(FeedbackReport.id.in_(guest_ids)))
    db.execute(delete(User).where(User.id.in_(user_ids)))
    db.commit()


def test_read_only_transaction_returns_only_owner_and_rejects_write():
    with Session(engine, expire_on_commit=False) as db:
        now = utc_now()
        user_ids, guest_ids = [], []
        try:
            owner, other = make_owner(db), make_owner(db)
            user_ids.extend((owner, other))
            wanted = make_report(db, owner, now, input_json="synthetic-private-input")
            make_report(db, other, now, comment="synthetic-foreign-comment")
            guest_ids.append(make_report(db, None, now, comment="synthetic-guest-comment"))
            db.commit()
            db.execute(text("SET TRANSACTION READ ONLY"))
            db.execute(text("SET LOCAL statement_timeout = '5s'"))
            result = personal_feedback_page(db, user_id=owner, now=now)
            assert result.total == 1 and [row.id for row in result.items] == [wanted]
            assert result.items[0].input_attached is True
            assert result.items[0].created_at.utcoffset() == timedelta(0)
            assert not hasattr(result.items[0], "input_json") and not hasattr(result.items[0], "user_id")
            with pytest.raises(DBAPIError) as failure:
                db.execute(update(FeedbackReport).where(FeedbackReport.id == wanted).values(comment="Не должно записаться"))
            assert failure.value.orig.sqlstate == "25006"
        finally:
            cleanup(db, user_ids, guest_ids)


def test_other_session_status_commit_and_delete_are_visible_without_cached_model():
    with Session(engine, expire_on_commit=False) as setup:
        now = utc_now()
        user_ids = []
        try:
            owner = make_owner(setup)
            user_ids.append(owner)
            report_id = make_report(setup, owner, now)
            setup.commit()
            with Session(engine) as reader, Session(engine) as operator:
                assert personal_feedback_page(reader, user_id=owner, now=now).items[0].processing_status == "new"
                change = feedback_status.change_feedback_status(operator, report_id=report_id, status="in_progress",
                                                                 expected_status="new", now=now)
                assert change.changed
                operator.commit()
                current = personal_feedback_page(reader, user_id=owner, now=now).items[0]
                assert current.processing_status == "in_progress" and current.processing_updated_at == now
                operator.execute(delete(FeedbackReport).where(FeedbackReport.id == report_id))
                operator.commit()
                empty = personal_feedback_page(reader, user_id=owner, now=now)
                assert empty.total == 0 and empty.items == ()
        finally:
            cleanup(setup, user_ids)


def test_postgres_filters_retention_and_global_cap_before_owner(monkeypatch):
    with Session(engine, expire_on_commit=False) as db:
        now = utc_now()
        user_ids, guest_ids = [], []
        try:
            owner, other = make_owner(db), make_owner(db)
            user_ids.extend((owner, other))
            make_report(db, owner, now - timedelta(days=30, microseconds=1), processing_status="closed")
            edge = make_report(db, owner, now - timedelta(days=30), processing_status="closed")
            newest = make_report(db, owner, now, processing_status="closed")
            db.commit()
            result = personal_feedback_page(db, user_id=owner, now=now, kind="problem", processing_status="closed", page_size=1, page=2)
            assert result.total == 2 and result.items[0].id == edge
            make_report(db, other, now + timedelta(seconds=1))
            guest_ids.append(make_report(db, None, now + timedelta(seconds=2)))
            db.commit()
            monkeypatch.setattr(feedback_status, "MAX_ROWS", 2)
            limited = personal_feedback_page(db, user_id=owner, now=now, processing_status="closed")
            assert limited.total == 0 and limited.items == ()
            assert db.get(FeedbackReport, newest) is not None
        finally:
            cleanup(db, user_ids, guest_ids)
