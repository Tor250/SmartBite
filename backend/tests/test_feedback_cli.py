"""CLI работает только на синтетике, без Docker и настоящей БД."""
import importlib.util
import json
from pathlib import Path
import subprocess
from types import SimpleNamespace

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts/feedback_reports.py"
spec = importlib.util.spec_from_file_location("feedback_operator_cli", SCRIPT)
cli = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cli)


@pytest.mark.parametrize("arguments", [
    ["--limit", "0"], ["--limit", "101"], ["--offset", "-1"],
    ["--id", "0"], ["--kind", "bad"],
])
def test_invalid_options_stop_before_docker(arguments, monkeypatch):
    monkeypatch.setattr(cli.subprocess, "run", lambda *a, **k: pytest.fail("Docker не нужен"))
    with pytest.raises(SystemExit):
        cli.parse_args(arguments)


def test_command_uses_all_three_prescribed_compose_files():
    command = cli.compose_command()
    assert command.count("-f") == 3
    assert "deploy/compose.egress.yaml" in " ".join(command)
    assert "deploy/compose.release.yaml" in " ".join(command)
    assert command[-5:] == ["exec", "-T", "backend", "python", "-"]
    assert not any(word in command for word in ("up", "down", "logs", "--env"))


def test_readonly_and_bounded_supervisor_contract():
    source = cli.remote_source(cli.parse_args(["--id", "3"]))
    compile(source, "<synthetic-supervisor>", "exec")
    assert "SET TRANSACTION READ ONLY" in source and "statement_timeout" in source and "lock_timeout" in source
    assert "timeout=30" in source
    assert "commit(" not in source and "prune_" not in source
    assert "getenv" not in source and "environ" not in source


@pytest.mark.parametrize("result", [
    SimpleNamespace(returncode=1, stdout="private", stderr="private"),
    SimpleNamespace(returncode=0, stdout="private-invalid-json", stderr="private"),
])
def test_bad_backend_response_is_closed(result, monkeypatch, capsys):
    monkeypatch.setattr(cli.subprocess, "run", lambda *a, **k: result)
    assert cli.main([]) == 1
    out = capsys.readouterr()
    assert "private" not in out.out + out.err and "Обратная связь недоступна" in out.err


def test_default_summary_and_explicit_detail_output(monkeypatch, capsys):
    monkeypatch.setattr(cli, "fetch_records", lambda args: [{"id": 3, "reason_code": "none"}])
    assert cli.main(["--json"]) == 0
    assert json.loads(capsys.readouterr().out)["records"][0]["id"] == 3
    monkeypatch.setattr(cli, "fetch_records", lambda args: [{"id": 3, "input": {"description": "\x1b[31mСинтетика"}}])
    assert cli.main(["--id", "3"]) == 0
    assert "\x1b" not in capsys.readouterr().out


def test_host_timeout_does_not_leak_or_retry(monkeypatch, capsys):
    calls = []
    def run(*a, **k):
        calls.append(k["timeout"])
        raise subprocess.TimeoutExpired("private-command", 45)
    monkeypatch.setattr(cli.subprocess, "run", run)
    assert cli.main([]) == 1 and calls == [45]
    assert "private" not in capsys.readouterr().err


def test_problem_filter_is_explicit_in_remote_options():
    args = cli.parse_args(["--kind", "problem"])
    source = cli.remote_source(args)
    assert "problem" in source and "list_feedback" in source
