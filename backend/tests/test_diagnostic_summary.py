"""Сводка отказов: синтетические SQLite/PostgreSQL и CLI без Docker и рабочей БД."""
import ast
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import importlib.util
import json
from pathlib import Path
import subprocess
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, event, func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateSchema, DropSchema

from app.database import Base, engine as application_engine
from app import generation_diagnostics as diagnostics
from app.models import GenerationDiagnostic, User

NOW = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)
SCRIPT = Path(__file__).resolve().parents[2] / "scripts/generation_diagnostics.py"
SPEC = importlib.util.spec_from_file_location("diagnostic_summary_cli", SCRIPT)
cli = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(cli)


@pytest.fixture(params=("sqlite", "postgres"))
def db(request):
    if request.param == "sqlite":
        engine = create_engine("sqlite://")
        event.listen(engine, "connect", lambda connection, _: connection.execute("PRAGMA foreign_keys=ON"))
        Base.metadata.create_all(engine)
        try:
            with Session(engine, expire_on_commit=False) as session:
                yield session
        finally:
            engine.dispose()
        return
    if application_engine.dialect.name != "postgresql":
        pytest.skip("Требуется отдельная тестовая PostgreSQL")
    # Свой schema исключает влияние других интеграционных фикстур и удаляется целиком.
    schema = "diagnostic_summary_test_" + uuid4().hex
    with application_engine.connect() as connection:
        connection.execute(CreateSchema(schema))
        connection.execute(text(f'SET search_path TO "{schema}"'))
        Base.metadata.create_all(connection)
        connection.commit()
        try:
            with Session(connection, expire_on_commit=False) as session:
                yield session
        finally:
            connection.rollback()
            connection.execute(text("SET search_path TO public"))
            connection.execute(DropSchema(schema, cascade=True))
            connection.commit()


def add(db, **changes):
    options = dict(user_id=None, request_id="private-synthetic-correlation", operation="generate",
                   mode="from_products", provider="gemini", outcome="invalid_response",
                   stage="provider", reason_code="output_truncated", duration_ms=10,
                   input_snapshot={"products_text": "private-synthetic-input"},
                   now=NOW - timedelta(minutes=1))
    options.update(changes)
    return diagnostics.add_diagnostic(db, **options)


def test_counts_keep_operations_stages_modes_providers_and_http_status_separate(db):
    add(db)
    add(db)
    add(db, operation="ai_review", outcome="validation_rejected", stage="review", reason_code="review_rejected")
    add(db, mode="preferences", provider="qwen", outcome="provider_http", reason_code="provider_http",
        provider_http_status=503)
    add(db, mode="preferences", provider="qwen", outcome="provider_http", reason_code="provider_http",
        provider_http_status=429)
    add(db, outcome="success", stage="success", reason_code="none")
    db.commit()
    report = diagnostics.summarize_diagnostics(db, now=NOW)
    assert report["matched_records"] == 6 and report["retained_records"] == 6
    assert report["shown_records"] == 6 and report["other_records"] == 0
    assert report["groups_complete"] is True and len(report["groups"]) == 5
    assert report["groups"][0]["count"] == 2
    assert {row["provider_http_status"] for row in report["groups"]} == {None, 429, 503}
    assert next(row for row in report["groups"] if row["operation"] == "ai_review")["stage"] == "review"
    assert diagnostics.summarize_diagnostics(db, errors_only=True, now=NOW)["matched_records"] == 5
    exact = diagnostics.summarize_diagnostics(db, errors_only=True, outcome="invalid_response",
                                             reason_code="output_truncated", now=NOW)
    assert exact["matched_records"] == 2 and len(exact["groups"]) == 1
    assert diagnostics.summarize_diagnostics(db, outcome="timeout", now=NOW)["groups"] == []


def test_period_is_utc_half_open_and_clamps_to_retention(db):
    start = NOW - timedelta(hours=2)
    for instant in (start - timedelta(microseconds=1), start, NOW - timedelta(microseconds=1), NOW):
        add(db, now=instant)
    db.commit()
    moscow = timezone(timedelta(hours=3))
    report = diagnostics.summarize_diagnostics(db, since=start.astimezone(moscow), now=NOW)
    assert report["since_utc"] == start.isoformat()
    assert report["until_utc_exclusive"] == NOW.isoformat()
    assert report["retained_records"] == 4 and report["matched_records"] == 2
    add(db, now=NOW - timedelta(days=7))
    add(db, now=NOW - timedelta(days=7, microseconds=1))
    db.commit()
    clamped = diagnostics.summarize_diagnostics(db, since=NOW - timedelta(days=30), now=NOW)
    assert clamped["since_utc"] == (NOW - timedelta(days=7)).isoformat()
    assert clamped["retained_records"] == 5 and clamped["matched_records"] == 4


def test_global_cap_precedes_period_and_error_filters_and_matches_prune(db, monkeypatch):
    add(db, now=NOW - timedelta(days=8))
    add(db, now=NOW - timedelta(minutes=5))
    add(db, now=NOW - timedelta(minutes=4))
    add(db, now=NOW - timedelta(minutes=3))
    add(db, now=NOW - timedelta(minutes=2), outcome="success", reason_code="none")
    add(db, now=NOW - timedelta(minutes=1), outcome="success", reason_code="none")
    db.commit()
    monkeypatch.setattr(diagnostics, "MAX_ROWS", 3)
    report = diagnostics.summarize_diagnostics(db, errors_only=True, now=NOW)
    assert report["retained_records"] == 3 and report["matched_records"] == 1
    assert db.scalar(select(func.count()).select_from(GenerationDiagnostic)) == 6
    diagnostics.prune_diagnostics(db, now=NOW)
    assert diagnostics.summarize_diagnostics(db, errors_only=True, now=NOW) == report
    assert db.scalar(select(func.count()).select_from(GenerationDiagnostic)) == 3


def test_group_limit_exposes_other_count_and_ties_are_stable(db, monkeypatch):
    for outcome, copies in (("provider_http", 2), ("network", 2), ("timeout", 1)):
        for _ in range(copies):
            add(db, outcome=outcome, reason_code=outcome)
    db.commit()
    monkeypatch.setattr(diagnostics, "SUMMARY_MAX_GROUPS", 2)
    report = diagnostics.summarize_diagnostics(db, now=NOW)
    assert report["matched_records"] == 5 and report["shown_records"] == 4
    assert report["other_records"] == 1 and report["groups_complete"] is False
    assert [row["outcome"] for row in report["groups"]] == ["network", "provider_http"]
    assert diagnostics.summarize_diagnostics(db, now=NOW) == report


def test_unknown_legacy_values_collapse_before_grouping_and_never_escape(db):
    for suffix in ("one", "two"):
        db.add(GenerationDiagnostic(user_id=None, request_id="private-" + suffix,
               operation="private-" + suffix, mode="private-" + suffix, provider="private-" + suffix,
               outcome="private-" + suffix, stage="private-" + suffix, reason_code="private-" + suffix,
               input_json='{"products_text":"private input"}', occurred_at=NOW - timedelta(seconds=1)))
    db.commit()
    report = diagnostics.summarize_diagnostics(db, errors_only=True, now=NOW)
    assert report["matched_records"] == 2 and len(report["groups"]) == 1
    row = report["groups"][0]
    assert all(row[name] == "unknown" for name in cli.SUMMARY_DIMENSIONS)
    assert "private" not in json.dumps(report)
    assert not {"id", "request_id", "user_id", "input", "input_json", "registered_user"}.intersection(row)


def test_summary_is_read_only_without_input_selection_autoflush_or_commit(db):
    add(db)
    db.commit()
    db.autoflush = True
    with db.no_autoflush:
        db.execute(text("PRAGMA query_only=ON" if db.bind.dialect.name == "sqlite"
                        else "SET TRANSACTION READ ONLY"))
    pending = User(email="private-pending@example.test", password_salt="synthetic", password_hash="synthetic")
    db.add(pending)
    statements, commits = [], []
    def capture(_connection, _cursor, statement, _parameters, _context, _many):
        statements.append(statement)
    def committed(_connection):
        commits.append(True)
    event.listen(db.bind, "before_cursor_execute", capture)
    event.listen(db.bind, "commit", committed)
    try:
        report = diagnostics.summarize_diagnostics(db, now=NOW)
        assert report["matched_records"] == 1
        assert pending.id is None and pending in db.new
        assert not commits and statements and all(s.lstrip().upper().startswith("SELECT") for s in statements)
        assert all(not any(name in s for name in ("input_json", "request_id", "user_id", "email")) for s in statements)
        with db.no_autoflush, pytest.raises(DBAPIError):
            db.execute(text("UPDATE generation_diagnostics SET outcome = outcome WHERE 1=0"))
    finally:
        event.remove(db.bind, "before_cursor_execute", capture)
        event.remove(db.bind, "commit", committed)
        db.rollback()
        if db.bind.dialect.name == "sqlite":
            db.execute(text("PRAGMA query_only=OFF"))
            db.rollback()


def test_deletion_removes_owner_contribution_without_excluding_guest(db):
    user = User(email="private-summary-owner@example.test", password_salt="synthetic", password_hash="synthetic")
    db.add(user)
    db.flush()
    add(db, user_id=user.id)
    add(db)
    db.commit()
    assert diagnostics.summarize_diagnostics(db, now=NOW)["matched_records"] == 2
    db.delete(user)
    db.commit()
    report = diagnostics.summarize_diagnostics(db, now=NOW)
    assert report["matched_records"] == 1 and "private" not in json.dumps(report)


@pytest.mark.parametrize("options", [
    {"errors_only": 1}, {"errors_only": None}, {"outcome": []}, {"outcome": "private"},
    {"reason_code": True}, {"reason_code": "private"}, {"errors_only": True, "outcome": "success"},
    {"since": NOW.replace(tzinfo=None)}, {"since": "private"}, {"since": NOW},
    {"since": NOW + timedelta(seconds=1)}, {"now": NOW.replace(tzinfo=None)}, {"now": "private"},
])
def test_invalid_summary_options_stop_before_sql(db, options):
    def unexpected(*_args):
        pytest.fail("Некорректный фильтр не должен читать БД")
    event.listen(db.bind, "before_cursor_execute", unexpected)
    try:
        with pytest.raises(ValueError):
            diagnostics.summarize_diagnostics(db, **({"now": NOW} | options))
    finally:
        event.remove(db.bind, "before_cursor_execute", unexpected)


def sample_report():
    return {
        "since_utc": (NOW - timedelta(days=1)).isoformat(), "until_utc_exclusive": NOW.isoformat(),
        "retention_days": 7, "row_cap": 5000, "max_groups": 100, "retained_records": 4,
        "matched_records": 2, "shown_records": 2, "other_records": 0, "groups_complete": True,
        "filters": {"errors_only": True, "outcome": None, "reason_code": None},
        "groups": [{"operation": "generate", "mode": "from_products", "provider": "gemini",
                    "outcome": "invalid_response", "stage": "provider", "reason_code": "output_truncated",
                    "provider_http_status": None, "count": 2}],
    }


def test_cli_summary_vocabularies_match_server_and_worker_contains_no_detail_options():
    for name in cli.SUMMARY_DIMENSIONS:
        allowed = diagnostics.REASONS if name == "reason_code" else getattr(diagnostics, name.upper() + "S")
        assert set(cli.SUMMARY_DIMENSIONS[name]) == allowed
    args = cli.parse_args(["--summary", "--errors-only", "--since", "2026-12-21T15:00:00+03:00"])
    assert args.since == "2026-12-21T12:00:00+00:00"
    source = cli.remote_source(args)
    tree = ast.parse(source)
    worker = next(node.value for node in ast.walk(tree) if isinstance(node, ast.Constant)
                  and isinstance(node.value, str) and "options = json.loads" in node.value)
    assignment = next(node for node in ast.parse(worker).body
                      if isinstance(node, ast.Assign) and node.targets[0].id == "options")
    options = json.loads(ast.literal_eval(assignment.value.args[0]))
    assert options == {"summary": True, "errors_only": True, "outcome": None, "reason_code": None,
                       "since": "2026-12-21T12:00:00+00:00"}
    assert worker.index("SET TRANSACTION READ ONLY") < worker.index("ISOLATION LEVEL REPEATABLE READ")
    assert worker.index("ISOLATION LEVEL REPEATABLE READ") < worker.index("summarize_diagnostics(db")
    assert "timeout=30" in source and "commit(" not in source and "prune_" not in source


@pytest.mark.parametrize("arguments", [
    ["--summary", "--limit", "20"], ["--summary", "--offset", "0"], ["--summary", "--id", "1"],
    ["--summary", "--request-id", "synthetic"], ["--summary", "--include-input"],
    ["--since", "2026-12-21T12:00:00Z"], ["--summary", "--since", "2026-12-21T12:00:00"],
    ["--summary", "--since", "2026-02-30T12:00:00Z"], ["--summary", "--since", "2026-12-21 12:00:00Z"],
    ["--summary", "--since", "private\n2026-12-21T12:00:00Z"],
    ["--summary", "--errors-only", "--outcome", "success"],
])
def test_invalid_summary_cli_never_launches_docker(arguments, monkeypatch):
    monkeypatch.setattr(cli.subprocess, "run", lambda *a, **k: pytest.fail("Docker не нужен"))
    with pytest.raises(SystemExit) as stopped:
        cli.main(arguments)
    assert stopped.value.code == 2


def test_cli_human_json_empty_and_truncated_results(monkeypatch, capsys):
    report = sample_report()
    monkeypatch.setattr(cli, "fetch_summary", lambda args: report)
    assert cli.main(["--summary", "--errors-only", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == {"summary": report}
    assert cli.main(["--summary"]) == 0
    human = capsys.readouterr().out
    assert "не число пользователей" in human and "output_truncated" in human and "2:" in human
    report.update(groups=[], matched_records=0, shown_records=0)
    assert cli.main(["--summary"]) == 0
    assert "Совпадений нет" in capsys.readouterr().out
    report.update(groups=sample_report()["groups"], matched_records=3, shown_records=2,
                  other_records=1, groups_complete=False)
    assert cli.main(["--summary"]) == 0
    assert "в остальных 1 записей" in capsys.readouterr().out


@pytest.mark.parametrize("alter", [
    lambda v: v.update(input="private-input"),
    lambda v: v["groups"][0].update(request_id="private-request"),
    lambda v: v["groups"][0].update(reason_code="private-reason"),
    lambda v: v["groups"][0].update(count=True),
    lambda v: v["groups"][0].update(count=-1),
    lambda v: v["groups"][0].update(provider_http_status=True),
    lambda v: v["groups"].append(deepcopy(v["groups"][0])),
    lambda v: v.update(since_utc="private-date"),
    lambda v: v.update(since_utc=(NOW - timedelta(days=8)).isoformat()),
    lambda v: v.update(until_utc_exclusive=v["since_utc"]),
    lambda v: v.update(matched_records=3),
    lambda v: v.update(retained_records=1),
    lambda v: v.update(groups_complete=False),
    lambda v: v["filters"].update(reason_code="private-filter"),
    lambda v: v["filters"].update(outcome="timeout"),
    lambda v: v["groups"][0].update(outcome="success"),
])
def test_unsupported_summary_is_closed_before_human_or_json_output(alter, monkeypatch, capsys):
    report = sample_report()
    alter(report)
    monkeypatch.setattr(cli, "fetch_summary", lambda args: report)
    for arguments in (["--summary"], ["--summary", "--json"]):
        assert cli.main(arguments) == 1
        output = capsys.readouterr()
        assert not output.out and "Диагностика недоступна" in output.err
        assert "private" not in output.err


def test_summary_host_timeout_and_backend_error_do_not_leak_or_retry(monkeypatch, capsys):
    calls = []
    def run(*args, **kwargs):
        calls.append(kwargs["timeout"])
        raise subprocess.TimeoutExpired("private-command", 45)
    monkeypatch.setattr(cli.subprocess, "run", run)
    assert cli.main(["--summary"]) == 1 and calls == [45]
    assert "private" not in capsys.readouterr().err
    for result in (SimpleNamespace(returncode=1, stdout="private", stderr="private"),
                   SimpleNamespace(returncode=0, stdout='{"ok":true,"summary":[]}', stderr="private")):
        monkeypatch.setattr(cli.subprocess, "run", lambda *a, **k: result)
        assert cli.main(["--summary"]) == 1
        assert "private" not in capsys.readouterr().err
