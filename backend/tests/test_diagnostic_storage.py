"""Закрытое хранение диагностики: только синтетические данные и изолированная БД."""
from datetime import datetime, timedelta, timezone
import json

import pytest
from sqlalchemy import create_engine, event, func, select, text
from sqlalchemy.orm import Session

from app.database import Base
from app import generation_diagnostics as diagnostics
from app.models import GenerationDiagnostic, User

NOW = datetime(2026, 12, 20, 1, 0, tzinfo=timezone.utc)


@pytest.fixture
def diagnostic_db():
    engine = create_engine("sqlite://")
    event.listen(engine, "connect", lambda connection, _: connection.execute("PRAGMA foreign_keys=ON"))
    Base.metadata.create_all(engine)
    try:
        with Session(engine, autoflush=False, expire_on_commit=False) as db:
            yield db
    finally:
        engine.dispose()


def add(db, **changes):
    values = dict(user_id=None, request_id="synthetic-request", operation="generate",
                  mode="from_products", provider="gemini", outcome="validation_rejected",
                  duration_ms=123.456, input_snapshot={"products_text": "мясо рис", "equipment": ["Без нагрева"]},
                  stage="validation", reason_code="inventory_mismatch", now=NOW)
    values.update(changes)
    return diagnostics.add_diagnostic(db, **values)


def owner(db, suffix="one"):
    user = User(email="diagnostic-" + suffix + "@example.test", password_salt="synthetic", password_hash="synthetic")
    db.add(user)
    db.flush()
    return user


def count(db):
    return db.scalar(select(func.count()).select_from(GenerationDiagnostic))


def test_input_allowlist_preserves_request_and_drops_profile_credentials_response_and_headers():
    source = {
        "products_text": "мясо рис", "products": [], "description": "Сытный ужин",
        "preferences": ["неострое"], "exclusions": ["молоко"], "equipment": ["Без нагрева"],
        "request_context": "На двоих", "instruction": "Уточни количество воды",
        "difficulty_min": 2, "difficulty_max": 4, "ai_review_enabled": False,
        "headers": {"Authorization": "private-token"}, "password": "private-password", "code": "private-code",
        "profile": {"conditions": ["private-condition"]}, "health_context": ["private-health"],
        "conditions": ["private-condition"], "medications": ["private-medication"],
        "email": "private@example.test", "model_response": "private-model-output",
    }
    snapshot = diagnostics.snapshot_input(source)
    assert snapshot["products_text"] == "мясо рис"
    assert snapshot["instruction"] == "Уточни количество воды"
    assert snapshot["equipment"] == ["Без нагрева"]
    assert snapshot["truncated_fields"] == []
    assert snapshot["difficulty_min"] == 2 and snapshot["ai_review_enabled"] is False
    assert "private" not in json.dumps(snapshot)
    assert source["headers"]["Authorization"] == "private-token"


def test_free_text_is_preserved_as_input_without_claiming_anonymization():
    value = "Произвольная строка пользователя"
    assert diagnostics.snapshot_input({"request_context": value})["request_context"] == value


def test_snapshot_unicode_byte_budget_and_truncation_are_real_and_idempotent():
    source = {
        "products_text": "Я" * 4000, "description": "😀" * 1000, "instruction": "Ж" * 1000,
        "request_context": "\n" * 1000, "preferences": ["Ю" * 100] * 30,
        "exclusions": ["Ф" * 100] * 30, "products": ["Б" * 100] * 40,
        "equipment": ["К" * 80] * 12,
    }
    snapshot = diagnostics.snapshot_input(source)
    encoded = json.dumps(snapshot, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    assert len(encoded) <= diagnostics.MAX_INPUT_BYTES
    assert snapshot["truncated_fields"]
    assert set(snapshot["truncated_fields"]).issubset(diagnostics.INPUT_FIELDS)
    assert diagnostics.snapshot_input(snapshot) == snapshot
    assert len(source["products_text"]) == 4000


def test_per_field_count_length_types_and_surrogates_are_bounded_without_stringifying_objects():
    snapshot = diagnostics.snapshot_input({
        "products": ["рис" * 100] * 45, "equipment": [{"token": "private"}, "x" * 100],
        "preferences": {"password": "private"}, "description": "\ud800",
        "instruction": "x" * 1001, "difficulty_min": True, "difficulty_max": 9, "ai_review_enabled": "yes",
    })
    assert len(snapshot["products"]) == 40
    assert all(len(value) <= 100 for value in snapshot["products"])
    assert snapshot["equipment"] == ["x" * 80]
    assert snapshot["description"] == "?"
    assert len(snapshot["instruction"]) == 1000
    assert "difficulty_min" not in snapshot and "difficulty_max" not in snapshot
    assert "ai_review_enabled" not in snapshot
    assert "preferences" not in snapshot
    assert "private" not in json.dumps(snapshot)


def test_add_has_no_commit_or_automatic_prune_and_rollback_removes_it(diagnostic_db):
    commits = []
    def committed(_connection):
        commits.append(True)
    event.listen(diagnostic_db.bind, "commit", committed)
    try:
        row = add(diagnostic_db, now=NOW - timedelta(days=8))
        assert row.id is not None
        assert count(diagnostic_db) == 1
        assert not commits
        diagnostic_db.rollback()
        assert count(diagnostic_db) == 0
    finally:
        event.remove(diagnostic_db.bind, "commit", committed)


def test_known_metadata_exact_and_unknown_metadata_never_leak_raw_strings(diagnostic_db):
    good = add(diagnostic_db, outcome="provider_http", stage="provider", reason_code="provider_http",
               provider_http_status=503, app_version="20261220-test")
    assert good.provider_http_status == 503 and good.app_version == "20261220-test"
    bad = add(diagnostic_db, operation="private-operation", mode="private-mode", provider="private-provider",
              outcome="private-error", stage="private-stage", reason_code="private-reason",
              request_id="private\nid", app_version="https://private.example", provider_http_status=True,
              duration_ms=float("nan"))
    assert {bad.operation, bad.mode, bad.provider, bad.outcome, bad.stage, bad.reason_code} == {"unknown"}
    assert bad.request_id is None and bad.app_version is None and bad.provider_http_status is None
    assert bad.duration_ms is None
    assert good.duration_ms == 123.456
    assert "private" not in json.dumps(diagnostics.list_diagnostics(diagnostic_db, now=NOW))


def test_request_id_is_correlation_not_unique_identity_and_defaults_hide_owner_and_content(diagnostic_db):
    user = owner(diagnostic_db)
    one = add(diagnostic_db, user_id=user.id)
    two = add(diagnostic_db)
    diagnostic_db.commit()
    assert one.id != two.id
    rows = diagnostics.list_diagnostics(diagnostic_db, request_id="synthetic-request", now=NOW)
    assert len(rows) == 2
    assert {row["registered_user"] for row in rows} == {True, False}
    assert all("input" not in row and "input_json" not in row and "user_id" not in row for row in rows)
    assert user.email not in json.dumps(rows)
    detail = diagnostics.list_diagnostics(diagnostic_db, diagnostic_id=one.id, now=NOW)[0]
    assert detail["user_id"] == user.id and "input" not in detail
    full = diagnostics.list_diagnostics(diagnostic_db, diagnostic_id=one.id, include_input=True, now=NOW)[0]
    assert full["input"]["products_text"] == "мясо рис"
    assert full["reason_code"] == "inventory_mismatch"
    assert full["occurred_at"] == NOW.isoformat()


def test_input_requires_exact_id_and_summary_query_does_not_even_fetch_input_column(diagnostic_db):
    add(diagnostic_db)
    diagnostic_db.commit()
    with pytest.raises(ValueError):
        diagnostics.list_diagnostics(diagnostic_db, include_input=True, now=NOW)
    statements = []
    def record(_connection, _cursor, statement, _parameters, _context, _many):
        statements.append(statement)
    event.listen(diagnostic_db.bind, "before_cursor_execute", record)
    try:
        assert diagnostics.list_diagnostics(diagnostic_db, now=NOW)
        assert statements and all("input_json" not in statement for statement in statements)
    finally:
        event.remove(diagnostic_db.bind, "before_cursor_execute", record)


def test_logical_retention_matches_prune_including_global_cap_before_filters(diagnostic_db, monkeypatch):
    user = owner(diagnostic_db)
    stale = add(diagnostic_db, now=NOW - timedelta(days=8))
    cutoff = add(diagnostic_db, now=NOW - timedelta(days=7), user_id=user.id)
    older = add(diagnostic_db, now=NOW - timedelta(minutes=2), request_id="older")
    latest = add(diagnostic_db, now=NOW - timedelta(minutes=1))
    diagnostic_db.commit()
    monkeypatch.setattr(diagnostics, "MAX_ROWS", 2)
    before = diagnostics.list_diagnostics(diagnostic_db, now=NOW)
    assert [row["id"] for row in before] == [latest.id, older.id]
    assert diagnostics.list_diagnostics(diagnostic_db, diagnostic_id=cutoff.id, now=NOW) == []
    assert count(diagnostic_db) == 4
    diagnostics.prune_diagnostics(diagnostic_db, now=NOW)
    assert diagnostics.list_diagnostics(diagnostic_db, now=NOW) == before
    assert count(diagnostic_db) == 2
    assert stale.id not in {row["id"] for row in before}


def test_cutoff_includes_exact_seven_days_and_tied_timestamps_order_by_id(diagnostic_db):
    first = add(diagnostic_db, now=NOW - timedelta(days=7))
    second = add(diagnostic_db, now=NOW - timedelta(days=7))
    add(diagnostic_db, now=NOW - timedelta(days=7, microseconds=1))
    diagnostic_db.commit()
    assert [row["id"] for row in diagnostics.list_diagnostics(diagnostic_db, now=NOW)] == [second.id, first.id]
    assert [row["id"] for row in diagnostics.list_diagnostics(diagnostic_db, limit=1, offset=1, now=NOW)] == [first.id]


def test_select_only_path_under_actual_query_only_and_pending_state_does_not_autoflush(diagnostic_db):
    add(diagnostic_db)
    diagnostic_db.commit()
    pending = User(email="pending@example.test", password_salt="synthetic", password_hash="synthetic")
    diagnostic_db.add(pending)
    diagnostic_db.autoflush = True
    # Включение query_only не должно само flush pending ORM-объект.
    with diagnostic_db.no_autoflush:
        diagnostic_db.execute(text("PRAGMA query_only=ON"))
    assert pending.id is None and pending in diagnostic_db.new
    try:
        assert diagnostics.list_diagnostics(diagnostic_db, now=NOW)
        assert pending.id is None and pending in diagnostic_db.new
    finally:
        diagnostic_db.rollback()
        diagnostic_db.execute(text("PRAGMA query_only=OFF"))
        diagnostic_db.rollback()


def test_delete_account_cascades_and_explicit_forget_keeps_other_owner_and_guest(diagnostic_db):
    first, second = owner(diagnostic_db, "first"), owner(diagnostic_db, "second")
    add(diagnostic_db, user_id=first.id)
    add(diagnostic_db, user_id=second.id)
    guest = add(diagnostic_db)
    diagnostic_db.commit()
    diagnostic_db.delete(first)
    diagnostic_db.commit()
    assert count(diagnostic_db) == 2
    diagnostics.forget_diagnostics(diagnostic_db, second.id)
    assert count(diagnostic_db) == 1
    assert diagnostics.list_diagnostics(diagnostic_db, now=NOW)[0]["id"] == guest.id
    diagnostic_db.rollback()
    assert count(diagnostic_db) == 2


@pytest.mark.parametrize("options", [
    {"limit": 0}, {"limit": 101}, {"limit": True}, {"offset": -1},
    {"diagnostic_id": 0}, {"diagnostic_id": True}, {"request_id": "bad\nid"},
])
def test_query_options_are_closed(diagnostic_db, options):
    with pytest.raises(ValueError):
        diagnostics.list_diagnostics(diagnostic_db, now=NOW, **options)
