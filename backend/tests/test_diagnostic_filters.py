"""Поиск отказов: реальный SQL на синтетике, без внешнего API и рабочей базы."""
import ast
from datetime import datetime, timedelta, timezone
import importlib.util
import json
from pathlib import Path

import pytest
from sqlalchemy import create_engine, event, func, select, text
from sqlalchemy.orm import Session

from app.database import Base
from app import generation_diagnostics as diagnostics
from app.models import GenerationDiagnostic, User

NOW = datetime(2026, 12, 20, 15, 0, tzinfo=timezone.utc)
SCRIPT = Path(__file__).resolve().parents[2] / "scripts/generation_diagnostics.py"
SPEC = importlib.util.spec_from_file_location("diagnostic_filter_cli", SCRIPT)
cli = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(cli)


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    try:
        with Session(engine, expire_on_commit=False) as session:
            yield session
    finally:
        engine.dispose()


def add(db, **changes):
    values = dict(user_id=None, request_id="synthetic-filter", operation="generate",
                  mode="from_products", provider="gemini", outcome="invalid_response",
                  stage="provider", reason_code="output_truncated", duration_ms=10,
                  input_snapshot={"products_text": "синтетический скрытый ввод"}, now=NOW)
    values.update(changes)
    return diagnostics.add_diagnostic(db, **values)


def ids(rows):
    return [row["id"] for row in rows]


def test_errors_and_reason_are_applied_before_pagination(db):
    old_error = add(db, now=NOW - timedelta(minutes=5))
    newer_error = add(db, now=NOW - timedelta(minutes=4))
    add(db, now=NOW - timedelta(minutes=3), reason_code="provider_empty_text")
    add(db, now=NOW - timedelta(minutes=2), outcome="refused", reason_code="model_refusal")
    for minutes in (1, 0):
        add(db, now=NOW - timedelta(minutes=minutes), outcome="success", reason_code="none")
    db.commit()
    page = diagnostics.list_diagnostics(db, errors_only=True, reason_code="output_truncated",
                                        limit=1, offset=1, now=NOW)
    assert ids(page) == [old_error.id]
    assert ids(diagnostics.list_diagnostics(db, reason_code="output_truncated", limit=1, now=NOW)) == [newer_error.id]
    assert len(diagnostics.list_diagnostics(db, errors_only=True, now=NOW)) == 4
    assert len(diagnostics.list_diagnostics(db, outcome="invalid_response", now=NOW)) == 3


def test_filters_intersect_with_correlation_and_exact_id_without_disclosing_other_records(db):
    selected = add(db, request_id="synthetic-selected")
    add(db, request_id="synthetic-other")
    db.commit()
    filters = dict(errors_only=True, outcome="invalid_response", reason_code="output_truncated",
                   request_id="synthetic-selected", now=NOW)
    assert ids(diagnostics.list_diagnostics(db, **filters)) == [selected.id]
    detail = diagnostics.list_diagnostics(db, diagnostic_id=selected.id, include_input=True, **filters)
    assert detail[0]["input"]["products_text"] == "синтетический скрытый ввод"
    assert diagnostics.list_diagnostics(db, diagnostic_id=selected.id, reason_code="provider_empty_text", now=NOW) == []
    assert diagnostics.list_diagnostics(db, diagnostic_id=selected.id, request_id="synthetic-other", now=NOW) == []


def test_global_retention_and_cap_stay_before_filters_and_match_prune(db, monkeypatch):
    add(db, now=NOW - timedelta(days=8))
    add(db, now=NOW - timedelta(days=7))
    add(db, now=NOW - timedelta(minutes=4))
    latest = add(db, now=NOW - timedelta(minutes=3))
    add(db, now=NOW - timedelta(minutes=2), outcome="success", reason_code="none")
    add(db, now=NOW - timedelta(minutes=1), outcome="success", reason_code="none")
    db.commit()
    monkeypatch.setattr(diagnostics, "MAX_ROWS", 3)
    before = diagnostics.list_diagnostics(db, errors_only=True, reason_code="output_truncated", now=NOW)
    assert ids(before) == [latest.id]
    assert db.scalar(select(func.count()).select_from(GenerationDiagnostic)) == 6
    diagnostics.prune_diagnostics(db, now=NOW)
    assert diagnostics.list_diagnostics(db, errors_only=True, reason_code="output_truncated", now=NOW) == before
    assert db.scalar(select(func.count()).select_from(GenerationDiagnostic)) == 3


def test_cutoff_and_tied_timestamps_keep_inclusive_boundary_and_stable_pages(db):
    first = add(db, now=NOW - timedelta(days=7))
    second = add(db, now=NOW - timedelta(days=7))
    add(db, now=NOW - timedelta(days=7, microseconds=1))
    db.commit()
    assert ids(diagnostics.list_diagnostics(db, errors_only=True, limit=1, now=NOW)) == [second.id]
    assert ids(diagnostics.list_diagnostics(db, errors_only=True, limit=1, offset=1, now=NOW)) == [first.id]


def test_unknown_outcome_is_visible_in_errors_and_success_filter_still_works(db):
    unknown = add(db, outcome="unknown", reason_code="unknown")
    success = add(db, outcome="success", reason_code="none")
    db.commit()
    assert ids(diagnostics.list_diagnostics(db, errors_only=True, now=NOW)) == [unknown.id]
    assert ids(diagnostics.list_diagnostics(db, outcome="success", now=NOW)) == [success.id]
    assert len(diagnostics.list_diagnostics(db, now=NOW)) == 2
    assert diagnostics.list_diagnostics(db, outcome="timeout", now=NOW) == []


def test_filtered_summary_is_select_only_without_fetching_input_or_flushing_pending_state(db):
    user = User(email="synthetic-filters@example.test", password_salt="synthetic", password_hash="synthetic")
    db.add(user)
    db.flush()
    add(db, user_id=user.id)
    db.commit()
    pending = User(email="synthetic-pending@example.test", password_salt="synthetic", password_hash="synthetic")
    db.add(pending)
    with db.no_autoflush:
        db.execute(text("PRAGMA query_only=ON"))
    statements = []
    def capture(_connection, _cursor, statement, _parameters, _context, _many):
        statements.append(statement)
    event.listen(db.bind, "before_cursor_execute", capture)
    try:
        rows = diagnostics.list_diagnostics(db, errors_only=True, outcome="invalid_response",
                                            reason_code="output_truncated", now=NOW)
        assert len(rows) == 1 and rows[0]["registered_user"] is True
        assert pending.id is None and pending in db.new
        assert statements and all(s.lstrip().upper().startswith("SELECT") for s in statements)
        assert all("input_json" not in s for s in statements)
        assert not {"input", "input_json", "user_id", "email"}.intersection(rows[0])
        assert "синтетический скрытый ввод" not in json.dumps(rows, ensure_ascii=False)
    finally:
        event.remove(db.bind, "before_cursor_execute", capture)
        db.rollback()
        db.execute(text("PRAGMA query_only=OFF"))
        db.rollback()


@pytest.mark.parametrize("options", [
    {"errors_only": 1}, {"errors_only": "true"}, {"errors_only": None},
    {"outcome": "not_a_known_outcome"}, {"outcome": True}, {"outcome": []},
    {"reason_code": "not_a_known_reason"}, {"reason_code": True}, {"reason_code": []},
    {"errors_only": True, "outcome": "success"}, {"errors_only": True, "include_input": True},
])
def test_invalid_filters_stop_before_sql(db, options):
    def unexpected(*_args):
        pytest.fail("Некорректный фильтр не должен обращаться к БД")
    event.listen(db.bind, "before_cursor_execute", unexpected)
    try:
        with pytest.raises(ValueError):
            diagnostics.list_diagnostics(db, now=NOW, **options)
    finally:
        event.remove(db.bind, "before_cursor_execute", unexpected)


def test_cli_vocabularies_match_server_and_every_reason_can_be_queried(db):
    assert set(cli.OUTCOME_FILTERS) == diagnostics.OUTCOMES
    assert set(cli.REASON_FILTERS) == diagnostics.REASONS
    records = {reason: add(db, reason_code=reason) for reason in diagnostics.REASONS}
    db.commit()
    for reason, record in records.items():
        assert ids(diagnostics.list_diagnostics(db, reason_code=reason, now=NOW)) == [record.id]
        assert cli.parse_args(["--reason", reason]).reason_code == reason
    for outcome in diagnostics.OUTCOMES:
        assert cli.parse_args(["--outcome", outcome]).outcome == outcome


def worker_options(args):
    supervisor = ast.parse(cli.remote_source(args))
    worker = next(node.value for node in ast.walk(supervisor)
                  if isinstance(node, ast.Constant) and isinstance(node.value, str)
                  and "from app.generation_diagnostics import list_diagnostics" in node.value)
    assignment = next(node for node in ast.parse(worker).body
                      if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name)
                      and node.targets[0].id == "options")
    return json.loads(ast.literal_eval(assignment.value.args[0]))


def test_cli_transfers_filters_and_pagination_to_worker_with_default_privacy():
    args = cli.parse_args(["--errors-only", "--outcome", "invalid_response", "--reason", "output_truncated",
                           "--request-id", "synthetic-request", "--limit", "3", "--offset", "2", "--json"])
    assert worker_options(args) == dict(limit=3, offset=2, request_id="synthetic-request", diagnostic_id=None,
                                        include_input=False, errors_only=True, outcome="invalid_response",
                                        reason_code="output_truncated")
    default = worker_options(cli.parse_args([]))
    assert default["errors_only"] is False and default["outcome"] is None and default["reason_code"] is None
    source = cli.remote_source(args)
    assert "SET TRANSACTION READ ONLY" in source and "timeout=30" in source
    assert "statement_timeout" in source and "lock_timeout" in source
    assert "commit(" not in source and "prune_" not in source


@pytest.mark.parametrize("arguments", [
    ["--reason", "unknown-free-text"], ["--outcome", "unknown-free-text"],
    ["--errors-only", "--outcome", "success"], ["--errors-only", "--include-input"],
])
def test_cli_invalid_filters_never_launch_docker(arguments, monkeypatch):
    monkeypatch.setattr(cli.subprocess, "run", lambda *a, **k: pytest.fail("Docker не нужен"))
    with pytest.raises(SystemExit) as stopped:
        cli.main(arguments)
    assert stopped.value.code == 2


def test_cli_json_empty_result_is_not_reported_as_failure(monkeypatch, capsys):
    calls = []
    def fetch(args):
        calls.append((args.errors_only, args.reason_code))
        return []
    monkeypatch.setattr(cli, "fetch_records", fetch)
    assert cli.main(["--errors-only", "--reason", "output_truncated", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == {"records": [], "retention_days": 7}
    assert calls == [(True, "output_truncated")]
