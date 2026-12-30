"""Общие счётчики, CLI и настоящий SELECT-only путь штатной агрегации."""
import ast
import asyncio
from datetime import datetime, timedelta, timezone
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, event, func, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app import operation_metrics
from app.database import Base, engine as configured_engine
from app.generator import DemoRecipeGenerator
from app.models import OperationMetric, ProductActivity, Profile, Recipe, User
from app.operation_report import operation_report
from app.product_activity import add_activity

NOW = datetime(2026, 12, 19, 12, tzinfo=timezone.utc)
ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("smartbite_operation_stats_tested", ROOT / "scripts/operation_stats.py")
stats = importlib.util.module_from_spec(spec)
spec.loader.exec_module(stats)


@pytest.fixture
def stats_db():
    engine = create_engine("sqlite://")
    event.listen(engine, "connect", lambda connection, _: connection.execute("PRAGMA foreign_keys=ON"))
    Base.metadata.create_all(engine)
    try:
        with Session(engine, autoflush=False, expire_on_commit=False) as db:
            yield db
    finally:
        engine.dispose()


def metric(**changes):
    values = dict(operation="generate", mode="from_products", provider="demo", outcome="success",
        occurred_at=NOW - timedelta(hours=2), duration_ms=12.345, calls=1, attempts=1, finished_attempts=1,
        http_429=0, http_503=0, recovered_request=False, input_token_calls=0, output_token_calls=0,
        input_tokens=None, output_tokens=None, thought_tokens=None, total_tokens=None, difficulty=2, equipment="pot")
    values.update(changes)
    return OperationMetric(**values)


def seed(db):
    user = User(email="stats-synthetic@example.test", password_salt="synthetic", password_hash="synthetic",
                profile=Profile(collect_statistics=False))
    db.add(user)
    db.flush()
    recipe = Recipe(user_id=user.id, title="Синтетический рис", mode="from_products",
                    ingredients=[{"name": "рис", "quantity": "100 г"}], steps=["Сварите рис"])
    db.add(recipe)
    db.flush()
    db.add_all([
        metric(input_tokens=0, input_token_calls=1),
        metric(user_id=user.id, occurred_at=NOW - timedelta(hours=1), presented_at=NOW - timedelta(minutes=30)),
        metric(user_id=user.id, occurred_at=NOW - timedelta(days=91), presented_at=NOW - timedelta(minutes=20)),
        ProductActivity(user_id=user.id, recipe_id=recipe.id, occurred_at=NOW - timedelta(hours=1),
                        event_type="rated", taste_score=4, liked=True),
        ProductActivity(user_id=user.id, recipe_id=recipe.id, occurred_at=NOW - timedelta(days=91),
                        event_type="saved"),
    ])
    db.commit()
    return user, recipe


def count(db, model):
    return db.scalar(select(func.count()).select_from(model))


def test_readonly_path_really_works_under_sqlite_query_only_without_commit_or_mutation(stats_db):
    seed(stats_db)
    stats_db.execute(text("PRAGMA query_only=ON"))
    statements, commits = [], []
    def record(_connection, _cursor, statement, _parameters, _context, _many):
        statements.append(statement)
    def commit(_connection):
        commits.append(True)
    event.listen(stats_db.bind, "before_cursor_execute", record)
    event.listen(stats_db.bind, "commit", commit)
    try:
        report = operation_report(stats_db, "today", "UTC", now=NOW, cleanup=False)
        assert report.totals.requests == 2
        assert report.totals.input_tokens == 0 and report.totals.output_tokens is None
        assert report.product_activity.presented == 1
        assert report.repeat_presentations.one_or_more == 1
        assert report.repeat_presentations.two_or_more == 0
        assert report.product_activity.rated == 1 and report.product_activity.taste.mean == 4
        assert report.first_record_at == NOW - timedelta(hours=2)
        assert count(stats_db, OperationMetric) == 3 and count(stats_db, ProductActivity) == 2
        assert not commits and statements
        assert all(statement.lstrip().upper().startswith("SELECT") for statement in statements)
    finally:
        event.remove(stats_db.bind, "before_cursor_execute", record)
        event.remove(stats_db.bind, "commit", commit)
        stats_db.rollback()
        stats_db.execute(text("PRAGMA query_only=OFF"))
        stats_db.rollback()


def test_readonly_retention_matches_default_cleanup_including_stale_presentation_and_global_cap(stats_db, monkeypatch):
    user, recipe = seed(stats_db)
    for minutes in (30, 15):
        stats_db.add(metric(user_id=user.id, occurred_at=NOW - timedelta(minutes=minutes)))
        stats_db.add(ProductActivity(user_id=user.id, recipe_id=recipe.id,
            occurred_at=NOW - timedelta(minutes=minutes), event_type="saved"))
    stats_db.commit()
    monkeypatch.setattr(operation_metrics, "MAX_ROWS", 2)
    readonly = operation_report(stats_db, "today", "UTC", now=NOW, cleanup=False)
    assert count(stats_db, OperationMetric) == 5 and count(stats_db, ProductActivity) == 4
    assert readonly.first_record_at == NOW - timedelta(minutes=30)
    assert readonly.repeat_presentations.one_or_more == 0
    cleaned = operation_report(stats_db, "today", "UTC", now=NOW)
    assert readonly.model_dump() == cleaned.model_dump()
    assert count(stats_db, OperationMetric) == count(stats_db, ProductActivity) == 2


def test_cutoff_is_inclusive_for_first_record_and_presented_even_outside_request_period(stats_db):
    cutoff = NOW - timedelta(days=90)
    stats_db.add_all([
        metric(occurred_at=cutoff, presented_at=NOW - timedelta(minutes=1)),
        metric(occurred_at=cutoff - timedelta(microseconds=1), presented_at=NOW - timedelta(minutes=2)),
    ])
    stats_db.commit()
    readonly = operation_report(stats_db, "today", "UTC", now=NOW, cleanup=False)
    assert readonly.first_record_at == cutoff and readonly.totals.requests == 0
    assert readonly.product_activity.presented == 1
    assert readonly.model_dump() == operation_report(stats_db, "today", "UTC", now=NOW).model_dump()


def test_default_path_keeps_housekeeping_and_commit(stats_db):
    seed(stats_db)
    commits = []
    def committed(_connection):
        commits.append(True)
    event.listen(stats_db.bind, "commit", committed)
    try:
        operation_report(stats_db, "today", "UTC", now=NOW)
        assert commits == [True]
        assert count(stats_db, OperationMetric) == 2 and count(stats_db, ProductActivity) == 1
    finally:
        event.remove(stats_db.bind, "commit", committed)


def test_late_metric_and_activity_do_not_recreate_deleted_account_data_or_break_result(stats_db):
    user, recipe = seed(stats_db)
    stale_user, stale_recipe = SimpleNamespace(id=user.id), SimpleNamespace(id=recipe.id)
    stats_db.delete(user)
    stats_db.commit()
    trace = operation_metrics.Trace("generate", "from_products", "demo")
    trace.finish("success")
    command = SimpleNamespace(mode="from_products", difficulty=None, equipment=[])
    assert operation_metrics._persist(stats_db, stale_user, trace, command) is None
    add_activity(stats_db, stale_user, stale_recipe, "saved")
    stats_db.commit()
    class Runner:
        async def run(self, *_):
            return "checked-result"
    receipt = operation_metrics.PresentationReceipt()
    value = asyncio.run(operation_metrics.measured_run(stats_db, stale_user, Runner(), lambda: None,
        command, DemoRecipeGenerator(), None, receipt=receipt))
    assert value == "checked-result" and receipt.value is None
    assert stats_db.scalar(select(OperationMetric.id).where(OperationMetric.user_id == stale_user.id)) is None
    assert count(stats_db, ProductActivity) == 0


@pytest.mark.skipif(configured_engine.dialect.name != "postgresql", reason="Нужна изолированная PostgreSQL")
def test_actual_postgres_read_only_transaction_accepts_report_and_rejects_writes():
    with Session(configured_engine, autoflush=False) as db:
        db.execute(text("SET TRANSACTION READ ONLY"))
        report = operation_report(db, "today", "UTC", cleanup=False)
        assert report.totals.requests >= 0
        with pytest.raises(SQLAlchemyError):
            db.execute(text("DELETE FROM operation_metrics WHERE false"))
        db.rollback()


def test_cli_command_is_only_exec_with_all_three_production_compose_files():
    command = stats.compose_command()
    assert command[-5:] == ["exec", "-T", "backend", "python", "-"]
    files = [command[index + 1] for index, value in enumerate(command) if value == "-f"]
    assert files == ["/opt/smartbite/compose.production.yaml", "/opt/smartbite/deploy/compose.egress.yaml",
                     "/opt/smartbite/deploy/compose.release.yaml"]
    assert command[command.index("--env-file") + 1] == "/opt/smartbite/.env.production"
    assert command[command.index("-p") + 1] == "smartbite"
    assert not set(command) & {"up", "down", "restart", "build", "config", "run"}


def test_cli_arguments_defaults_and_json_custom_period():
    defaults = stats.parse_args([])
    assert (defaults.period, defaults.timezone, defaults.format) == ("7d", "Europe/Moscow", "human")
    custom = stats.parse_args(["--period", "custom", "--start", "2026-12-01", "--end", "2026-12-19", "--tz", "UTC", "--json"])
    assert custom.format == "json" and custom.timezone == "UTC"


@pytest.mark.parametrize("argv", [
    ["--period", "bad"], ["--period", "custom"], ["--start", "2026-12-01"],
    ["--period", "custom", "--start", "2026-12-19", "--end", "2026-12-01"],
    ["--period", "custom", "--start", "2026-02-30", "--end", "2026-12-01"],
    ["--tz", "Bad/Zone"], ["--format", "bad"],
])
def test_cli_rejects_invalid_args_before_compose(argv, monkeypatch):
    monkeypatch.setattr(stats.subprocess, "run", lambda *_args, **_kwargs: pytest.fail("Docker не должен запускаться"))
    with pytest.raises(SystemExit) as caught:
        stats.main(argv)
    assert caught.value.code == 2


def test_stdin_script_uses_stock_session_read_only_and_shared_cleanup_false():
    source = stats.remote_source(stats.parse_args(["--period", "today", "--tz", "UTC"]))
    ast.parse(source)
    assert "SessionLocal()" in source and "SET TRANSACTION READ ONLY" in source and "cleanup=False" in source
    assert "SET LOCAL statement_timeout" in source
    assert ".commit(" not in source and "prune_metrics(" not in source
    assert "getenv" not in source and "os.environ" not in source
    assert "SMTP" not in source and "GEMINI" not in source


def test_cli_json_preserves_unknown_and_known_zero_and_uses_bounded_subprocess(stats_db, monkeypatch, capsys):
    seed(stats_db)
    value = operation_report(stats_db, "today", "UTC", now=NOW, cleanup=False).model_dump(mode="json")
    calls = []
    def run(command, **kwargs):
        calls.append((command, kwargs))
        return subprocess.CompletedProcess(command, 0, json.dumps({"ok": True, "report": value}), "PRIVATE_STDERR_SENTINEL")
    monkeypatch.setattr(stats.subprocess, "run", run)
    assert stats.main(["--period", "today", "--tz", "UTC", "--json"]) == 0
    captured = capsys.readouterr()
    output = json.loads(captured.out)
    assert output["totals"]["input_tokens"] == 0 and output["totals"]["output_tokens"] is None
    assert captured.err == "" and "PRIVATE_STDERR_SENTINEL" not in captured.out
    kwargs = calls[0][1]
    assert kwargs["timeout"] == 45 and kwargs["capture_output"] and kwargs["text"]
    assert kwargs["cwd"] == Path("/opt/smartbite")
    assert kwargs.get("shell", False) is False and "cleanup=False" in kwargs["input"]


def test_cli_human_format_keeps_null_zero_and_server_units(stats_db):
    seed(stats_db)
    value = operation_report(stats_db, "today", "UTC", now=NOW, cleanup=False).model_dump(mode="json")
    output = stats.human_report(value)
    assert "1+ — 1, 2+ — 0, 3+ — 0; в разные дни — 0" in output
    del value["repeat_presentations"]
    assert "Аккаунты с показами" not in stats.human_report(value)
    assert "0 / нет данных" in output and "p50 / p95, мс" in output
    assert "доля 0–1" in output and "не конверсия одной группы" in output
    assert "stats-synthetic@example.test" not in output and "Синтетический рис" not in output


@pytest.mark.parametrize("kind", ["status", "malformed", "bad_shape", "read_failed", "period", "timeout", "oserror"])
def test_cli_failures_are_closed_without_raw_stdout_stderr_or_exception_values(kind, monkeypatch, capsys):
    private = "PRIVATE_CREDENTIAL_SENTINEL"
    def run(command, **kwargs):
        if kind == "timeout":
            raise subprocess.TimeoutExpired(command, 45, output=private, stderr=private)
        if kind == "oserror":
            raise OSError(private)
        if kind == "status":
            return subprocess.CompletedProcess(command, 1, private, private)
        payload = {
            "malformed": private, "bad_shape": json.dumps({"ok": True, "report": private}),
            "read_failed": json.dumps({"ok": False, "error": private}),
            "period": json.dumps({"ok": False, "error": "invalid_period"}),
        }[kind]
        return subprocess.CompletedProcess(command, 0, payload, private)
    monkeypatch.setattr(stats.subprocess, "run", run)
    assert stats.main(["--json"]) == 1
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err
    assert private not in captured.out + captured.err


def test_remote_deadline_is_shorter_than_host_and_wraps_all_application_imports():
    assert 0 < stats.REMOTE_TIMEOUT_SECONDS < stats.TIMEOUT_SECONDS
    assert "app.database" not in stats.REMOTE_SCRIPT
    assert "app.operation_report" not in stats.REMOTE_SCRIPT
    source = stats.remote_source(stats.parse_args([]))
    ast.parse(source)
    assert "timeout=30" in source and "subprocess.run" in source


@pytest.mark.parametrize("phase", ["import", "connect"])
def test_remote_deadline_kills_and_reaps_hung_worker_without_database(phase, monkeypatch, tmp_path):
    pid_file = tmp_path / "synthetic-worker.pid"
    prefix = "import os, sys, time\nfrom pathlib import Path\nPath(" + repr(str(pid_file)) + ").write_text(str(os.getpid()))\n"
    if phase == "import":
        hang = (
            "class BlockedImport:\n"
            " def find_spec(self, fullname, path=None, target=None):\n"
            "  if fullname == 'sqlalchemy':\n"
            "   time.sleep(2)\n"
            "   raise RuntimeError('PRIVATE_SYNTHETIC_IMPORT')\n"
            "sys.meta_path.insert(0, BlockedImport())\n"
            "import sqlalchemy\n"
        )
    else:
        hang = "def connect():\n time.sleep(2)\nconnect()\n"
    monkeypatch.setattr(stats, "REMOTE_WORKER_SCRIPT", prefix + hang)
    monkeypatch.setattr(stats, "REMOTE_TIMEOUT_SECONDS", 0.4)
    started = time.monotonic()
    result = subprocess.run([sys.executable, "-"], input=stats.remote_source(stats.parse_args([])),
        text=True, capture_output=True, timeout=5)
    assert result.returncode == 124
    assert json.loads(result.stdout) == {"ok": False, "error": "deadline"}
    assert "PRIVATE_SYNTHETIC" not in result.stdout + result.stderr
    assert time.monotonic() - started < 5
    worker_pid = int(pid_file.read_text())
    with pytest.raises(ProcessLookupError):
        os.kill(worker_pid, 0)


@pytest.mark.parametrize("failure", ["stderr", "malformed"])
def test_remote_supervisor_does_not_forward_worker_failure_or_malformed_output(failure, monkeypatch):
    worker = "import sys\nprint('PRIVATE_WORKER_STDERR',file=sys.stderr)\n"
    worker += "raise RuntimeError('PRIVATE_WORKER_EXCEPTION')\n" if failure == "stderr" else "print('PRIVATE_WORKER_STDOUT')\n"
    monkeypatch.setattr(stats, "REMOTE_WORKER_SCRIPT", worker)
    result = subprocess.run([sys.executable, "-"], input=stats.remote_source(stats.parse_args([])),
        text=True, capture_output=True, timeout=5)
    assert result.returncode == 1
    assert json.loads(result.stdout) == {"ok": False, "error": "read_failed"}
    assert "PRIVATE_WORKER" not in result.stdout + result.stderr


def test_remote_supervisor_forwards_success_without_changing_zero_or_null(monkeypatch):
    monkeypatch.setattr(stats, "REMOTE_WORKER_SCRIPT",
        'print(\'{"ok":true,"report":{"totals":{"input_tokens":0,"output_tokens":null}}}\')')
    result = subprocess.run([sys.executable, "-"], input=stats.remote_source(stats.parse_args([])),
        text=True, capture_output=True, timeout=5)
    assert result.returncode == 0
    assert json.loads(result.stdout)["report"]["totals"] == {"input_tokens": 0, "output_tokens": None}


def test_cli_internal_deadline_has_closed_message_without_raw_process_data(monkeypatch, capsys):
    monkeypatch.setattr(stats.subprocess, "run", lambda command, **kwargs:
        subprocess.CompletedProcess(command, 124, "PRIVATE_OUT", "PRIVATE_ERR"))
    assert stats.main(["--json"]) == 1
    result = capsys.readouterr()
    assert result.out == "" and "процесс отчёта остановлен" in result.err
    assert "PRIVATE_" not in result.out + result.err


def test_repeat_groups_use_display_days_and_successful_new_generations_only(stats_db):
    members = [User(email=f"repeat-{i}@example.test", password_salt="s", password_hash="h") for i in range(3)]
    stats_db.add_all(members)
    stats_db.flush()
    a, b, c = (user.id for user in members)
    # Московская полночь, но всё ещё один и тот же день по UTC.
    midnight = NOW.replace(hour=21) - timedelta(days=1)
    minute = timedelta(minutes=1)

    def shown(owner, when, **fields):
        return metric(user_id=owner, occurred_at=when - minute, presented_at=when, **fields)

    stats_db.add_all([
        shown(a, midnight - minute), shown(a, midnight), shown(a, midnight + minute, mode="preferences"),
        shown(b, midnight), shown(b, midnight + minute),
        shown(c, midnight), shown(c, midnight + minute, operation="adjust"),
        shown(c, midnight + minute, operation="replace"), shown(c, midnight + minute, operation="clarify"),
        shown(c, midnight + minute, operation="ai_review"), shown(c, midnight + minute, outcome="refused"),
        metric(user_id=c), shown(None, midnight), shown(None, midnight + minute),
    ])
    stats_db.commit()
    observed = operation_report(stats_db, "7d", "Europe/Moscow", now=NOW, cleanup=False)
    assert observed.repeat_presentations.model_dump() == {
        "one_or_more": 3, "two_or_more": 2, "three_or_more": 1, "multiple_days": 1,
    }
    assert operation_report(stats_db, "7d", "UTC", now=NOW).repeat_presentations.multiple_days == 0
    day = operation_report(stats_db, "today", "Europe/Moscow", now=NOW)
    assert day.repeat_presentations.model_dump() == {
        "one_or_more": 3, "two_or_more": 2, "three_or_more": 0, "multiple_days": 0,
    }
    yesterday = (NOW - timedelta(days=1)).date()
    prev = operation_report(stats_db, "custom", "Europe/Moscow", start=yesterday, end=yesterday, now=NOW)
    assert prev.repeat_presentations.one_or_more == 1
    assert prev.repeat_presentations.two_or_more == 0
    stats_db.delete(members[0])
    stats_db.commit()
    assert operation_report(stats_db, "7d", now=NOW).repeat_presentations.model_dump() == {
        "one_or_more": 2, "two_or_more": 1, "three_or_more": 0, "multiple_days": 0,
    }


@pytest.mark.skipif(configured_engine.dialect.name != "postgresql", reason="Нужна изолированная PostgreSQL")
def test_postgres_repeats_count_once_per_account_across_midnight():
    from uuid import uuid4

    with Session(configured_engine) as db:
        def snapshot():
            return operation_report(db, "7d", "Europe/Moscow", now=NOW, cleanup=False).repeat_presentations

        before = snapshot()
        member = User(email=f"repeat-{uuid4().hex}@example.test", password_salt="s", password_hash="h")
        db.add(member)
        db.flush()
        for hour in (20, 21):
            t = NOW.replace(hour=hour) - timedelta(days=1)
            db.add(metric(user_id=member.id, occurred_at=t, presented_at=t))
        db.flush()
        after = snapshot()
        assert after.one_or_more == before.one_or_more + 1
        assert after.two_or_more == before.two_or_more + 1
        assert after.three_or_more == before.three_or_more
        assert after.multiple_days == before.multiple_days + 1
        db.rollback()
