"""Синтетические проверки отдельного экспорта без приложения, модели и рабочих данных."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from app import metrics_exporter as exporter

NOW = datetime(2026, 12, 19, 3, 0, tzinfo=timezone.utc)


def report(**changes):
    value = {
        "period": "today", "timezone": "Europe/Moscow",
        "start_date": "2026-12-19", "end_date": "2026-12-19",
        "totals": {
            "requests": 4, "successful_requests": 3, "provider_attempts": 6,
            "success_rate": 0.75, "latency_p50_ms": 1250, "latency_p95_ms": 3000.5,
            "http_429": 0, "http_503": 2, "input_tokens": 0,
            "output_tokens": None, "thought_tokens": 8, "total_tokens": 99,
        },
        "by_operation": [
            {"operation": "generate", "mode": "from_products", "provider": "gemini",
             "outcomes": {"success": 2, "timeout": 1}},
            {"operation": "ai_review", "mode": "preferences", "provider": "qwen",
             "outcomes": {"success": 1}},
        ],
        "product_activity": dict(zip(exporter.ACTIONS, (8, 3, 2, 1, 2, 1))),
        # Эти поля намеренно не входят в разрешённую сериализацию.
        "coverage": "private text must never appear",
        "email": "private@example.test", "diagnosis": "private condition",
    }
    value.update(changes)
    return value


def snapshot(**changes):
    return exporter.snapshot_from_report(report(**changes))


def cache_with_snapshot():
    clock = [NOW]
    cache = exporter.SnapshotCache(clock=lambda: clock[0])
    cache.success(snapshot())
    return cache, clock


def metric_lines(cache):
    return [line for line in cache.render().splitlines() if not line.startswith("#")]


def test_projection_has_exact_units_and_unknown_is_not_zero():
    cache, _ = cache_with_snapshot()
    text = cache.render()
    assert "smartbite_report_requests 4\n" in text
    assert "smartbite_report_successful_requests 3\n" in text
    assert "smartbite_report_success_ratio 0.75\n" in text
    assert 'smartbite_report_latency_seconds{quantile="0.5"} 1.25\n' in text
    assert 'smartbite_report_latency_seconds{quantile="0.95"} 3.0005\n' in text
    assert 'smartbite_report_http_responses{code="429"} 0\n' in text
    assert 'smartbite_report_token_count{type="input"} 0\n' in text
    assert 'smartbite_report_token_count{type="thought"} 8\n' in text
    assert 'smartbite_report_token_count{type="output"}' not in text
    assert "private" not in text and "example.test" not in text
    assert all(line.endswith(" gauge") for line in text.splitlines() if line.startswith("# TYPE"))
    assert not any(word in text for word in ("_bucket", "_sum", "_count_total", "counter"))


def test_operation_labels_and_activity_are_allowlisted_and_do_not_mix_ai_review_with_requests():
    cache, _ = cache_with_snapshot()
    lines = metric_lines(cache)
    assert 'smartbite_report_operations{mode="from_products",operation="generate",outcome="timeout",provider="gemini"} 1' in lines
    assert 'smartbite_report_operations{mode="preferences",operation="ai_review",outcome="success",provider="qwen"} 1' in lines
    assert 'smartbite_report_activity{action="saved"} 3' in lines
    assert "smartbite_report_requests 4" in lines


def test_empty_day_has_zero_counts_without_invented_ratio_latency_or_tokens():
    source = report(by_operation=[])
    source["totals"].update({key: 0 for key in ("requests", "successful_requests", "provider_attempts", "http_429", "http_503")})
    source["totals"].update({key: None for key in ("success_rate", "latency_p50_ms", "latency_p95_ms",
                                                  "input_tokens", "output_tokens", "thought_tokens", "total_tokens")})
    source["product_activity"] = dict.fromkeys(exporter.ACTIONS, 0)
    cache = exporter.SnapshotCache(clock=lambda: NOW)
    cache.success(exporter.snapshot_from_report(source))
    lines = metric_lines(cache)
    assert "smartbite_report_requests 0" in lines
    assert "smartbite_report_read_success 1" in lines
    assert not any(line.startswith(("smartbite_report_token_count", "smartbite_report_success_ratio",
                                    "smartbite_report_latency_seconds", "smartbite_report_operations")) for line in lines)


@pytest.mark.parametrize("section,key,value", [
    ("totals", "requests", True), ("totals", "requests", -1),
    ("totals", "requests", 3.5), ("totals", "success_rate", 1.1),
    ("totals", "success_rate", float("nan")), ("totals", "latency_p50_ms", float("inf")),
    ("totals", "input_tokens", "secret"), ("totals", "input_tokens", 10 ** 400),
    ("product_activity", "saved", None),
])
def test_bad_numbers_fail_closed(section, key, value):
    source = report()
    source[section][key] = value
    with pytest.raises(exporter.ExportError):
        exporter.snapshot_from_report(source)


@pytest.mark.parametrize("field,value", [
    ("operation", "private@example.test"), ("provider", 'gemini"\nprivate'),
    ("mode", "health-context"), ("outcomes", {"private-review": 1}),
])
def test_unknown_categories_cannot_become_prometheus_labels(field, value):
    source = report()
    source["by_operation"][0][field] = value
    with pytest.raises(exporter.ExportError):
        exporter.snapshot_from_report(source)


@pytest.mark.parametrize("changes", [
    {"period": "7d"}, {"timezone": "UTC"}, {"start_date": "2026-12-18"},
    {"start_date": "2026-02-30", "end_date": "2026-02-30"},
])
def test_wrong_calendar_slice_is_rejected(changes):
    with pytest.raises(exporter.ExportError):
        snapshot(**changes)


def test_duplicate_series_and_inconsistent_success_counts_are_rejected():
    source = report()
    source["by_operation"].append(deepcopy(source["by_operation"][0]))
    with pytest.raises(exporter.ExportError):
        exporter.snapshot_from_report(source)
    source = report()
    source["totals"]["successful_requests"] = 5
    with pytest.raises(exporter.ExportError):
        exporter.snapshot_from_report(source)


def test_wire_roundtrip_is_closed_and_does_not_send_unselected_report_fields():
    payload = exporter.encode_snapshot(snapshot())
    assert exporter.decode_snapshot(payload) == snapshot()
    assert set(payload) == {"ok", "day", "samples"}
    serialized = json.dumps(payload)
    assert "private" not in serialized and "example.test" not in serialized
    assert "coverage" not in serialized and "diagnosis" not in serialized
    payload["email"] = "private@example.test"
    with pytest.raises(exporter.ExportError):
        exporter.decode_snapshot(payload)


@pytest.mark.parametrize("mutate", [
    lambda payload: payload.update(ok=False),
    lambda payload: payload.update(samples=[]),
    lambda payload: payload["samples"].append({"name": "requests", "labels": {}, "value": 4}),
    lambda payload: payload["samples"][0].update(extra="private"),
    lambda payload: payload["samples"][0].update(name="private"),
    lambda payload: payload["samples"][0].update(labels={"email": "private@example.test"}),
])
def test_invalid_worker_wire_is_not_exposed(mutate):
    payload = exporter.encode_snapshot(snapshot())
    mutate(payload)
    with pytest.raises(exporter.ExportError):
        exporter.decode_snapshot(payload)


def test_cache_failure_keeps_known_same_day_values_and_marks_read_failure():
    cache, clock = cache_with_snapshot()
    clock[0] += timedelta(seconds=60)
    cache.failure()
    lines = metric_lines(cache)
    assert "smartbite_report_requests 4" in lines
    assert "smartbite_report_snapshot_age_seconds 60.0" in lines
    assert "smartbite_report_read_success 0" in lines
    assert not cache.is_ready()
    cache.success(snapshot())
    assert cache.is_ready()
    assert "smartbite_report_snapshot_age_seconds 0" in cache.render()


def test_never_observed_is_absent_and_not_a_fake_zero_snapshot():
    cache = exporter.SnapshotCache(clock=lambda: NOW)
    cache.failure()
    assert metric_lines(cache) == ["smartbite_report_read_success 0"]
    assert not cache.is_ready()


def test_max_age_boundary_and_expired_values_are_hidden():
    cache, clock = cache_with_snapshot()
    clock[0] += timedelta(seconds=exporter.MAX_SNAPSHOT_AGE_SECONDS)
    assert cache.is_ready()
    clock[0] += timedelta(microseconds=1)
    assert not cache.is_ready()
    lines = metric_lines(cache)
    assert "smartbite_report_read_success 0" in lines
    assert not any(line.startswith("smartbite_report_requests") for line in lines)
    assert any(line.startswith("smartbite_report_last_success_timestamp_seconds ") for line in lines)


def test_moscow_midnight_hides_previous_day_immediately_even_when_age_is_small():
    clock = [datetime(2026, 12, 19, 20, 59, 59, tzinfo=timezone.utc)]
    cache = exporter.SnapshotCache(clock=lambda: clock[0])
    cache.success(snapshot())
    assert cache.is_ready()
    clock[0] += timedelta(seconds=1)
    assert not cache.is_ready()
    assert not any(line.startswith("smartbite_report_requests") for line in metric_lines(cache))
    # Чтение, начавшееся до полуночи и закончившееся после, также отвергается.
    cache.success(snapshot())
    assert not cache.is_ready()
    tomorrow = report(start_date="2026-12-20", end_date="2026-12-20")
    cache.success(exporter.snapshot_from_report(tomorrow))
    assert cache.is_ready()
    assert "smartbite_report_requests 4" in metric_lines(cache)


def test_collect_uses_own_bounded_worker_and_does_not_expose_stderr(monkeypatch):
    calls = []
    def run(command, **kwargs):
        calls.append((command, kwargs))
        return subprocess.CompletedProcess(command, 0, json.dumps(exporter.encode_snapshot(snapshot())), "secret")
    monkeypatch.setattr(exporter.subprocess, "run", run)
    assert exporter.collect_snapshot() == snapshot()
    command, options = calls[0]
    assert command == [sys.executable, "-m", "app.metrics_exporter", "--worker"]
    assert options == {"capture_output": True, "text": True, "check": False,
                       "timeout": exporter.WORKER_TIMEOUT_SECONDS}


@pytest.mark.parametrize("status,stdout", [
    (1, "private stderr"), (0, "not json"), (0, '{"ok":false}'),
    (0, json.dumps({"ok": True, "report": {"email": "private@example.test"}})),
    (0, "x" * (exporter.MAX_WORKER_BYTES + 1)),
])
def test_failed_or_malformed_worker_result_is_closed(monkeypatch, status, stdout):
    monkeypatch.setattr(exporter.subprocess, "run", lambda *args, **kwargs:
                        subprocess.CompletedProcess(args[0], status, stdout, "private password"))
    with pytest.raises(exporter.ExportError) as error:
        exporter.collect_snapshot()
    assert str(error.value) == ""


@pytest.mark.parametrize("failure", [OSError("private connection"), subprocess.TimeoutExpired("private", 1)])
def test_worker_start_or_deadline_errors_have_no_raw_message(monkeypatch, failure):
    def fail(*args, **kwargs):
        raise failure
    monkeypatch.setattr(exporter.subprocess, "run", fail)
    with pytest.raises(exporter.ExportError) as error:
        exporter.collect_snapshot()
    assert str(error.value) == ""


def test_real_blocked_worker_is_killed_and_reaped_before_collect_returns(tmp_path):
    pid_file = tmp_path / "synthetic-worker.pid"
    code = "import os,pathlib,time; pathlib.Path(" + repr(str(pid_file)) + ").write_text(str(os.getpid())); time.sleep(20)"
    start = time.monotonic()
    with pytest.raises(exporter.ExportError):
        exporter.collect_snapshot(command=[sys.executable, "-c", code], timeout=0.4)
    assert time.monotonic() - start < 3
    assert pid_file.exists()
    with pytest.raises(ProcessLookupError):
        os.kill(int(pid_file.read_text()), 0)


def test_worker_uses_native_readonly_session_and_shared_report_without_commit(monkeypatch):
    from app import database, operation_report
    statements, report_calls, exits = [], [], []
    class Session:
        def __enter__(self):
            return self
        def __exit__(self, *args):
            exits.append(True)
        def get_bind(self):
            return SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))
        def execute(self, statement):
            statements.append(str(statement))
        def commit(self):
            pytest.fail("Экспортер не должен делать commit")
    def aggregate(db, **options):
        assert isinstance(db, Session)
        report_calls.append(options)
        return SimpleNamespace(model_dump=lambda **kwargs: report())
    monkeypatch.setattr(database, "SessionLocal", Session)
    monkeypatch.setattr(operation_report, "operation_report", aggregate)
    assert exporter.read_snapshot() == snapshot()
    assert statements == ["SET TRANSACTION READ ONLY", "SET LOCAL statement_timeout = '5000ms'",
                          "SET LOCAL lock_timeout = '2000ms'"]
    assert report_calls == [{"period": "today", "timezone_name": "Europe/Moscow", "cleanup": False}]
    assert exits == [True]


def test_worker_refuses_non_postgres_before_queries_and_closes_session(monkeypatch):
    from app import database
    exits = []
    class Session:
        def __enter__(self):
            return self
        def __exit__(self, *args):
            exits.append(True)
        def get_bind(self):
            return SimpleNamespace(dialect=SimpleNamespace(name="sqlite"))
        def execute(self, statement):
            pytest.fail("Не должно быть запроса к неподдерживаемой БД")
    monkeypatch.setattr(database, "SessionLocal", Session)
    with pytest.raises(exporter.ExportError):
        exporter.read_snapshot()
    assert exits == [True]


def test_worker_json_closes_all_import_or_database_exceptions(monkeypatch, capsys):
    monkeypatch.setattr(exporter.logging, "disable", lambda *_: None)
    def fail():
        raise RuntimeError("private connection and password")
    monkeypatch.setattr(exporter, "read_snapshot", fail)
    assert exporter.worker_main() == 0
    assert json.loads(capsys.readouterr().out) == {"ok": False}


def test_worker_success_json_contains_only_closed_snapshot(monkeypatch, capsys):
    monkeypatch.setattr(exporter.logging, "disable", lambda *_: None)
    monkeypatch.setattr(exporter, "read_snapshot", snapshot)
    assert exporter.worker_main() == 0
    assert exporter.decode_snapshot(json.loads(capsys.readouterr().out)) == snapshot()


@pytest.fixture
def http_exporter():
    cache, clock = cache_with_snapshot()
    server = exporter.ExportServer(("127.0.0.1", 0), exporter.make_handler(cache))
    worker = threading.Thread(target=lambda: server.serve_forever(poll_interval=0.01))
    worker.start()
    try:
        yield cache, clock, server.server_port
    finally:
        server.shutdown()
        worker.join(timeout=2)
        server.server_close()
        assert not worker.is_alive()


def request(port, path, method="GET"):
    connection = HTTPConnection("127.0.0.1", port, timeout=2)
    try:
        connection.request(method, path)
        response = connection.getresponse()
        return response.status, dict(response.getheaders()), response.read().decode("utf-8")
    finally:
        connection.close()


def test_http_scrapes_only_cache_and_readiness_is_distinct_from_health(http_exporter, monkeypatch):
    cache, clock, port = http_exporter
    monkeypatch.setattr(exporter, "collect_snapshot", lambda: pytest.fail("Scrape не должен обращаться к БД"))
    for _ in range(3):
        status, headers, body = request(port, "/metrics")
        assert status == 200 and headers["Cache-Control"] == "no-store"
        assert headers["Content-Type"].startswith("text/plain; version=0.0.4")
        assert "smartbite_report_requests 4" in body
    assert request(port, "/ready")[0] == 200
    cache.failure()
    assert request(port, "/ready")[0] == 503
    assert request(port, "/health")[0] == 200
    assert request(port, "/metrics")[0] == 200
    clock[0] += timedelta(seconds=200)
    assert "smartbite_report_requests 4" not in request(port, "/metrics")[2]
    assert request(port, "/unknown")[0] == 404


def test_http_does_not_log_request_paths_or_query_values(http_exporter, capsys):
    _, _, port = http_exporter
    assert request(port, "/metrics?private@example.test")[0] == 404
    captured = capsys.readouterr()
    assert "private" not in captured.err and "private" not in captured.out


def test_sampling_is_serial_bounded_and_failure_does_not_clear_previous_snapshot():
    cache, _ = cache_with_snapshot()
    stop = threading.Event()
    calls = []
    def collect():
        calls.append(True)
        stop.set()
        raise exporter.ExportError
    exporter.sampling_loop(cache, stop, collect=collect, interval=1)
    assert calls == [True]
    assert not cache.is_ready()
    assert "smartbite_report_requests 4" in metric_lines(cache)


def test_sampler_does_not_start_work_after_stop():
    stop = threading.Event()
    stop.set()
    exporter.sampling_loop(exporter.SnapshotCache(), stop,
                           collect=lambda: pytest.fail("После остановки чтение не стартует"))


def test_cli_rejects_unknown_arguments_without_starting_server(capsys):
    assert exporter.main(["--private"]) == 2
    assert "Неподдерживаемые параметры" in capsys.readouterr().err


def test_cli_worker_dispatch_avoids_server(monkeypatch):
    monkeypatch.setattr(exporter, "worker_main", lambda: 7)
    assert exporter.main(["--worker"]) == 7


def test_module_import_contains_no_app_imports_before_worker():
    import ast
    tree = ast.parse(Path(exporter.__file__).read_text())
    for node in tree.body:
        if isinstance(node, ast.ImportFrom):
            assert not node.level and not (node.module or "").startswith(("app", "sqlalchemy"))
        elif isinstance(node, ast.Import):
            assert not any(name.name.startswith(("app", "sqlalchemy")) for name in node.names)
