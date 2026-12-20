"""Настоящие блокировки PostgreSQL: два оператора, rollback и удаление обращения."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import json
from queue import Queue
import time
from uuid import uuid4

import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

from app.database import engine
from app.feedback_status import (
    FeedbackNotFound, FeedbackStatusConflict, change_feedback_status,
)
from app.models import FeedbackReport, utc_now


pytestmark = pytest.mark.skipif(
    engine.dialect.name != "postgresql",
    reason="Нужна отдельная синтетическая PostgreSQL с настоящими блокировками строк.",
)


def limited_session():
    db = Session(engine, expire_on_commit=False)
    db.execute(text("SET LOCAL lock_timeout = '5000ms'"))
    db.execute(text("SET LOCAL statement_timeout = '8000ms'"))
    return db


@pytest.fixture
def reports():
    marker = uuid4().hex
    moment = utc_now()
    values = {
        "kind": "problem",
        "comment": "Синтетическое обращение " + marker,
        "input_json": json.dumps({"products_text": "синтетический скрытый ввод"}),
        "created_at": moment,
    }
    with limited_session() as seed:
        selected = FeedbackReport(**values)
        other = FeedbackReport(kind="feedback", comment="Другое синтетическое обращение " + marker,
                               created_at=moment)
        seed.add_all([selected, other])
        seed.commit()
        identifiers = [selected.id, other.id]
    try:
        yield {"selected": identifiers[0], "other": identifiers[1], "moment": moment,
               "original": (values["kind"], values["comment"], values["input_json"], moment)}
    finally:
        # Удаляются ровно две собственные строки; общая очистка таблиц не нужна.
        with limited_session() as cleanup:
            cleanup.execute(delete(FeedbackReport).where(FeedbackReport.id.in_(identifiers)))
            cleanup.commit()


def wait_for_real_block(waiting_pid, owner_pid):
    """Проверяет фактическое ожидание БД, а не только начало Python-потока."""
    deadline = time.monotonic() + 3
    with limited_session() as observer:
        while time.monotonic() < deadline:
            blocked = observer.scalar(text(
                "SELECT :owner = ANY(pg_blocking_pids(:waiting))"
            ), {"owner": owner_pid, "waiting": waiting_pid})
            if blocked:
                return
            time.sleep(0.02)
    pytest.fail("Второй оператор не дошёл до настоящего ожидания блокировки строки")


def update_in_worker(record, target, moment, pid_queue):
    with limited_session() as db:
        pid_queue.put(db.scalar(text("SELECT pg_backend_pid()")), timeout=3)
        try:
            result = change_feedback_status(
                db, report_id=record, status=target, expected_status="new", now=moment,
            )
        except FeedbackStatusConflict as error:
            db.rollback()
            return ("conflict", error.current_status)
        except FeedbackNotFound:
            db.rollback()
            return ("not_found",)
        db.commit()
        return result


def assert_original_content_and_other_row(reports, status, changed_at):
    with limited_session() as db:
        selected = db.get(FeedbackReport, reports["selected"])
        assert selected is not None
        assert (selected.kind, selected.comment, selected.input_json, selected.created_at) == reports["original"]
        assert (selected.processing_status, selected.processing_updated_at) == (status, changed_at)
        other = db.get(FeedbackReport, reports["other"])
        assert other is not None and other.processing_status == "new"
        assert other.processing_updated_at is None


@pytest.mark.parametrize("second_target", ["in_progress", "closed"])
def test_waiting_operator_sees_committed_status_without_lost_update_or_timestamp_reset(
    reports, second_target,
):
    first_time = reports["moment"] + timedelta(seconds=1)
    retry_time = first_time + timedelta(minutes=10)
    pid_queue = Queue(maxsize=1)
    with limited_session() as first:
        first_pid = first.scalar(text("SELECT pg_backend_pid()"))
        result = change_feedback_status(
            first, report_id=reports["selected"], status="in_progress",
            expected_status="new", now=first_time,
        )
        assert result.changed is True
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(update_in_worker, reports["selected"], second_target, retry_time, pid_queue)
            try:
                wait_for_real_block(pid_queue.get(timeout=3), first_pid)
                first.commit()
                second = pending.result(timeout=12)
            finally:
                # При дефекте сначала снимаем свою блокировку, затем дожидаемся потока.
                first.rollback()
    if second_target == "in_progress":
        assert second.changed is False and second.processing_status == "in_progress"
        assert second.processing_updated_at == first_time
    else:
        assert second == ("conflict", "in_progress")
    assert_original_content_and_other_row(reports, "in_progress", first_time)


def test_rollback_of_first_operator_allows_waiting_operator_to_apply_its_change(reports):
    first_time = reports["moment"] + timedelta(seconds=1)
    second_time = first_time + timedelta(seconds=1)
    pid_queue = Queue(maxsize=1)
    with limited_session() as first:
        first_pid = first.scalar(text("SELECT pg_backend_pid()"))
        assert change_feedback_status(
            first, report_id=reports["selected"], status="in_progress",
            expected_status="new", now=first_time,
        ).changed
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(update_in_worker, reports["selected"], "closed", second_time, pid_queue)
            try:
                wait_for_real_block(pid_queue.get(timeout=3), first_pid)
                first.rollback()
                second = pending.result(timeout=12)
            finally:
                first.rollback()
    assert second.changed is True and second.processing_status == "closed"
    assert second.processing_updated_at == second_time
    assert_original_content_and_other_row(reports, "closed", second_time)


def test_waiting_status_update_cannot_restore_an_already_deleted_report(reports):
    pid_queue = Queue(maxsize=1)
    with limited_session() as deleting:
        deleting_pid = deleting.scalar(text("SELECT pg_backend_pid()"))
        deleting.execute(delete(FeedbackReport).where(FeedbackReport.id == reports["selected"]))
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(update_in_worker, reports["selected"], "closed",
                                  reports["moment"] + timedelta(seconds=1), pid_queue)
            try:
                wait_for_real_block(pid_queue.get(timeout=3), deleting_pid)
                deleting.commit()
                assert pending.result(timeout=12) == ("not_found",)
            finally:
                deleting.rollback()
    with limited_session() as db:
        assert db.get(FeedbackReport, reports["selected"]) is None
        other = db.get(FeedbackReport, reports["other"])
        assert other is not None and other.processing_status == "new"
        assert other.processing_updated_at is None
